"""C12 Security Gate: Verify zero real secrets exist in working tree or Git history."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT_REPORT = ROOT / "data" / "eval" / "secret_scan_report.json"

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("GOOGLE_API_KEY", re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b")),
    ("GOOGLE_VERTEX_EXPRESS_KEY", re.compile(r"\bAQ\.[A-Za-z0-9_\-]{30,}\b")),
    ("OPENAI_API_KEY", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("AWS_ACCESS_KEY", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GITHUB_TOKEN", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("PRIVATE_KEY_HEADER", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
]

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules", "uploads"}
SKIP_FILES = {".env", "secret_scan_report.json"}
TEXT_SUFFIXES = {".py", ".yml", ".yaml", ".json", ".md", ".txt", ".toml", ".env", ".example", ".ps1", ".sh", ".cfg", ".ini"}


def scan_text(text: str, location: str) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    for name, pattern in SECRET_PATTERNS:
        for m in pattern.finditer(text):
            findings.append(
                {
                    "rule": name,
                    "location": location,
                    "preview": m.group(0)[:6] + "***REDACTED***",
                }
            )
    return findings


def run_secret_scan() -> dict[str, Any]:
    findings: list[dict[str, str]] = []
    files_scanned = 0

    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if path.name in SKIP_FILES or path.name.endswith(".pyc"):
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES and path.name not in {"Dockerfile", ".gitignore", ".dockerignore"}:
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        files_scanned += 1
        findings.extend(scan_text(content, str(rel).replace("\\", "/")))

    # Check .gitignore protects .env
    gitignore_path = ROOT / ".gitignore"
    gitignore_protects_env = (
        gitignore_path.exists()
        and any(line.strip() == ".env" for line in gitignore_path.read_text(encoding="utf-8").splitlines())
    )

    # Scan full Git commit history if git is installed and .git exists
    git_history_scanned = False
    git_commits_scanned = 0
    env_tracked_in_git = False
    git_bin = shutil.which("git")
    if git_bin and (ROOT / ".git").exists():
        git_history_scanned = True
        log_proc = subprocess.run(
            [git_bin, "-C", str(ROOT), "log", "--all", "-p", "--no-color"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            check=False,
        )
        if log_proc.returncode == 0:
            git_commits_scanned = log_proc.stdout.count("\ncommit ") + (1 if log_proc.stdout.startswith("commit ") else 0)
            findings.extend(scan_text(log_proc.stdout, "git-history"))

        ls_proc = subprocess.run(
            [git_bin, "-C", str(ROOT), "ls-files", ".env"],
            capture_output=True,
            text=True,
            check=False,
        )
        env_tracked_in_git = bool(ls_proc.stdout.strip())
        if env_tracked_in_git:
            findings.append({"rule": "DOTENV_TRACKED_IN_GIT", "location": ".env", "preview": ".env is tracked"})

    report = {
        "files_scanned": files_scanned,
        "gitignore_protects_env": gitignore_protects_env,
        "git_history_scanned": git_history_scanned,
        "git_commits_scanned": git_commits_scanned,
        "env_tracked_in_git": env_tracked_in_git,
        "secret_findings_count": len(findings),
        "findings": findings,
        "passed": len(findings) == 0 and gitignore_protects_env and not env_tracked_in_git,
    }
    OUT_REPORT.parent.mkdir(parents=True, exist_ok=True)
    OUT_REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    rep = run_secret_scan()
    print(json.dumps(rep, indent=2))
    sys.exit(0 if rep["passed"] else 1)
