"""Product help search and filter — the backend loader for the JSON export
of frontend/src/lib/workflowCatalog.ts.

Ranking is token overlap with extra weight on title and href. A topic is
shown only when every listed module is installed, or the module is "base".
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_CATALOG: dict[str, Any] | None = None


def _load_catalog() -> dict[str, Any]:
    global _CATALOG
    if _CATALOG is not None:
        return _CATALOG
    path = Path(__file__).parent / "data" / "product_help.json"
    with open(path, encoding="utf-8") as f:
        _CATALOG = json.load(f)
    return _CATALOG


def _tokens(s: str) -> set[str]:
    """Tokenize a string into lowercase words."""
    return set(s.lower().split())


def _rank_topic(topic: dict[str, Any], query_tokens: set[str]) -> int:
    """Rank a topic by token overlap. Higher = better match."""
    score = 0
    # Title gets 3 points per match
    title_tokens = _tokens(topic.get("title", ""))
    score += 3 * len(query_tokens & title_tokens)
    
    # Href gets 2 points per match
    href_tokens = _tokens(topic.get("href", ""))
    score += 2 * len(query_tokens & href_tokens)
    
    # Explanation gets 1 point per match
    expl_tokens = _tokens(topic.get("explanation", ""))
    score += len(query_tokens & expl_tokens)
    
    # Tags get 1 point per match
    tag_tokens = set()
    for tag in topic.get("tags", []):
        tag_tokens.update(_tokens(tag))
    score += len(query_tokens & tag_tokens)
    
    return score


def _topic_visible(topic: dict[str, Any], enabled_modules: set[str]) -> bool:
    """A topic is visible when every required module is installed, or is base."""
    required = topic.get("modules", ["base"])
    if not required:
        return True
    return all(mod == "base" or mod in enabled_modules for mod in required)


def search_product_help(
    query: str,
    enabled_modules: set[str],
    limit: int = 3,
) -> list[dict[str, Any]]:
    """Search the product help catalog by query string.
    
    Returns at most `limit` topics, filtered by installed modules and
    ranked by token overlap. Each result includes id, title, kind, href,
    explanation, steps, gl, tags, modules, segment.
    """
    catalog = _load_catalog()
    query_tokens = _tokens(query)
    if not query_tokens:
        return []
    
    candidates = []
    for topic in catalog.get("topics", []):
        if not _topic_visible(topic, enabled_modules):
            continue
        score = _rank_topic(topic, query_tokens)
        if score > 0:
            candidates.append((score, topic))
    
    # Sort by score descending, then by title for stability
    candidates.sort(key=lambda x: (-x[0], x[1].get("title", "")))
    
    # Return at most limit topics, without the score
    return [
        {
            "id": t["id"],
            "title": t["title"],
            "kind": t["kind"],
            "href": t["href"],
            "explanation": t["explanation"],
            "steps": t.get("steps", []),
            "gl": t.get("gl", ""),
            "tags": t.get("tags", []),
            "modules": t.get("modules", ["base"]),
            "segment": t["segment"],
        }
        for _, t in candidates[:limit]
    ]


def list_product_help(
    enabled_modules: set[str],
    kind: str | None = None,
    q: str | None = None,
    limit: int = 30,
) -> dict[str, Any]:
    """List product help topics with optional filters.
    
    Args:
        enabled_modules: Set of installed module IDs
        kind: Optional filter by catalog kind (tenant/segment/workflow/form/report/screen)
        q: Optional query string for token-subset filtering
        limit: Maximum number of results (default 30)
    
    Returns:
        {"total": int, "topics": [...]}
    """
    catalog = _load_catalog()
    all_topics = catalog.get("topics", [])
    
    # Filter by module visibility
    visible = [t for t in all_topics if _topic_visible(t, enabled_modules)]
    
    # Filter by kind
    if kind:
        visible = [t for t in visible if t.get("kind") == kind]
    
    # Filter by query tokens (all query tokens must appear somewhere in the topic)
    if q:
        q_tokens = _tokens(q)
        filtered = []
        for topic in visible:
            # Collect all tokens from title, explanation, tags
            topic_tokens = _tokens(topic.get("title", ""))
            topic_tokens.update(_tokens(topic.get("explanation", "")))
            topic_tokens.update(_tokens(topic.get("href", "")))
            for tag in topic.get("tags", []):
                topic_tokens.update(_tokens(tag))
            # Include if all query tokens are present
            if q_tokens.issubset(topic_tokens):
                filtered.append(topic)
        visible = filtered
    
    # Sort by title for stable ordering
    visible.sort(key=lambda x: x.get("title", ""))
    
    # Limit results
    capped = visible[:limit]
    
    return {
        "total": len(visible),
        "topics": [
            {
                "id": t["id"],
                "title": t["title"],
                "kind": t["kind"],
                "href": t["href"],
                "explanation": t["explanation"],
                "steps": t.get("steps", []),
                "gl": t.get("gl", ""),
                "tags": t.get("tags", []),
                "modules": t.get("modules", ["base"]),
                "segment": t["segment"],
            }
            for t in capped
        ],
    }
