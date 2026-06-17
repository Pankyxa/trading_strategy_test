from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Iterable, Literal

from bs4 import BeautifulSoup

SkuPosition = int | str


@dataclass(frozen=True)
class SearchCard:
    sku: str
    page: int
    page_position: int


@dataclass(frozen=True)
class SearchResult:
    query: str
    sku: str
    status: Literal["found", "not_found"]
    position: SkuPosition
    page: int | None
    total_checked: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


class SearchPageParser:
    _RAW_SKU_PATTERN = re.compile(
        r"(?:data-sku|data-product-id)\s*=\s*[\"'](?P<sku>\d{1,20})[\"']",
        re.IGNORECASE,
    )
    _SKU_PATTERNS = (
        re.compile(r"/product/(?P<sku>\d{1,20})(?:[/?#]|$)"),
        re.compile(r"/product/[^/?#]+-(?P<sku>\d{6,20})(?:[/?#]|$)", re.IGNORECASE),
        re.compile(r"(?:sku|артикул|article)\D*(?P<sku>\d{1,20})", re.IGNORECASE),
    )
    _RAW_PRODUCT_HREF_PATTERN = re.compile(
        r"/product/[^\"'>\s]+-(\d{6,20})/",
        re.IGNORECASE,
    )

    def parse(self, html: str, page_number: int) -> tuple[SearchCard, ...]:
        if not html:
            return ()

        raw_cards = tuple(self._extract_raw_cards(html, page_number))
        if raw_cards:
            return raw_cards

        soup = BeautifulSoup(html, "lxml")
        cards: list[SearchCard] = []
        for node in self._candidate_nodes(soup):
            sku = self._extract_sku(node)
            if sku is None:
                continue
            cards.append(
                SearchCard(
                    sku=sku,
                    page=page_number,
                    page_position=len(cards) + 1,
                )
            )
        return tuple(cards)

    def _extract_raw_cards(self, html: str, page_number: int) -> Iterable[SearchCard]:
        seen: set[str] = set()
        position = 0

        for match in self._RAW_SKU_PATTERN.finditer(html):
            sku = match.group("sku")
            if sku in seen:
                continue
            seen.add(sku)
            position += 1
            yield SearchCard(sku=sku, page=page_number, page_position=position)

        if seen:
            return

        for match in self._RAW_PRODUCT_HREF_PATTERN.finditer(html):
            sku = match.group(1)
            if sku in seen:
                continue
            seen.add(sku)
            position += 1
            yield SearchCard(sku=sku, page=page_number, page_position=position)

    def _candidate_nodes(self, soup: BeautifulSoup):
        selectors = (
            "[data-sku]",
            "[data-product-id]",
            "a[href*='/product/']",
        )
        candidates = list(soup.select(", ".join(selectors)))
        candidate_ids = {id(node) for node in candidates}
        seen: set[int] = set()

        for node in candidates:
            node_id = id(node)
            if node_id in seen:
                continue
            if any(id(parent) in candidate_ids for parent in node.parents):
                continue
            seen.add(node_id)
            yield node

    def _extract_sku(self, node) -> str | None:
        for attr in ("data-sku", "data-product-id"):
            value = node.get(attr)
            sku = self._normalize_sku(value)
            if sku is not None:
                return sku

        for attr in ("href", "content", "data-href"):
            value = node.get(attr)
            sku = self._sku_from_text(value)
            if sku is not None:
                return sku

        return self._sku_from_text(node.get_text(" ", strip=True))

    def _sku_from_text(self, value: str | None) -> str | None:
        if not value:
            return None
        normalized = self._normalize_sku(value)
        if normalized is not None:
            return normalized

        for pattern in self._SKU_PATTERNS:
            match = pattern.search(value)
            if match:
                return match.group("sku")
        return None

    def _normalize_sku(self, value: str | None) -> str | None:
        if value is None:
            return None
        candidate = value.strip()
        if candidate.isdigit():
            return candidate
        return None


def find_sku_in_pages(
    pages: Iterable[str],
    sku: str,
    *,
    query: str = "",
    parser: SearchPageParser | None = None,
    max_results: int = 100,
) -> SearchResult:
    page_parser = parser or SearchPageParser()
    checked = 0

    for page_number, html in enumerate(pages, start=1):
        for card in page_parser.parse(html, page_number):
            checked += 1
            if checked > max_results:
                return SearchResult(
                    query=query,
                    sku=sku,
                    status="not_found",
                    position="not_found",
                    page=None,
                    total_checked=max_results,
                )
            if card.sku == sku:
                return SearchResult(
                    query=query,
                    sku=sku,
                    status="found",
                    position=checked,
                    page=card.page,
                    total_checked=checked,
                )
        if checked >= max_results:
            break

    return SearchResult(
        query=query,
        sku=sku,
        status="not_found",
        position="not_found",
        page=None,
        total_checked=min(checked, max_results),
    )
