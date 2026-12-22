"""The queue for tests and builds (examples/job_slots.py)."""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import time

import pytest

if sys.platform == "win32":
    pytest.skip("fcntl", allow_module_level=True)

ROOT = pathlib.Path(__file__).resolve().parent.parent
TOOL = ROOT / "examples" / "job_slots.py"
_spec = importlib.util.spec_from_file_location("job_slots", TOOL)
js = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(js)


@pytest.mark.parametrize("command, expected", [
    ("npm test", "heavy"),
    ("cd web && npm run build 2>&1 | tail -5", "heavy"),
    ("cd x; CI=1 timeout 300 npx vitest run", "heavy"),
    ("npm --prefix web test", "heavy"),
    ("./gradlew :app:testDebugUnitTest", "heavy"),
    ("./gradlew tasks", None),
    ("./gradlew --stop", None),
    ("cargo test -p core", "heavy"),
    (".venv/bin/python -m pytest -q", "heavy"),
    (".venv/bin/python -m pytest -q tests/test_a.py", "light"),
    ("npx vitest run src/a.test.ts", "light"),
    ("npx vitest run 'src/**/*.test.ts'", "heavy"),
    ("npx playwright test a.spec.ts", "heavy"),
    ("npx tsc --noEmit", "light"),
    ("npx tsc --noEmit && npm test", "heavy"),
    ("OUT=$(npm test 2>&1); echo $OUT", "heavy"),
    ("for i in 1 2; do pytest; done", "heavy"),
    ("# now the tests\nnpm test", "heavy"),
    ("ls # npm test", None),
    ("npm run dev", None),
    ("npm install", None),
    ("ssh host 'npm test'", None),
    ("git commit -m 'npm test && pytest'", None),
    ("grep -rn pytest .", None),
    ("cat > a.sh <<'E'\nnpm test\nE\nls", None),
    ("cat > a.sh <<'E'\nx\nE\nnpm test", "heavy"),
    ("cat > a.sh <<'E'\nx\nnpm test\nE\nls", None),
    ("cat <<< word\nnpm test", "heavy"),
    ("echo 'unbalanced", None),
    ("", None),
])
def test_lane(command, expected):
    assert js.lane(command) == expected


def test_first_come_first_served_within_the_limit():
    tickets, ask = [], lambda pid, since, now=100, name="heavy": js.turn(tickets, pid, name, since, now, 2, living=lambda p: p not in gone)
    gone = set()
    assert ask(1, 10) and ask(2, 11)
    assert not ask(3, 12) and not ask(4, 13)
    assert ask(9, 14, name="light")                 # its own lane
    gone.add(1)
    assert not ask(4, 13)                           # the third was there first
    assert ask(3, 12) and not ask(4, 13)
    assert ask(3, 12)                               # asking again keeps the slot


def test_a_waiting_command_that_vanished_does_not_block():
    tickets = []
    ask = lambda pid, now: js.turn(tickets, pid, "heavy", pid, now, 1, living=lambda p: p != 1 or now < 120)
    assert ask(1, 100)
    assert not ask(2, 100) and not ask(3, 100)
    assert not ask(3, 130)                          # 2 still counts
    assert ask(3, 100 + js.STALE_S + 1)             # and now it does not


def test_a_slot_that_went_on_to_serve_is_given_back():
    tickets = [{"pid": 1, "lane": "heavy", "since": 0, "seen": 0, "runs": True, "idle": None}]
    js.release_idle(tickets, {1}, 100)
    js.release_idle(tickets, set(), 110)
    js.release_idle(tickets, {1}, 150)              # the next test of the same command
    js.release_idle(tickets, set(), 160)
    js.release_idle(tickets, set(), 160 + js.IDLE_S - 1)
    assert tickets
    js.release_idle(tickets, set(), 160 + js.IDLE_S)
    assert not tickets


def test_an_uncollected_process_is_not_alive():
    run = subprocess.Popen(["/bin/sh", "-c", "exit 0"], stdout=subprocess.PIPE)
    run.stdout.read()
    time.sleep(0.3)
    assert not js.alive(run.pid)                    # still a zombie: nobody has waited for it
    run.wait()
    assert not js.alive(run.pid) and js.alive(os.getpid())


def test_busy_shells():
    table = {1: (0, 9, "zsh -c x"), 2: (1, 9, "npm test"), 3: (2, 9, "node /x/.bin/vitest run"), 4: (0, 9, "zsh -c y"), 5: (4, 9, "vite preview")}
    assert js.busy_shells(table) == {1, 2}


def call(command, env=None, **more):
    text = json.dumps({"tool_name": "Bash", "tool_input": {"command": command, **more}})
    return subprocess.run([sys.executable, str(TOOL), "hook"], input=text, capture_output=True, text=True,
                          env={**{k: v for k, v in os.environ.items() if k != js.MARK}, **(env or {})})   # this suite may run in a slot itself


def test_the_hook_only_puts_the_queue_in_front(tmp_path):
    home = {"HOME": str(tmp_path)}
    out = json.loads(call("npm test", home, timeout=5000, description="d").stdout)["hookSpecificOutput"]
    assert "permissionDecision" not in out
    new = out["updatedInput"]
    assert (new["timeout"], new["description"]) == (5000, "d")
    first, rest = new["command"].split("\n", 1)
    assert rest == "npm test" and " take $$ heavy; export TERMSTATS_SLOT=heavy" in first
    assert call("ls -la", home).stdout == ""
    assert call("npm test", {**home, "TERMSTATS_SLOT": "heavy"}).stdout == ""
    broken = subprocess.run([sys.executable, str(TOOL), "hook"], input="{", capture_output=True, text=True)
    assert (broken.returncode, broken.stdout) == (0, "")


def test_real_shells_take_turns_and_keep_their_exit_code(tmp_path):
    (tmp_path / ".config" / "termstats").mkdir(parents=True)
    (tmp_path / ".config" / "termstats" / "slots.json").write_text('{"heavy": 1}')
    env = {**os.environ, "HOME": str(tmp_path), "TERMSTATS_STATE_DIR": str(tmp_path / "s")}
    log = tmp_path / "log"
    line = f"{sys.executable} {TOOL} take $$ heavy\necho in >> {log}; sleep 1.5; echo out >> {log}; exit 7"
    shells = [subprocess.Popen(["/bin/sh", "-c", line], env=env, stderr=subprocess.PIPE, text=True) for _ in range(3)]
    errors = [s.communicate(timeout=60)[1] for s in shells]
    assert [s.returncode for s in shells] == [7, 7, 7]
    assert log.read_text().split() == ["in", "out"] * 3
    assert sum("[queue] waited" in e for e in errors) >= 1


def test_without_a_place_to_write_the_command_still_runs(tmp_path):
    (tmp_path / "file").write_text("")
    env = {**os.environ, "HOME": str(tmp_path), "TERMSTATS_STATE_DIR": str(tmp_path / "file" / "x")}
    began = time.time()
    done = subprocess.run(["/bin/sh", "-c", f"{sys.executable} {TOOL} take $$ heavy\necho ran"], env=env, capture_output=True, text=True)
    assert done.stdout == "ran\n" and time.time() - began < 20
