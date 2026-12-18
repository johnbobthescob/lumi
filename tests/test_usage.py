import json
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from windfall import usage


@pytest.fixture
def logs(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    codex = tmp_path / "codex/sessions/2026/01/rollout-example.jsonl"
    claude = tmp_path / "claude/projects/work/subagents/agent.jsonl"
    for path in (codex, claude):
        path.parent.mkdir(parents=True)
    now = datetime.now().replace(microsecond=0).timestamp()
    monkeypatch.setattr(usage.time, "time", lambda: now)
    return usage.Meter(), codex, claude, now


def write(path, *rows):
    with path.open("a", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row) + "\n")


def event(now, tokens, limits=None):
    counts = {
        "input_tokens": tokens,
        "cached_input_tokens": tokens // 2,
        "output_tokens": 2,
        "reasoning_output_tokens": 1,
        "total_tokens": tokens + 2,
    }
    return {
        "timestamp": datetime.fromtimestamp(now).astimezone().isoformat(),
        "type": "event_msg",
        "payload": {
            "type": "token_count",
            "rate_limits": limits,
            "info": {"total_token_usage": counts, "last_token_usage": counts},
        },
    }


def message(now, output):
    return {
        "timestamp": now,
        "cwd": "C:/projects/foo",
        "type": "assistant",
        "requestId": "r",
        "message": {
            "model": "sonnet",
            "id": "id",
            "usage": {
                "input_tokens": 3,
                "output_tokens": output,
                "cache_creation_input_tokens": 6,
                "cache_read_input_tokens": 8,
            },
        },
    }


def test_logs_and_duplicates(logs):
    meter, codex, claude, now = logs
    write(
        codex,
        {"type": "session_meta", "payload": {"originator": "windfall"}},
        {"type": "turn_context", "payload": {"model": "gpt"}},
        event(now, 10),
        event(now, 10),
        event(now, 20),
    )
    write(claude, message(now, 1), message(now, 5))
    write(claude.with_name("copy.jsonl"), message(now, 5))
    meter._scan()
    report = meter.snapshot()
    assert (
        report["today"]
        == report["week"]
        == report["five_hours"]
        == {
            "input": 13,
            "output": 7,
            "cache_read": 18,
            "cache_write": 6,
            "total": 44,
            "providers": {"Codex": 22, "Claude Code": 22},
            "models": {"gpt": 22, "sonnet": 22},
            "sources": {"Windfall": 22, "Other": 22},
        }
    )
    assert report["tokens_per_hour"] == 44
    assert meter.badge() == "44 tokens today"
    report["today"]["sources"].clear()
    assert meter.snapshot()["today"]["sources"]


def test_offsets_and_truncation(logs, monkeypatch):
    meter, codex, _, now = logs
    write(codex, event(now, 4))
    meter._scan()
    offset = codex.stat().st_size
    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", lambda *args: pytest.fail("unexpected read"))
        meter._scan()
    with codex.open("ab") as stream:
        stream.write(json.dumps(event(now, 10)).encode())
    meter._scan()
    assert meter._files[codex].offset == offset
    with codex.open("ab") as stream:
        stream.write(b"\n")
    meter._scan()
    assert meter.snapshot()["today"]["total"] == 12
    codex.write_text(json.dumps(event(now, 1)) + "\n", encoding="utf-8")
    meter._scan()
    assert meter.snapshot()["today"]["total"] == 3
    codex.unlink()
    meter._scan()
    assert meter.snapshot()["today"]["total"] == 0


def test_invalid_records_and_missing_fields(logs):
    meter, codex, claude, now = logs
    codex.write_bytes(b'{"token_count":\xff}\n')
    write(
        codex,
        {"type": "event_msg", "payload": {"type": "token_count", "info": "?"}},
        {
            "timestamp": now,
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {"last_token_usage": {"input_tokens": 7, "output_tokens": -2}},
            },
        },
    )
    write(
        claude,
        {"type": "assistant", "timestamp": "bad", "message": {"usage": {}}},
        {
            "type": "assistant",
            "timestamp": now,
            "cwd": "C:/Temp/windfall-abcd1234",
            "message": {
                "usage": {
                    "cache_creation": {"ephemeral_5m_input_tokens": 3},
                    "input_tokens": True,
                    "output_tokens": [],
                }
            },
        },
    )
    write(codex.with_name("private.jsonl"), event(now, 1234))
    meter._scan()
    assert meter.snapshot()["today"]["sources"] == {"Windfall": 3, "Unknown": 7}
    assert meter.snapshot()["limits"] == {}


def test_calendar_and_rolling_periods():
    now = datetime(2026, 1, 6, 1)
    rows = [
        (
            (now - timedelta(hours=h)).timestamp(),
            "Codex",
            "m",
            "Other",
            (1, 0, 0, 0, 1),
            None,
        )
        for h in (0, 0.5, 1.5, 4, 6, 26, -1)
    ]
    report = usage._aggregate(rows, now.timestamp())
    assert report["today"]["total"] == report["tokens_per_hour"] == 2
    assert report["five_hours"]["total"] == 4
    assert report["week"]["total"] == 5


def test_live_precedence_projection_and_expiry(logs, monkeypatch):
    meter, codex, _, now = logs
    write(
        codex,
        event(
            now - 30,
            5,
            {
                "primary": {
                    "used_percent": 10,
                    "window_minutes": 300,
                    "resets_at": now + 18000,
                },
                "secondary": {
                    "used_percent": 49,
                    "window_minutes": 10080,
                    "resets_at": now + 84 * 3600,
                },
            },
        ),
    )
    meter.observe_rate_limits(
        {
            "method": "account/rateLimits/updated",
            "params": {
                "rateLimits": {
                    "limitId": "codex",
                    "primary": {
                        "usedPercent": 62,
                        "windowDurationMins": 300,
                        "resetsAt": now + 4 * 3600,
                    },
                }
            },
        }
    )
    meter._scan()
    primary = meter.limits()["primary"]
    assert primary["percent_per_hour"] == 62
    assert primary["seconds_left"] == round(38 / 62 * 3600)
    assert meter.limits()["secondary"]["seconds_left"] is None
    assert "62% of your 5-hour Codex limit" in meter.summary()
    assert "resets at" in meter.summary()
    assert "week 49%" in meter.badge()
    monkeypatch.setattr(usage.time, "time", lambda: now + 4 * 3600)
    assert list(meter.limits()) == ["secondary"]


def test_buckets_weekly_limit_and_missing_reset(logs, monkeypatch):
    meter, _, _, now = logs
    meter.observe_rate_limits(
        {
            "result": {
                "rateLimitsByLimitId": {
                    "codex": {
                        "secondary": {
                            "usedPercent": 90,
                            "windowDurationMins": 10080,
                            "resetsAt": now + 100 * 3600,
                        }
                    }
                }
            }
        }
    )
    meter.observe_rate_limits(
        {"rateLimits": {"limitId": "spark", "primary": {"usedPercent": 99}}}
    )
    meter.observe_rate_limits({"primary": {"usedPercent": "NaN"}})
    assert meter.limits()["secondary"]["seconds_left"] == 27200
    assert "primary" not in meter.limits()
    meter.observe_rate_limits({"primary": {"usedPercent": 100}})
    assert meter.limits()["primary"]["seconds_left"] == 0
    monkeypatch.setattr(usage.time, "time", lambda: now + 3600)
    assert "primary" not in meter.limits()


def test_refresh_coalesces_without_blocking(logs, monkeypatch):
    meter, _, _, _ = logs
    release, entered = threading.Event(), threading.Event()
    calls = []

    def scan():
        calls.append(1)
        entered.set()
        release.wait(3)

    monkeypatch.setattr(meter, "_scan", scan)
    meter.refresh()
    try:
        assert entered.wait(2)
        meter.refresh()
        meter.observe_rate_limits({"primary": {"usedPercent": 20}})
        assert meter.snapshot()["limits"]["primary"]["used_percent"] == 20
        assert calls == [1]
    finally:
        release.set()
    assert meter._busy.acquire(timeout=2)
    meter._busy.release()


@pytest.mark.parametrize(
    "used, expected",
    [
        (0, "full"),
        (59.9, "full"),
        (60, "gpt-mini"),
        (84, "gpt-mini"),
        (85, None),
        (100, None),
    ],
)
def test_advice(used, expected):
    settings = {
        "model": "full",
        "speed": "Fast",
        "limits": {"primary": {"used_percent": 1}, "secondary": {"used_percent": used}},
    }
    result = usage.advise([("gpt-mini", "Mini", ["text"], False)], settings)
    assert result["foreground"] == {"model": "full", "speed": "Fast"}
    assert result["background"] == (
        None if expected is None else {"model": expected, "speed": "Standard"}
    )


def test_advice_defaults_and_other_clients():
    limits = {"primary": {"used_percent": 100}}
    assert (
        usage.advise([], {"client": "Claude Code", "limits": limits})["background"][
            "model"
        ]
        == ""
    )
    assert usage.advise([], {"client": "Local only"})["background"] is None
    assert (
        usage.advise(["gpt-mini"], {"model": "full"})["background"]["model"] == "full"
    )
    limits["primary"]["used_percent"] = 70
    assert (
        usage.advise(["gpt"], {"model": "full", "limits": limits})["background"][
            "model"
        ]
        == "full"
    )


def test_ephemeral_codex_threads(logs):
    meter, _, _, _now = logs
    params = {
        "threadId": "one",
        "tokenUsage": {
            "total": {
                "inputTokens": 50,
                "cachedInputTokens": 20,
                "outputTokens": 5,
                "totalTokens": 55,
            }
        },
    }
    meter.observe_tokens(params, "gpt")
    meter.observe_tokens(params, "gpt")
    meter._scan()
    assert meter.snapshot()["today"]["models"] == {"gpt": 55}
    meter.observe_tokens(dict(params, threadId="two"), "gpt-mini")
    meter._scan()
    row = meter.snapshot()["today"]
    assert row["sources"] == {"Windfall": 110}
    assert row["input"] == 60
    assert row["cache_read"] == 40
