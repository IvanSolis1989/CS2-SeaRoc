#!/usr/bin/env python3
"""Git privacy guard — auto-redact local paths before commit and block leaks before push.

Usage:
  python scripts/git_privacy_guard.py install     # enable .githooks for this clone
  python scripts/git_privacy_guard.py pre-commit  # run by .githooks/pre-commit
  python scripts/git_privacy_guard.py pre-push    # run by .githooks/pre-push
  python scripts/git_privacy_guard.py scan        # scan tracked working-tree files

Design:
  * Local path/username patterns are auto-redacted at pre-commit time and re-staged.
  * Secret/credential patterns are never auto-rewritten: commit/push is blocked so the
    credential can be removed or rotated safely.
  * Pre-push scans all outgoing commits (not just the working tree) and blocks history
    that still contains path or credential markers. It does not silently rewrite history.
"""
from __future__ import annotations

import argparse
import getpass
import os
import re
import subprocess
import sys
from pathlib import Path

USER_HOME = "<USER_HOME>"
LOCAL_PATH = "<LOCAL_PATH>"
REPO_ROOT_TOKEN = "<REPO_ROOT>"
LOCAL_USER = "<LOCAL_USER>"
AUTHOR_EMAIL = "<AUTHOR_EMAIL>"

PATH_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)\b[A-Za-z][:/\\]+Users[\\/]+[^\\/\s\"'`<>]+"), USER_HOME),
    (re.compile(r"(?<![\w<])/(?:home|Users)/[^/\s\"'`<>]+"), USER_HOME),
    (re.compile(r"(?i)\b[A-Za-z][:/\\]+(?:GitHub|SteamLibrary|Projects|Workspace|Workspaces|code|dev)[\\/]+[^\s\"'`<>]+"), LOCAL_PATH),
]

SECRET_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("openai_key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("bearer_token", re.compile(r"Authorization\s*[:=]\s*[\"']?Bearer\s+[A-Za-z0-9._-]{15,}")),
    ("credential_assignment", re.compile(
        r"(?i)(?:api[_-]?key|access[_-]?token|refresh[_-]?token|auth[_-]?token|password|passwd|secret|token)"
        r"\s*[:=]\s*(?:[\"']([A-Za-z0-9_./+=-]{12,})[\"']|([A-Za-z0-9_+/=-]{12,}))"
    )),
]

TEXT_HINT_SUFFIXES = {
    ".md", ".txt", ".json", ".jsonc", ".jsonl", ".py", ".ts", ".tsx", ".js", ".mjs", ".cjs",
    ".toml", ".yml", ".yaml", ".ini", ".cfg", ".conf", ".sh", ".ps1", ".cmd", ".bat",
    ".xml", ".html", ".css", ".gitignore", ".example", ".template", ".tmpl", ".rst",
}


def _git(args: list[str], *, cwd: Path, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=str(cwd), input=input_text, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )


def repo_root(start: Path | None = None) -> Path:
    cwd = (start or Path.cwd()).resolve()
    r = _git(["rev-parse", "--show-toplevel"], cwd=cwd)
    if r.returncode == 0 and r.stdout.strip():
        return Path(r.stdout.strip()).resolve()
    return cwd


def _local_username() -> str | None:
    names: list[str] = []
    for candidate in (getpass.getuser(), os.environ.get("USERNAME"), os.environ.get("USER"), os.environ.get("LOGNAME")):
        if candidate:
            names.append(candidate)
    username = Path.home().name
    if username:
        names.append(username)
    safe_names = {"user", "users", "admin", "administrator", "runner", "root", "codex", "github", "sea"}
    for name in sorted(set(names), key=len, reverse=True):
        if len(name) >= 3 and name.lower() not in safe_names:
            return name
    return None


def _local_repo_paths(repo: Path) -> list[tuple[re.Pattern[str], str]]:
    raw = str(repo)
    variants = {raw, raw.replace("\\", "/"), raw.replace("/", "\\")}
    out: list[tuple[re.Pattern[str], str]] = []
    for v in sorted(variants, key=len, reverse=True):
        if len(v) >= 4:
            out.append((re.compile(re.escape(v), re.I), REPO_ROOT_TOKEN))
    return out


def _local_email() -> str | None:
    r = _git(["config", "--get", "user.email"], cwd=Path.cwd())
    email = r.stdout.strip()
    if email and not email.lower().endswith("@users.noreply.github.com"):
        return email
    return None


def redact_text(text: str, repo: Path | None = None) -> tuple[str, int]:
    """Return (redacted_text, replacements). Never rewrites credential-looking secrets."""
    hits = 0
    root = repo or repo_root()
    rules = _local_repo_paths(root) + PATH_RULES

    def sub(pattern: re.Pattern[str], replacement: str, s: str) -> tuple[str, int]:
        return pattern.subn(lambda _m: replacement, s)

    for pattern, replacement in rules:
        text, n = sub(pattern, replacement, text)
        hits += n

    username = _local_username()
    if username:
        text, n = re.subn(rf"(?i)(?<![\w-]){re.escape(username)}(?![\w-])", LOCAL_USER, text)
        hits += n

    email = _local_email()
    if email:
        text, n = re.subn(re.escape(email), AUTHOR_EMAIL, text, flags=re.I)
        hits += n
    return text, hits


def find_secrets(text: str) -> list[str]:
    """Return category names only; never return or print matched secret values."""
    found: list[str] = []
    for name, rx in SECRET_RULES:
        for m in rx.finditer(text):
            if name == "credential_assignment":
                val = (m.group(1) or m.group(2) or "").upper()
                if any(safe in val for safe in ("YOUR", "EXAMPLE", "PLACEHOLDER", "CHANGEME", "XXXXXXXX")):
                    continue
            if name not in found:
                found.append(name)
    return found


def _looks_binary(data: bytes) -> bool:
    if not data:
        return False
    return b"\x00" in data[:4096]


def _staged_files(repo: Path) -> list[str]:
    r = _git(["diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"], cwd=repo)
    if r.returncode != 0:
        raise RuntimeError("cannot enumerate staged files")
    return [p for p in r.stdout.split("\0") if p]


def cmd_pre_commit(repo: Path) -> int:
    blocked = False
    redacted_files: list[tuple[str, int]] = []
    pending: list[tuple[str, Path, bytes, int]] = []
    try:
        files = _staged_files(repo)
    except RuntimeError as exc:
        print(f"[privacy-guard] BLOCKED commit: {exc}", file=sys.stderr)
        return 1
    for rel in files:
        p = repo / rel
        staged = subprocess.run(["git", "show", f":{rel}"], cwd=repo, capture_output=True)
        if staged.returncode != 0:
            print(f"[privacy-guard] BLOCKED commit: cannot read staged file {rel}", file=sys.stderr)
            blocked = True
            continue
        raw = staged.stdout
        if _looks_binary(raw):
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            print(f"[privacy-guard] BLOCKED commit: {rel} is not valid UTF-8", file=sys.stderr)
            blocked = True
            continue
        secrets = find_secrets(text)
        if secrets:
            print(f"[privacy-guard] BLOCKED commit: {rel}: credential pattern(s) {', '.join(secrets)}", file=sys.stderr)
            blocked = True
            continue
        new_text, hits = redact_text(text, repo)
        if hits and new_text != text:
            index_oid = _git(["rev-parse", "--verify", f":{rel}"], cwd=repo)
            work_oid = _git(["hash-object", f"--path={rel}", "--", rel], cwd=repo) if p.is_file() and not p.is_symlink() else None
            diff = _git(["diff", "--quiet", "--", rel], cwd=repo)
            # Preserve exact working-tree bytes as well as Git-visible changes.
            # Filters and newline conversion can make the working tree differ
            # from the index, so redact the working tree itself when possible.
            if index_oid.returncode or work_oid is None or work_oid.returncode or diff.returncode or index_oid.stdout.strip() != work_oid.stdout.strip():
                print(f"[privacy-guard] BLOCKED commit: {rel} has unstaged changes or cannot be safely read; stage or preserve them first.", file=sys.stderr)
                blocked = True
                continue
            try:
                work_text = p.read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError):
                print(f"[privacy-guard] BLOCKED commit: cannot safely decode {rel}", file=sys.stderr)
                blocked = True
                continue
            work_redacted, work_hits = redact_text(work_text, repo)
            # Reject filters that change content beyond newline normalization.
            if work_text.replace("\r\n", "\n") != text.replace("\r\n", "\n") or not work_hits:
                print(f"[privacy-guard] BLOCKED commit: unsupported working-tree conversion in {rel}", file=sys.stderr)
                blocked = True
                continue
            pending.append((rel, p, work_redacted.encode("utf-8"), work_hits))
        else:
            # re-scan after redaction in case a secret-like literal remained untouched
            if find_secrets(new_text):
                blocked = True
                print(f"[privacy-guard] BLOCKED commit: {rel}: credential pattern remains", file=sys.stderr)
    if blocked:
        return 1
    for rel, p, new_bytes, hits in pending:
        p.write_bytes(new_bytes)
        added = _git(["add", "--", rel], cwd=repo)
        if added.returncode:
            print(f"[privacy-guard] BLOCKED commit: could not stage {rel}", file=sys.stderr)
            return 1
        redacted_files.append((rel, hits))
    for rel, hits in redacted_files:
        print(f"[privacy-guard] auto-redacted {hits} local identifier(s) in {rel} (re-staged)")
    if blocked:
        print("[privacy-guard] remove/rotate credentials before committing; values were not written to stdout.", file=sys.stderr)
        return 1
    return 0


def _parse_pre_push_input(stdin_text: str) -> list[tuple[str, str, str, str]]:
    rows = []
    for line in stdin_text.splitlines():
        parts = line.strip().split()
        if len(parts) == 4:
            rows.append((parts[0], parts[1], parts[2], parts[3]))
    return rows


def _is_zero_sha(sha: str) -> bool:
    return not sha or set(sha) <= {"0"}


def _commits_to_push(repo: Path, local_sha: str, remote_sha: str) -> list[str]:
    if _is_zero_sha(local_sha):
        return []
    if not _is_zero_sha(remote_sha):
        r = _git(["rev-list", f"{remote_sha}..{local_sha}"], cwd=repo)
    else:
        r = _git(["rev-list", local_sha, "--not", "--remotes=origin"], cwd=repo)
        if r.returncode != 0 or not r.stdout.strip():
            r = _git(["rev-list", local_sha], cwd=repo)
    return [line.strip() for line in r.stdout.splitlines() if line.strip()]


def _commit_files(repo: Path, sha: str) -> list[str]:
    r = _git(["diff-tree", "--root", "--no-commit-id", "--name-only", "-r", "-z", sha], cwd=repo)
    if r.returncode != 0:
        return []
    files = [p for p in r.stdout.split("\0") if p]
    out = []
    for rel in files:
        chk = _git(["cat-file", "-e", f"{sha}:{rel}"], cwd=repo)
        if chk.returncode == 0:
            out.append(rel)
    return sorted(set(out))


def cmd_pre_push(repo: Path, stdin_text: str) -> int:
    leaks: list[tuple[str, str, int, list[str]]] = []
    for _local_ref, local_sha, _remote_ref, remote_sha in _parse_pre_push_input(stdin_text):
        for sha in _commits_to_push(repo, local_sha, remote_sha):
            for rel in _commit_files(repo, sha):
                blob = _git(["show", f"{sha}:{rel}"], cwd=repo)
                if blob.returncode != 0:
                    continue
                if _looks_binary(blob.stdout.encode("utf-8", errors="replace")):
                    continue
                _red, hits = redact_text(blob.stdout, repo)
                secrets = find_secrets(blob.stdout)
                if hits or secrets:
                    leaks.append((sha[:12], rel, hits, secrets))
    if leaks:
        print("[privacy-guard] BLOCKED push: outgoing commit history still contains private paths or credentials:", file=sys.stderr)
        old = None
        for sha, rel, hits, secrets in leaks:
            key = (sha, rel)
            if key == old:
                continue
            old = key
            cats = []
            if hits:
                cats.append(f"local_identifier={hits}")
            if secrets:
                cats.append("credential=" + ",".join(secrets))
            print(f"  {sha} {rel}: {'; '.join(cats)}", file=sys.stderr)
        print("[privacy-guard] Run the pre-commit redactor on the affected files, amend/rewrite local history, and push again.", file=sys.stderr)
        return 1
    return 0


def cmd_scan(repo: Path) -> int:
    files = _git(["ls-files", "-z"], cwd=repo)
    leaks = []
    for rel in [p for p in files.stdout.split("\0") if p]:
        p = repo / rel
        if not p.is_file():
            continue
        data = p.read_bytes()
        if _looks_binary(data):
            continue
        text = data.decode("utf-8", errors="replace")
        _new, hits = redact_text(text, repo)
        secrets = find_secrets(text)
        if hits or secrets:
            leaks.append((rel, hits, secrets))
    if leaks:
        for rel, hits, secrets in leaks:
            print(f"[privacy-guard] {rel}: local_identifier={hits} credential={','.join(secrets) or '-'}")
        return 1
    print(f"[privacy-guard] clean: {len([p for p in files.stdout.split(chr(0)) if p])} tracked files")
    return 0


def cmd_install(repo: Path) -> int:
    r = _git(["config", "core.hooksPath", ".githooks"], cwd=repo)
    if r.returncode != 0:
        print(r.stderr, file=sys.stderr)
        return 1
    print("[privacy-guard] enabled core.hooksPath=.githooks (pre-commit auto-redacts local identifiers; pre-push blocks leaks)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Git privacy guard (auto-redact at commit, block leaks at push)")
    ap.add_argument("command", nargs="?", choices=["install", "pre-commit", "pre-push", "scan"], default="scan")
    args = ap.parse_args(argv)
    repo = repo_root()
    if args.command == "install":
        return cmd_install(repo)
    if args.command == "pre-commit":
        return cmd_pre_commit(repo)
    if args.command == "pre-push":
        return cmd_pre_push(repo, sys.stdin.read())
    return cmd_scan(repo)


if __name__ == "__main__":
    raise SystemExit(main())
