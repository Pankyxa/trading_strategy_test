from __future__ import annotations

from pathlib import Path

from ozon_parser.client import OzonSearchClient, SearchPageRequest
from ozon_parser.parser import SearchPageParser, find_sku_in_pages


FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_search_page_parser_handles_malformed_html() -> None:
    parser = SearchPageParser()
    cards = parser.parse(load_fixture("ozon_search_malformed.html"), page_number=1)

    assert [card.sku for card in cards] == ["1001", "1002"]
    assert [card.page_position for card in cards] == [1, 2]


def test_find_sku_in_pages_returns_first_match_across_pages() -> None:
    result = find_sku_in_pages(
        [
            load_fixture("ozon_search_found.html"),
            load_fixture("ozon_search_duplicate.html"),
        ],
        "2002",
        query="phones",
    )

    assert result.status == "found"
    assert result.position == 2
    assert result.page == 1
    assert result.total_checked == 2


def test_find_sku_in_pages_returns_not_found_after_first_100_results() -> None:
    pages = [load_fixture("ozon_search_bulk_page_1.html"), load_fixture("ozon_search_bulk_page_2.html"), load_fixture("ozon_search_bulk_page_3.html")]

    result = find_sku_in_pages(pages, "9999", query="bulk search")

    assert result.status == "not_found"
    assert result.position == "not_found"
    assert result.page is None
    assert result.total_checked == 100


def test_client_builds_search_url_and_uses_injected_fetcher() -> None:
    requested: list[SearchPageRequest] = []

    def fetch_page(request: SearchPageRequest) -> str:
        requested.append(request)
        return load_fixture("ozon_search_found.html")

    client = OzonSearchClient(fetch_page=fetch_page)
    result = client.search("coffee grinder", "2002")

    assert requested == [SearchPageRequest(query="coffee grinder", page=1)]
    assert client.build_search_url("coffee grinder", 1) == "https://www.ozon.ru/search/?text=coffee+grinder&page=1"
    assert result.status == "found"
    assert result.position == 2


def test_find_sku_in_pages_parses_ozon_slug_product_urls() -> None:
    result = find_sku_in_pages(
        [load_fixture("ozon_search_slug_urls.html")],
        "3927544842",
        query="провода зажигания ваз 2107",
    )

    assert result.status == "found"
    assert result.position == 1
    assert result.total_checked == 1


def test_client_builds_search_url_with_custom_base_url() -> None:
    client = OzonSearchClient(base_url="http://127.0.0.1:8765/search/")

    assert client.build_search_url("coffee grinder", 1) == "http://127.0.0.1:8765/search/?text=coffee+grinder&page=1"
