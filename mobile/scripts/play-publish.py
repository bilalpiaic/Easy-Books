#!/usr/bin/env python3
"""Upload a signed AAB to Google Play.

Uses a Play Console service account (JSON key) and the Android Publisher API.
The app app.easybooks.mobile must already exist in Play Console; Google does
not let this API create the first listing. The default track is internal.

Without --self-test this reads the service-account JSON from
PLAY_SERVICE_ACCOUNT_JSON (raw JSON or a file path).
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PACKAGE_DEFAULT = "app.easybooks.mobile"
SCOPE = "https://www.googleapis.com/auth/androidpublisher"
TOKEN_URL = "https://oauth2.googleapis.com/token"
PUBLISHER = "https://androidpublisher.googleapis.com/androidpublisher/v3"
UPLOAD = "https://androidpublisher.googleapis.com/upload/androidpublisher/v3"


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def load_service_account(raw: str) -> dict:
    text = raw.strip()
    if text.startswith("{"):
        data = json.loads(text)
    else:
        data = json.loads(Path(text).read_text())
    if "client_email" not in data or "private_key" not in data:
        raise ValueError("service account JSON is missing client_email or private_key")
    return data


def service_account_jwt(account: dict, now: int | None = None) -> str:
    issued = int(time.time() if now is None else now)
    header = b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    claims = {
        "iss": account["client_email"],
        "scope": SCOPE,
        "aud": TOKEN_URL,
        "iat": issued,
        "exp": issued + 3600,
    }
    payload = b64url(json.dumps(claims, separators=(",", ":")).encode())
    signing_input = f"{header}.{payload}".encode()
    with tempfile.NamedTemporaryFile("w", delete=False) as key_file:
        key_file.write(account["private_key"])
        key_path = key_file.name
    try:
        signature = subprocess.check_output(
            ["openssl", "dgst", "-sha256", "-sign", key_path],
            input=signing_input,
        )
    finally:
        os.unlink(key_path)
    return signing_input.decode() + "." + b64url(signature)


def _request(url: str, data: bytes | None, headers: dict, method: str) -> dict:
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, context=ssl.create_default_context()) as response:
            body = response.read().decode()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")
        raise RuntimeError(f"Play API {exc.code} {method} {url}\n{detail}") from exc
    return json.loads(body) if body else {}


def access_token(account: dict) -> str:
    assertion = service_account_jwt(account)
    form = urllib.parse.urlencode(
        {
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": assertion,
        }
    ).encode()
    token = _request(TOKEN_URL, form, {"Content-Type": "application/x-www-form-urlencoded"}, "POST")
    if "access_token" not in token:
        raise RuntimeError(f"token response had no access_token: {token}")
    return token["access_token"]


def publish_bundle(
    account: dict,
    aab: Path,
    package: str,
    track: str,
    version_name: str,
) -> int:
    token = access_token(account)
    auth = {"Authorization": f"Bearer {token}"}
    edit = _request(f"{PUBLISHER}/applications/{package}/edits", b"{}", {**auth, "Content-Type": "application/json"}, "POST")
    edit_id = edit["id"]
    bundle = _request(
        f"{UPLOAD}/applications/{package}/edits/{edit_id}/bundles?uploadType=media",
        aab.read_bytes(),
        {**auth, "Content-Type": "application/octet-stream"},
        "POST",
    )
    version_code = int(bundle["versionCode"])
    track_body = json.dumps(
        {
            "track": track,
            "releases": [
                {
                    "name": version_name,
                    "status": "completed",
                    "versionCodes": [str(version_code)],
                    "releaseNotes": [
                        {"language": "en-US", "text": f"Easy-Books {version_name}"}
                    ],
                }
            ],
        }
    ).encode()
    _request(
        f"{PUBLISHER}/applications/{package}/edits/{edit_id}/tracks/{track}",
        track_body,
        {**auth, "Content-Type": "application/json"},
        "PUT",
    )
    _request(
        f"{PUBLISHER}/applications/{package}/edits/{edit_id}:commit",
        b"",
        auth,
        "POST",
    )
    return version_code


def _self_test() -> None:
    openssl = subprocess.run(["openssl", "version"], check=False, capture_output=True, text=True)
    if openssl.returncode != 0:
        raise AssertionError("openssl is required to sign the Play JWT")
    with tempfile.TemporaryDirectory() as directory:
        key = Path(directory) / "key.pem"
        pub = Path(directory) / "key.pub"
        subprocess.check_call(
            ["openssl", "genrsa", "-out", str(key), "2048"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        subprocess.check_call(["openssl", "rsa", "-in", str(key), "-pubout", "-out", str(pub)])
        account = {"client_email": "play@example.iam.gserviceaccount.com", "private_key": key.read_text()}
        jwt = service_account_jwt(account, now=1_700_000_000)
        header, payload, signature = jwt.split(".")
        signing_input = f"{header}.{payload}".encode()
        pad = "=" * (-len(signature) % 4)
        sig_path = Path(directory) / "sig"
        sig_path.write_bytes(base64.urlsafe_b64decode(signature + pad))
        verify = subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", str(pub), "-signature", str(sig_path)],
            input=signing_input,
            capture_output=True,
        )
        if verify.returncode != 0:
            raise AssertionError(verify.stderr.decode())
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if claims["scope"] != SCOPE or claims["iss"] != account["client_email"]:
            raise AssertionError(claims)
    print("play-publish self-test ok")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--aab", type=Path)
    parser.add_argument("--package", default=PACKAGE_DEFAULT)
    parser.add_argument("--track", default=os.environ.get("PLAY_TRACK", "internal"))
    parser.add_argument("--version-name", default=os.environ.get("VERSION_NAME", ""))
    args = parser.parse_args(argv)

    if args.self_test:
        _self_test()
        return 0
    if args.aab is None:
        parser.error("--aab is required")
    raw = os.environ.get("PLAY_SERVICE_ACCOUNT_JSON", "").strip()
    if not raw:
        print("PLAY_SERVICE_ACCOUNT_JSON is not set — skipping Play upload.")
        return 0
    if not args.aab.is_file():
        raise SystemExit(f"AAB not found: {args.aab}")
    account = load_service_account(raw)
    version_name = args.version_name or args.aab.stem
    code = publish_bundle(account, args.aab, args.package, args.track, version_name)
    print(f"Uploaded {args.aab.name} to Play track {args.track} as versionCode {code}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except (ValueError, RuntimeError) as exc:
        print(exc, file=__import__("sys").stderr)
        raise SystemExit(1)
