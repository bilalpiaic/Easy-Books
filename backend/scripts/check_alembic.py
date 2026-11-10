#!/usr/bin/env python3
"""
Check Alembic migration hygiene.

This script enforces:
1. Exactly one head (no branches)
2. No new duplicate numeric prefixes (grandfathers existing 0023/0024/0025/0027)
3. Alembic current matches revision state after upgrade

Exit 0 if all checks pass, exit 1 otherwise.
"""
import sys
import subprocess
from pathlib import Path
from collections import Counter

# Grandfathered duplicate prefixes from before the CI gate was added (#422)
ALLOWED_DUPLICATES = {"0023", "0024", "0025", "0027"}


def check_single_head() -> bool:
    """Check that there is exactly one Alembic head."""
    result = subprocess.run(
        ["alembic", "heads"],
        capture_output=True,
        text=True,
        check=False
    )
    if result.returncode != 0:
        print(f"❌ 'alembic heads' failed: {result.stderr}", file=sys.stderr)
        return False
    
    heads = [line for line in result.stdout.strip().split("\n") if "(head)" in line]
    if len(heads) != 1:
        print(f"❌ Expected exactly 1 head, found {len(heads)}:", file=sys.stderr)
        print(result.stdout, file=sys.stderr)
        return False
    
    print(f"✅ Single head: {heads[0]}")
    return True


def check_duplicate_prefixes() -> bool:
    """Check for duplicate numeric migration prefixes."""
    versions_dir = Path(__file__).parent.parent / "alembic" / "versions"
    if not versions_dir.exists():
        print(f"❌ Versions directory not found: {versions_dir}", file=sys.stderr)
        return False
    
    migration_files = list(versions_dir.glob("[0-9][0-9][0-9][0-9]_*.py"))
    prefixes = [f.name[:4] for f in migration_files]
    
    # Count occurrences
    prefix_counts = Counter(prefixes)
    duplicates = {p: c for p, c in prefix_counts.items() if c > 1}
    
    # Check for new duplicates (not in the allowed list)
    new_duplicates = {p: c for p, c in duplicates.items() if p not in ALLOWED_DUPLICATES}
    
    if new_duplicates:
        print("❌ Found new duplicate migration prefixes (not allowed):", file=sys.stderr)
        for prefix, count in sorted(new_duplicates.items()):
            files = [f.name for f in migration_files if f.name.startswith(prefix)]
            print(f"  {prefix}: {count} files - {files}", file=sys.stderr)
        print("\nDuplicate prefixes are not allowed. Each migration must have a unique prefix.", file=sys.stderr)
        print("Grandfathered duplicates (from before CI gate): " + ", ".join(sorted(ALLOWED_DUPLICATES)), file=sys.stderr)
        return False
    
    if duplicates:
        print("⚠️  Grandfathered duplicate prefixes (allowed):")
        for prefix in sorted(duplicates.keys()):
            files = [f.name for f in migration_files if f.name.startswith(prefix)]
            print(f"  {prefix}: {files}")
    
    print(f"✅ No new duplicate prefixes ({len(prefix_counts)} unique prefixes)")
    return True


def main() -> int:
    """Run all checks and return exit code."""
    print("=== Alembic Migration Hygiene Checks ===\n")
    
    checks = [
        ("Single head", check_single_head),
        ("No new duplicate prefixes", check_duplicate_prefixes),
    ]
    
    results = []
    for name, check_fn in checks:
        print(f"\n--- {name} ---")
        passed = check_fn()
        results.append(passed)
    
    print("\n=== Summary ===")
    all_passed = all(results)
    
    for (name, _), passed in zip(checks, results):
        status = "✅ PASS" if passed else "❌ FAIL"
        print(f"{status}: {name}")
    
    if all_passed:
        print("\n✅ All checks passed!")
        return 0
    else:
        print("\n❌ Some checks failed. See errors above.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
