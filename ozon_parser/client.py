from __future__ import annotations

import platform
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from random import random
from typing import Callable, Iterable, Mapping, Sequence
from urllib.parse import urlencode

from playwright.sync_api import Browser, BrowserContext, Error as PlaywrightError
from playwright.sync_api import Playwright, TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright
from playwright_stealth import Stealth

from .parser import SearchPageParser, SearchResult, find_sku_in_pages


DEFAULT_HEADER_PRESETS: tuple[dict[str, str], ...] = (
    {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Referer": "https://www.ozon.ru/",
    },
    {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.8,en-US;q=0.7,en;q=0.6",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Referer": "https://www.ozon.ru/search/",
    },
)

DEFAULT_VIEWPORT = {"width": 1365, "height": 900}
DEFAULT_CDP_URL = "http://127.0.0.1:9222"


def _default_user_agent() -> str:
    if platform.system() == "Darwin":
        return (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        )
    return (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )


DEFAULT_USER_AGENT = _default_user_agent()
DEFAULT_CHROMIUM_ARGS = (
    "--disable-blink-features=AutomationControlled",
    "--disable-infobars",
    "--lang=ru-RU,ru",
)
OZON_HOME_URL = "https://www.ozon.ru/"
_SEARCH_RESULTS_SELECTOR = 'a[href*="/product/"]'
_PRODUCT_PATTERN = re.compile(r"/product/\d+")


def _block_reason(html: str) -> str | None:
    if "Выключите VPN" in html and "Похоже, нет" in html:
        return "geo/vpn"
    if "abt-challenge/incidents/images/warn.png" in html and "Инцидент:" in html:
        return "challenge"
    if re.search(r"<title>\s*Доступ ограничен", html, re.IGNORECASE):
        return "access_restricted"
    return None


class OzonRequestError(RuntimeError):
    pass


class OzonBlockedError(OzonRequestError):
    pass


@dataclass(frozen=True)
class SearchPageRequest:
    query: str
    page: int


class _BrowserSession:
    def __init__(
        self,
        *,
        profile_path: Path,
        timeout_ms: int,
        headers: Mapping[str, str],
        sleep: Callable[[float], None],
        headless: bool = False,
        cdp_url: str | None = None,
    ) -> None:
        self._profile_path = profile_path
        self._timeout_ms = timeout_ms
        self._headers = dict(headers)
        self._sleep = sleep
        self._headless = headless
        self._cdp_url = cdp_url
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._owns_context = True
        self._warmed_up = False
        self._stealth = Stealth(navigator_languages_override=("ru-RU", "ru"))

    def fetch(self, url: str, *, wait_for_results: bool = False) -> str:
        context = self._ensure_context()
        if not self._warmed_up:
            self._warm_up(context)
        page = context.new_page()
        try:
            response = page.goto(url, wait_until="domcontentloaded", timeout=self._timeout_ms)
            try:
                page.wait_for_load_state("networkidle", timeout=self._timeout_ms)
            except PlaywrightTimeoutError:
                pass

            if wait_for_results:
                try:
                    page.wait_for_selector(_SEARCH_RESULTS_SELECTOR, timeout=self._timeout_ms)
                except PlaywrightTimeoutError:
                    pass
                page.evaluate("window.scrollBy(0, Math.min(document.body.scrollHeight, 1200))")
                self._sleep(0.8)

            if response is None:
                raise OzonRequestError(f"Ozon navigation returned no response for {url}")

            html = page.content()
            self._raise_for_block(response.status, url, html)
            return html
        finally:
            page.close()

    def close(self) -> None:
        if self._context is not None and self._owns_context:
            self._context.close()
            self._context = None
        elif self._context is not None:
            self._context = None
        if self._browser is not None:
            self._browser.close()
            self._browser = None
        if self._playwright is not None:
            self._playwright.stop()
            self._playwright = None
        self._warmed_up = False

    def _ensure_context(self) -> BrowserContext:
        if self._context is not None:
            return self._context

        self._playwright = sync_playwright().start()
        if self._cdp_url:
            return self._connect_over_cdp()

        launch_kwargs: dict[str, object] = {
            "user_data_dir": str(self._profile_path),
            "headless": self._headless,
            "args": list(DEFAULT_CHROMIUM_ARGS),
            "ignore_default_args": ["--enable-automation"],
            "locale": "ru-RU",
            "timezone_id": "Europe/Moscow",
            "user_agent": DEFAULT_USER_AGENT,
            "viewport": DEFAULT_VIEWPORT,
            "extra_http_headers": self._headers,
            "service_workers": "block",
            "java_script_enabled": True,
        }
        last_error: PlaywrightError | None = None
        for channel in ("chrome", None):
            try:
                kwargs = dict(launch_kwargs)
                if channel is not None:
                    kwargs["channel"] = channel
                self._context = self._playwright.chromium.launch_persistent_context(**kwargs)
                break
            except PlaywrightError as exc:
                last_error = exc
        if self._context is None:
            raise last_error or PlaywrightError("Failed to launch Chromium")
        self._stealth.apply_stealth_sync(self._context)
        return self._context

    def _connect_over_cdp(self) -> BrowserContext:
        assert self._cdp_url is not None
        assert self._playwright is not None
        self._browser = self._playwright.chromium.connect_over_cdp(self._cdp_url)
        if self._browser.contexts:
            self._context = self._browser.contexts[0]
            self._owns_context = False
        else:
            self._context = self._browser.new_context()
            self._owns_context = True
        self._warmed_up = True
        return self._context

    def _warm_up(self, context: BrowserContext) -> None:
        page = context.new_page()
        try:
            page.goto(OZON_HOME_URL, wait_until="domcontentloaded", timeout=self._timeout_ms)
            self._sleep(1.5)
        finally:
            page.close()
        self._warmed_up = True

    @staticmethod
    def _raise_for_block(status_code: int, url: str, html: str) -> None:
        reason = _block_reason(html)
        if reason == "geo/vpn":
            raise OzonBlockedError(
                "Ozon blocked access (geo/VPN). Disable VPN or use a Russian IP, then retry."
            )
        if reason == "challenge":
            raise OzonBlockedError(
                f"Ozon returned an anti-bot challenge page for {url}. "
                "Try --cdp with your own Chrome or retry later."
            )
        if reason == "access_restricted":
            raise OzonBlockedError(f"Ozon access is restricted for {url}.")

        if status_code == 403:
            raise OzonBlockedError(f"Ozon blocked the request with HTTP 403 for {url}.")

        if status_code in {408, 429, 500, 502, 503, 504}:
            raise OzonRequestError(f"Ozon returned HTTP {status_code} for {url}.")

        if not 200 <= status_code < 300:
            raise OzonRequestError(f"Ozon request failed with HTTP {status_code} for {url}.")


class OzonSearchClient:
    def __init__(
        self,
        *,
        base_url: str = "https://www.ozon.ru/search/",
        timeout: float = 15.0,
        page_size: int = 50,
        max_retries: int = 2,
        backoff_base: float = 0.5,
        backoff_cap: float = 4.0,
        jitter: float = 0.15,
        parser: SearchPageParser | None = None,
        fetch_page: Callable[[SearchPageRequest], str] | None = None,
        header_presets: Sequence[Mapping[str, str]] = DEFAULT_HEADER_PRESETS,
        sleep: Callable[[float], None] | None = None,
        random_source: Callable[[], float] | None = None,
        profile_dir: str | Path | None = None,
        headless: bool = False,
        cdp_url: str | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/") + "/"
        self._timeout = timeout
        self._page_size = page_size
        self._max_retries = max(0, max_retries)
        self._backoff_base = backoff_base
        self._backoff_cap = backoff_cap
        self._jitter = max(0.0, jitter)
        self._parser = parser or SearchPageParser()
        self._fetch_page = fetch_page or self._load_search_page_with_playwright
        self._header_presets = tuple(dict(preset) for preset in header_presets) or ({},)
        self._sleep = sleep or time.sleep
        self._random = random_source or random
        self._headless = headless
        self._cdp_url = cdp_url
        self._profile_dir: tempfile.TemporaryDirectory[str] | None = None
        if profile_dir is None:
            self._profile_dir = tempfile.TemporaryDirectory(prefix="ozon-parser-")
            self._profile_path = Path(self._profile_dir.name)
        else:
            self._profile_path = Path(profile_dir)
        self._browser_session: _BrowserSession | None = None

    def close(self) -> None:
        if self._browser_session is not None:
            self._browser_session.close()
            self._browser_session = None
        if self._profile_dir is not None:
            self._profile_dir.cleanup()
            self._profile_dir = None

    def build_search_url(self, query: str, page: int) -> str:
        return f"{self._base_url}?{urlencode({'text': query, 'page': page})}"

    def _headers_for_attempt(self, attempt: int) -> dict[str, str]:
        preset = self._header_presets[(attempt - 1) % len(self._header_presets)]
        return dict(preset)

    def _retry_delay(self, attempt: int) -> float:
        delay = min(self._backoff_base * (2 ** (attempt - 1)), self._backoff_cap)
        if self._jitter:
            delay += self._random() * self._jitter
        return delay

    def _browser_for_attempt(self, attempt: int) -> _BrowserSession:
        if self._browser_session is None:
            self._browser_session = _BrowserSession(
                profile_path=self._profile_path,
                timeout_ms=int(self._timeout * 1000),
                headers=self._headers_for_attempt(attempt),
                sleep=self._sleep,
                headless=self._headless,
                cdp_url=self._cdp_url,
            )
        return self._browser_session

    def _load_search_page_with_playwright(self, request: SearchPageRequest) -> str:
        url = self.build_search_url(request.query, request.page)
        try:
            return self._browser_for_attempt(1).fetch(url, wait_for_results=True)
        except PlaywrightTimeoutError as exc:
            raise OzonRequestError(f"Ozon request timed out for {url}") from exc
        except PlaywrightError as exc:
            message = str(exc)
            if self._cdp_url and "connect" in message.lower():
                raise OzonRequestError(
                    f"Could not connect to Chrome at {self._cdp_url}. "
                    "Start Chrome with remote debugging, for example:\n"
                    '  /Applications/Google\\ Chrome.app/Contents/MacOS/Google\\ Chrome '
                    '--remote-debugging-port=9222 --user-data-dir="$HOME/.ozon-chrome-profile"'
                ) from exc
            if "Executable doesn't exist" in message:
                raise OzonRequestError(
                    "Playwright browsers are not installed. Run once: "
                    "python3 -m playwright install chromium chromium-headless-shell"
                ) from exc
            raise OzonRequestError(f"Ozon browser request failed for {url}: {exc}") from exc

    def fetch_search_page(self, query: str, page: int) -> str:
        request = SearchPageRequest(query=query, page=page)
        url = self.build_search_url(query, page)
        last_error: Exception | None = None
        blocked_error = False
        attempts = self._max_retries + 1
        use_headless = self._headless

        for attempt in range(1, attempts + 1):
            try:
                if self._browser_session is not None and self._browser_session._headless != use_headless:
                    self._browser_session.close()
                    self._browser_session = None
                return self._fetch_page(request)
            except OzonBlockedError as exc:
                last_error = exc
                blocked_error = True
                if self._browser_session is not None:
                    self._browser_session.close()
                    self._browser_session = None
                if use_headless:
                    use_headless = False
                    self._headless = False
                    continue
            except OzonRequestError as exc:
                last_error = exc

            if attempt < attempts:
                self._sleep(self._retry_delay(attempt))

        if blocked_error:
            detail = str(last_error) if last_error else "Ozon blocked the request."
            raise OzonBlockedError(
                f"{detail} Failed after {attempts} attempts."
            ) from last_error

        if last_error is not None:
            raise OzonRequestError(f"Ozon request failed after {attempts} attempts for {url}: {last_error}") from last_error

        raise OzonRequestError(f"Ozon request failed after {attempts} attempts for {url}")

    def search(self, query: str, sku: str, *, max_results: int = 100) -> SearchResult:
        max_pages = max(1, (max_results + self._page_size - 1) // self._page_size)

        def pages() -> Iterable[str]:
            for page in range(1, max_pages + 1):
                yield self.fetch_search_page(query, page)

        return find_sku_in_pages(
            pages(),
            sku,
            query=query,
            parser=self._parser,
            max_results=max_results,
        )
