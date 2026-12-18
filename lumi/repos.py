"""Read-only repository snapshots for an idle worker. No model or scheduler."""

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from .log import log

_SKIP = {".git", ".venv", "venv", "node_modules", "__pycache__", "target", "dist",
         "build", ".cache", ".idea", ".vs", "vendor", "packages", "bin", "obj"}
_cache = {}
_MARK = re.compile(r"\b(?:TODO|FIXME)\b", re.IGNORECASE)
_RUNNING = {"queued", "in_progress", "pending", "waiting", "requested"}


def roots():
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    return [home / name for name in ("source", "projects", "Documents", ".t3/projects")]


def _scan(root, depth=0):
    try:
        if root.is_symlink() or root.is_junction():
            return
        if (root / ".git").exists():
            yield root
        elif depth < 3:
            for entry in root.iterdir():
                if entry.name.lower() not in _SKIP and entry.is_dir():
                    yield from _scan(entry, depth + 1)
    except OSError:
        return


def discover(configured=(), search=None, ttl=900):
    """Explicit paths first. Pass search=[] to disable discovery, ttl=0 to rescan."""
    dirs = tuple(Path(p) for p in (roots() if search is None else search))
    now = time.monotonic()
    if dirs not in _cache or now - _cache[dirs][0] >= ttl:
        _cache[dirs] = now, [repo for root in dirs for repo in _scan(root)]
    paths = [Path(os.path.expandvars(p)).expanduser() for p in configured if p]
    return list(dict.fromkeys(p.absolute() for p in paths + _cache[dirs][1] if (p / ".git").exists()))


def _run(repo, *args):
    executable = shutil.which(args[0])
    if not executable:
        return None
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GH_PROMPT_DISABLED="1",
               GH_NO_UPDATE_NOTIFIER="1")
    if args[0] == "git":
        args = ("git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=NUL", *args[1:])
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


def _todos(repo, base, untracked):
    diff = _run(repo, "git", "diff", "--no-ext-diff", "--no-textconv", "--unified=0", *base, "--") or ""
    lines = [line[1:].strip()[:160] for line in diff.splitlines()
             if line.startswith("+") and not line.startswith("+++") and _MARK.search(line)]
    for name in untracked[:32]:
        if len(lines) >= 10:
            break
        path = repo / name
        try:
            if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(repo.resolve()):
                continue
            with path.open("rb") as file:
                chunk = file.read(65536)
            if b"\0" not in chunk:
                lines.extend(s.strip()[:160] for s in chunk.decode("utf-8", "replace").splitlines() if _MARK.search(s))
        except OSError:
            pass
    return lines[:10]


def status(repo, github=False, previous=None, now=None, *, gh_ready=None):
    """Unix seconds. Only consecutive observations on the same branch establish dirty age."""
    repo = Path(repo).absolute()
    now = time.time() if now is None else now
    raw = _run(repo, "git", "status", "--porcelain=v2", "--branch", "-z", "-uall", "--ignore-submodules=all")
    if not raw:
        return None
    row = {"path": str(repo), "branch": "?", "dirty": 0, "ahead": None, "behind": None, "age": None, "todos": []}
    untracked = []
    records = iter(raw.split("\0"))
    for item in records:
        if item.startswith("# branch.head "):
            row["branch"] = item[14:]
        elif item.startswith("# branch.ab "):
            ahead, behind = item[12:].split()
            row.update(ahead=int(ahead), behind=-int(behind))
        elif item.startswith(("1 ", "2 ", "u ", "? ")):
            row["dirty"] += 1
            if item.startswith("2 "):
                next(records, None)
            if item.startswith("? "):
                untracked.append(item[2:])
    stamp = (_run(repo, "git", "log", "-1", "--format=%ct") or "").strip()
    if stamp.isdigit():
        row["age"] = max(0, int(now - int(stamp)))
    stashes = _run(repo, "git", "stash", "list", "--format=%H")
    row["stashes"] = len(stashes.splitlines()) if stashes is not None else None
    if row["dirty"]:
        since = now
        if previous and previous["branch"] == row["branch"] and previous["dirty"]:
            since = previous.get("dirty_since", now)
        row.update(dirty_since=since, dirty_days=int((now - since) // 86400),
                   todos=_todos(repo, ["HEAD"] if stamp else ["--cached"], untracked))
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
    old = {r["path"]: r for r in prev}
    gh_ready = None
    if github and paths:
        first = Path(paths[0]).absolute()
        gh_ready = bool(shutil.which("gh")) and _run(first, "gh", "auth", "status", "--hostname", "github.com") is not None
    return [r for p in paths if (r := status(p, github, old.get(str(Path(p).absolute())), gh_ready=gh_ready))]


def status_text(repos):
    lines = []
    for r in repos:
        parts = [f"{Path(r['path']).name} [{r['branch']}]", f"{r['dirty']} dirty"]
        if r["ahead"] is not None:
            parts += [f"+{r['ahead']}/-{r['behind']}"]
        if r["age"] is not None:
            parts.append(f"commit {r['age'] // 3600}h ago")
        if r["stashes"]:
            parts.append(f"{r['stashes']} stashes")
        for key in ("runs", "reviews", "checks", "todos"):
            if r.get(key):
                parts.append(f"{key}: {r[key]}")
        lines.append(" · ".join(parts))
    return "\n".join(lines)[:10000]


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
        if row.get("dirty_days", 0) >= 2 > last.get("dirty_days", 0):
            notes.append(f"{name} has been dirty for {row['dirty_days']} days")
    return notes
