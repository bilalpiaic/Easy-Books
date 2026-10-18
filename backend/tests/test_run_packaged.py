"""Tests for run_packaged.backup_db version-aware backup logic."""
import ast
from pathlib import Path
import pytest


from run_packaged import (
    backup_db,
    write_last_version,
    _configure_windows_stdio,
    _ALEMBIC_RUNTIME_MODULES,
    preload_alembic_runtime_modules,
)

BACKEND = Path(__file__).resolve().parents[1]
_FIRST_PARTY_TOP = {
    "models",
    "models_telecom",
    "models_healthcare",
    "models_weaving",
    "models_spinning",
    "models_textile_processing",
    "models_weighbridge",
    "models_pos",
    "models_plc",
    "models_ecommerce",
    "services",
    "scripts",
    "routers",
    "db",
    "auth",
    "local_config",
    "main",
    "run_packaged",
}


def test_backup_skipped_when_no_db(tmp_path):
    """No DB file → no backup created, returns None."""
    db = tmp_path / "database.db"
    result = backup_db(db, tmp_path, "2.6.0")
    assert result is None


def test_backup_skipped_on_same_version(tmp_path):
    """DB exists but version unchanged → no backup."""
    db = tmp_path / "database.db"
    db.write_text("fake db")
    (tmp_path / ".last-app-version").write_text("2.6.0")
    result = backup_db(db, tmp_path, "2.6.0")
    assert result is None


def test_backup_created_on_version_change(tmp_path):
    """DB exists and version has changed → backup created."""
    db = tmp_path / "database.db"
    db.write_text("fake db content")
    (tmp_path / ".last-app-version").write_text("2.5.0")
    result = backup_db(db, tmp_path, "2.6.0")
    assert result is not None
    assert result == tmp_path / "database.db.bak-2.6.0"
    assert result.exists()
    assert result.read_text() == "fake db content"
    assert db.exists()          # original untouched


def test_backup_created_on_first_install(tmp_path):
    """DB exists but no .last-app-version file → backup on first update."""
    db = tmp_path / "database.db"
    db.write_text("data")
    result = backup_db(db, tmp_path, "2.6.0")
    assert result == tmp_path / "database.db.bak-2.6.0"
    assert result.exists()


def test_write_last_version(tmp_path):
    write_last_version(tmp_path, "2.6.0")
    assert (tmp_path / ".last-app-version").read_text() == "2.6.0"


def test_write_last_version_overwrites(tmp_path):
    (tmp_path / ".last-app-version").write_text("2.5.0")
    write_last_version(tmp_path, "2.6.0")
    assert (tmp_path / ".last-app-version").read_text() == "2.6.0"


def test_app_version_reads_version_file(monkeypatch, tmp_path):
    """_app_version() reads VERSION from the bundle dir."""
    import run_packaged
    (tmp_path / "VERSION").write_text("3.1.4")
    monkeypatch.setattr(run_packaged, "_bundle_dir", lambda: tmp_path)
    assert run_packaged._app_version() == "3.1.4"


def test_app_version_fallback_when_no_version_file(monkeypatch, tmp_path):
    """_app_version() returns 'dev' when VERSION file is absent."""
    import run_packaged
    monkeypatch.setattr(run_packaged, "_bundle_dir", lambda: tmp_path)
    assert run_packaged._app_version() == "dev"


def test_run_packaged_print_statements_are_cp1252_safe():
    """Windows desktop spawn uses cp1252; a '→' in print() exits the frozen exe."""
    text = Path(__file__).resolve().parents[1].joinpath("run_packaged.py").read_text(encoding="utf-8")
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("print(") or stripped.startswith("print ("):
            stripped.encode("cp1252")


def test_configure_windows_stdio_allows_arrow_on_cp1252(monkeypatch):
    import io
    import sys
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252", errors="strict", line_buffering=True))
    _configure_windows_stdio()
    print("Backed up DB \u2192 x", flush=True)
    sys.stdout.buffer.seek(0)
    assert b"Backed up DB" in sys.stdout.buffer.getvalue()


def _first_party_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
        for name in names:
            if name.split(".", 1)[0] in _FIRST_PARTY_TOP:
                found.add(name)
    return found


def _static_imports_in(func) -> set[str]:
    src = ast.parse(Path(func.__code__.co_filename).read_text(encoding="utf-8"))
    for node in src.body:
        if isinstance(node, ast.FunctionDef) and node.name == func.__name__:
            names: set[str] = set()
            for child in ast.walk(node):
                if isinstance(child, ast.Import):
                    names.update(alias.name for alias in child.names)
                elif isinstance(child, ast.ImportFrom) and child.module and child.level == 0:
                    names.add(child.module)
            return names
    raise AssertionError(f"function {func.__name__} not found")


def test_alembic_runtime_imports_are_statically_preloaded():
    """3.1.2: packaged migrate() crashed on services.voucher_backfill.

    Alembic scripts are DATA; PyInstaller only bundles modules run_packaged
    imports with a static `import` statement.
    """
    required: set[str] = set()
    required |= _first_party_imports(BACKEND / "alembic" / "env.py")
    for path in (BACKEND / "alembic" / "versions").glob("*.py"):
        required |= _first_party_imports(path)

    preloaded = set(_ALEMBIC_RUNTIME_MODULES)
    static = _static_imports_in(preload_alembic_runtime_modules)
    missing_from_tuple = sorted(required - preloaded)
    missing_from_func = sorted(preloaded - static)
    assert missing_from_tuple == [], (
        "Alembic imports these first-party modules; add a static import in "
        f"preload_alembic_runtime_modules() and _ALEMBIC_RUNTIME_MODULES: {missing_from_tuple}"
    )
    assert missing_from_func == [], (
        f"_ALEMBIC_RUNTIME_MODULES entries missing a static import: {missing_from_func}"
    )
    assert "services.voucher_backfill" in preloaded
    assert "services.voucher_backfill" in static


def test_spec_ships_services_as_data_and_walks_local_packages():
    spec = (BACKEND / "easybooks-backend.spec").read_text(encoding="utf-8")
    assert '("services", "services")' in spec or "('services', 'services')" in spec
    assert "_walk_local_package(" in spec
    assert '_walk_local_package("services")' in spec or "_walk_local_package('services')" in spec
    assert "voucher_backfill" in spec


def test_spec_ships_litellm_model_price_json():
    """3.1.4: frozen import of litellm crashed on a missing package JSON."""
    spec = (BACKEND / "easybooks-backend.spec").read_text(encoding="utf-8")
    assert "collect_data_files" in spec
    assert "litellm" in spec
    assert 'includes=["**/*.json"]' in spec or "includes=['**/*.json']" in spec

    from PyInstaller.utils.hooks import collect_data_files

    datas = collect_data_files("litellm", includes=["**/*.json"])
    priced = [
        (src, dest)
        for src, dest in datas
        if str(src).endswith("model_prices_and_context_window_backup.json")
    ]
    assert priced, "LiteLLM price map JSON must be collected for the frozen backend"
    _src, dest = priced[0]
    assert dest.replace("\\", "/") == "litellm"


def test_run_packaged_starts_trial_clock_before_autoseed():
    text = (BACKEND / "run_packaged.py").read_text(encoding="utf-8")
    assert "start_trial_clock" in text
    assert text.index("start_trial_clock") < text.index("autoseed_demo()")
    assert "dispatch_cli" in text
    assert "--extend-trial" in text
    assert "--expire-trial" in text
    assert "--activate-license" in text
    assert "--deactivate-license" in text


def test_dispatch_cli_extend_trial(monkeypatch, tmp_path):
    monkeypatch.setenv("EB_STANDALONE", "true")
    monkeypatch.setenv("EB_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("APP_ENV", "local")
    digest = __import__("hashlib").sha256(b"pw").hexdigest()
    monkeypatch.setenv("EB_EXTEND_TRIAL_PASSWORD_SHA256", digest)
    import run_packaged
    from services import standalone_trial as st

    started = __import__("datetime").datetime.now(
        __import__("datetime").timezone.utc
    ) - __import__("datetime").timedelta(days=20)
    text = started.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    (tmp_path / st.STAMP_NAME).write_text(text + "\n", encoding="utf-8")
    assert st.demo_trial_expired() is True
    rc = run_packaged.dispatch_cli(
        ["run_packaged.py", "--extend-trial", "--password", "pw"]
    )
    assert rc == 0
    assert st.demo_trial_expired() is False


def test_dispatch_cli_activate_and_deactivate(monkeypatch, tmp_path):
    monkeypatch.setenv("EB_STANDALONE", "true")
    monkeypatch.setenv("EB_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("APP_ENV", "local")
    seed = __import__("os").urandom(32)
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    priv = Ed25519PrivateKey.from_private_bytes(seed)
    pub = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
    monkeypatch.setenv("EB_LICENSE_SIGNING_SEED", seed.hex())
    monkeypatch.setenv("EB_LICENSE_PUBKEY_HEX", pub)
    monkeypatch.setattr(
        "services.entitlements.apply_licensed_commercial",
        lambda session: {"applied": False},
    )
    import run_packaged
    from services import standalone_license as lic

    iid = lic.ensure_install_id()
    token = lic.issue_token(install_id=iid, email="owner@co.test", plan="pro")
    rc = run_packaged.dispatch_cli(
        ["run_packaged.py", "--activate-license", "--token", token, "--plan", "pro"]
    )
    assert rc == 0
    assert lic.is_licensed() is True
    assert lic.license_status()["plan"] == "pro"
    rc = run_packaged.dispatch_cli(
        ["run_packaged.py", "--deactivate-license", "--yes"]
    )
    assert rc == 0
    assert lic.is_licensed() is False


def test_run_packaged_uses_local_litellm_cost_map():
    text = (BACKEND / "run_packaged.py").read_text(encoding="utf-8")
    assert "LITELLM_LOCAL_MODEL_COST_MAP" in text
    assert "preload_tiktoken_encodings" in text
    assert "tiktoken_ext.openai_public" in text


def test_spec_ships_tiktoken_ext_plugin_and_tokenizer_cache():
    """3.1.5: frozen litellm died with Unknown encoding cl100k_base / Plugins found: []."""
    spec = (BACKEND / "easybooks-backend.spec").read_text(encoding="utf-8")
    assert "tiktoken_ext" in spec
    assert "openai_public" in spec
    assert "litellm_core_utils/tokenizers/*" in spec
    assert "collect_all" in spec

    from PyInstaller.utils.hooks import collect_all, collect_data_files

    _datas, _bins, hidden = collect_all("tiktoken_ext")
    assert "tiktoken_ext.openai_public" in hidden
    tok = collect_data_files("litellm", includes=["litellm_core_utils/tokenizers/*"])
    names = {src.rsplit("/", 1)[-1].rsplit("\\", 1)[-1] for src, _dest in tok}
    # SHA1 of the cl100k_base.tiktoken URL — LiteLLM's offline tiktoken cache.
    assert "9b5ad71b2ce5302211f9c61530b329a4922fc6a4" in names


def test_preload_tiktoken_encodings_registers_cl100k_base():
    import tiktoken
    import tiktoken.registry as registry
    from run_packaged import preload_tiktoken_encodings

    registry.ENCODING_CONSTRUCTORS = None
    preload_tiktoken_encodings()
    assert registry.ENCODING_CONSTRUCTORS is not None
    assert "cl100k_base" in registry.ENCODING_CONSTRUCTORS
    enc = tiktoken.get_encoding("cl100k_base")
    assert enc.name == "cl100k_base"
    assert enc.encode("hello")


def test_ai_chat_litellm_import_cannot_abort_app_boot():
    """3.1.4/3.1.5: `import litellm` at module level killed the frozen exe."""
    text = (BACKEND / "routers" / "ai_chat.py").read_text(encoding="utf-8")
    assert "except Exception" in text
    assert "LiteLLM import failed" in text
    assert "_LiteLLMUnavailable" in text


def test_voucher_backfill_module_is_importable():
    import services.voucher_backfill as vb

    assert callable(vb.backfill_vouchers)
