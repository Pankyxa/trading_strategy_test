from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from typing import Callable, Protocol, TextIO

from tqdm import tqdm

from .client import DEFAULT_CDP_URL, OzonBlockedError, OzonRequestError, OzonSearchClient
from .parser import SearchResult


class SearchClient(Protocol):
    def search(self, query: str, sku: str) -> SearchResult: ...


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ozon_parser",
        description="Find an Ozon product by query and SKU.",
    )
    parser.add_argument("--query", required=True, help="Search query")
    parser.add_argument("--sku", required=True, help="Target SKU")
    parser.add_argument(
        "--base-url",
        default="https://www.ozon.ru/search/",
        help="Override the Ozon search base URL for smoke testing",
    )
    parser.add_argument("--repeat", type=int, default=1, help="Run the search multiple times")
    parser.add_argument(
        "--interval",
        type=float,
        default=30.0,
        help="Seconds to wait between repeated runs",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run browser headless (Ozon often blocks headless; default is visible Chrome)",
    )
    parser.add_argument(
        "--cdp",
        nargs="?",
        const=DEFAULT_CDP_URL,
        default=None,
        metavar="URL",
        help=(
            "Attach to an existing Chrome via CDP instead of launching Playwright "
            f"(default URL: {DEFAULT_CDP_URL})"
        ),
    )
    return parser


def _wait_interval(
    seconds: float,
    sleep: Callable[[float], None],
    *,
    progress_stream: TextIO,
) -> None:
    if seconds <= 0:
        return
    with tqdm(
        total=seconds,
        desc="пауза",
        unit="s",
        file=progress_stream,
        leave=False,
    ) as bar:
        remaining = seconds
        while remaining > 0:
            step = min(0.5, remaining)
            sleep(step)
            bar.update(step)
            remaining -= step


def build_scaffold_response(
    query: str,
    sku: str,
    *,
    client: SearchClient | None = None,
    base_url: str = "https://www.ozon.ru/search/",
    headless: bool = False,
    cdp_url: str | None = None,
) -> dict[str, object]:
    resolved_client = client or OzonSearchClient(
        base_url=base_url,
        headless=headless,
        cdp_url=cdp_url,
    )
    try:
        result = resolved_client.search(query=query, sku=sku)
    finally:
        if client is None:
            close = getattr(resolved_client, "close", None)
            if callable(close):
                close()
    return {
        "query": query,
        "sku": sku,
        "status": result.status,
        "position": result.position,
        "page": result.page,
        "total_checked": result.total_checked,
        "timestamp": datetime.now().replace(microsecond=0).isoformat(sep="T"),
    }


def run_searches(
    query: str,
    sku: str,
    *,
    base_url: str = "https://www.ozon.ru/search/",
    repeat: int = 1,
    interval: float = 30.0,
    headless: bool = False,
    cdp_url: str | None = None,
    client: SearchClient | None = None,
    sleep: Callable[[float], None] = time.sleep,
    output_stream: TextIO | None = None,
    error_stream: TextIO | None = None,
    show_progress: bool | None = None,
) -> int:
    if repeat < 1:
        raise ValueError("repeat must be at least 1")
    if interval < 0:
        raise ValueError("interval must not be negative")

    resolved_client = client or OzonSearchClient(
        base_url=base_url,
        headless=headless,
        cdp_url=cdp_url,
    )
    resolved_output_stream = output_stream or sys.stdout
    resolved_error_stream = error_stream or sys.stderr
    use_progress = show_progress if show_progress is not None else resolved_error_stream.isatty()

    try:
        runs: tqdm | range = (
            tqdm(
                range(repeat),
                desc="запуски",
                unit="run",
                file=resolved_error_stream,
            )
            if use_progress and repeat > 1
            else range(repeat)
        )

        for run_index in runs:
            if isinstance(runs, tqdm):
                runs.set_postfix_str(f"{run_index + 1}/{repeat}")
            payload = build_scaffold_response(
                query,
                sku,
                client=resolved_client,
                base_url=base_url,
                headless=headless,
                cdp_url=cdp_url,
            )
            json.dump(payload, resolved_output_stream, ensure_ascii=False)
            resolved_output_stream.write("\n")
            resolved_output_stream.flush()
            if run_index + 1 < repeat:
                if use_progress and interval > 0:
                    _wait_interval(interval, sleep, progress_stream=resolved_error_stream)
                else:
                    sleep(interval)
    except OzonBlockedError as exc:
        print(f"ozon_parser: {exc}", file=resolved_error_stream)
        return 1
    except OzonRequestError as exc:
        print(f"ozon_parser: {exc}", file=resolved_error_stream)
        return 1
    finally:
        close = getattr(resolved_client, "close", None)
        if callable(close):
            close()

    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return run_searches(
        args.query,
        args.sku,
        base_url=args.base_url,
        repeat=args.repeat,
        interval=args.interval,
        headless=args.headless,
        cdp_url=args.cdp,
    )


if __name__ == "__main__":
    raise SystemExit(main())
