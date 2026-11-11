#!/usr/bin/env python3
"""Map an Easy-Books semver to the integer Play requires.

Play Console rejects an upload unless versionCode is a positive integer
greater than every code already uploaded for app.easybooks.mobile.
3.1.14 becomes 30114 (major * 10000 + minor * 100 + patch). Minor and
patch must stay below 100 so later versions keep sorting in the same order.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def version_code(version: str) -> int:
    core = version.split("-", 1)[0]
    parts = core.split(".")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise ValueError(f"version must be major.minor.patch, got {version!r}")
    major, minor, patch = (int(part) for part in parts)
    if major < 0 or not (0 <= minor < 100) or not (0 <= patch < 100):
        raise ValueError(
            f"minor and patch must be 0..99 so version codes stay ordered, got {version}"
        )
    return major * 10000 + minor * 100 + patch


def read_package_version(package_json: Path) -> str:
    data = json.loads(package_json.read_text())
    version = data.get("version")
    if not isinstance(version, str) or not version:
        raise ValueError(f"no version string in {package_json}")
    return version


def _self_test() -> None:
    assert version_code("3.1.14") == 30114
    assert version_code("3.1.14-beta.1") == 30114
    assert version_code("1.0.0") == 10000
    assert version_code("3.2.0") > version_code("3.1.99")
    try:
        version_code("3.1")
    except ValueError:
        pass
    else:
        raise AssertionError("short versions must be rejected")
    here = Path(__file__).resolve().parents[1] / "package.json"
    code = version_code(read_package_version(here))
    if code <= 0:
        raise AssertionError(code)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument(
        "--export",
        action="store_true",
        help="print shell assignments for VERSION_NAME and VERSION_CODE",
    )
    parser.add_argument("--package", type=Path, default=None)
    args = parser.parse_args(argv)

    if args.self_test:
        _self_test()
        print("version_code self-test ok")
        return 0

    package_json = args.package or (Path(__file__).resolve().parents[1] / "package.json")
    name = read_package_version(package_json)
    code = version_code(name)
    if args.export:
        print(f"VERSION_NAME={name}")
        print(f"VERSION_CODE={code}")
    else:
        print(code)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except ValueError as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(2)
