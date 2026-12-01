#!/usr/bin/env python3
"""Scan the working tree, or the whole git history, for credentials.

Why this exists rather than relying on the hooks already configured: a live Anthropic API key
reached this repository inside a .docx and passed every layer.

  - The CI grep covered `agents evals specs *.md`. The file was at the repository root.
  - detect-secrets reads text. A .docx is a zip, so the key was compressed and invisible.
  - check-added-large-files allows 1024 KB. The file was 13 KB.

So this unzips office documents before matching, and defaults to the entire tree rather than a
list of directories someone has to remember to extend.

    python scripts/scan_secrets.py            # working tree, exit 1 on a finding
    python scripts/scan_secrets.py --history  # every blob that has ever existed

Secrets are never printed. A finding reports kind, path and a short fingerprint, which is
enough to tell two keys apart and to confirm a rotation actually changed the value.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import re
import subprocess
import sys
import zipfile
from pathlib import Path

PATTERNS: dict[str, re.Pattern[bytes]] = {
    "anthropic-key":  re.compile(rb"sk-ant-[A-Za-z0-9_\-]{20,}"),
    "aws-access-key": re.compile(rb"AKIA[0-9A-Z]{16}"),
    "github-token":   re.compile(rb"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"),
    "google-api-key": re.compile(rb"AIza[0-9A-Za-z_\-]{35}"),
    "private-key":    re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----"),
    "gcp-sa-json":    re.compile(rb'"private_key"\s*:\s*"-----BEGIN'),
    "slack-token":    re.compile(rb"xox[abprs]-[A-Za-z0-9-]{10,}"),
}

# Deliberately credential-shaped strings. Each is a fixture something asserts on, so a scanner
# that flagged them would be ignored within a week.
ALLOWED = {
    b"AKIAABCDEFGHIJKLMNOP",      # tests/test_harness.py: sanitize_args must catch this shape
    b"AKIAIOSFODNN7EXAMPLE",      # AWS's own published example key
    # cloudbuild.yaml: lets the test step construct a client, which rejects a value that does
    # not start "sk-ant-". It is never sent to the API; the suite makes no model calls.
    b"sk-ant-placeholder-used-only-to-construct-a-client",
}

OFFICE = (".docx", ".xlsx", ".pptx", ".dotx", ".potx", ".odt", ".ods", ".zip")
SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache"}
MAX_BYTES = 25 * 1024 * 1024


def fingerprint(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()[:12]


def scan(data: bytes, path: str) -> list[tuple[str, str]]:
    """Matches in `data`, unzipping office documents first. Returns (kind, fingerprint)."""
    payloads = [data]
    if path.lower().endswith(OFFICE):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                payloads += [z.read(n) for n in z.namelist()
                             if n.endswith((".xml", ".rels", ".txt", ".json"))]
        except (zipfile.BadZipFile, RuntimeError, OSError):
            pass        # not a zip after all, or encrypted; the raw scan above still ran
    found: set[tuple[str, str]] = set()
    for payload in payloads:
        for kind, pattern in PATTERNS.items():
            for match in pattern.findall(payload):
                value = match if isinstance(match, bytes) else match[0]
                if value in ALLOWED:
                    continue
                found.add((kind, fingerprint(value)))
    return sorted(found)


def git(*args: str) -> bytes:
    # Fixed executable, argument list (no shell); git is resolved from PATH by design.
    return subprocess.run(["git", *args], capture_output=True).stdout  # noqa: S603, S607


def scan_worktree(root: Path) -> list[tuple[str, str, str]]:
    out = []
    for path in root.rglob("*"):
        if not path.is_file() or SKIP_DIRS & set(path.parts):
            continue
        try:
            if path.stat().st_size > MAX_BYTES:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        rel = str(path.relative_to(root))
        out += [(kind, rel, fp) for kind, fp in scan(data, rel)]
    return out


def scan_history() -> list[tuple[str, str, str]]:
    out, seen = [], set()
    for line in git("rev-list", "--objects", "--all").decode("utf8", "ignore").splitlines():
        sha, _, path = line.partition(" ")
        if not path or sha in seen:
            continue
        seen.add(sha)
        if git("cat-file", "-t", sha).decode().strip() != "blob":
            continue
        size = git("cat-file", "-s", sha).decode().strip()
        if not size.isdigit() or int(size) > MAX_BYTES:
            continue
        out += [(kind, f"{path} (blob {sha[:8]})", fp)
                for kind, fp in scan(git("cat-file", "blob", sha), path)]
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--history", action="store_true",
                    help="scan every blob that has ever existed, not just the working tree")
    args = ap.parse_args()

    findings = scan_history() if args.history else scan_worktree(Path.cwd())
    where = "git history" if args.history else "working tree"
    if not findings:
        print(f"No credentials found in the {where}.")
        return 0
    print(f"{len(findings)} credential(s) found in the {where}:\n")
    for kind, path, fp in sorted(findings):
        print(f"  {kind:<16} {path}")
        print(f"  {'':<16} fingerprint {fp} (value not shown)")
    if args.history:
        print("\nA finding in history is not fixed by deleting the file: rewrite the history "
              "(git filter-repo) AND rotate the credential, because it has been distributed.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
