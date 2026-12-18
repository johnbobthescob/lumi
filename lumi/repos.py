"""Read-only repository snapshots for an idle worker. No model or scheduler."""

import json
import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path

from .log import log

_RUNNING = {"queued", "in_progress", "pending", "waiting", "requested"}


def trusted_paths():
    """An empty/missing list means no monitoring, regardless of agent alerts."""
    return list(dict.fromkeys(Path(raw) for raw in os.environ.get("LUMI_TRUSTED_REPOS", "").split(os.pathsep)
                              if raw and Path(raw).is_absolute()))


def _safe_config(repo):
    """Only ordinary local checkouts. Reject includes and command-bearing config before spawning Git."""
    git = repo / ".git"
    config = git / "config"
    try:
        if any(p.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT for p in (repo, git, config)):
            return False
        if not git.is_dir() or (git / "commondir").exists() or (git / "config.worktree").exists():
            return False
        if not config.is_file() or config.stat().st_size > 1024 * 1024:
            return False
        for line in config.read_text(encoding="utf-8-sig").splitlines():
            key = line.strip().lower()
            if not key or key.startswith(("#", ";")):
                continue
            if key.endswith("\\") or "\0" in key:
                return False
            if key.startswith("["):
                if re.match(r"\[\s*(?:filter|diff|credential|include)", key):
                    return False
                if not re.fullmatch(r'\[[\w.-]+(?:\s+"[^"]*")?\]\s*(?:[#;].*)?', key):
                    return False
            elif re.match(r"(?:sshcommand|pager)\b", key):
                return False
        return True
    except (OSError, UnicodeError):
        return False


def discover(configured=None):
    paths = trusted_paths() if configured is None else map(Path, configured)
    return list(dict.fromkeys(p for p in paths if p.is_absolute() and _safe_config(p)))


def _run(repo, *args):
    executable = shutil.which(args[0])
    if not executable:
        return None
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GH_PROMPT_DISABLED="1",
               GH_NO_UPDATE_NOTIFIER="1", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="NUL",
               GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")
    if args[0] == "git":
        args = ("git", "--git-dir", str(repo / ".git"), "-c", "core.fsmonitor=false", "-c", "core.hooksPath=NUL", *args[1:])
    try:
        result = subprocess.run((executable, *args[1:]), cwd=repo, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, check=False, timeout=5, encoding="utf-8", errors="replace",
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode == 0:
            return result.stdout
    except (OSError, subprocess.TimeoutExpired):
        log.debug("Skipped repository command: %s", args[0])
    return None


def _github(repo):
    # Only contact github.com, even if a discovered repo names another host.
    remote = _run(repo, "git", "remote", "get-url", "origin") or ""
    match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:)([\w.-]+/[\w.-]+)", remote.strip())
    if not match:
        return {}
    slug = "github.com/" + match[1].removesuffix(".git")

    def query(*args):
        try:
            data = json.loads(_run(repo, "gh", *args, "--repo", slug) or "null")
            if isinstance(data, list):
                return [item for item in data if isinstance(item, dict)]
        except (ValueError, RecursionError):
            pass
        return None

    result = {}
    runs = query("run", "list", "--limit", "3", "--json", "workflowName,status,conclusion")
    if runs is not None:
        result["runs"] = [(str(r.get("workflowName", ""))[:80], str(r.get("conclusion") or r.get("status")))
                          for r in runs[:3]]
    reviews = query("pr", "list", "--search", "review-requested:@me", "--json", "number")
    if reviews is not None:
        result["reviews"] = [r["number"] for r in reviews if type(r.get("number")) is int]
    prs = query("pr", "list", "--state", "open", "--limit", "10", "--json", "number,statusCheckRollup")
    if prs is not None:
        result["checks"] = {}
        for pr in prs[:10]:
            items = pr.get("statusCheckRollup")
            if type(pr.get("number")) is not int or not isinstance(items, list):
                continue
            states = {str(c.get("conclusion") or c.get("state") or c.get("status")).lower()
                      for c in items if isinstance(c, dict)}
            state = "none"
            if states & {"failure", "error", "timed_out", "action_required", "cancelled"}:
                state = "failed"
            elif states:
                state = "passed" if states <= {"success", "skipped", "neutral"} else "pending"
            result["checks"][pr["number"]] = state
    return result


def status(repo, github=False, previous=None, now=None, *, gh_ready=None):
    """Read refs and commit metadata only. Never refresh the index or inspect worktree contents."""
    repo = Path(repo).absolute()
    if not _safe_config(repo):
        return None
    branch = _run(repo, "git", "symbolic-ref", "--quiet", "--short", "HEAD")
    stamp = (_run(repo, "git", "log", "-1", "--format=%ct", "HEAD", "--") or "").strip()
    if not branch and not stamp:
        return None
    row = {"path": str(repo), "branch": (branch or "detached").strip(), "age": None}
    if stamp.isdigit():
        row["age"] = max(0, int((time.time() if now is None else now) - int(stamp)))
    if github:
        if gh_ready is None:
            gh_ready = bool(shutil.which("gh")) and _run(repo, "gh", "auth", "status", "--hostname", "github.com") is not None
        fetched = _github(repo) if gh_ready else {}
        for key in ("runs", "reviews", "checks"):
            if key in fetched:
                row[key] = fetched[key]
            elif previous and key in previous:
                row[key] = previous[key]
    return row


def watch(paths, prev=(), github=False):
    paths = discover(paths)
    old = {r["path"]: r for r in prev}
    gh_ready = None
    if github and paths:
        first = Path(paths[0]).absolute()
        gh_ready = bool(shutil.which("gh")) and _run(first, "gh", "auth", "status", "--hostname", "github.com") is not None
    return [r for p in paths if (r := status(p, github, old.get(str(Path(p).absolute())), gh_ready=gh_ready))]


def changes(prev, now):
    old = {r["path"]: r for r in prev}
    notes = []
    for row in now:
        last = old.get(row["path"], {})
        name = Path(row["path"]).name
        for number in sorted(set(row.get("reviews", [])) - set(last.get("reviews", []))):
            notes.append(f"{name} PR #{number} needs your review")
        for number, state in row.get("checks", {}).items():
            was = last.get("checks", {}).get(number)
            if state == "failed" and was != state:
                notes.append(f"{name} PR #{number} checks failed")
            elif state == "passed" and was == "pending":
                notes.append(f"{name} PR #{number} checks passed")
        before = dict(reversed(last.get("runs", [])))
        for job, state in dict(reversed(row.get("runs", []))).items():
            if state in ("failure", "timed_out") and before.get(job) not in ("failure", "timed_out"):
                notes.append(f"{name} CI failed: {job}")
            elif state == "success" and before.get(job) in _RUNNING:
                notes.append(f"{name} CI passed: {job}")
    return notes
