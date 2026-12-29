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
    return {k: v for k, v in at.read(day, day, tmp_path)[day].items() if v and k in at.KINDS}


@pytest.mark.parametrize("name, command, expected", [
    ("Bash", "cd x && npx vitest run", "test"), ("Bash", "node e2e/parallel.mjs", "test"), ("Bash", "npm test && git push", "test"),
    ("Bash", "ssh host 'systemctl restart x'", "deploy"), ("Bash", "git -C a push origin main", "deploy"), ("Bash", "./deploy/deploy.sh", "deploy"),
    ("Bash", "sleep 595; tail -3 x.log", "await"), ("Bash", "until [ -s x ]; do sleep 5; done", "await"),
    ("Bash", "for i in $(seq 97); do [ -f x.done ] && break; sleep 6; done; grep FAIL x.log", "await"),
    ("Bash", "xargs npx vitest run < list.txt", "test"), ("Bash", "perl -e 'alarm 580; exec @ARGV' uv run pytest -q", "test"),
    ("Bash", "npx tsx tools/lab-report.ts --live", "check"), ("Bash", "node $S/probe.mjs a", "check"), ("Bash", "python3 temp/mut.py", "check"),
    ("Bash", "pkill -f vitest", "other"), ("Bash", "pgrep -f temp/suite.sh", "other"), ("Bash", "node -e 1", "other"),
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


def started(second, one, command):
    return row(second, "assistant", [{"type": "tool_use", "id": one, "name": "Bash", "input": {"command": command, "run_in_background": True}}], stop="tool_use")


def finished(second, one):
    stamp = json.loads(row(second, "user", ""))["timestamp"]
    return json.dumps({"type": "queue-operation", "operation": "enqueue", "timestamp": stamp,
                       "content": f"<task-notification>\n<task-id>b1</task-id>\n<tool-use-id>{one}</tool-use-id>\n<status>completed</status>"})


def test_a_session_that_only_waits_for_its_test_in_the_background_waits(tmp_path):
    lines = [row(0, "user", "go"), started(5, "a", "npm test"), result(6, "a"), said(10), finished(610, "a")]
    assert sums(tmp_path, *lines) == {"model": 9, "test": 1 + 600}


def test_work_beside_the_background_run_is_not_counted_twice(tmp_path):
    lines = [row(0, "user", "go"), started(5, "a", "npm test"), result(6, "a"), call(8, "b", "ls"), result(38, "b"), said(40), finished(100, "a")]
    assert sums(tmp_path, *lines) == {"model": 5 + 2 + 2, "test": 1 + 60, "other": 30}


@pytest.mark.parametrize("command", ["npx vite preview --port 5333", "sleep 8000; date", "rsync -a x host:y"])
def test_servers_alarms_and_deployments_in_the_background_are_no_test(tmp_path, command):
    found = sums(tmp_path, row(0, "user", "go"), started(5, "a", command), result(6, "a"), said(10), finished(610, "a"))
    assert sum(found.values()) == 10


def test_a_background_run_without_an_end_or_beyond_the_limit_or_during_a_question_does_not_count(tmp_path):
    lines = [row(0, "user", "go"), started(5, "a", "npm test"), result(6, "a"), said(10)]
    assert sums(tmp_path, *lines) == {"model": 9, "test": 1}
    assert sums(tmp_path, *lines, finished(6 + at.BACKGROUND_S, "a")) == {"model": 9, "test": 1}
    asked = lines[:3] + [call(10, "q", name="AskUserQuestion"), result(500, "q"), said(503), finished(503, "a")]
    assert sums(tmp_path, *asked) == {"model": 4 + 5 + 3, "test": 1}


def test_waiting_by_the_clock_counts_sessions_side_by_side_once_and_knows_when_you_were_there(tmp_path):
    human = {"origin": {"kind": "human"}}
    (tmp_path / "q").mkdir()
    (tmp_path / "q" / "b.jsonl").write_text("\n".join([row(0, "user", "b"), call(100, "z", "npm test"), result(1300, "z")]))
    sums(tmp_path, row(0, "user", "go", **human), call(0, "a", "npm test"), result(1000, "a"))
    day = at.read(DAY, DAY, tmp_path)[DAY]
    assert day["test"] == 2200 and day["waited"] == 1300 and day["there"] == at.THERE_S


def test_a_notification_is_not_somebody_at_the_keyboard(tmp_path):
    sums(tmp_path, row(0, "user", "<task-notification>", origin={"kind": "task-notification"}), call(0, "a", "npm test"), result(60, "a"))
    assert at.read(DAY, DAY, tmp_path)[DAY]["there"] == 0
