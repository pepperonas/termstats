"""The recorder of test and build runs (examples/job_times.py)."""
import datetime as dt
import importlib.util
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("job_times", ROOT / "examples" / "job_times.py")
jt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(jt)

OLD, NEW = {"single": 2000, "multi": 10000}, {"single": 4000, "multi": 30000}


@pytest.mark.parametrize("args, expected", [
    ("npm exec vitest run --shard=1/3 --maxWorkers=2", ("test", "vitest")),
    ("node /x/node_modules/.bin/vitest run", ("test", "vitest")),
    ("node /x/node_modules/vitest/vitest.mjs run", ("test", "vitest")),
    ("npm test", ("test", "npm")),
    ("npm run test:unit", ("test", "npm")),
    ("npm run build", ("build", "npm")),
    ("npm run dev", None),
    ("/x/node_modules/@esbuild/darwin-arm64/bin/esbuild --service=0.25.0 --ping", None),      # a helper, up for hours
    ("/x/node_modules/.bin/esbuild src/a.ts --bundle", ("build", "esbuild")),
    ("node --test test/a.test.js", ("test", "node --test")),
    ("node /x/node_modules/.bin/tsc -b", ("build", "tsc")),
    ("node /x/node_modules/.bin/tsc -b --watch", None),
    ("node /x/node_modules/.bin/playwright test", ("test", "playwright")),
    ("node /x/node_modules/@playwright/test/cli.js test", ("test", "playwright")),
    ("node /x/node_modules/vite/bin/vite.js build", ("build", "vite")),
    ("node /x/node_modules/vite/bin/vite.js preview --port 1", None),
    ("npm exec vite --port 5197", None),
    ("npm exec @playwright/mcp@latest", None),
    ("node /x/node_modules/.bin/playwright-mcp", None),
    ("/x/.venv/bin/python -m pytest -q", ("test", "pytest")),
    ("/usr/bin/python3 /x/.venv/bin/pytest -q", ("test", "pytest")),
    ("python3 server.py", None),
    ("cargo test --release", ("test", "cargo")),
    ("/u/.rustup/bin/cargo +nightly build", ("build", "cargo")),
    ("cargo run", None),
    ("rustc --crate-name x", None),
    ("java -Dorg.gradle.appname=gradlew -classpath /g/gradle-wrapper.jar org.gradle.wrapper.GradleWrapperMain testDebugUnitTest", ("test", "gradle")),
    ("java -Dorg.gradle.appname=gradlew -classpath /g/gradle-wrapper.jar org.gradle.wrapper.GradleWrapperMain assembleDebug", ("build", "gradle")),
    ("java org.gradle.launcher.daemon.bootstrap.GradleDaemon 8.9", None),
    ("xcodebuild -scheme A test", ("test", "xcodebuild")),
    ("make -j8", ("build", "make")),
    ("go test ./...", ("test", "go")),
    ("bash tests/run.sh", ("test", "script")),
    ("bash latest.sh", None),
    ("/bin/zsh -c cd x && npm test && pytest", None),
    ("grep -r pytest .", None),
    ("ssh host npm test", None),
    ("tail -f vitest.log", None),
    ("", None),
])
def test_classify(args, expected):
    assert jt.classify(args) == expected


def test_elapsed():
    assert (jt.elapsed("00:07"), jt.elapsed("01:02:03"), jt.elapsed("2-01:00:00")) == (7, 3723, 2 * 86400 + 3600)


def watcher(cpu):
    return jt.Watcher(10, interval=5, cpu=lambda pid: cpu.get(pid, 0.0), where=lambda pid: "p")


def test_a_run_inside_a_run_is_one_run_and_its_children_count():
    cpu = {2: 1.0, 3: 2.0, 4: 7.0}
    w = watcher(cpu)
    table = {1: (0, 900, "zsh -c npm test"), 2: (1, 10, "npm test"), 3: (2, 9, "node /x/.bin/vitest run"), 4: (3, 8, "node worker")}
    assert w.step(1000, table, 20) == []
    cpu[4] = 12.0
    assert w.step(1005, {p: (q, a + 5, c) for p, (q, a, c) in table.items()}, 5) == []
    (job,) = w.step(1010, {1: (0, 910, "zsh")}, 5)
    assert (job["start"], job["end"], job["wall_s"], job["cpu_s"], job["tool"]) == (990, 1005, 15, 15.0, "npm")
    assert job["crowded"] == pytest.approx(10 / 15)


def test_sleep_is_not_waiting_and_a_reused_number_is_a_new_run():
    w = watcher({})
    w.step(1000, {2: (1, 0, "pytest")}, 1)
    assert w.step(4600, {2: (1, 3600, "pytest")}, 1) == []
    (job,) = w.step(4605, {2: (1, 2, "pytest")}, 1)
    assert job["wall_s"] == 30                      # an hour asleep counts as the longest gap allowed
    assert w.live[2]["wall_s"] == 2


def test_the_gradle_daemon_works_for_the_run_that_asked():
    cpu = {9: 100.0}
    w = watcher(cpu)
    line = "java -Dorg.gradle.appname=gradlew org.gradle.wrapper.GradleWrapperMain test"
    daemon = (1, 5000, "java org.gradle.launcher.daemon.bootstrap.GradleDaemon")
    w.step(1000, {2: (1, 0, line), 9: daemon}, 1)
    cpu.update({9: 110.0, 10: 30.0})                # it hands the work to processes of its own
    w.step(1005, {2: (1, 5, line), 9: daemon, 10: (9, 4, "java GradleWorkerMain")}, 1)
    (job,) = w.step(1010, {9: daemon}, 1)
    assert job["cpu_s"] == 40.0                     # not the 100 from before


def job(start, wall, cpu=0.0, crowded=0.0, kind="test"):
    return {"pid": 7, "start": start, "end": start + wall, "wall_s": wall, "cpu_s": cpu, "crowded": crowded, "kind": kind, "tool": "t", "project": "p"}


def test_overlapping_runs_are_waited_for_once():
    jobs = [job(0, 100), job(50, 100), job(1000, 10)]
    assert jt.covered(jobs) == 160
    assert jt.covered(jobs, 1800) == 1010
    s = jt.summary(jobs)
    assert (s["wall"], s["most"], s["runs"]) == (210, 2, 3)


def test_factors():
    assert jt.factors(job(0, 100, 100), OLD, NEW, 10) == pytest.approx((0.5, 0.5))           # one core: the single-core score
    assert jt.factors(job(0, 100, 1000), OLD, NEW, 10) == pytest.approx((1 / 3, 1 / 3))      # all cores: the multi-core score
    assert jt.factors(job(0, 100, 40), OLD, NEW, 10) == pytest.approx((0.8, 0.8))            # waiting stays
    assert jt.factors(job(0, 100, 40, crowded=1), OLD, NEW, 10) == pytest.approx((0.8, 1 / 3))
    assert jt.factors(job(0, 600, 1, crowded=1), OLD, NEW, 10) == (1.0, 1.0)                 # stuck: no machine helps


def test_upgrade_is_the_mean_of_the_days_with_runs():
    days = [[job(0, 600, 600), job(1200, 600, 600)], [], [job(0, 1200, 1200)]]
    u = jt.upgrade(days, OLD, NEW, 10)
    assert (u["days"], u["here"]) == (2, 1200)
    assert u["saved"] == pytest.approx((600, 600))
    assert u["factor"] == pytest.approx((2, 2))
    assert u["gain"][0] == pytest.approx(3000 / (3000 - 1200) - 1)
    assert jt.upgrade([[]], OLD, NEW, 10) is None


def test_write_and_read(tmp_path):
    start = dt.datetime(2026, 1, 5, 23, 59).timestamp()
    jt.write(tmp_path, [{**job(start, 120.04, 3.21, 0.5), "project": "a\tb"}])
    (back,) = jt.read_jobs(dt.date(2026, 1, 5), tmp_path)
    assert (back["wall_s"], back["cpu_s"], back["crowded"], back["project"]) == (120.0, 3.2, 0.5, "a b")
    assert (tmp_path / "2026-01-05.tsv").stat().st_mode & 0o077 == 0


def test_a_run_that_outlived_the_recorder_counts_once(tmp_path):
    start = dt.datetime(2026, 1, 5, 12).timestamp()
    jt.write(tmp_path, [job(start, 50), job(start + 1, 200), {**job(start, 90), "pid": 8}])
    assert [j["wall_s"] for j in jt.read_jobs(dt.date(2026, 1, 5), tmp_path)] == [90, 200]


def test_a_worktree_belongs_to_its_repository(tmp_path):
    (tmp_path / "repo" / ".git" / "worktrees" / "w").mkdir(parents=True)
    (tmp_path / "w" / "src").mkdir(parents=True)
    (tmp_path / "w" / ".git").write_text(f"gitdir: {tmp_path}/repo/.git/worktrees/w\n")
    assert jt.project(tmp_path / "w" / "src") == "repo"
    assert jt.project(tmp_path / "repo") == "repo"


@pytest.mark.skipif(sys.platform == "win32", reason="ps, /proc and libproc")
def test_finished_children_count_on_this_system():
    code = "import subprocess,sys;subprocess.run([sys.executable,'-c','import time\\nwhile time.process_time()<.3: pass']);print(1,flush=True);input()"
    run = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=str(ROOT))
    try:
        run.stdout.readline()
        assert jt.cpu_seconds(run.pid) >= 0.3
        assert pathlib.Path(jt.folder(run.pid)).resolve() == ROOT
        assert run.pid in jt.processes()
    finally:
        run.communicate(b"\n")


NOON = dt.datetime(2026, 12, 23, 12).timestamp()


def test_the_counter_adds_up_only_while_somebody_is_there(tmp_path):
    jt.count_waited(tmp_path, NOON, 5, 3.0)
    jt.count_waited(tmp_path, NOON + 5, 5, jt.PRESENT_S - 1)
    jt.count_waited(tmp_path, NOON + 10, 5, jt.PRESENT_S)       # away
    jt.count_waited(tmp_path, NOON + 15, 5, None)               # unknown
    jt.count_waited(tmp_path, NOON + 86400, 7, 0.0)
    first, both, since = jt.waited(dt.date(2026, 12, 24), tmp_path)
    assert (first, both, since) == (7.0, 17.0, dt.datetime(2026, 12, 23, 12))
    assert jt.waited(dt.date(2026, 12, 23), tmp_path)[:2] == (10.0, 10.0)
    assert jt.waited(dt.date(2026, 12, 22), tmp_path) is None
    assert (tmp_path / "waited.json").stat().st_mode & 0o777 == 0o600


def test_an_unknown_presence_starts_no_counter_and_a_broken_one_is_kept(tmp_path):
    jt.count_waited(tmp_path, NOON, 5, None)
    assert not list(tmp_path.iterdir())
    (tmp_path / "waited.json").write_text("{broken")
    jt.count_waited(tmp_path, NOON, 5, 1.0)
    assert [p.read_text() for p in tmp_path.glob("*broken*")] == ["{broken"]
    assert jt.read_waited(tmp_path)["days"] == {"2026-12-23": 5.0}


def test_sleep_is_left_out_of_the_time_between_two_looks():
    w = watcher({7: 1.0})
    table = {7: (1, 100, "npx vitest run")}
    w.step(1000.0, table, 1)
    assert w.awake == 0
    w.step(1005.0, {7: (1, 105, "npx vitest run")}, 1)
    assert w.awake == 5
    w.step(4605.0, {7: (1, 3705, "npx vitest run")}, 1)
    assert w.awake == 6 * w.interval


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS tells how long nobody typed")
def test_the_idle_time_can_be_read_here():
    idle = jt.idle_seconds()
    assert idle is None or idle >= 0
