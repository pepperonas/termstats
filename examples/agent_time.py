#!/usr/bin/env python3
"""Where the time of your Claude Code sessions goes: the model, tests, deployment, other commands.

    agent_time.py [DAYS]      the last DAYS days up to today (default: 7), as a table

Claude Code keeps a transcript of every session (~/.claude/projects/**/*.jsonl) with a time stamp on
each step. This reads the stamps and which kind of command ran, nothing else, and adds up:

    model    from a prompt or a command's result to the model's next step (it runs on a server:
             a faster computer changes nothing here); foreground subagents count as model too
    test     commands that run tests or a build (what job_slots.py and job_times.py recognise, and
             end-to-end scripts); their time in the queue is included
    check    a project's own checking and measuring scripts (node tools/x.mjs, tsx, mutation runs)
    browser  steps in a test browser
    deploy   ssh, rsync, scp, git push, deploy scripts: mostly network and the other machine
    await    commands that sleep until something in the background is done, mostly long test runs
    other    everything else on this machine: files, searches, small commands

A test, check or waiting loop in the background counts from the moment the session has nothing else
to do until the run reports back (servers, alarms and runs over two hours do not).

Two more numbers per day go by the clock, sessions side by side counted once: `waited`, at least one
session stood still for a test, check or background run; `there`, the part of it within ten minutes
of something you typed into any session.

Not counted: the time until you write the next prompt or answer a question, steps without a
recorded end, and gaps so long (model 15 min, commands 30 min) that the machine slept or a limit
was reached. Sessions side by side are added up. A command that does several things counts as the
first kind that fits, in the order test, deploy, check, await, other.
Days that are over are kept as sums in <state dir>/agent/DAY.json, so that they are read only once.
Standard library only (Python 3.9+); a template, not part of the package.
"""

import datetime as dt
import json
import os
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import job_slots  # noqa: E402
import job_times  # noqa: E402

KINDS = ("model", "test", "check", "await", "browser", "deploy", "other")
CLOCK = ("waited", "there")                     # by the clock, not added up over the sessions
WAITS = ("test", "check", "await")
RANK = {kind: i for i, kind in enumerate(("test", "check", "browser", "deploy", "await", "other", "model"))}
MODEL_GAP_S, TOOL_GAP_S, BACKGROUND_S, THERE_S = 900, 1800, 7200, 600
VERSION = 2                                     # of the kept sums: another number reads the days again
YOURS = {"AskUserQuestion", "ExitPlanMode", "EnterPlanMode"}
MODELS = {"Agent", "Task", "WebSearch", "WebFetch", "Workflow"}
E2E = re.compile(r"\b(node|python3?|bash|sh|tsx|bun)\s+(\S*/)?(e2e|tests?)/\S+|\brun-?tests\b")
DEPLOY = re.compile(r"(^|[\s;&|(/])(ssh|scp|rsync|sftp)\s|\bgit\s+(-C\s+\S+\s+)?push\b|deploy[\w.-]*\.sh\b|\bnpm run deploy|\bgh\s+(release|workflow|run)\b")

RUNNER = re.compile(r"\b(npx|bunx|pnpm|yarn|uvx|uv\s+run)\s+(-\S+\s+)*(vitest|jest|mocha|pytest|playwright\s+test)\b")
CHECK = re.compile(r"\b(tsx|node)\s+(-\S+\s+)*[\"']?(\S*/)?(tools|te?mp|scripts|scratchpad|\$\{?\w+\}?)/\S+\.[cm]?[jt]s\b"
                   r"|\b(tsx|node|python3?|bash|zsh|sh)\s+(-\S+\s+)*[\"']?(\S*/)?(mut|suite|sweep|check|verify|bench)[\w-]*\.(py|sh|[cm]?[jt]s)\b")
LOOP = re.compile(r"(^|[\s;&|(])(for|until|while)\s.*\bsleep\s+[\d$]", re.S)
SLEEP = re.compile(r"(^|[\s;&|(])sleep\s+(\d{2,}|\$)")
REPORTED = re.compile(r"<tool-use-id>([\w-]+)")


def kind_of(name, given):
    """The kind of a tool call; None for one that waits for you."""
    if name in YOURS:
        return None
    if name in MODELS:
        return "model"
    if "browser" in name:
        return "browser"
    if name != "Bash":
        return "other"
    command = str((given or {}).get("command") or "")
    if job_slots.lane(command) or E2E.search(command) or RUNNER.search(command):
        return "test"
    if DEPLOY.search(command):
        return "deploy"
    return "check" if CHECK.search(command) else "await" if LOOP.search(command) or SLEEP.search(command) else "other"


def stamp(row):
    return dt.datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00")).timestamp()


def note(line, runs, typed):
    """Collects from a line: background runs {id: [start, end, kind]}, and when somebody typed."""
    begins, reports = '"run_in_background":true' in line.replace(" ", ""), "<task-notification>" in line
    if not (begins or reports or '"human"' in line):
        return
    try:
        row = json.loads(line)
        if row.get("isSidechain"):
            return
        if reports and row.get("type") in ("queue-operation", "user"):
            for one in REPORTED.findall(str(row.get("content") or row["message"]["content"])):
                if one in runs and runs[one][1] is None:
                    runs[one][1] = stamp(row)
        elif row.get("type") == "user" and (row.get("origin") or {}).get("kind") == "human":
            typed.append(stamp(row))
        elif begins and row.get("type") == "assistant":
            for b in row["message"]["content"]:
                given = b.get("input") or {}
                if b.get("type") == "tool_use" and given.get("run_in_background"):
                    kind = kind_of(b.get("name") or "", given)
                    if kind in ("test", "check") or (kind == "await" and LOOP.search(str(given.get("command")))):
                        runs.setdefault(b["id"], [stamp(row), None, kind])
    except (ValueError, KeyError, TypeError, AttributeError):
        return


def union(stretches):
    out = []
    for start, end in sorted((a, b) for a, b in stretches):
        if out and start <= out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return out


def without(stretches, taken):
    """The parts of `stretches` outside `taken` (a union)."""
    for start, end in stretches:
        for a, b in taken:
            if b <= start:
                continue
            if a >= end:
                break
            if a > start:
                yield start, a
            start = b
        if start < end:
            yield start, end


def steps(lines, seen):
    """(time, what, tool id, kind) of a transcript's steps: prompt, model, end, call, result."""
    for line in lines:
        if '"timestamp"' not in line or ('"assistant"' not in line and '"user"' not in line):
            continue
        try:
            row = json.loads(line)
            if row.get("type") not in ("assistant", "user") or row.get("isSidechain") or row.get("uuid") in seen:
                continue                        # a resumed session repeats the steps of the first
            when = dt.datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00")).timestamp()
            message = row["message"]
            content = message["content"]
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        seen.add(row.get("uuid"))
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        if row["type"] == "user":
            results = [b.get("tool_use_id") for b in blocks if b.get("type") == "tool_result"]
            for one in results:
                yield when, "result", one, None
            if not results and not row.get("isMeta"):
                stopped = "[Request interrupted" in str(content)[:200]
                yield when, "end" if stopped else "prompt", None, None
            continue
        calls = [b for b in blocks if b.get("type") == "tool_use"]
        yield when, "model", None, None
        for b in calls:
            yield when, "call", b.get("id"), kind_of(b.get("name") or "", b.get("input"))
        if not calls and message.get("stop_reason") in ("end_turn", "stop_sequence", "refusal"):
            yield when, "end", None, None


def spans(walk):
    """(start, end, kind) of the stretches between the steps; kind None: a question to you was open."""
    last, busy, open_calls = None, False, {}
    for when, what, call, kind in walk:
        if last is not None and when > last:
            if open_calls:
                if None in open_calls.values():
                    yield last, when, None
                elif what != "prompt" and when - last <= TOOL_GAP_S:
                    yield last, when, min(open_calls.values(), key=RANK.get)
            elif busy and what == "model" and when - last <= MODEL_GAP_S:
                yield last, when, "model"
        last = max(when, last or when)
        if what == "prompt":
            busy, open_calls = True, {}
        elif what == "end":
            busy, open_calls = False, {}
        elif what == "call":
            open_calls[call] = kind
        elif what == "result":
            open_calls.pop(call, None)
            busy = True
        else:
            busy = True


def split(start, end):
    """The stretch cut at midnight: (day, seconds)."""
    while start < end:
        day = dt.date.fromtimestamp(start)
        stop = min(end, dt.datetime.combine(day + dt.timedelta(days=1), dt.time()).timestamp())
        yield day, stop - start
        start = stop


def read(first, last, root=None):
    """{day: {kind: seconds, and those of CLOCK}} for the days first..last."""
    root = root or pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR") or pathlib.Path.home() / ".claude") / "projects"
    since = dt.datetime.combine(first, dt.time()).timestamp()
    days = {first + dt.timedelta(days=i): dict.fromkeys(KINDS + CLOCK, 0.0) for i in range((last - first).days + 1)}
    seen, waits, typed = set(), [], []

    def add(start, end, kind):
        for day, seconds in split(start, end):
            if day in days:
                days[day][kind] += seconds

    for path in sorted(root.glob("*/*.jsonl")):
        try:
            if path.stat().st_mtime < since:
                continue
            with open(path, encoding="utf-8", errors="replace") as lines:
                runs = {}

                def noted(lines=lines, runs=runs):
                    for line in lines:
                        note(line, runs, typed)
                        yield line
                found = list(spans(steps(noted(), seen)))
        except OSError:
            continue
        # a run in the background counts where the session itself has nothing to do
        taken = union((start, end) for start, end, _kind in found)
        for begin, over, kind in sorted((r for r in runs.values() if r[1]), key=lambda r: (RANK[r[2]], r[0])):
            if 0 < over - begin <= BACKGROUND_S:
                free = list(without([(begin, over)], taken))
                found += [(start, end, kind) for start, end in free]
                taken = union([*taken, *free])
        for start, end, kind in found:
            if kind:
                add(start, end, kind)
            if kind in WAITS and end > since:
                waits.append((start, end))
    waits, there = union(waits), union((t - THERE_S, t + THERE_S) for t in typed)
    away = list(without(waits, there))
    for start, end in waits:
        add(start, end, "waited")
        add(start, end, "there")
    for start, end in away:
        for day, seconds in split(start, end):
            if day in days:
                days[day]["there"] -= seconds
    return days


def usage(first, last, root=None, where=None, today=None):
    """Like read(), but days that are over come from the kept sums."""
    where, today = where or job_times.state_dir() / "agent", today or dt.date.today()
    out, missing = {}, []
    for i in range((last - first).days + 1):
        day = first + dt.timedelta(days=i)
        try:
            kept = json.loads((where / f"{day}.json").read_text(encoding="utf-8"))
            if kept["version"] != VERSION:
                raise ValueError
            out[day] = {kind: float(kept[kind]) for kind in KINDS + CLOCK}
        except (OSError, ValueError, KeyError, TypeError):
            missing.append(day)
    if missing:
        found = read(missing[0], missing[-1], root)
        for day in missing:
            out[day] = found[day]
            if day < today:
                where.mkdir(parents=True, exist_ok=True, mode=0o700)
                (where / f"{day}.json").write_text(json.dumps({"version": VERSION, **{k: round(v, 1) for k, v in found[day].items()}}), encoding="utf-8")
    return dict(sorted(out.items()))


def total(days):
    return {kind: sum(day.get(kind, 0.0) for day in days.values()) for kind in KINDS}


def on_another(sums, factor):
    """Seconds saved (cautious, hopeful) per kind on a machine that runs tests `factor` times as fast.

    Tests and builds: by that factor. The model and the network do not get faster. Checks, other commands,
    the browser and waiting for the background: nothing for certain; at best as much as tests at the lower factor."""
    low, high = sorted(factor)
    saved = {kind: (0.0, 0.0) for kind in KINDS}
    saved["test"] = (sums["test"] * (1 - 1 / low), sums["test"] * (1 - 1 / high))
    for kind in ("check", "await", "browser", "other"):
        saved[kind] = (0.0, sums[kind] * (1 - 1 / low))
    return saved


def main(argv):
    n = int(argv[0]) if argv else 7
    today = dt.date.today()
    days = usage(today - dt.timedelta(days=n - 1), today)
    print("day         " + "".join(f"{kind:>9}" for kind in KINDS + CLOCK) + "   (minutes)")
    whole = {**total(days), **{kind: sum(day[kind] for day in days.values()) for kind in CLOCK}}
    for day, sums in [*days.items(), ("total     ", whole)]:
        print(f"{day}  " + "".join(f"{sums[kind] / 60:9.0f}" for kind in KINDS + CLOCK))


if __name__ == "__main__":
    main(sys.argv[1:])
