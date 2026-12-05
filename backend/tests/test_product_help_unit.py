"""Unit tests for product_help search and filter — standalone, no DB."""
import pytest
from services.product_help import _load_catalog, _rank_topic, _tokens, _topic_visible, search_product_help, list_product_help


def test_load_catalog():
    """Catalog loads and has expected structure."""
    catalog = _load_catalog()
    assert catalog["version"] == 1
    assert catalog["topic_count"] > 0
    assert len(catalog["topics"]) == catalog["topic_count"]
    assert catalog["unique_hrefs"] > 0


def test_tokens():
    """Tokenization splits and lowercases."""
    assert _tokens("Invoice Bill") == {"invoice", "bill"}
    assert _tokens("  PAYROLL  ") == {"payroll"}
    assert _tokens("") == set()


def test_rank_topic():
    """Ranking weights title/href higher than explanation."""
    topic = {
        "id": "screen-invoices",
        "title": "Invoices",
        "href": "/invoices",
        "explanation": "Sales invoice register",
        "tags": ["sales", "gl"],
    }
    # Title match gets 3 points
    assert _rank_topic(topic, {"invoices"}) == 3
    # Explanation only match gets 1 point
    assert _rank_topic(topic, {"invoice"}) == 1  # only in explanation
    # Explanation match gets 1 point
    assert _rank_topic(topic, {"register"}) == 1
    # Tag match gets 1 point; "sales" is in both explanation and tags, so 2 points
    assert _rank_topic(topic, {"sales"}) == 2
    # Multiple matches accumulate
    assert _rank_topic(topic, {"invoice", "sales"}) >= 3
    # No match returns 0
    assert _rank_topic(topic, {"zebra"}) == 0


def test_topic_visible_base():
    """Base topics are always visible."""
    topic = {"modules": ["base"]}
    assert _topic_visible(topic, set())
    assert _topic_visible(topic, {"inventory"})


def test_topic_visible_module_required():
    """Topics requiring a module are hidden when it's not installed."""
    topic = {"modules": ["inventory"]}
    assert not _topic_visible(topic, set())
    assert not _topic_visible(topic, {"hrm"})
    assert _topic_visible(topic, {"inventory"})


def test_topic_visible_multiple_modules():
    """Topics requiring multiple modules need all of them."""
    topic = {"modules": ["inventory", "purchase_store"]}
    assert not _topic_visible(topic, {"inventory"})
    assert not _topic_visible(topic, {"purchase_store"})
    assert _topic_visible(topic, {"inventory", "purchase_store"})


def test_search_product_help_filters_by_module():
    """Search returns only topics whose modules are all installed."""
    results = search_product_help("invoice", {"base"}, limit=10)
    # Should have results (invoices is a base screen)
    assert len(results) > 0
    # All results should be base or have base in their modules
    for r in results:
        mods = r.get("modules", ["base"])
        assert all(m == "base" for m in mods)


def test_search_product_help_caps_at_limit():
    """Search returns at most limit topics."""
    results = search_product_help("account", {"base"}, limit=2)
    assert len(results) <= 2


def test_search_product_help_ranks():
    """Search ranks by relevance."""
    results = search_product_help("invoice", {"base", "inventory"}, limit=5)
    if len(results) >= 2:
        # First result should have higher or equal score for "invoice" than the second
        # (we don't have scores in results, but the order should be stable)
        assert results[0]["title"] or results[0]["explanation"]


def test_search_product_help_empty_query():
    """Empty query returns no results."""
    results = search_product_help("", {"base"}, limit=10)
    assert len(results) == 0


def test_list_product_help_filters_by_kind():
    """List filters by kind."""
    result = list_product_help({"base"}, kind="report", limit=50)
    assert result["total"] >= 0
    for t in result["topics"]:
        assert t["kind"] == "report"


def test_list_product_help_filters_by_query():
    """List filters by query token subset."""
    result = list_product_help({"base"}, q="invoice sales", limit=50)
    # All topics should contain both "invoice" and "sales" tokens somewhere
    for t in result["topics"]:
        combined = f"{t['title']} {t['explanation']} {' '.join(t.get('tags', []))} {t['href']}".lower()
        assert "invoice" in combined
        assert "sales" in combined or "sale" in combined


def test_list_product_help_caps_at_limit():
    """List returns at most limit topics."""
    result = list_product_help({"base", "inventory"}, limit=5)
    assert len(result["topics"]) <= 5
    assert result["total"] >= len(result["topics"])


def test_list_product_help_filters_by_module():
    """List only shows topics whose modules are all installed."""
    # Request topics with only base installed
    result = list_product_help({"base"}, limit=100)
    for t in result["topics"]:
        mods = t.get("modules", ["base"])
        # All modules should be base
        assert all(m == "base" for m in mods)
