import shutil
import subprocess

import pytest

from windfall import repos


@pytest.fixture
def repo(tmp_path, monkeypatch):
    if not shutil.which("git"):
        pytest.skip("Git unavailable")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "no-config"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(key, raising=False)
    git(tmp_path, "init", "-b", "main")
    return tmp_path


def git(repo, *args):
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                   cwd=repo, capture_output=True, check=True)


def test_discovery(tmp_path):
    def create(name):
        root = tmp_path / name
        (root / ".git").mkdir(parents=True)
        return root

    first = create("projects/group/sample")
    extra = create("outside")
    create("projects/node_modules/dep")
    create("projects/.venv/dep")
    create("projects/a/b/c/d")
    roots = [tmp_path / "projects"]
    assert repos.discover([extra, first], roots) == [extra, first]
    second = create("projects/a/b/c")
    assert repos.discover([], roots) == [first]
    assert set(repos.discover([], roots, ttl=0)) == {first, second}


def test_worktree(repo):
    file = repo / "file.txt"
    file.write_text("TODO old\n")
    git(repo, "add", ".")
    initial = repos.status(repo)
    assert initial["age"] is None and initial["todos"] == ["TODO old"]
    git(repo, "commit", "-m", "first")
    git(repo, "branch", "up")
    git(repo, "branch", "--set-upstream-to=up")
    file.write_text("change")
    git(repo, "stash", "push")
    git(repo, "commit", "--allow-empty", "-m", "second")
    file.write_text("TODO old\n# FIXME new\n")
    (repo / "new.txt").write_text("TODO new\n")
    before = repos.status(repo, now=100)
    assert before["branch"] == "main"
    assert (before["ahead"], before["behind"]) == (1, 0)
    assert before["dirty"] == 2 and before["stashes"] == 1
    assert before["todos"] == ["# FIXME new", "TODO new"]
    after = repos.status(repo, previous=before, now=100 + 2 * 86400)
    assert "dirty for 2 days" in repos.changes([before], [after])[0]
    assert not repos.changes([after], [after])
    assert "2 dirty" in repos.status_text([after])
    git(repo, "add", ".")
    git(repo, "commit", "-m", "changes")
    git(repo, "switch", "up")
    git(repo, "branch", "--set-upstream-to=main")
    assert repos.watch([repo])[0]["behind"] == 2


def test_github(repo, monkeypatch):
    git(repo, "remote", "add", "origin", "https://github.com/test/dummy.git")
    real = repos._run
    calls = []

    def fake(path, *args):
        if args[0] == "git":
            return real(path, *args)
        calls.append(args)
        if args[1] == "auth":
            return ""
        if args[1] == "run":
            return '[{"workflowName":"build","conclusion":"failure"},{"workflowName":"build","conclusion":"success"}]'
        if "--search" in args:
            return '[{"number":3},false]'
        return '[{"number":5,"statusCheckRollup":[{"state":"ERROR"}]}]'

    monkeypatch.setattr(repos, "_run", fake)
    which = shutil.which
    monkeypatch.setattr(repos.shutil, "which", lambda cmd: "fake" if cmd == "gh" else which(cmd))
    old = repos.status(repo)
    assert not calls
    new = repos.status(repo, github=True)
    assert len(calls) == 4
    assert new["reviews"] == [3] and new["checks"] == {5: "failed"}
    assert len(repos.changes([old], [new])) == 3
    assert repos.changes([new], [new]) == []
    monkeypatch.setattr(repos, "_run", lambda p, *a: real(p, *a) if a[0] == "git" else "bad")
    assert "runs" not in repos.status(repo, github=True)


def test_timeout(tmp_path, monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("git", kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", timeout)
    assert repos.watch([tmp_path]) == []


def test_no_gh_or_auth(repo, monkeypatch):
    which = shutil.which
    monkeypatch.setattr(repos.shutil, "which", lambda cmd: None if cmd == "gh" else which(cmd))
    assert "reviews" not in repos.status(repo, github=True)
    monkeypatch.setattr(repos.shutil, "which", lambda cmd: "fake" if cmd == "gh" else which(cmd))
    real = repos._run

    def denied(path, *args):
        if args[0] == "git":
            return real(path, *args)
        assert args[1] == "auth"
        return None

    monkeypatch.setattr(repos, "_run", denied)
    assert "reviews" not in repos.status(repo, github=True)


def test_changes_announce_finished_ci():
    base = {"path": "C:/x/app", "branch": "main", "dirty": 0}
    running = dict(base, runs=[("build", "in_progress")], checks={7: "pending"})
    green = dict(base, runs=[("build", "success")], checks={7: "passed"})
    assert repos.changes([running], [green]) == ["app PR #7 checks passed", "app CI passed: build"]
    assert repos.changes([green], [green]) == []
    assert repos.changes([], [green]) == []  # never seen running: stay quiet
