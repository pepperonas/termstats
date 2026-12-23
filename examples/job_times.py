#!/usr/bin/env python3
"""How long tests and builds take on this machine - a small recorder, and the sums over its record.

    job_times.py record            watch the processes and write one line per finished run
    job_times.py show [DATE]       that day (default: today) in numbers

Every few seconds the recorder looks at your own processes, recognises test and build commands
(pytest, vitest, jest, playwright, node --test, cargo, gradle, xcodebuild, tsc, vite build, ...),
and follows each until it ends. A run started by another run (npm test -> vitest) is one run.
Written to <state dir>/jobs/YYYY-MM-DD.tsv: start, end, wall seconds, processor seconds (children
included), the share of the time the machine was crowded (more runnable threads than cores), the
process number, the kind, the tool and the project's folder name. No command lines, no file names, nothing leaves
the machine. Dev servers and watchers are not counted: nobody waits for those to finish.

A counter next to it (waited.json) adds up the time you really waited: a run was under way AND you
were at the machine (keyboard or mouse used within the last two minutes). Runs side by side count
once, runs while you were away not at all. macOS only; elsewhere there is no counter.

Runs shorter than the interval (5 s) are mostly missed; helpers that detach themselves from the run
(a browser's, for example) are missing from its processor time. macOS and Linux, standard library
only (Python 3.9+); a template, not part of the package. The daily-report example shows the result.
"""

import ctypes
import datetime as dt
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import time

INTERVAL = 5.0
PRESENT_S = 120                       # no key and no mouse for longer than this: nobody is waiting
FIELDS = ("start", "end", "wall_s", "cpu_s", "crowded", "pid", "kind", "tool", "project")
TEST, BUILD = "test", "build"

SHELLS = {"sh", "bash", "zsh", "dash", "fish"}
RUNNERS = {"npm", "npx", "pnpm", "yarn", "bun", "bunx", "uv", "uvx", "poetry", "corepack"}
WATCH = {"--watch", "--watchall", "-w", "watch", "dev", "serve", "preview", "start", "--ui"}
SCRIPT_TOOLS = {"vitest": TEST, "jest": TEST, "mocha": TEST, "ava": TEST, "karma": TEST, "cypress": TEST, "pytest": TEST, "py.test": TEST,
                "tox": TEST, "nox": TEST, "tsc": BUILD, "vue-tsc": BUILD, "webpack": BUILD, "rollup": BUILD, "esbuild": BUILD, "tsup": BUILD,
                "parcel": BUILD}
VERBS = {"playwright": {"test": TEST}, "vite": {"build": BUILD}, "next": {"build": BUILD}, "astro": {"build": BUILD, "check": BUILD},
         "ng": {"build": BUILD, "test": TEST}, "react-scripts": {"build": BUILD, "test": TEST}, "turbo": {"build": BUILD, "test": TEST},
         "cargo": {"test": TEST, "nextest": TEST, "bench": TEST, "build": BUILD, "check": BUILD, "clippy": BUILD, "install": BUILD},
         "go": {"test": TEST, "build": BUILD, "vet": BUILD}, "swift": {"test": TEST, "build": BUILD},
         "flutter": {"test": TEST, "build": BUILD}, "dart": {"test": TEST, "compile": BUILD}, "deno": {"test": TEST, "compile": BUILD},
         "docker": {"build": BUILD, "buildx": BUILD}, "mvn": {"test": TEST, "verify": TEST, "package": BUILD, "install": BUILD}}


def base(token):
    name = token.rstrip("/").rsplit("/", 1)[-1].lower()
    return re.sub(r"\.(c|m)?js$|\.exe$", "", name)


def classify(args):
    """(kind, tool) of a command line that runs tests or a build; None for everything else."""
    tokens = args.split()
    if not tokens:
        return None
    if any(t.startswith("--service=") for t in tokens[1:4]) and base(tokens[0]) == "esbuild":
        return None                             # the helper a dev server or test runner keeps: no build
    head, rest = base(tokens[0]), tokens[1:]
    words = [t for t in rest if not t.startswith("-")]
    if any(t.lower() in WATCH for t in rest[:6]):
        return None
    if head in SHELLS:                          # a script of tests, never the text behind -c
        script = rest[0] if rest and not rest[0].startswith("-") else ""
        return (TEST, "script") if re.search(r"(^|/)tests?(/|[-_.]|$)|(^|[-_./])test[-_.]?\w*\.sh$|run-?tests", script) else None
    if head in RUNNERS:
        while words and words[0].lower() in ("exec", "run", "x", "dlx", "--"):
            verb = words.pop(0).lower()
            if verb == "run" and words:         # a script from package.json: its name tells
                name = words[0].lower()
                if re.match(r"(test|e2e|unit|spec)", name):
                    return TEST, head
                if re.match(r"(build|bundle|compile|typecheck|type-check|tsc)", name):
                    return BUILD, head
        if words and words[0].lower() in ("test", "t"):
            return TEST, head
        return classify(" ".join(words)) if words else None
    if head == "node" or head.startswith("python"):
        if head == "node" and "--test" in rest:
            return TEST, "node --test"
        if "-m" in rest[:3]:
            module = rest[rest.index("-m") + 1: rest.index("-m") + 2]
            return (TEST, module[0]) if module and module[0] in ("pytest", "unittest") else None
        if not words:
            return None
        inner = base(words[0])
        if inner in ("cli", "index", "vite", "playwright") or inner.startswith("npm"):
            owner = re.search(r"node_modules/(?:\.bin/)?(@?[\w.-]+(?:/test)?)", words[0])
            inner = {"@playwright/test": "playwright"}.get(owner.group(1), owner.group(1)) if owner else inner
        if inner in SCRIPT_TOOLS or inner in VERBS:
            return classify(" ".join([inner] + rest[rest.index(words[0]) + 1:]))
        return None
    if head == "java":
        if "org.gradle.appname" not in args and "gradle-wrapper.jar" not in args:
            return None
        tasks = args.split("GradleWrapperMain", 1)[-1] if "GradleWrapperMain" in args else args.split("gradle-wrapper.jar", 1)[-1]
        return (TEST if re.search(r"test|\bcheck\b", tasks, re.I) else BUILD), "gradle"
    if head == "xcodebuild":
        return (TEST if any(w.startswith("test") for w in words) else BUILD), head
    if head in ("make", "gmake", "ninja"):
        return (TEST if any(w in ("test", "check") for w in words) else BUILD), "make"
    if head == "cmake":
        return (BUILD, "cmake") if "--build" in rest else None
    if head == "ctest":
        return TEST, "ctest"
    if head in SCRIPT_TOOLS:
        return SCRIPT_TOOLS[head], head
    if head in VERBS:
        verb = next((w for w in words if not w.startswith("+")), "").lower()
        kind = VERBS[head].get(verb)
        return (kind, head) if kind else None
    return None


# ------------------------------------------------------------- reading the processes

if sys.platform == "darwin":
    _proc = ctypes.CDLL("/usr/lib/libproc.dylib")

    class _Timebase(ctypes.Structure):
        _fields_ = [("numer", ctypes.c_uint32), ("denom", ctypes.c_uint32)]

    _tb = _Timebase()
    ctypes.CDLL(None).mach_timebase_info(ctypes.byref(_tb))
    _TICK = _tb.numer / _tb.denom / 1e9

    def cpu_seconds(pid):
        """Processor time of a process and of its finished children (rusage_info_v1)."""
        buf = (ctypes.c_uint64 * 40)()
        if _proc.proc_pid_rusage(pid, 1, ctypes.byref(buf)) != 0:
            return 0.0
        return (buf[2] + buf[3] + buf[12] + buf[13]) * _TICK

    def running(pid):
        """False for a process that ended but was not collected by its parent yet."""
        return _proc.proc_pidinfo(pid, 3, ctypes.c_uint64(0), ctypes.create_string_buffer(136), 136) > 0

    def folder(pid):
        buf = ctypes.create_string_buffer(4096)     # proc_vnodepathinfo: the path follows 152 bytes of vnode_info
        size = _proc.proc_pidinfo(pid, 9, ctypes.c_uint64(0), buf, 4096)
        return buf.raw[152:152 + 1024].split(b"\0", 1)[0].decode(errors="replace") if size > 0 else ""
else:
    def cpu_seconds(pid):
        try:
            fields = pathlib.Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            return sum(int(v) for v in fields[11:15]) / os.sysconf("SC_CLK_TCK")
        except (OSError, IndexError, ValueError):
            return 0.0

    def running(pid):
        try:
            return pathlib.Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] not in "ZX"
        except (OSError, IndexError):
            return False

    def folder(pid):
        try:
            return os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            return ""


def project(path):
    """The repository's folder name; a git worktree counts towards the repository it belongs to."""
    here = pathlib.Path(path or "/")
    for place in (here, *here.parents):
        mark = place / ".git"
        try:
            if mark.is_dir():
                return place.name
            if mark.is_file():
                target = mark.read_text(errors="replace").partition("gitdir:")[2].strip()
                return pathlib.Path(target.split("/.git/", 1)[0]).name if "/.git/" in target else place.name
        except OSError:
            break
    return here.name or "?"


def elapsed(text):
    """Seconds of ps's [[dd-]hh:]mm:ss."""
    days, _, clock = text.rpartition("-")
    seconds = 0
    for part in clock.split(":"):
        seconds = seconds * 60 + int(part)
    return seconds + 86400 * int(days or 0)


def processes():
    """{pid: (ppid, age in seconds, command line)} of the user's own processes."""
    out = subprocess.run(["ps", "-ww", "-x", "-o", "pid=,ppid=,etime=,args="], capture_output=True, text=True, errors="replace", timeout=60).stdout
    table = {}
    for line in out.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4:
            try:
                table[int(parts[0])] = (int(parts[1]), elapsed(parts[2]), parts[3])
            except ValueError:
                continue
    return table


def roots(table):
    """{pid: (kind, tool)} of the outermost test and build commands."""
    kinds = {pid: classify(args) for pid, (_p, _age, args) in table.items()}
    found = {}
    for pid, kind in kinds.items():
        if not kind:
            continue
        parent, seen = table[pid][0], {pid}
        while parent in table and parent not in seen and not kinds[parent]:
            seen.add(parent)
            parent = table[parent][0]
        if not kinds.get(parent):
            found[pid] = kind
    return found


class Watcher:
    """Follows the runs from sample to sample; `step` returns those that ended."""

    def __init__(self, ncpu, interval=INTERVAL, cpu=cpu_seconds, where=lambda pid: project(folder(pid))):
        self.ncpu, self.interval, self.cpu, self.where = ncpu, interval, cpu, where
        self.live, self.last, self.daemons = {}, None, {}
        self.awake = 0.0                        # seconds since the last sample, without sleep

    def step(self, now, table, load):
        gap = now - self.last if self.last is not None else 0.0
        slept = max(0.0, gap - 6 * self.interval)       # the machine was asleep: that is not waiting
        self.awake = gap - slept
        crowded = load > self.ncpu
        found = roots(table)
        children = {}
        for pid, (parent, _age, _args) in table.items():
            children.setdefault(parent, []).append(pid)
        done = [self.live.pop(pid) for pid in list(self.live)
                if pid not in table or abs((now - table[pid][1]) - self.live[pid]["born"]) > 30 + slept]   # the number was given out again
        for pid, (kind, tool) in found.items():
            job = self.live.get(pid)
            if job is None:
                born = now - table[pid][1]
                job = self.live[pid] = {"pid": pid, "born": born, "start": born, "end": now, "wall_s": now - born, "cpu_s": 0.0, "extra": 0.0,
                                        "busy": now - born if crowded else 0.0, "kind": kind, "tool": tool, "project": self.where(pid)}
            else:
                step = gap - slept
                job["wall_s"] += step
                job["busy"] += step if crowded else 0.0
                job["end"] = now
            job["cpu_s"] = max(job["cpu_s"], self.tree(pid, children))
        self._gradle(table, children)
        self.last = now
        return [self.line(job) for job in done]

    def tree(self, pid, children):
        """Processor time of a process, everything below it, and what of that has finished."""
        total, todo, seen = 0.0, [pid], set()
        while todo:
            one = todo.pop()
            if one not in seen:
                seen.add(one)
                total += self.cpu(one)
                todo += children.get(one, [])
        return total

    def _gradle(self, table, children):
        """Gradle works in a daemon that is nobody's child: its time goes to the Gradle runs under way."""
        now = {pid: self.tree(pid, children) for pid, (_p, _a, args) in table.items() if "GradleDaemon" in args}
        spent = sum(max(0.0, value - self.daemons[pid]) for pid, value in now.items() if pid in self.daemons)
        runs = [job for job in self.live.values() if job["tool"] == "gradle"]
        for job in runs:
            job["extra"] += spent / len(runs)
        self.daemons = now

    @staticmethod
    def line(job):
        wall = max(job["wall_s"], 0.1)
        return {"pid": job["pid"], "start": job["start"], "end": job["end"], "wall_s": wall, "cpu_s": job["cpu_s"] + job["extra"],
                "crowded": min(1.0, job["busy"] / wall), "kind": job["kind"], "tool": job["tool"], "project": job["project"]}


def state_dir():
    if os.environ.get("TERMSTATS_STATE_DIR"):
        return pathlib.Path(os.environ["TERMSTATS_STATE_DIR"])
    if os.environ.get("XDG_STATE_HOME"):
        return pathlib.Path(os.environ["XDG_STATE_HOME"]) / "termstats"
    return pathlib.Path.home() / ".local" / "state" / "termstats"


def write(where, jobs):
    where.mkdir(parents=True, exist_ok=True, mode=0o700)
    for job in jobs:
        path = where / f'{dt.date.fromtimestamp(job["start"]).isoformat()}.tsv'
        fresh = not path.exists()
        with open(path, "a", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as out:
            if fresh:
                out.write("#termstats-jobs v1\t" + "\t".join(FIELDS) + "\n")
            clean = [re.sub(r"[\t\r\n]", " ", str(job[k])) for k in ("kind", "tool", "project")]
            out.write(f'{job["start"]:.0f}\t{job["end"]:.0f}\t{job["wall_s"]:.1f}\t{job["cpu_s"]:.1f}\t{job["crowded"]:.2f}\t{job["pid"]}\t' + "\t".join(clean) + "\n")


def idle_seconds():
    """Seconds since the last key press or mouse movement; None where that is unknown."""
    if sys.platform != "darwin":
        return None
    try:
        out = subprocess.run(["/usr/sbin/ioreg", "-c", "IOHIDSystem", "-d", "4", "-r", "-k", "HIDIdleTime"],
                             capture_output=True, text=True, errors="replace", timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.search(r'"HIDIdleTime" = (\d+)', out)
    return int(found.group(1)) / 1e9 if found else None


def read_waited(where=None):
    """The counter: {"since": time it started, "days": {"YYYY-MM-DD": seconds}}; None without one."""
    try:
        found = json.loads(((where or state_dir() / "jobs") / "waited.json").read_text(encoding="utf-8"))
        return {"since": float(found["since"]), "days": {str(k): float(v) for k, v in found["days"].items()}}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def count_waited(where, now, seconds, idle):
    """Adds the seconds since the last look, if somebody was there to wait."""
    if idle is None:
        return
    path = where / "waited.json"
    counter = read_waited(where)
    if counter is None:
        if path.exists():                       # unreadable: kept aside, never silently started over
            os.replace(path, path.with_suffix(f".broken-{now:.0f}"))
        counter = {"since": now, "days": {}}
    if idle < PRESENT_S:
        day = dt.date.fromtimestamp(now).isoformat()
        counter["days"][day] = round(counter["days"].get(day, 0.0) + seconds, 1)
    fresh = path.with_suffix(".new")
    with open(fresh, "w", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as out:
        json.dump(counter, out)
    os.replace(fresh, path)


def waited(day, where=None):
    """(that day, all days up to it, start of the counter) in seconds; None before the counter began."""
    counter = read_waited(where)
    if not counter or dt.date.fromtimestamp(counter["since"]) > day:
        return None
    days = counter["days"]
    return days.get(day.isoformat(), 0.0), sum(v for k, v in days.items() if k <= day.isoformat()), dt.datetime.fromtimestamp(counter["since"])


def record():
    where = state_dir() / "jobs"
    watcher = Watcher(os.cpu_count() or 1)
    if read_waited(where) is None:
        where.mkdir(parents=True, exist_ok=True, mode=0o700)
        count_waited(where, time.time(), 0.0, idle_seconds())
    stop = []
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.append(1))
    where.mkdir(parents=True, exist_ok=True, mode=0o700)
    since = where / "since"
    if not since.exists():
        since.write_text(f"{time.time():.0f}\n")
    while not stop:
        began = time.time()
        try:
            write(where, watcher.step(began, processes(), os.getloadavg()[0]))
            if watcher.live and watcher.awake:
                count_waited(where, began, watcher.awake, idle_seconds())
        except (OSError, subprocess.SubprocessError) as error:
            print(f"job-times: {error}", file=sys.stderr, flush=True)
        while not stop and time.time() - began < INTERVAL:
            time.sleep(0.5)
    write(where, [watcher.line(job) for job in watcher.live.values()])     # what is still running counts up to here


# ------------------------------------------------------------- what the record says

STUCK_S, STUCK_CORES = 300, 0.05      # at least five minutes with next to no processor time
BREAK_S = 1800                        # a pause this long ends a stretch of work


def read_jobs(day, where=None):
    path = (where or state_dir() / "jobs") / f"{day.isoformat()}.tsv"
    jobs = []
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            fields = line.split("\t")
            if line.startswith("#") or len(fields) != len(FIELDS):
                continue
            try:
                jobs.append({**{k: float(v) for k, v in zip(FIELDS[:6], fields)}, **dict(zip(FIELDS[6:], fields[6:]))})
            except ValueError:
                continue
    kept = []                           # a run that outlived a restart of the recorder is there twice
    for job in sorted(jobs, key=lambda j: -j["wall_s"]):
        if not any(job["pid"] == k["pid"] and abs(job["start"] - k["start"]) <= 5 for k in kept):
            kept.append(job)
    return sorted(kept, key=lambda j: j["start"])


def write_wait(start, seconds, lane, where=None):
    """Time spent in the queue of job_slots.py - kept apart, it is not the run's own time."""
    where = where or state_dir() / "jobs"
    where.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = where / f"{dt.date.fromtimestamp(start).isoformat()}.waits.tsv"
    with open(path, "a", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as out:
        out.write(f"{start:.0f}\t{seconds:.1f}\t{lane}\n")


def read_waits(day, where=None):
    """Seconds waited in the queue that day, one number per run that had to wait."""
    try:
        lines = ((where or state_dir() / "jobs") / f"{day.isoformat()}.waits.tsv").read_text(encoding="utf-8").splitlines()
        return [float(line.split("\t")[1]) for line in lines if line.count("\t") == 2]
    except (OSError, ValueError):
        return []


def since(where=None):
    try:
        return dt.datetime.fromtimestamp(float(((where or state_dir() / "jobs") / "since").read_text()))
    except (OSError, ValueError):
        return None


def covered(jobs, bridge=0.0):
    """Seconds in which at least one of the runs was under way (pauses up to `bridge` count too)."""
    total, reach = 0.0, None
    for start, end in sorted((j["start"], j["end"]) for j in jobs):
        if reach is None or start > reach + bridge:
            total += end - start
            reach = end
        elif end > reach:
            total += end - reach
            reach = end
    return total


def stuck(job):
    return job["wall_s"] >= STUCK_S and job["cpu_s"] < STUCK_CORES * job["wall_s"]


def factors(job, now, new, ncpu):
    """(cautious, hopeful) length of the run on another machine, as a share of its length here.

    Cautious: only the time it computed gets shorter - by the single-core score as long as it used
    one core, towards the multi-core score the more it used; waiting stays. Hopeful: while the
    machine was crowded the run stood in line for a core, so that time shrinks with the machine's
    total throughput. A run that was stuck gains nothing from a faster machine either way."""
    if stuck(job):
        return 1.0, 1.0
    single, multi = new["single"] / now["single"], new["multi"] / now["multi"]
    cores = job["cpu_s"] / job["wall_s"] if job["wall_s"] else 0.0
    speed = single + (multi - single) * min(1.0, max(0.0, (cores - 1) / max(1, ncpu - 1)))
    computing = min(1.0, cores)
    cautious = computing / speed + 1 - computing
    hopeful = job["crowded"] / multi + (1 - job["crowded"]) * cautious
    return max(cautious, hopeful), min(cautious, hopeful)


def summary(jobs):
    def top(key):
        sums = {}
        for j in jobs:
            sums[j[key]] = sums.get(j[key], 0.0) + j["wall_s"]
        return sorted(sums.items(), key=lambda x: (-x[1], x[0]))[:5]
    wall = sum(j["wall_s"] for j in jobs)
    edges = sorted([(j["start"], 1) for j in jobs] + [(j["end"], -1) for j in jobs])
    level = most = 0
    for _t, change in edges:
        level += change
        most = max(most, level)
    return {"runs": len(jobs), "tests": sum(j["kind"] == TEST for j in jobs), "wall": wall,
            "wall_test": sum(j["wall_s"] for j in jobs if j["kind"] == TEST), "covered": covered(jobs), "stretch": covered(jobs, BREAK_S),
            "cpu": sum(j["cpu_s"] for j in jobs), "crowded": sum(j["crowded"] * j["wall_s"] for j in jobs) / wall if wall else 0.0,
            "stuck": sum(stuck(j) for j in jobs), "stuck_s": sum(j["wall_s"] for j in jobs if stuck(j)), "most": most,
            "projects": top("project"), "tools": top("tool"), "longest": max(jobs, key=lambda j: j["wall_s"]) if jobs else None}


def upgrade(days, now, new, ncpu):
    """Per recorded day, on average: seconds waited here, there (cautious, hopeful), and the gain.

    The gain compares the stretches of work with and without the seconds saved; it assumes that
    every run is waited for, which makes it an upper bound."""
    days = [jobs for jobs in days if jobs]
    if not days:
        return None
    here = there_slow = there_fast = stretch = all_slow = all_fast = wall = 0.0
    for jobs in days:
        both = [(j["wall_s"],) + factors(j, now, new, ncpu) for j in jobs]
        total = sum(w for w, _a, _b in both) or 1.0
        slow, fast = sum(w * a for w, a, _b in both) / total, sum(w * b for w, _a, b in both) / total
        one = covered(jobs)
        here, there_slow, there_fast = here + one, there_slow + one * slow, there_fast + one * fast
        wall, all_slow, all_fast = wall + total, all_slow + total * slow, all_fast + total * fast
        stretch += covered(jobs, BREAK_S)
    n = len(days)
    return {"days": n, "here": here / n, "there": (there_slow / n, there_fast / n), "saved": ((here - there_slow) / n, (here - there_fast) / n),
            "factor": tuple(here / there if there else 1.0 for there in (there_slow, there_fast)),
            "saved_all": ((wall - all_slow) / n, (wall - all_fast) / n),
            "gain": tuple(stretch / (stretch - s) - 1 if stretch > s else 0.0 for s in (here - there_slow, here - there_fast))}


def show(day):
    s = summary(read_jobs(day))
    print(f'{day}: {s["runs"]} runs ({s["tests"]} tests), at least one under way {s["covered"] / 60:.0f} min, '
          f'summed {s["wall"] / 60:.0f} min, processor {s["cpu"] / 60:.0f} min, crowded {100 * s["crowded"]:.0f} %, '
          f'at once {s["most"]}, stuck {s["stuck"]}')
    counter = waited(day)
    if counter:
        print(f"  waited while you were there: {counter[0] / 60:.1f} min, {counter[1] / 60:.1f} min since {counter[2]:%Y-%m-%d %H:%M}")
    for name in ("projects", "tools"):
        print(f"  {name}: " + ", ".join(f"{k} {v / 60:.1f} min" for k, v in s[name]))


if __name__ == "__main__":
    if sys.argv[1:] == ["record"]:
        record()
    elif sys.argv[1:2] == ["show"]:
        show(dt.date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else dt.date.today())
    else:
        sys.exit(__doc__)
