"""Ozon parser package."""

from .parser import SearchCard, SearchPageParser, SearchResult, find_sku_in_pages

__all__ = [
    "__version__",
    "SearchCard",
    "SearchPageParser",
    "SearchResult",
    "find_sku_in_pages",
]

__version__ = "0.1.0"
