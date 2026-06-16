from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from typing import Callable, Protocol, TextIO

from .client import OzonBlockedError, OzonRequestError, OzonSearchClient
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
    return parser


def build_scaffold_response(
    query: str,
    sku: str,
    *,
    client: SearchClient | None = None,
    base_url: str = "https://www.ozon.ru/search/",
    headless: bool = False,
) -> dict[str, object]:
    resolved_client = client or OzonSearchClient(base_url=base_url, headless=headless)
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
    client: SearchClient | None = None,
    sleep: Callable[[float], None] = time.sleep,
    output_stream: TextIO | None = None,
    error_stream: TextIO | None = None,
) -> int:
    if repeat < 1:
        raise ValueError("repeat must be at least 1")
    if interval < 0:
        raise ValueError("interval must not be negative")

    resolved_client = client or OzonSearchClient(base_url=base_url, headless=headless)
    resolved_output_stream = output_stream or sys.stdout
    resolved_error_stream = error_stream or sys.stderr

    try:
        for run_index in range(repeat):
            payload = build_scaffold_response(
                query, sku, client=resolved_client, base_url=base_url, headless=headless
            )
            json.dump(payload, resolved_output_stream, ensure_ascii=False)
            resolved_output_stream.write("\n")
            if run_index + 1 < repeat:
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
    )


if __name__ == "__main__":
    raise SystemExit(main())
