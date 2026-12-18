import os
import shutil
import subprocess
from unittest.mock import Mock

import pytest

from lumi import repos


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


def test_only_explicit_absolute_roots(repo, monkeypatch):
    monkeypatch.delenv("LUMI_TRUSTED_REPOS", raising=False)
    assert repos.discover() == []
    monkeypatch.setenv("LUMI_TRUSTED_REPOS", os.pathsep.join([".", str(repo.parent), str(repo), str(repo)]))
    assert repos.discover() == [repo]


@pytest.mark.parametrize("extra", [
    '[filter "example"]\n clean = ignored', '[diff.driver]\n command = ignored',
    '[credential "https://example.com"]\n helper = ignored', '[include]\n path = config2',
    '[includeIf "gitdir:..."]\n path = config2', '[core]\n sSHCommand = ignored',
    '[Core]\n PaGeR = ignored', '[core] pager = ignored',
])
def test_untrusted_config_never_spawns_git_or_gh(tmp_path, monkeypatch, extra):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git/config").write_text(extra)
    (tmp_path / ".gitattributes").write_text("* filter=example")
    run = Mock()
    monkeypatch.setattr(repos, "_run", run)
    assert repos.watch([tmp_path], github=True) == []
    assert repos.status(tmp_path) is None
    run.assert_not_called()


def test_metadata_only(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git/config").write_text("[core]\n bare = false")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setattr(shutil, "which", lambda _: "git.exe")
    run = Mock(side_effect=[Mock(returncode=0, stdout="main\n"), Mock(returncode=0, stdout="80\n")])
    monkeypatch.setattr(subprocess, "run", run)
    row = repos.status(tmp_path, now=100)
    assert row["branch"] == "main" and row["age"] == 20
    for call in run.call_args_list:
        env, args = call.kwargs["env"], call.args[0]
        assert env["GIT_CONFIG_GLOBAL"] == "NUL" and env["GIT_CONFIG_NOSYSTEM"] == "1"
        assert "GIT_CONFIG_COUNT" not in env
        assert "core.fsmonitor=false" in args and "core.hooksPath=NUL" in args
        assert {"symbolic-ref", "log"} & set(args)
        assert not {"status", "diff"} & set(args)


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


def test_timeout(repo, monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("git", kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", timeout)
    assert repos.watch([repo]) == []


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
