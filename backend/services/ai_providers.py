"""Multi-provider LLM registry for the AI Financial Assistant (#117).

Single source of truth for which providers/models exist, how their API
keys resolve (tenant Settings KV wins; ANTHROPIC_API_KEY / XAI_API_KEY
env are a dev/demo fallback for those providers), and what the chat
UI's model dropdown may offer. All key material stays server-side —
callers that need to show key state use mask_key().

Ollama and OpenCode are self-hosted providers, not cloud ones: no fixed
model catalog. Ollama tags are locally pulled model names
(`ai_ollama_models`). OpenCode tags are `provider/model` ids from the
tenant's `opencode serve` (`ai_opencode_models`). Both catalogs on
`PROVIDERS` are empty; the `*_models()` / `*_base_url()` helpers resolve
the tenant settings. OpenCode's optional HTTP Basic password is write-only
and is NOT `settings_key` — a missing password must still list the provider.
Chat reaches OpenCode via services/opencode_llm.py (generate/text), not LiteLLM."""
import os
from typing import Optional

from sqlmodel import Session, select

from models import Settings

PROVIDERS: dict[str, dict] = {
    "anthropic": {
        "label": "Anthropic (Claude)",
        "settings_key": "ai_api_key_anthropic",
        "env_fallback": "ANTHROPIC_API_KEY",
        # claude-sonnet-4-6 kept selectable for tenants already using it
        "models": ["claude-sonnet-5", "claude-sonnet-4-6", "claude-haiku-4-5"],
    },
    "openai": {
        "label": "OpenAI (GPT)",
        "settings_key": "ai_api_key_openai",
        "env_fallback": None,
        "models": ["gpt-4o-mini", "gpt-4o"],
    },
    "gemini": {
        "label": "Google (Gemini)",
        "settings_key": "ai_api_key_gemini",
        "env_fallback": None,
        # Dated gemini-2.5-* IDs are being sunset by Google for newer API
        # keys ("model ... is no longer available to new users" -- a 404
        # from the Gemini API itself, confirmed live 2026-07-14). The
        # "-latest" aliases are Google's own auto-updating pointer to the
        # current recommended model and stay available regardless of
        # account age; dated IDs kept selectable for tenants whose key
        # still has access to them.
        "models": ["gemini-flash-latest", "gemini-pro-latest", "gemini-2.0-flash", "gemini-2.5-flash", "gemini-2.5-pro"],
    },
    # xAI Grok (Cursor Grok family) — LiteLLM routes as `xai/<id>` with
    # XAI_API_KEY / tenant Settings KV. Flagship grok-4.5 matches the
    # Cursor Grok 4.5 line; fast-non-reasoning is the cheap-tier stage.
    "xai": {
        "label": "xAI / Cursor Grok",
        "settings_key": "ai_api_key_xai",
        "env_fallback": "XAI_API_KEY",
        "models": [
            "grok-4.5",
            "grok-4.5-latest",
            "grok-4",
            "grok-4-1-fast-reasoning",
            "grok-4-1-fast-non-reasoning",
            "grok-3-mini",
            "grok-code-fast",
        ],
    },
    "ollama": {
        "label": "Ollama (Local)",
        "settings_key": None,   # no secret -- self-hosted, gated by tagged models instead
        "env_fallback": None,
        "models": [],           # dynamic per tenant; see ollama_models()
    },
    # OpenCode (`opencode serve`) is a local model gateway. Password is
    # optional HTTP Basic and lives outside settings_key so configured_providers
    # does not require one. See opencode_password().
    "opencode": {
        "label": "OpenCode (Local)",
        "settings_key": None,
        "env_fallback": None,
        "models": [],           # dynamic per tenant; see opencode_models()
    },
}

DEFAULT_MODEL = "anthropic/claude-sonnet-5"

OLLAMA_BASE_URL_SETTING = "ai_ollama_base_url"
OLLAMA_MODELS_SETTING = "ai_ollama_models"
OLLAMA_DEFAULT_BASE_URL = "http://localhost:11434"

OPENCODE_BASE_URL_SETTING = "ai_opencode_base_url"
OPENCODE_MODELS_SETTING = "ai_opencode_models"
OPENCODE_USERNAME_SETTING = "ai_opencode_username"
OPENCODE_PASSWORD_SETTING = "ai_opencode_password"
OPENCODE_DEFAULT_BASE_URL = "http://127.0.0.1:4096"
OPENCODE_DEFAULT_USERNAME = "opencode"

# Settings keys that must never leave the server unredacted.
AI_SECRET_SETTINGS_KEYS = frozenset(
    cfg["settings_key"] for cfg in PROVIDERS.values() if cfg["settings_key"]
)


def _setting(session: Session, tenant_id: int, key: str) -> Optional[str]:
    row = session.exec(
        select(Settings).where(Settings.tenant_id == tenant_id, Settings.key == key)
    ).first()
    from services.crypto_secrets import reveal_setting
    return reveal_setting(row.value) if row and row.value else None


def normalize_api_key(value: Optional[str]) -> Optional[str]:
    """Strip paste noise from a cloud API key.

    Whitespace, a leading ``Bearer``, and a matching pair of quotes are
    removed (repeatedly, so ``Bearer 'xai-…'`` and ``'Bearer xai-…'`` both
    collapse). Empty after that is ``None``, so a blank paste does not
    count as a configured provider.
    """
    if value is None:
        return None
    text = value.strip()
    changed = True
    while text and changed:
        changed = False
        if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
            text = text[1:-1].strip()
            changed = True
            continue
        if text.lower().startswith("bearer "):
            text = text[7:].strip()
            changed = True
    return text or None


def key_origin(session: Session, tenant_id: int, provider: str) -> str:
    """Where ``resolve_api_key`` would read from: ``settings``, ``env``, or ``none``.

    Never returns the secret itself. A company key that normalizes to empty
    does not count, so the env fallback is reported instead.
    """
    cfg = PROVIDERS.get(provider)
    if not cfg or not cfg["settings_key"]:
        return "none"
    if normalize_api_key(_setting(session, tenant_id, cfg["settings_key"])):
        return "settings"
    env_name = cfg.get("env_fallback")
    if env_name and normalize_api_key(os.environ.get(env_name)):
        return "env"
    return "none"


def resolve_api_key(session: Session, tenant_id: int, provider: str) -> Optional[str]:
    cfg = PROVIDERS.get(provider)
    if not cfg or not cfg["settings_key"]:
        return None
    tenant_key = normalize_api_key(_setting(session, tenant_id, cfg["settings_key"]))
    if tenant_key:
        return tenant_key
    if cfg["env_fallback"]:
        return normalize_api_key(os.environ.get(cfg["env_fallback"]))
    return None


def _csv_tags(raw: str) -> list[str]:
    """Order preserved, duplicates dropped, blanks filtered."""
    seen: dict[str, None] = {}
    for tag in raw.split(","):
        tag = tag.strip()
        if tag:
            seen.setdefault(tag, None)
    return list(seen)


def ollama_models(session: Session, tenant_id: int) -> list[str]:
    """Tenant-tagged local model names (Settings -> AI), comma-separated in
    storage. Order preserved, duplicates dropped, blanks filtered."""
    return _csv_tags(_setting(session, tenant_id, OLLAMA_MODELS_SETTING) or "")


def ollama_base_url(session: Session, tenant_id: int) -> str:
    return _setting(session, tenant_id, OLLAMA_BASE_URL_SETTING) or OLLAMA_DEFAULT_BASE_URL


def opencode_tag_error(raw: str) -> Optional[str]:
    """Reject a saved tag that is not ``provider/model`` (both sides non-empty)."""
    for tag in raw.split(","):
        tag = tag.strip()
        if not tag:
            continue
        provider, _, model_id = tag.partition("/")
        if not provider or not model_id:
            return (
                "OpenCode model tags must be provider/model, "
                "for example ollama/qwen3.5"
            )
    return None


def opencode_models(session: Session, tenant_id: int) -> list[str]:
    """Tenant-tagged OpenCode model ids (``provider/model``). Invalid tags
    are dropped so a bad row cannot be selected."""
    tags = []
    for tag in _csv_tags(_setting(session, tenant_id, OPENCODE_MODELS_SETTING) or ""):
        provider, _, model_id = tag.partition("/")
        if provider and model_id:
            tags.append(tag)
    return tags


def opencode_effective_base_url(value: Optional[str]) -> str:
    """Blank and a trailing slash use the same server as the default."""
    return (value or "").strip().rstrip("/") or OPENCODE_DEFAULT_BASE_URL


def opencode_effective_username(value: Optional[str]) -> str:
    return (value or "").strip() or OPENCODE_DEFAULT_USERNAME


def opencode_base_url(session: Session, tenant_id: int) -> str:
    return opencode_effective_base_url(_setting(session, tenant_id, OPENCODE_BASE_URL_SETTING))


def opencode_username(session: Session, tenant_id: int) -> str:
    return opencode_effective_username(_setting(session, tenant_id, OPENCODE_USERNAME_SETTING))


def opencode_password(session: Session, tenant_id: int) -> Optional[str]:
    """Optional HTTP Basic password. None when unset — the provider still works."""
    return _setting(session, tenant_id, OPENCODE_PASSWORD_SETTING) or None


def configured_providers(session: Session, tenant_id: int) -> list[dict]:
    """Providers ready to use — the /api/ai/models payload. Cloud providers
    need a resolvable key; Ollama and OpenCode need at least one tagged model.
    OpenCode does not need its optional password."""
    default_model = _setting(session, tenant_id, "ai_default_model") or DEFAULT_MODEL
    out = []
    local_tags = {
        "ollama": ollama_models,
        "opencode": opencode_models,
    }
    for provider, cfg in PROVIDERS.items():
        if provider in local_tags:
            tags = local_tags[provider](session, tenant_id)
            if not tags:
                continue
            out.append({
                "provider": provider,
                "label": cfg["label"],
                "models": [f"{provider}/{m}" for m in tags],
            })
            continue
        if resolve_api_key(session, tenant_id, provider) is None:
            continue
        out.append({
            "provider": provider,
            "label": cfg["label"],
            "models": [f"{provider}/{m}" for m in cfg["models"]],
        })
    # The tenant default only counts if its provider is configured;
    # otherwise fall back to the FIRST configured provider's FIRST model
    # (registry order — deliberately not sorted(), which would put
    # "gpt-4o" ahead of "gpt-4o-mini").
    valid = {m for p in out for m in p["models"]}
    fallback = out[0]["models"][0] if out else None
    for p in out:
        p["default"] = default_model if default_model in valid else fallback
    return out


def validate_model(session: Session, tenant_id: int, model: str) -> tuple[str, Optional[str], Optional[str]]:
    """Return (litellm_model_string, api_key, api_base) or raise ValueError.

    api_key is None for Ollama. For OpenCode it is the optional HTTP Basic
    password (None when unset). api_base is the tenant server URL for Ollama
    and OpenCode, and None for cloud providers."""
    if "/" not in model:
        raise ValueError(f"Unknown model: {model!r}")
    provider, _, model_id = model.partition("/")
    cfg = PROVIDERS.get(provider)
    if not cfg:
        raise ValueError(f"Unknown model: {model!r}")
    if provider == "ollama":
        if model_id not in ollama_models(session, tenant_id):
            raise ValueError(f"Unknown model: {model!r}")
        return model, None, ollama_base_url(session, tenant_id)
    if provider == "opencode":
        if model_id not in opencode_models(session, tenant_id):
            raise ValueError(f"Unknown model: {model!r}")
        return model, opencode_password(session, tenant_id), opencode_base_url(session, tenant_id)
    if model_id not in cfg["models"]:
        raise ValueError(f"Unknown model: {model!r}")
    key = resolve_api_key(session, tenant_id, provider)
    if not key:
        raise ValueError(f"Provider '{provider}' is not configured")
    return model, key, None


# Cheap/fast model per provider — used by the AI chat pipeline's triage
# (routing) and drafting (formatting) stages so only the specialist stage's
# actual analysis pays for the (possibly much pricier) model the user
# selected. No entry for ollama or opencode: self-hosted has no cost-tiering
# concept, so those stages just fall through to whatever model the user picked.
CHEAP_TIER: dict[str, str] = {
    "anthropic": "claude-haiku-4-5",
    "openai": "gpt-4o-mini",
    # "-latest" alias, not a dated ID — see the sunset note on PROVIDERS above.
    "gemini": "gemini-flash-latest",
    "xai": "grok-4-1-fast-non-reasoning",
}


def resolve_cheap_tier(
    session: Session, tenant_id: int,
    litellm_model: str, api_key: Optional[str], api_base: Optional[str],
) -> tuple[str, Optional[str], Optional[str]]:
    """Cheap-tier (model, key, base) for the same provider as `litellm_model`,
    falling back to the exact triple passed in if there's no cheap-tier entry
    for that provider (ollama, opencode) or the mapped model is no longer valid (e.g.
    removed from PROVIDERS) — never raises, always returns something usable.
    """
    provider = litellm_model.partition("/")[0]
    cheap_model_id = CHEAP_TIER.get(provider)
    if not cheap_model_id:
        return litellm_model, api_key, api_base
    try:
        return validate_model(session, tenant_id, f"{provider}/{cheap_model_id}")
    except ValueError:
        return litellm_model, api_key, api_base


def mask_key(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    if len(value) <= 8:
        return "•" * 4
    return "•" * 4 + value[-4:]
