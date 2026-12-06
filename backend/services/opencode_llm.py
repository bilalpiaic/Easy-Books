"""Client for a tenant's local OpenCode server (`opencode serve`).

OpenCode is a model gateway, not a weight server. This module calls only:

- ``GET /api/model`` — chat model ids as ``provider/model``
- ``POST /api/experimental/generate/text`` — one stateless generation

It never calls ``/api/session/.../prompt``. That route runs OpenCode's
coding agent (shell and file edits) on the machine that hosts the server.
The bookkeeping tool loop stays in this app: when tools are offered, the
model is asked to emit ``{"tool_calls":[...]}`` or plain text, and the
existing specialist loop executes the accounting tools.
"""
from __future__ import annotations

import json
import re
from types import SimpleNamespace
from typing import Any, Optional

import httpx

from services.ssrf import public_url_error

GENERATE_PATH = "/api/experimental/generate/text"
MODELS_PATH = "/api/model"
GENERATE_TIMEOUT = 60.0
LIST_TIMEOUT = 10.0

# Model.Info nests these objects; they are not further model catalogs.
_MODEL_META_KEYS = frozenset({
    "capabilities", "compatibility", "cost", "limit", "variants",
    "settings", "headers", "body", "time", "experimental", "status",
})

_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)


class OpenCodeError(Exception):
    """The local OpenCode server could not complete the request."""


def _check_base(base_url: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    if not base:
        raise OpenCodeError("OpenCode server URL is not set")
    err = public_url_error(base, allow_loopback=True)
    if err:
        raise OpenCodeError(err)
    return base


def _auth(username: Optional[str], password: Optional[str]):
    if not password:
        return None
    return (username or "opencode", password)


def split_model(model: str) -> tuple[str, str]:
    """``opencode/ollama/qwen3.5`` → ``("ollama", "qwen3.5")``."""
    rest = model.split("/", 1)[1] if model.startswith("opencode/") else model
    provider, _, model_id = rest.partition("/")
    if not provider or not model_id:
        raise OpenCodeError(
            "OpenCode model must be provider/model, for example ollama/qwen3.5"
        )
    return provider, model_id


def extract_text(payload: Any) -> str:
    data = payload
    if isinstance(payload, dict) and "data" in payload:
        data = payload["data"]
    if isinstance(data, str):
        return data
    if isinstance(data, dict) and isinstance(data.get("text"), str):
        return data["text"]
    raise OpenCodeError("OpenCode response had no assistant text")


def collect_model_tags(payload: Any) -> list[str]:
    """Pull ``provider/model`` chat ids out of ``GET /api/model``.

    Accepts a bare list, a ``{data: [...]}`` envelope, or a provider→model
    map. Embedding and other non-chat types are skipped when ``type`` is set.
    """
    root: Any = payload
    if isinstance(payload, dict):
        if isinstance(payload.get("data"), (list, dict)):
            root = payload["data"]
        elif isinstance(payload.get("models"), (list, dict)):
            root = payload["models"]
    seen: dict[str, None] = {}

    def add(provider: str, model_id: str) -> None:
        provider = provider.strip()
        model_id = model_id.strip()
        if provider and model_id:
            seen.setdefault(f"{provider}/{model_id}", None)

    def walk(node: Any, provider: Optional[str] = None) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item, provider)
            return
        if not isinstance(node, dict):
            return
        prov = node.get("providerID") or node.get("provider_id") or provider
        model_id = node.get("modelID") or node.get("model_id")
        model_type = node.get("type")
        looks_like_model = isinstance(prov, str) and (
            isinstance(model_id, str) or ("name" in node and "capabilities" in node)
        )
        if looks_like_model:
            if model_type in (None, "chat"):
                mid = model_id if isinstance(model_id, str) else ""
                if not mid and isinstance(node.get("id"), str):
                    raw_id = node["id"]
                    prefix = f"{prov}/"
                    mid = raw_id[len(prefix):] if raw_id.startswith(prefix) else raw_id
                if isinstance(prov, str):
                    add(prov, mid)
            return
        # provider → { modelID: Model.Info }
        nested_models = [
            (key, val) for key, val in node.items()
            if key not in _MODEL_META_KEYS and isinstance(val, dict)
        ]
        if provider is None and not node.get("providerID") and nested_models and all(
            "name" in val or "modelID" in val or "capabilities" in val
            or any(isinstance(child, dict) for child in val.values())
            for _, val in nested_models
        ):
            for key, val in nested_models:
                if "modelID" in val or ("name" in val and "capabilities" in val):
                    walk(val, provider=key if not val.get("providerID") else None)
                else:
                    for model_key, model_val in val.items():
                        if isinstance(model_val, dict):
                            enriched = dict(model_val)
                            enriched.setdefault("providerID", key)
                            enriched.setdefault("modelID", model_key)
                            walk(enriched, provider=key)
            return
        for key, val in node.items():
            if key in _MODEL_META_KEYS:
                continue
            if isinstance(val, (list, dict)):
                walk(val, prov if isinstance(prov, str) else None)

    walk(root)
    return list(seen)


def _error_from_response(resp: httpx.Response) -> OpenCodeError:
    if 300 <= resp.status_code < 400:
        return OpenCodeError("OpenCode redirected; redirects are not followed")
    detail = ""
    try:
        body = resp.json()
    except Exception:
        body = None
    if isinstance(body, dict):
        message = body.get("message") or body.get("error") or ""
        if isinstance(message, dict):
            message = message.get("message") or ""
        detail = str(message)[:200]
    elif resp.text:
        detail = resp.text[:200]
    suffix = f": {detail}" if detail else ""
    return OpenCodeError(f"OpenCode returned HTTP {resp.status_code}{suffix}")


def _tool_instructions(tools: list[dict]) -> str:
    lines = [
        "You may call tools to look up this company's books. When you need a tool, "
        "reply with ONLY this JSON object and no other text:",
        '{"tool_calls":[{"name":"<tool>","arguments":{}}]}',
        "arguments is an object of that tool's parameters. More than one tool call is allowed.",
        "When you can answer without a tool, reply in plain text. Do not wrap a plain answer in JSON.",
        "Available tools:",
    ]
    for tool in tools:
        fn = tool.get("function") or {}
        name = fn.get("name") or ""
        description = (fn.get("description") or "").strip().replace("\n", " ")
        params = fn.get("parameters") or {}
        lines.append(f"- {name}: {description}")
        lines.append(f"  parameters: {json.dumps(params, default=str)}")
    return "\n".join(lines)


def fold_messages(messages: list[dict], tools: Optional[list[dict]]) -> str:
    """Flatten chat messages into the single prompt generate/text accepts."""
    blocks: list[str] = []
    if tools:
        blocks.append(_tool_instructions(tools))
    for msg in messages:
        role = str(msg.get("role") or "user")
        content = msg.get("content") or ""
        if not isinstance(content, str):
            content = json.dumps(content, default=str)
        extra = ""
        if msg.get("tool_calls"):
            extra = json.dumps({
                "tool_calls": [
                    {
                        "name": (tc.get("function") or {}).get("name"),
                        "arguments": (tc.get("function") or {}).get("arguments"),
                    }
                    for tc in msg["tool_calls"]
                ]
            })
        if role == "tool":
            blocks.append(f"Tool result:\n{content}")
            continue
        body = content
        if extra:
            body = f"{body}\n{extra}" if body else extra
        blocks.append(f"{role}:\n{body}")
    return "\n\n".join(blocks)


def parse_tool_calls(text: str) -> Optional[list[dict]]:
    """Return tool calls when ``text`` is only the tool-call JSON.

    A fenced block that contains nothing else is accepted. Prose, extra
    keys, or a body that is not that object returns None so the caller
    treats the whole reply as the assistant's text.
    """
    raw = (text or "").strip()
    fenced = _FENCE.fullmatch(raw)
    if fenced:
        raw = fenced.group(1).strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or set(data) != {"tool_calls"}:
        return None
    calls = data["tool_calls"]
    if not isinstance(calls, list) or not calls:
        return None
    parsed: list[dict] = []
    for call in calls:
        if not isinstance(call, dict):
            return None
        name = call.get("name")
        if not isinstance(name, str) or not name.strip():
            return None
        args = call.get("arguments", {})
        if isinstance(args, str):
            try:
                args = json.loads(args or "{}")
            except json.JSONDecodeError:
                return None
        if not isinstance(args, dict):
            return None
        parsed.append({"name": name.strip(), "arguments": args})
    return parsed


def _chunk(*, content: Optional[str] = None, tool_calls: Optional[list] = None, finish_reason: Optional[str] = None):
    delta = SimpleNamespace(content=content, tool_calls=tool_calls)
    choice = SimpleNamespace(delta=delta, finish_reason=finish_reason, message=SimpleNamespace(content=content))
    return SimpleNamespace(choices=[choice])


class _Stream:
    def __init__(self, chunks: list):
        self._chunks = chunks

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        for chunk in self._chunks:
            yield chunk


def _completion(text: str):
    message = SimpleNamespace(content=text)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


async def generate_text(
    *,
    base_url: str,
    username: Optional[str],
    password: Optional[str],
    model: str,
    prompt: str,
    timeout: float = GENERATE_TIMEOUT,
) -> str:
    """POST generate/text and return the assistant text. Raises OpenCodeError."""
    base = _check_base(base_url)
    provider, model_id = split_model(model)
    url = f"{base}{GENERATE_PATH}"
    body = {
        "model": {"providerID": provider, "id": model_id},
        "prompt": prompt,
    }
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            resp = await client.post(url, json=body, auth=_auth(username, password))
    except httpx.RequestError as exc:
        raise OpenCodeError(f"OpenCode server is unreachable: {exc.__class__.__name__}") from exc
    if resp.status_code >= 300:
        raise _error_from_response(resp)
    try:
        payload = resp.json()
    except Exception as exc:
        raise OpenCodeError("OpenCode returned a non-JSON response") from exc
    return extract_text(payload)


def list_chat_models(
    *,
    base_url: str,
    username: Optional[str],
    password: Optional[str],
    timeout: float = LIST_TIMEOUT,
) -> list[str]:
    """GET /api/model and return ``provider/model`` chat tags."""
    base = _check_base(base_url)
    url = f"{base}{MODELS_PATH}"
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            resp = client.get(url, auth=_auth(username, password))
    except httpx.RequestError as exc:
        raise OpenCodeError(f"OpenCode server is unreachable: {exc.__class__.__name__}") from exc
    if resp.status_code >= 300:
        raise _error_from_response(resp)
    try:
        payload = resp.json()
    except Exception as exc:
        raise OpenCodeError("OpenCode returned a non-JSON model list") from exc
    return collect_model_tags(payload)


async def complete(
    *,
    model: str,
    base_url: str,
    username: Optional[str],
    password: Optional[str],
    messages: list[dict],
    tools: Optional[list[dict]],
    stream: bool,
):
    """Run one generate/text call and shape it like a LiteLLM completion.

    Streaming yields a single chunk (generate/text is not token-streaming).
    When ``tools`` is set and the model replies with only the tool-call JSON,
    the chunk carries ``tool_calls`` and ``finish_reason="tool_calls"``.
    Any other body is assistant text.
    """
    prompt = fold_messages(messages, tools or None)
    text = await generate_text(
        base_url=base_url,
        username=username,
        password=password,
        model=model,
        prompt=prompt,
    )
    calls = parse_tool_calls(text) if tools else None
    if not calls:
        if stream:
            return _Stream([_chunk(content=text, finish_reason="stop")])
        return _completion(text)
    tool_calls = []
    for index, call in enumerate(calls):
        tool_calls.append(SimpleNamespace(
            index=index,
            id=f"oc_tool_{index}",
            function=SimpleNamespace(
                name=call["name"],
                arguments=json.dumps(call["arguments"]),
            ),
        ))
    if stream:
        return _Stream([_chunk(tool_calls=tool_calls, finish_reason="tool_calls")])
    return _completion(text)
