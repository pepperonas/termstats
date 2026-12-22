#!/usr/bin/env python3
"""A queue for tests and builds: only a few at once, across every terminal and every agent.

Ten test suites on ten cores do not finish sooner side by side - they fight for cores and memory
and all take longer. This lets a few through and has the others wait their turn.

    job_slots.py hook                      for Claude Code: a PreToolUse hook on the Bash tool
    job_slots.py run npm test              by hand: wait for a slot, then run
    job_slots.py take PID [heavy|light]    wait until the process PID may start (the hook uses this)
    job_slots.py status                    who runs, who waits

The hook reads the command about to run. Does it start tests or a build (the same commands
job_times.py recognises), it puts `take` in front of it - nothing else about the command changes,
and it says nothing about permissions. Two lanes, so that a quick check does not stand behind
a twenty-minute suite: "light" for type checks and runs of single test files, "heavy" for the rest.

A slot belongs to the shell that runs the command and is free again when that shell ends, or when it
has had no test or build below it for a minute (npm test && npm run preview). Whatever goes wrong
here, the command runs: after `max_wait_s` it starts without a slot.

~/.config/termstats/slots.json (optional): {"heavy": 2, "light": 2, "max_wait_s": 1200, "off": false}
Standard library only (Python 3.9+), macOS and Linux; a template, not part of the package.
"""

import contextlib
import fcntl
import json
import os
import pathlib
import re
import shlex
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import job_times  # noqa: E402

DEFAULTS = {"heavy": 2, "light": 2, "max_wait_s": 1200, "off": False}
STALE_S = 45                # a waiting command that has not reported for this long is gone
IDLE_S = 60                 # a slot without a test or build below it for this long is free
MARK = "TERMSTATS_SLOT"     # set below a slot: what runs there must not queue behind itself


def settings():
    try:
        found = json.loads((pathlib.Path.home() / ".config" / "termstats" / "slots.json").read_text(encoding="utf-8"))
        return {**DEFAULTS, **{k: v for k, v in found.items() if k in DEFAULTS}}
    except (OSError, ValueError, AttributeError):
        return dict(DEFAULTS)


# ------------------------------------------------------------- what a command starts

SKIP = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "time", "nohup", "command", "exec", "env", "caffeinate", "builtin"}
NUMBERED = {"nice", "timeout", "gtimeout"}
PLACES = {"--prefix", "-C", "--dir", "--cwd", "-w", "--workspace", "--filter", "--project-dir", "-p"}
QUERIES = {"tasks", "projects", "properties", "dependencies", "help", "signingreport", "--version", "--stop", "--status", "-v"}
ONE_FILE = re.compile(r"\.(test|spec)\.\w+$|(^|/)test_\w+\.py|_test\.(py|go)$|::")


def segments(text):
    """The simple commands of a shell line, as token lists; here-documents and comments are left out."""
    text = text.replace("\\\n", " ")
    lines, waiting = [], []
    for line in text.split("\n"):
        if waiting:
            if line.strip() == waiting[0]:
                waiting.pop(0)
            continue
        lines.append(line)
        waiting = re.findall(r"(?<!<)<<-?\s*[\"']?([A-Za-z_]\w*)[\"']?", line)
    lexer = shlex.shlex("\n".join(lines), posix=True, punctuation_chars=";&|()\n")
    lexer.whitespace, lexer.commenters, lexer.whitespace_split = " \t\r", "", True
    out, now, comment = [], [], False
    for token in lexer:
        if token and set(token) <= set(";&|()\n"):
            comment = comment and "\n" not in token
            if not comment:
                out.append(now)
                now = []
        elif comment or token.startswith("#"):
            comment = True
        else:
            now.append(token)
    return [s for s in out + [now] if s]


def strip(tokens):
    """Without what stands in front of the actual program: VAR=x, time, nice -n 5, timeout 60 ..."""
    tokens = list(tokens)
    while tokens:
        head = job_times.base(tokens[0])
        if head in SKIP or re.match(r"[A-Za-z_]\w*=", tokens[0]):
            tokens.pop(0)
        elif head in NUMBERED:
            tokens.pop(0)
            while tokens and re.match(r"-|\d+(\.\d+)?[smh]?$", tokens[0]):
                tokens.pop(0)
        else:
            break
    return tokens


def lane_of(tokens):
    tokens = strip(tokens)
    if not tokens:
        return None
    head = job_times.base(tokens[0])
    if head in ("gradlew", "gradle"):
        words = [t.lower() for t in tokens[1:]]
        return "heavy" if words and not any(w.rsplit(":", 1)[-1] in QUERIES for w in words) else None
    if head in job_times.RUNNERS:           # npm --prefix web test
        kept, drop = [tokens[0]], False
        for token in tokens[1:]:
            if drop:
                drop = False
            elif token in PLACES:
                drop = True
            else:
                kept.append(token)
        tokens = kept
    found = job_times.classify(" ".join(t for t in tokens if t))
    if not found:
        return None
    kind, tool = found
    files = [t for t in tokens[1:] if ONE_FILE.search(t)]
    if tool in ("tsc", "vue-tsc") or (kind == "test" and tool != "playwright" and 1 <= len(files) <= 3 and not any("*" in f for f in files)):
        return "light"
    return "heavy"


def lane(text):
    """heavy, light or None for a whole command line."""
    try:
        lanes = {lane_of(s) for s in segments(text)}
    except ValueError:                      # quotes this reader does not understand: let it run
        return None
    return "heavy" if "heavy" in lanes else "light" if "light" in lanes else None


# ------------------------------------------------------------- the queue

def alive(pid):
    """Whether the process still runs; one that ended and was not collected yet does not."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return job_times.running(pid)


@contextlib.contextmanager
def queue(where=None):
    """The list of tickets, read and written under a lock."""
    where = where or job_times.state_dir()
    where.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(where / "slots.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = where / "slots.json"
        try:
            tickets = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            tickets = []
        yield tickets
        fresh = path.with_suffix(".new")
        fresh.write_text(json.dumps(tickets), encoding="utf-8")
        os.replace(fresh, path)


def turn(tickets, pid, lane_name, since, now, limit, living=alive):
    """One look at the queue: drops what is gone, keeps this command's place, True when it may start."""
    tickets[:] = [t for t in tickets if living(t["pid"]) and (t["runs"] or now - t["seen"] < STALE_S or t["pid"] == pid)]
    mine = next((t for t in tickets if t["pid"] == pid), None)
    if mine is None:
        mine = {"pid": pid, "lane": lane_name, "since": since, "seen": now, "runs": False, "idle": None}
        tickets.append(mine)
    mine["seen"] = now
    if mine["runs"]:
        return True
    lane_mates = [t for t in tickets if t["lane"] == lane_name]
    free = limit - sum(t["runs"] for t in lane_mates)
    ahead = sum(not t["runs"] and (t["since"], t["pid"]) < (mine["since"], pid) for t in lane_mates)
    mine["runs"] = ahead < free
    if mine["runs"]:
        mine["seen"] = mine["started"] = now
    return mine["runs"]


def release_idle(tickets, busy, now):
    """Slots whose command no longer runs a test or build (it went on to serve, or to sleep)."""
    for t in list(tickets):
        if t["runs"]:
            if t["pid"] in busy:
                t["idle"] = None
            elif t.get("idle") is None:
                t["idle"] = now
            elif now - t["idle"] >= IDLE_S:
                tickets.remove(t)


def busy_shells(table):
    """Every process that has a test or build at or below it."""
    out = set()
    for pid in job_times.roots(table):
        while pid in table and pid not in out:
            out.add(pid)
            pid = table[pid][0]
    return out


def take(pid, lane_name):
    config, since, looked = settings(), time.time(), 0.0
    others = 0
    while not config["off"]:
        now = time.time()
        with queue() as tickets:
            if turn(tickets, pid, lane_name, since, now, max(1, int(config[lane_name]))):
                break
            others = sum(t["runs"] for t in tickets if t["lane"] == lane_name)
            if now - since > config["max_wait_s"]:
                tickets[:] = [t for t in tickets if t["pid"] != pid]
                print(f"[queue] no slot after {(now - since) / 60:.0f} min - starting anyway", file=sys.stderr)
                break
        if not alive(pid):
            return
        if now - looked >= 10:
            looked = now
            busy = busy_shells(job_times.processes())
            with queue() as tickets:
                release_idle(tickets, busy, time.time())
        time.sleep(1)
    waited = time.time() - since
    if waited >= 3:
        print(f"[queue] waited {waited:.0f} s for a free slot ({others} other {lane_name} run{'s' * (others != 1)} at the time); "
              "that time is not part of this run", file=sys.stderr)
        job_times.write_wait(since, waited, lane_name)


def hook():
    """PreToolUse: puts `take` in front of a command that starts tests or a build."""
    call = json.load(sys.stdin)
    given = call.get("tool_input") or {}
    command = given.get("command") or ""
    if call.get("tool_name") != "Bash" or os.environ.get(MARK) or "job_slots.py" in command or settings()["off"]:
        return
    name = lane(command)
    if name:
        front = f"{shlex.quote(sys.executable)} {shlex.quote(str(pathlib.Path(__file__).resolve()))} take $$ {name}; export {MARK}={name}\n"
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": {**given, "command": front + command}}}))


def status():
    config = settings()
    with queue() as tickets:
        tickets[:] = [t for t in tickets if alive(t["pid"])]
        for name in ("heavy", "light"):
            mates = sorted((t for t in tickets if t["lane"] == name), key=lambda t: (not t["runs"], t["since"]))
            print(f'{name}: {sum(t["runs"] for t in mates)} of {config[name]} slots taken, {sum(not t["runs"] for t in mates)} waiting')
            for t in mates:
                print(f'  {"runs " if t["runs"] else "waits"} {(time.time() - (t.get("started") or t["since"])) / 60:5.1f} min  pid {t["pid"]}')


def main(argv):
    if argv == ["hook"]:
        try:
            hook()
        except Exception as error:          # never stand in the way of the command
            print(f"job-slots: {error}", file=sys.stderr)
    elif argv[:1] == ["take"] and len(argv) in (2, 3):
        try:
            take(int(argv[1]), argv[2] if argv[2:] in (["heavy"], ["light"]) else "heavy")
        except Exception as error:
            print(f"job-slots: {error} - starting without a slot", file=sys.stderr)
    elif argv == ["status"]:
        status()
    elif argv[:1] == ["run"] and len(argv) > 1:
        if not os.environ.get(MARK):
            take(os.getpid(), lane_of(argv[1:]) or "heavy")
        os.environ[MARK] = "1"
        os.execvp(argv[1], argv[1:])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
