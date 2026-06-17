from __future__ import annotations

import json
import re
from dataclasses import dataclass
from io import StringIO
from pathlib import Path

import pytest

from ozon_parser.client import OzonBlockedError, OzonRequestError, OzonSearchClient, SearchPageRequest
from ozon_parser.cli import main, run_searches
from ozon_parser.parser import SearchResult


FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@dataclass
class FakeResponse:
    status: int
    body: str = ""

    def text(self) -> str:
        return self.body


class FakeLoader:
    def __init__(self, outcomes: list[object]) -> None:
        self.outcomes = outcomes
        self.requests: list[SearchPageRequest] = []

    def __call__(self, request: SearchPageRequest) -> str:
        self.requests.append(request)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return str(outcome)


class FakePage:
    def __init__(self, responses: list[FakeResponse | None], html: str) -> None:
        self.responses = list(responses)
        self.html = html
        self.goto_calls: list[dict[str, object]] = []
        self.load_states: list[dict[str, object]] = []
        self.selector_waits: list[dict[str, object]] = []
        self.evaluations: list[str] = []
        self.closed = False

    def goto(self, url: str, *, wait_until: str, timeout: int) -> FakeResponse | None:
        self.goto_calls.append({"url": url, "wait_until": wait_until, "timeout": timeout})
        if not self.responses:
            return None
        return self.responses.pop(0)

    def wait_for_load_state(self, state: str, *, timeout: int) -> None:
        self.load_states.append({"state": state, "timeout": timeout})

    def wait_for_selector(self, selector: str, *, timeout: int) -> None:
        self.selector_waits.append({"selector": selector, "timeout": timeout})

    def evaluate(self, script: str) -> None:
        self.evaluations.append(script)

    def content(self) -> str:
        return self.html

    def close(self) -> None:
        self.closed = True


class FakeStealth:
    def __init__(self) -> None:
        self.apply_calls: list[object] = []

    def apply_stealth_sync(self, page_or_context: object) -> None:
        self.apply_calls.append(page_or_context)


class FakeContext:
    def __init__(self, page: FakePage) -> None:
        self.page = page
        self.launch_kwargs: dict[str, object] = {}
        self.closed = False
        self.pages_created = 0

    def new_page(self) -> FakePage:
        self.pages_created += 1
        return self.page

    def close(self) -> None:
        self.closed = True


class FakeChromium:
    def __init__(self, context: FakeContext) -> None:
        self.context = context
        self.launch_calls: list[dict[str, object]] = []
        self.connect_calls: list[str] = []

    def launch_persistent_context(self, **kwargs: object) -> FakeContext:
        self.launch_calls.append(dict(kwargs))
        return self.context

    def connect_over_cdp(self, url: str) -> FakeBrowser:
        self.connect_calls.append(url)
        return FakeBrowser(self.context)


class FakeBrowser:
    def __init__(self, context: FakeContext) -> None:
        self.contexts = [context]
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakePlaywright:
    def __init__(self, chromium: FakeChromium) -> None:
        self.chromium = chromium
        self.stopped = False

    def start(self) -> FakePlaywright:
        return self

    def stop(self) -> None:
        self.stopped = True


def test_client_retries_transient_failure_with_backoff() -> None:
    loader = FakeLoader([OzonRequestError("boom"), load_fixture("ozon_search_found.html")])
    sleeps: list[float] = []

    client = OzonSearchClient(
        fetch_page=loader,
        max_retries=2,
        backoff_base=1.0,
        backoff_cap=10.0,
        jitter=0.0,
        sleep=sleeps.append,
        random_source=lambda: 0.0,
    )

    result = client.fetch_search_page("coffee", 1)

    assert result == load_fixture("ozon_search_found.html")
    assert sleeps == [1.0]
    assert loader.requests == [SearchPageRequest(query="coffee", page=1), SearchPageRequest(query="coffee", page=1)]


def test_client_surfaces_blocked_response_without_traceback() -> None:
    loader = FakeLoader([OzonBlockedError("blocked"), OzonBlockedError("blocked again")])
    client = OzonSearchClient(fetch_page=loader, max_retries=1, jitter=0.0, sleep=lambda _: None)

    with pytest.raises(OzonBlockedError, match="Failed after"):
        client.fetch_search_page("coffee", 1)


def test_client_uses_playwright_stealth_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    html = load_fixture("ozon_search_found.html")
    page = FakePage([FakeResponse(200), FakeResponse(200)], html)
    context = FakeContext(page)
    chromium = FakeChromium(context)
    fake_stealth = FakeStealth()
    monkeypatch.setattr("ozon_parser.client.sync_playwright", lambda: FakePlaywright(chromium))
    monkeypatch.setattr("ozon_parser.client.Stealth", lambda **kwargs: fake_stealth)

    sleeps: list[float] = []
    client = OzonSearchClient(max_retries=0, jitter=0.0, sleep=sleeps.append)
    result = client.fetch_search_page("coffee grinder", 1)
    client.close()

    assert result == html
    assert chromium.launch_calls
    launch_kwargs = chromium.launch_calls[0]
    assert launch_kwargs["headless"] is False
    assert launch_kwargs["ignore_default_args"] == ["--enable-automation"]
    assert "--disable-blink-features=AutomationControlled" in launch_kwargs["args"]
    assert launch_kwargs["locale"] == "ru-RU"
    assert launch_kwargs["timezone_id"] == "Europe/Moscow"
    assert launch_kwargs.get("channel") == "chrome"
    assert launch_kwargs["user_agent"]
    assert launch_kwargs["viewport"] == {"width": 1365, "height": 900}
    assert launch_kwargs["service_workers"] == "block"
    assert fake_stealth.apply_calls == [context]
    assert page.goto_calls == [
        {
            "url": "https://www.ozon.ru/",
            "wait_until": "domcontentloaded",
            "timeout": 15000,
        },
        {
            "url": "https://www.ozon.ru/search/?text=coffee+grinder&page=1",
            "wait_until": "domcontentloaded",
            "timeout": 15000,
        },
    ]
    assert page.selector_waits == [
        {"selector": 'a[href*="/product/"]', "timeout": 15000},
    ]
    assert page.evaluations
    assert sleeps == [1.5, 0.8]
    assert page.closed is True
    assert context.closed is True


def test_client_uses_cdp_without_launching_playwright_chrome(monkeypatch: pytest.MonkeyPatch) -> None:
    html = load_fixture("ozon_search_found.html")
    page = FakePage([FakeResponse(200)], html)
    context = FakeContext(page)
    chromium = FakeChromium(context)
    monkeypatch.setattr("ozon_parser.client.sync_playwright", lambda: FakePlaywright(chromium))
    monkeypatch.setattr("ozon_parser.client.Stealth", lambda **kwargs: FakeStealth())

    client = OzonSearchClient(
        cdp_url="http://127.0.0.1:9222",
        max_retries=0,
        jitter=0.0,
        sleep=lambda _: None,
    )
    result = client.fetch_search_page("coffee grinder", 1)
    client.close()

    assert result == html
    assert chromium.connect_calls == ["http://127.0.0.1:9222"]
    assert chromium.launch_calls == []
    assert page.goto_calls == [
        {
            "url": "https://www.ozon.ru/search/?text=coffee+grinder&page=1",
            "wait_until": "domcontentloaded",
            "timeout": 15000,
        },
    ]


def test_repeat_mode_runs_three_times_and_waits_between_runs() -> None:
    sleeps: list[float] = []

    class FakeClient:
        def __init__(self) -> None:
            self.calls = 0
            self.closed = False

        def search(self, query: str, sku: str) -> SearchResult:
            self.calls += 1
            return SearchResult(
                query=query,
                sku=sku,
                status="found",
                position=self.calls,
                page=1,
                total_checked=1,
            )

        def close(self) -> None:
            self.closed = True

    client = FakeClient()
    output_stream = StringIO()
    error_stream = StringIO()

    exit_code = run_searches(
        "coffee",
        "2002",
        repeat=3,
        interval=30.0,
        client=client,
        sleep=sleeps.append,
        output_stream=output_stream,
        error_stream=error_stream,
        show_progress=False,
    )

    assert exit_code == 0
    assert sleeps == [30.0, 30.0]
    payloads = [
        json.loads(line)
        for line in output_stream.getvalue().splitlines()
        if line.strip()
    ]
    assert len(payloads) == 3
    timestamp_pattern = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
    for payload in payloads:
        assert timestamp_pattern.match(payload["timestamp"])
    assert payloads[0]["timestamp"] != payloads[1]["timestamp"] or payloads[0]["position"] != payloads[1]["position"]
    assert client.closed is True


def test_cli_passes_custom_base_url_to_run_searches(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: dict[str, object] = {}

    def fake_run_searches(query: str, sku: str, **kwargs: object) -> int:
        recorded["query"] = query
        recorded["sku"] = sku
        recorded.update(kwargs)
        return 0

    monkeypatch.setattr("ozon_parser.cli.run_searches", fake_run_searches)

    exit_code = main([
        "--query",
        "coffee",
        "--sku",
        "2002",
        "--base-url",
        "http://127.0.0.1:8765/search/",
    ])

    assert exit_code == 0
    assert recorded["query"] == "coffee"
    assert recorded["sku"] == "2002"
    assert recorded["base_url"] == "http://127.0.0.1:8765/search/"
    assert recorded["repeat"] == 1
    assert recorded["interval"] == 30.0
    assert recorded["headless"] is False


def test_cli_passes_headless_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: dict[str, object] = {}

    def fake_run_searches(query: str, sku: str, **kwargs: object) -> int:
        recorded.update(kwargs)
        return 0

    monkeypatch.setattr("ozon_parser.cli.run_searches", fake_run_searches)

    exit_code = main(["--query", "coffee", "--sku", "2002", "--headless"])

    assert exit_code == 0
    assert recorded["headless"] is True


def test_cli_passes_cdp_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: dict[str, object] = {}

    def fake_run_searches(query: str, sku: str, **kwargs: object) -> int:
        recorded.update(kwargs)
        return 0

    monkeypatch.setattr("ozon_parser.cli.run_searches", fake_run_searches)

    exit_code = main(["--query", "coffee", "--sku", "2002", "--cdp"])

    assert exit_code == 0
    assert recorded["cdp_url"] == "http://127.0.0.1:9222"


def test_repeat_mode_reports_blocked_error_without_traceback(capsys: pytest.CaptureFixture[str]) -> None:
    class FakeClient:
        def search(self, query: str, sku: str) -> SearchResult:
            raise OzonBlockedError(
                "Ozon blocked the request with HTTP 403 after 3 attempts. Slow down requests or try again later."
            )

    exit_code = run_searches(
        "coffee",
        "2002",
        repeat=3,
        interval=30.0,
        client=FakeClient(),
        sleep=lambda _: None,
        show_progress=False,
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "blocked" in captured.err
    assert "Traceback" not in captured.err
