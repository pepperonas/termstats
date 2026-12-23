"""Where the time of Claude Code sessions goes (examples/agent_time.py)."""
import datetime as dt
import importlib.util
import json
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("agent_time", ROOT / "examples" / "agent_time.py")
at = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(at)

DAY = dt.date(2026, 1, 5)
NOON = dt.datetime(2026, 1, 5, 12).timestamp()


def row(second, kind, content, uuid=None, **more):
    stamp = dt.datetime.fromtimestamp(NOON + second, dt.timezone.utc).isoformat().replace("+00:00", "Z")
    message = {"content": content, **({"stop_reason": more.pop("stop")} if "stop" in more else {})}
    return json.dumps({"type": kind, "timestamp": stamp, "uuid": uuid or f"{second}{kind}{str(content)[:60]}", "message": message, **more})


def call(second, one, command="ls", name="Bash", **more):
    return row(second, "assistant", [{"type": "tool_use", "id": one, "name": name, "input": {"command": command}}], stop="tool_use", **more)


def result(second, *ids):
    return row(second, "user", [{"type": "tool_result", "tool_use_id": one} for one in ids])


def said(second):
    return row(second, "assistant", [{"type": "text", "text": "x"}], stop="end_turn")


def sums(tmp_path, *lines, day=DAY):
    folder = tmp_path / "p"
    folder.mkdir(exist_ok=True)
    (folder / "s.jsonl").write_text("\n".join(lines) + "\n")
    return {k: v for k, v in at.read(day, day, tmp_path)[day].items() if v}


@pytest.mark.parametrize("name, command, expected", [
    ("Bash", "cd x && npx vitest run", "test"), ("Bash", "node e2e/parallel.mjs", "test"), ("Bash", "npm test && git push", "test"),
    ("Bash", "ssh host 'systemctl restart x'", "deploy"), ("Bash", "git -C a push origin main", "deploy"), ("Bash", "./deploy/deploy.sh", "deploy"),
    ("Bash", "sleep 595; tail -3 x.log", "await"), ("Bash", "until [ -s x ]; do sleep 5; done", "await"),
    ("Bash", "sleep 1; ls", "other"), ("Bash", "git status", "other"), ("Bash", "grep -rn deployment src", "other"), ("Read", "", "other"),
    ("Agent", "", "model"), ("mcp__playwright__browser_click", "", "browser"), ("AskUserQuestion", "", None),
])
def test_kinds(name, command, expected):
    assert at.kind_of(name, {"command": command}) == expected


def test_the_model_the_commands_and_the_pause_of_the_user(tmp_path):
    found = sums(tmp_path, row(0, "user", "do it"), call(10, "a", "npm test"), result(70, "a"), said(75), row(600, "user", "next"), said(608))
    assert found == {"model": 10 + 5 + 8, "test": 60}


def test_calls_side_by_side_count_once_as_the_first_kind(tmp_path):
    found = sums(tmp_path, row(0, "user", "go"), call(1, "a", "ls"), call(2, "b", "npm test"), result(12, "a"), result(32, "b"))
    assert found == {"model": 1, "other": 1, "test": 30}


def test_a_question_an_interruption_and_a_long_gap_do_not_count(tmp_path):
    assert sums(tmp_path, row(0, "user", "go"), call(2, "a", name="AskUserQuestion"), result(500, "a"), said(503)) == {"model": 5}
    assert sums(tmp_path, row(0, "user", "go"), call(2, "a"), row(400, "user", "stop, do that")) == {"model": 2}
    assert sums(tmp_path, row(0, "user", "go"), said(at.MODEL_GAP_S + 1)) == {}
    assert sums(tmp_path, row(0, "user", "go"), call(2, "a"), result(3 + at.TOOL_GAP_S, "a")) == {"model": 2}


def test_a_resumed_session_and_a_subagent_do_not_count_twice(tmp_path):
    lines = [row(0, "user", "go"), said(9)]
    (tmp_path / "q").mkdir()
    (tmp_path / "q" / "copy.jsonl").write_text("\n".join(lines))
    assert sums(tmp_path, *lines, call(12, "x", "npm test", isSidechain=True), result(40, "y")) == {"model": 9}


def test_midnight_splits_a_stretch(tmp_path):
    late = 12 * 3600
    lines = [row(late - 4, "user", "go"), said(late + 6)]
    assert sums(tmp_path, *lines) == {"model": 4}
    assert sums(tmp_path, *lines, day=DAY + dt.timedelta(days=1)) == {"model": 6}


def test_only_days_that_are_over_are_kept(tmp_path):
    sums(tmp_path, row(0, "user", "go"), said(9))
    kept, after = tmp_path / "kept", DAY + dt.timedelta(days=1)
    assert at.usage(DAY, DAY, tmp_path, kept, today=DAY)[DAY]["model"] == 9 and not kept.exists()
    assert at.usage(DAY, after, tmp_path, kept, today=after)[DAY]["model"] == 9
    assert [p.name for p in kept.iterdir()] == ["2026-01-05.json"]
    (tmp_path / "p" / "s.jsonl").unlink()
    assert at.usage(DAY, DAY, tmp_path, kept, today=after)[DAY]["model"] == 9


def test_a_faster_machine_helps_tests_never_the_model_or_the_network():
    saved = at.on_another(dict.fromkeys(at.KINDS, 100.0), (4.0, 2.0))
    assert saved["model"] == saved["deploy"] == (0.0, 0.0)
    assert saved["test"] == (50.0, 75.0) and saved["await"] == saved["other"] == (0.0, 50.0)
