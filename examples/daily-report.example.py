#!/usr/bin/env python3
"""A daily mail: what the machine did yesterday, and which computer fits.

Reads the history `termstats record` keeps, sums up one day, adds the current
`termstats recommend --now` report and sends both as one mail - with a PDF attached that
shows the day in charts (the report is built as HTML with inline SVG and printed to PDF by
a headless Chrome/Chromium/Edge/Brave; without one the mail goes out without the PDF).
Standard library only (Python 3.9+); a template, not part of the package.

The mail goes out through msmtp on another host, reached over ssh - handy when a server
already has SMTP set up and the laptop has not:

    TERMSTATS_REPORT_TO=you@example.org            recipient (required to send)
    TERMSTATS_REPORT_SSH=user@server               where msmtp runs (required to send)
    TERMSTATS_REPORT_SSH_KEY=~/.ssh/id_ed25519     optional: the key to use
    TERMSTATS_REPORT_FROM=reports@example.org      optional: From header (default: msmtp's)
    TERMSTATS_NATIVE_BIN=/path/termstats-native    optional: where the native core is
    TERMSTATS_REPORT_BROWSER=/path/to/chrome       optional: the browser that prints the PDF
    TERMSTATS_REPORT_CANDIDATE=~/wish.json         optional: a machine you have in mind (default
                                                   ~/.config/termstats/candidate.json, see candidate())

    daily-report.example.py              yesterday, once (a marker remembers what was sent)
    daily-report.example.py --date 2026-11-15      that day, sent regardless of the marker
    daily-report.example.py --print      print the text, send nothing
    daily-report.example.py --pdf out.pdf          write the PDF there, send nothing

Run it once a day (cron, a launchd agent with StartCalendarInterval, a systemd timer).
Note what it sends: the names of your busiest programs leave the machine with this mail.
"""

import datetime as dt
import html
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
from email.message import EmailMessage

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
try:
    import job_times                    # tests and builds, when its recorder runs (see job_times.py)
except ImportError:
    job_times = None                    # this file copied alone: the report comes without that section
try:
    import agent_time                   # what the Claude Code sessions waited for (see agent_time.py)
except ImportError:
    agent_time = None

COLUMNS = ["ts", "n", "gap_s", "cpu_avg", "cpu_p95", "cpu_max", "busy_avg", "busy_max", "single", "mem_avg_mb",
           "mem_max_mb", "demand_mb", "swap_mb", "pressure", "gpu_avg", "gpu_max", "disk_used_gb", "disk_total_gb",
           "read_mb", "write_mb", "rx_mb", "tx_mb", "ac", "battery", "thermal", "displays", "top_cpu", "top_mem"]


def state_dir():
    if os.environ.get("TERMSTATS_STATE_DIR"):
        return pathlib.Path(os.environ["TERMSTATS_STATE_DIR"])
    if os.environ.get("XDG_STATE_HOME"):
        return pathlib.Path(os.environ["XDG_STATE_HOME"]) / "termstats"
    return pathlib.Path.home() / ".local" / "state" / "termstats"


def native_bin():
    choice = os.environ.get("TERMSTATS_NATIVE_BIN")
    if choice:
        return choice
    for candidate in (shutil.which("termstats-native"), "~/.cargo/bin/termstats-native", "~/.local/bin/termstats-native"):
        if candidate and os.access(os.path.expanduser(candidate), os.X_OK):
            return os.path.expanduser(candidate)
    return None


def read_day(day):
    """(machine, rows) of one day file. A field the machine did not report is None."""
    path = state_dir() / "history" / f"{day.isoformat()}.tsv"
    machine, rows = {}, []
    if not path.exists():
        return machine, rows
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        fields = line.split("\t")
        if line.startswith("#termstats-history"):
            machine = dict(f.split("=", 1) for f in fields[1:] if "=" in f)
            continue
        if line.startswith("#") or len(fields) < 26:
            continue
        fields += [""] * (len(COLUMNS) - len(fields))
        row = {}
        try:
            for name, value in zip(COLUMNS, fields):
                row[name] = value if name.startswith("top_") else (float(value) if value != "" else None)
        except ValueError:
            continue                    # a damaged line costs that line only
        rows.append(row)
    return machine, rows


def percentile(values, share):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))] if ordered else None


def consumers(rows, column, combine):
    """Programs of a `name:value|name:value` column, combined over the day, largest first."""
    totals = {}
    for row in rows:
        for part in filter(None, row[column].split("|")):
            name, _, value = part.rpartition(":")
            try:
                totals[name] = combine(totals.get(name, 0.0), float(value))
            except ValueError:
                pass
    return sorted(totals.items(), key=lambda item: (-item[1], item[0]))[:5]


def summarise(machine, rows):
    """The day in numbers; None where nothing was reported."""
    def col(name):
        return [r[name] for r in rows if r[name] is not None]

    def mean(name):
        values = col(name)
        return sum(values) / len(values) if values else None

    def share(name, test):
        values = col(name)
        return sum(1 for v in values if test(v)) / len(values) if values else None

    installed = float(machine.get("mem_mb", 0)) or None
    last = rows[-1]
    return {
        "minutes": len(rows),
        "first": dt.datetime.fromtimestamp(rows[0]["ts"]),
        "last": dt.datetime.fromtimestamp(rows[-1]["ts"]),
        "gap_h": sum(col("gap_s")) / 3600,
        "cpu_avg": mean("cpu_avg"), "cpu_p95": percentile(col("cpu_p95"), 0.95), "cpu_max": max(col("cpu_max"), default=None),
        "cpu_busy_min": sum(1 for v in col("cpu_avg") if v >= 80),
        "busy_max": max(col("busy_max"), default=None),
        "mem_avg": mean("mem_avg_mb"), "mem_max": max(col("mem_max_mb"), default=None),
        "demand_p99": percentile(col("demand_mb"), 0.99), "demand_max": max(col("demand_mb"), default=None),
        "installed": installed,
        "over_min": sum(1 for v in col("demand_mb") if installed and v > installed),
        "swap_max": max(col("swap_mb"), default=None),
        "pressure": share("pressure", lambda v: v >= 1),
        "gpu_avg": mean("gpu_avg"), "gpu_max": max(col("gpu_max"), default=None),
        "disk_used": last["disk_used_gb"], "disk_total": last["disk_total_gb"],
        "disk_delta": (last["disk_used_gb"] - rows[0]["disk_used_gb"]) if None not in (last["disk_used_gb"], rows[0]["disk_used_gb"]) else None,
        "read_gb": sum(col("read_mb")) / 1024, "write_gb": sum(col("write_mb")) / 1024,
        "rx_gb": sum(col("rx_mb")) / 1024, "tx_gb": sum(col("tx_mb")) / 1024,
        "battery": share("ac", lambda v: v < 0.5),
        "thermal": share("thermal", lambda v: v >= 1),
        "displays": share("displays", lambda v: v >= 1),
        "top_cpu": consumers(rows, "top_cpu", lambda a, b: a + b),
        "top_mem": consumers(rows, "top_mem", max),
    }


def de(value, digits=1, unit=""):
    if value is None:
        return "nicht gemeldet"
    return f"{value:.{digits}f}".replace(".", ",") + unit


def lines_of(s, machine):
    """The summary as (label, text) pairs - one source for the plain and the HTML part."""
    gb = 1024.0
    hours, minutes = divmod(s["minutes"], 60)
    out = [
        ("Rechner", f'{machine.get("model", "?")}, {machine.get("chip", "?")}, {machine.get("ncpu", "?")} Kerne, '
                    f'{de((s["installed"] or 0) / gb, 0)} GB'),
        ("Erfasst", f'{hours} h {minutes:02d} min zwischen {s["first"]:%H:%M} und {s["last"]:%H:%M} Uhr'
                    + (f', dazu {de(s["gap_h"])} h Ruhezustand' if s["gap_h"] >= 0.1 else "")),
        ("Prozessor", f'im Mittel {de(s["cpu_avg"], 0)} %, 95 % der Zeit unter {de(s["cpu_p95"], 0)} %, Spitze {de(s["cpu_max"], 0)} %; '
                      f'{s["cpu_busy_min"]} min bei 80 % und mehr; bis zu {de(s["busy_max"], 0)} Kerne gleichzeitig beschäftigt'),
        ("Speicher", f'belegt im Mittel {de(s["mem_avg"] / gb if s["mem_avg"] else None)} GB, Spitze {de(s["mem_max"] / gb if s["mem_max"] else None)} GB; '
                     f'gebraucht hätte der Rechner bis zu {de(s["demand_max"] / gb if s["demand_max"] else None)} GB '
                     f'(99. Perzentil {de(s["demand_p99"] / gb if s["demand_p99"] else None)} GB); '
                     f'{s["over_min"]} min über dem verbauten Speicher; Swap bis {de(s["swap_max"] / gb if s["swap_max"] is not None else None)} GB'
                     + (f'; {de(s["pressure"] * 100, 0)} % der Zeit unter Speicherdruck' if s["pressure"] is not None else "")),
        ("Grafik", "nicht gemeldet" if s["gpu_avg"] is None else f'im Mittel {de(s["gpu_avg"], 0)} %, Spitze {de(s["gpu_max"], 0)} %'),
        ("Datenträger", f'{de(s["disk_used"], 0)} von {de(s["disk_total"], 0)} GB belegt'
                        + (f' ({de(100 * s["disk_used"] / s["disk_total"], 0)} %)' if s["disk_used"] and s["disk_total"] else "")
                        + (f', {"+" if s["disk_delta"] >= 0 else "−"}{de(abs(s["disk_delta"]))} GB an diesem Tag' if s["disk_delta"] is not None else "")
                        + f'; gelesen {de(s["read_gb"])} GB, geschrieben {de(s["write_gb"])} GB'),
        ("Netz", f'empfangen {de(s["rx_gb"], 2)} GB, gesendet {de(s["tx_gb"], 2)} GB'),
        ("Betrieb", ("kein Akku gemeldet" if s["battery"] is None else f'{de(s["battery"] * 100, 0)} % der Zeit im Akkubetrieb')
                    + ("" if s["displays"] is None else f'; {de(s["displays"] * 100, 0)} % mit externem Monitor')
                    + ("" if s["thermal"] is None else f'; {de(s["thermal"] * 100, 0)} % thermisch gedrosselt')),
        ("Meiste CPU-Zeit", ", ".join(f"{name} {de(sec / 60, 0)} min" for name, sec in s["top_cpu"]) or "nichts erfasst"),
        ("Größter Speicher", ", ".join(f"{name} {de(mb / gb)} GB" for name, mb in s["top_mem"]) or "nichts erfasst"),
    ]
    return out


def recommendation():
    """(text report, the middle tier's laptop and desktop as a short string or None, the JSON report or {})."""
    binary = native_bin()
    if not binary:
        return "termstats-native ist nicht installiert - keine Empfehlung.", None, {}
    text = subprocess.run([binary, "recommend", "--now"], capture_output=True, text=True, timeout=60)
    short, data = None, {}
    try:
        data = json.loads(subprocess.run([binary, "recommend", "--now", "--json"], capture_output=True, text=True, timeout=60).stdout)
        fit = data["tiers"][1]
        parts = [f'{label} {pick["name"]}, {pick["ram_gb"]} GB, {pick["price_eur"]} EUR'
                 for label, pick in (("mobil", fit.get("laptop")), ("Desktop", fit.get("desktop"))) if pick]
        short = "; ".join(parts) or None
    except (ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError):
        pass
    return (text.stdout or text.stderr).rstrip() or "Keine Empfehlung erhalten.", short, data


# --- the PDF: HTML with inline SVG, printed by a headless browser ---------------------------

INK, SOFT, MUTED, GRID = "#0b0b0b", "#52514e", "#8a897f", "#e4e3dd"
BLUE, ORANGE, AQUA = "#2a78d6", "#eb6834", "#1baf7a"     # categorical slots 1-3, fixed order
CHART_W, HALF_W, PAD_L, PAD_R, PAD_T, PAD_B = 720, 352, 46, 14, 10, 24
GAP_S = 150                                              # more than this between two lines: the line breaks


def nice_max(value):
    """The next round axis end at or above a value."""
    if not value or value <= 0:
        return 1.0
    power = 10.0 ** (len(str(int(value))) - 1) if value >= 1 else 0.1
    for step in (1.2, 2, 4, 6, 8, 10):          # each a quarter of which reads well on an axis
        if step * power >= value:
            return step * power
    return 10 * power


def num(value):
    if float(value).is_integer() or value >= 100:
        return f"{value:.0f}"
    return (f"{value:.1f}" if value >= 1 else f"{value:.2f}".rstrip("0")).replace(".", ",")


def axis_text(value, unit, top):
    """The unit stands at the topmost number only, and only where both fit left of the axis."""
    text = num(value)
    return f"{text} {unit}" if top and unit and len(text) + len(unit) <= 6 else text


def time_ticks(t0, t1, most=9):
    span = t1 - t0
    step = next((s for s in (900, 1800, 3600, 7200, 10800, 14400, 21600) if span / s <= most), 43200)
    first = (int(t0) // step + (1 if t0 % step else 0)) * step
    # Whole steps of LOCAL time: an hour grid must sit on local hours.
    offset = dt.datetime.fromtimestamp(first).utcoffset() or dt.timedelta(0)
    return [t for t in range(first, int(t1) + 1, step)], offset


def runs(rows, key, scale):
    """The series as unbroken runs of (ts, value): sleep and missing values break the line."""
    out, current, last_ts = [], [], None
    for row in rows:
        value = row[key]
        if value is None or (last_ts is not None and row["ts"] - last_ts > GAP_S):
            if current:
                out.append(current)
            current = []
        if value is not None:
            current.append((row["ts"], value * scale))
        last_ts = row["ts"]
    if current:
        out.append(current)
    return out


def line_chart(rows, series, unit, y_max=None, reference=None, height=150, width=CHART_W):
    """One y axis, time on x. series = [(column, label, colour, scale, filled)]."""
    t0 = (int(rows[0]["ts"]) // 3600) * 3600
    t1 = max(t0 + 3600, -(-int(rows[-1]["ts"]) // 3600) * 3600)
    drawn = [(label, colour, filled, runs(rows, key, scale)) for key, label, colour, scale, filled in series]
    top = max([v for _, _, _, rr in drawn for r in rr for _, v in r] + ([reference[1]] if reference else []) + [0])
    y_max = y_max or nice_max(top * 1.05)
    plot_w, plot_h = width - PAD_L - PAD_R, height - PAD_T - PAD_B

    def x(ts):
        return PAD_L + (ts - t0) / (t1 - t0) * plot_w

    def y(value):
        return PAD_T + plot_h - min(value, y_max) / y_max * plot_h

    parts = [f'<svg viewBox="0 0 {width} {height}" width="100%" role="img">']
    for i in range(5):
        value = y_max * i / 4
        parts.append(f'<line x1="{PAD_L}" x2="{width - PAD_R}" y1="{y(value):.1f}" y2="{y(value):.1f}" stroke="{GRID}" stroke-width="1"/>'
                     f'<text x="{PAD_L - 6}" y="{y(value) + 3.5:.1f}" text-anchor="end" font-size="10" fill="{MUTED}">{axis_text(value, unit, i == 4)}</text>')
    ticks, _ = time_ticks(t0, t1, 9 if width > 500 else 5)
    for tick in ticks:
        parts.append(f'<text x="{x(tick):.1f}" y="{height - 7}" text-anchor="middle" font-size="10" fill="{MUTED}">{dt.datetime.fromtimestamp(tick):%H:%M}</text>')
    base = y(0)
    for _label, colour, filled, series_runs in drawn:
        for run in series_runs:
            points = " ".join(f"{x(ts):.1f},{y(v):.1f}" for ts, v in run)
            if filled and len(run) > 1:
                parts.append(f'<polygon points="{x(run[0][0]):.1f},{base:.1f} {points} {x(run[-1][0]):.1f},{base:.1f}" fill="{colour}" fill-opacity="0.16"/>')
            if len(run) > 1:
                parts.append(f'<polyline points="{points}" fill="none" stroke="{colour}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>')
            else:
                parts.append(f'<circle cx="{x(run[0][0]):.1f}" cy="{y(run[0][1]):.1f}" r="2" fill="{colour}"/>')
    if reference:
        label, value = reference
        parts.append(f'<line x1="{PAD_L}" x2="{width - PAD_R}" y1="{y(value):.1f}" y2="{y(value):.1f}" stroke="{INK}" stroke-width="1" stroke-dasharray="5 4"/>'
                     f'<text x="{width - PAD_R - 4}" y="{y(value) - 5:.1f}" text-anchor="end" font-size="10" fill="{SOFT}">{html.escape(label)}</text>')
    parts.append("</svg>")
    legend = ""
    if len(series) > 1:
        legend = '<div class="legend">' + "".join(
            f'<span><i style="background:{colour}"></i>{html.escape(label)}</span>' for _key, label, colour, _scale, _filled in series) + "</div>"
    return legend + "".join(parts)


def bar_chart(items, unit, colour=BLUE, value_text=num, width=HALF_W):
    """Horizontal bars, largest first; the name and the value are text, the bar carries the size."""
    if not items:
        return '<p class="none">nichts erfasst</p>'
    row_h, label_w, value_w = 24, 138, 58
    height = row_h * len(items) + 4
    top = max(value for _name, value in items) or 1
    plot_w = width - label_w - value_w
    parts = [f'<svg viewBox="0 0 {width} {height}" width="100%" role="img">']
    for i, (name, value) in enumerate(items):
        yy = 2 + i * row_h
        shown = name if len(name) <= 21 else name[:20] + "…"
        bar = max(2.0, value / top * plot_w)
        parts.append(f'<text x="{label_w - 8}" y="{yy + 15}" text-anchor="end" font-size="11" fill="{INK}">{html.escape(shown)}</text>'
                     f'<rect x="{label_w}" y="{yy + 4}" width="{bar:.1f}" height="14" rx="3" fill="{colour}"/>'
                     f'<text x="{label_w + bar + 6:.1f}" y="{yy + 15}" font-size="11" fill="{SOFT}">{value_text(value)} {unit}</text>')
    parts.append("</svg>")
    return "".join(parts)


def day_columns(days, key, unit, colour, reference=None, width=HALF_W):
    """One column per day (date, value): the days side by side."""
    height, pad_b = 150, 24
    values = [v for _d, v in days if v is not None]
    y_max = nice_max(max(values + ([reference[1]] if reference else []) + [0]) * 1.05)
    plot_w, plot_h = width - PAD_L - PAD_R, height - PAD_T - pad_b
    slot = plot_w / len(days)
    bar_w = max(2.0, min(30.0, slot - 4))
    parts = [f'<svg viewBox="0 0 {width} {height}" width="100%" role="img">']
    for i in range(5):
        value = y_max * i / 4
        yy = PAD_T + plot_h - i / 4 * plot_h
        parts.append(f'<line x1="{PAD_L}" x2="{width - PAD_R}" y1="{yy:.1f}" y2="{yy:.1f}" stroke="{GRID}" stroke-width="1"/>'
                     f'<text x="{PAD_L - 6}" y="{yy + 3.5:.1f}" text-anchor="end" font-size="10" fill="{MUTED}">{axis_text(value, unit, i == 4)}</text>')
    every = max(1, -(-len(days) // 7))
    for i, (day, value) in enumerate(days):
        cx = PAD_L + slot * (i + 0.5)
        if value is not None:
            h = value / y_max * plot_h
            parts.append(f'<rect x="{cx - bar_w / 2:.1f}" y="{PAD_T + plot_h - h:.1f}" width="{bar_w:.1f}" height="{h:.1f}" rx="3" fill="{colour}"/>')
            if len(days) <= 8:
                parts.append(f'<text x="{cx:.1f}" y="{PAD_T + plot_h - h - 4:.1f}" text-anchor="middle" font-size="10" fill="{SOFT}">{num(value)}</text>')
        if i % every == 0:
            parts.append(f'<text x="{cx:.1f}" y="{height - 7}" text-anchor="middle" font-size="10" fill="{MUTED}">{day:%d.%m.}</text>')
    if reference:
        label, value = reference
        yy = PAD_T + plot_h - value / y_max * plot_h
        parts.append(f'<line x1="{PAD_L}" x2="{width - PAD_R}" y1="{yy:.1f}" y2="{yy:.1f}" stroke="{INK}" stroke-width="1" stroke-dasharray="5 4"/>'
                     f'<text x="{width - PAD_R - 4}" y="{yy - 5:.1f}" text-anchor="end" font-size="10" fill="{SOFT}">{html.escape(label)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def earlier_days(day, limit=14):
    """(date, demand p99 in GB, mean CPU %) for the days on file up to `day`."""
    out = []
    for back in range(limit - 1, -1, -1):
        date = day - dt.timedelta(days=back)
        _machine, rows = read_day(date)
        if rows:
            demand = percentile([r["demand_mb"] for r in rows if r["demand_mb"] is not None], 0.99)
            cpu = [r["cpu_avg"] for r in rows if r["cpu_avg"] is not None]
            out.append((date, demand / 1024 if demand else None, sum(cpu) / len(cpu) if cpu else None))
    return out


def size(gb):
    return f"{gb // 1000} TB" if gb >= 1000 and gb % 1000 in (0, 24, 48, 96) else f"{gb} GB"


def unfold(report, limit=118):
    """Long lines of the text report broken at their semicolons, so a page does not wrap them blindly."""
    out = []
    for line in report.splitlines():
        if len(line) <= limit or "; " not in line:
            out.append(line)
            continue
        first, *rest = line.split("; ")
        out.append(first + ";")
        out += [" " * 16 + part + (";" if i < len(rest) - 1 else "") for i, part in enumerate(rest)]
    return "\n".join(out)


TIER_DE = {"just enough": "reicht knapp", "fits": "passt", "with reserve": "mit Reserve"}
SHORT_DE = {"memory": "Arbeitsspeicher", "storage": "Datenträger", "processor": "Prozessor", "graphics": "Grafik"}
RAM_FACTOR, SSD_FACTOR = (1.10, 1.30, 1.80), (1.25, 1.5, 2.0)     # the tiers' headroom, as termstats applies it


SETUP_DE = (("laptop", "Mobil (MacBook)"), ("desktop", "Schreibtisch (Desktop)"))


def euro(value):
    return f"{value:,.0f} €".replace(",", ".")


def pick_text(pick):
    return (f'{pick["vendor"]} {pick["name"]} – {pick["chip"]}, {pick["ram_gb"]} GB Speicher, {size(pick["ssd_gb"])} SSD – {euro(pick["price_eur"])}'
            + ("" if pick.get("verified", True) else " (Preis nicht beim Hersteller bestätigt)"))


def german(data):
    """The recommendation in German, from the JSON report: what the history says, whether this
    machine does, and why each level asks for what it asks."""
    pr, machine, hist = data["profile"], data["machine"], data["history"]

    def pct(share):
        return de(share * 100, 0, " %")

    first, last = dt.date.fromtimestamp(hist["first"]), dt.date.fromtimestamp(hist["last"])
    facts = [
        ("Verlauf", f'{first:%d.%m.} bis {last:%d.%m.%Y}: {hist["days"]} Tage, {hist["minutes"]} Minuten erfasst '
                    f'({pct(hist["awake_share"])} dieser Zeit war der Rechner wach)'),
        ("Speicher", f'gebraucht {de(pr["ram_p99_gb"])} GB (99. Perzentil), Spitze {de(pr["ram_max_gb"])} GB, verbaut {machine["mem_gb"]} GB; '
                     f'an {pr["days_over_ram"]} von {(last - first).days + 1} Kalendertagen über dem verbauten Speicher'
                     + ("" if pr["pressure_share"] is None else f'; {pct(pr["pressure_share"])} der Zeit unter Speicherdruck')),
        ("Prozessor", f'95 % der Zeit unter {de(pr["cpu_p95"], 0)} % Last auf {machine["ncpu"]} Kernen; {pct(pr["saturated_share"])} der Zeit bei 80 % und mehr; '
                      f'{pr["sustained_runs"]} anhaltende Spitzen von zehn Minuten oder länger; {pct(pr["single_share"])} der Zeit an einen einzelnen Kern gebunden'),
        ("Grafik", "von diesem Rechner nicht gemeldet, nicht bewertet" if pr["gpu_p95"] is None else f'95 % der Zeit unter {de(pr["gpu_p95"], 0)} %'),
        ("Datenträger", f'{de(pr["disk_used_gb"], 0)} von {de(pr["disk_total_gb"], 0)} GB belegt'
                        + (f' ({de(100 * pr["disk_used_gb"] / pr["disk_total_gb"], 0)} %)' if pr["disk_total_gb"] else "")
                        + f', Zuwachs {de(pr["disk_growth_gb_day"], 2)} GB je Tag'),
        ("Mobilität", ("kein Akku" if pr["battery_share"] is None else f'{pct(pr["battery_share"])} der Zeit im Akkubetrieb')
                      + ("" if pr["display_share"] is None else f'; {pct(pr["display_share"])} mit externem Monitor')
                      + ("" if pr["thermal_share"] is None else f'; {pct(pr["thermal_share"])} thermisch gedrosselt')),
    ]
    if "fits" not in machine:
        verdict = ""
    elif machine["fits"]:
        verdict = "Dieser Rechner reicht für das Gemessene aus. Die Tabelle zeigt, was dieselbe Arbeit neu kosten würde."
    else:
        verdict = "Dieser Rechner ist zu knapp bei: " + ", ".join(SHORT_DE.get(name, name) for name in machine.get("short", [])) + "."
    if not machine.get("chip_known", True):
        verdict += (f' Sein Chip ({machine["chip"]}) steht nicht im Katalog; Prozessor und Grafik ließen sich deshalb nicht vergleichen, '
                    "die Auswahl stützt sich nur auf Speicher, Datenträger und Mobilität.")
    form = ("Genannt sind immer beide Aufbauten, mobil und für den Schreibtisch: "
            "wo der nächste Auftrag erledigt wird, steht nicht im Verlauf.")
    tiers, setups = [], {"laptop": [], "desktop": []}
    for i, tier in enumerate(data["tiers"]):
        need = tier["need"]
        why = [f'Speicher {de(need["ram_gb"], 0)} GB = {de(pr["ram_p99_gb"])} GB × {de(RAM_FACTOR[i], 2)}',
               f'Datenträger {de(need["ssd_gb"], 0)} GB = {de(pr["disk_used_gb"], 0)} GB × {de(SSD_FACTOR[i], 2)} plus Zuwachs']
        if machine.get("multi"):
            why.append(f'Prozessor mindestens {de(need["multi"] * 100 / machine["multi"], 0)} % des jetzigen {machine["chip"]}')
        label = TIER_DE.get(tier["tier"], tier["tier"])
        tiers.append((label, "; ".join(why)))
        for kind in setups:
            setups[kind].append((label, tier.get(kind)))
    linux = data.get("linux") or {}
    for kind in setups:
        setups[kind].append(("unter Linux (passt)", linux.get(kind)))
    fit = data["tiers"][1] if len(data["tiers"]) > 1 else {}
    display = "" if pr["display_share"] is None else f'{pct(pr["display_share"])} der Zeit hing ein externer Monitor am Rechner'
    compare = []
    if fit.get("laptop") and fit.get("desktop"):
        gap = fit["laptop"]["price_eur"] - fit["desktop"]["price_eur"]
        compare.append(f'In der Stufe „passt“ kostet das MacBook {euro(abs(gap))} {"mehr" if gap >= 0 else "weniger"} als der Desktop.')
    compare.append("Mobil: " + ("der Verlauf stammt von einem Rechner ohne Akku" if pr["battery_share"] is None
                                else f'im Verlauf lief der Rechner {pct(pr["battery_share"])} der Zeit im Akkubetrieb')
                   + (f'; {display}' if display else "") + ". Die Auswahl hängt davon nicht ab.")
    if any(pick and pick.get("form") == "desktop" for _label, pick in setups["desktop"]):
        compare.append("Desktop: der Preis gilt für den Rechner allein. Monitor, Tastatur und Maus kommen dazu, soweit sie nicht schon da sind"
                       + (f' ({display})' if display else "") + ".")
    if fit.get("need", {}).get("no_fanless"):
        compare.append("Rechner ohne Lüfter sind in beiden Aufbauten ausgeschlossen: die Last hielt über längere Zeit an.")
    try:
        stand = f'{dt.date.fromisoformat(data["catalogue"]):%d.%m.%Y}'
    except ValueError:
        stand = data["catalogue"]
    notes = [f'Genannt ist je Stufe die günstigste Ausstattung, die den Bedarf deckt. Listenpreise in Euro laut Katalog vom {stand}.',
             "Prozessor und Grafik werden über veröffentlichte Benchmark-Werte verglichen: eine Näherung, gut für Klassen, nicht für Prozente.",
             "Nicht gemessen: Software, die ein bestimmtes System braucht, Anschlüsse, Bildschirmgröße, Geschmack."]
    if data.get("catalogue_age_days", 0) > 120:
        notes.insert(0, f'Der Katalog ist {data["catalogue_age_days"]} Tage alt: Modelle und Preise können sich geändert haben, termstats aktualisieren.')
    provisional = "" if data.get("ready", True) else (f'Vorläufig: erst {hist["days"]} von 14 Tagen sind aufgezeichnet. '
                                                      "Die Empfehlung kann sich noch deutlich ändern.")
    return {"facts": facts, "verdict": verdict, "form": form, "tiers": tiers, "setups": setups, "compare": compare, "notes": notes,
            "provisional": provisional}


def german_plain(g):
    width = max(len(label) for label, _ in g["facts"]) + 2
    out = ([g["provisional"], ""] if g["provisional"] else []) + ["Was der Verlauf sagt"]
    out += [f"  {label + ':':<{width}}{text}" for label, text in g["facts"]]
    out += ["", g["verdict"], g["form"], ""]
    for kind, title in SETUP_DE:
        out.append(title)
        out += [f"  {label}:  " + (pick_text(pick) if pick else "nichts im Katalog erfüllt das") for label, pick in g["setups"][kind]]
        out.append("")
    out.append("Was jede Stufe verlangt (für beide Aufbauten gleich)")
    out += [f"  {label}:  {why}" for label, why in g["tiers"]]
    out += ["", "Die beiden Aufbauten im Vergleich"] + [f"  {line}" for line in g["compare"]]
    return "\n".join(out + [""] + g["notes"])

# --- the machine you have in mind: how well it matches the measured need ----------------------
#
# A JSON file names one configuration out of catalog/hardware.json, for example
#   {"device": "macbook-pro-16", "chip": "apple-m5-pro-18c", "ram_gb": 64, "ssd_gb": 2048,
#    "note": "Standard-Display, ohne Netzteil"}
# at ~/.config/termstats/candidate.json or wherever TERMSTATS_REPORT_CANDIDATE points. The report
# then says every day how well it matches what the history asks for, and whether it is worth buying.
# Several machines side by side, with a budget and - for desktops - the laptop that reaches them remotely:
#   {"budget_eur": 4000, "remote_from": "MacBook Air M2", "machines": [{...}, {...}]}
# Per machine optional: "price_eur" (a real offer instead of the catalogue's list price) and
# "display_eur" (an external display to be bought with it).

CANDIDATE_WEIGHTS = (("ram", 0.35), ("cpu", 0.25), ("ssd", 0.20), ("gpu", 0.20))   # memory is what runs out first
OVERSIZE_PENALTY = 0.5        # beyond "with reserve": 50 % off for capacity that would sit idle entirely
WORTH_EXTRA_SHARE = 0.10      # up to 10 % over the cheapest laptop "with reserve" counts as the same price


def catalogue_path():
    choice = os.environ.get("TERMSTATS_CATALOG")
    return pathlib.Path(choice) if choice else pathlib.Path(__file__).resolve().parent.parent / "catalog" / "hardware.json"


def candidate_path():
    choice = os.environ.get("TERMSTATS_REPORT_CANDIDATE")
    return pathlib.Path(os.path.expanduser(choice)) if choice else pathlib.Path.home() / ".config" / "termstats" / "candidate.json"


def configure(catalogue, wish):
    """The wished-for configuration with name, scores and price, plus the other RAM/SSD steps of the
    same device and chip (for "the same machine with less would do"). None when it is not in the catalogue."""
    chip = catalogue["chips"].get(wish.get("chip"))
    device = next((d for d in catalogue["devices"] if d["id"] == wish.get("device")), None)
    if not chip or not device:
        return None
    variant = next((v for v in device["variants"] if v["chip"] == wish["chip"]), None)
    if not variant:
        return None
    rams = {o["gb"]: o["plus_eur"] for o in variant["ram_options"]}
    ssds = {o["gb"]: o["plus_eur"] for o in variant["ssd_options"]}
    if wish.get("ram_gb") not in rams or wish.get("ssd_gb") not in ssds:
        return None

    listed = variant["base_price_eur"] + rams[wish["ram_gb"]] + ssds[wish["ssd_gb"]]
    offer = wish.get("price_eur") or listed

    def build(ram, ssd):            # the other steps keep the distance they have in the catalogue
        return {"ram_gb": ram, "ssd_gb": ssd, "price_eur": variant["base_price_eur"] + rams[ram] + ssds[ssd] + offer - listed}

    display = wish.get("display_eur") or 0
    return {"single": chip.get("single"), "form": "desktop" if device.get("form") == "desktop" else "laptop", "list_eur": listed, "display_eur": display, "total_eur": offer + display,
            "name": f'{device["vendor"]} {device["name"]}', "chip": chip["name"], "multi": chip.get("multi"), "gpu": chip.get("gpu"),
            "display_inch": device.get("display_inch"), "note": wish.get("note", ""),
            **build(wish["ram_gb"], wish["ssd_gb"]),
            "steps": sorted((build(r, s) for r in rams for s in ssds), key=lambda c: c["price_eur"])}


def dimension_score(have, fits, reserve):
    """100 between the needs of "fits" and "with reserve"; less below "fits" (in proportion), and a
    gentle discount above "with reserve" for capacity the history gives no use for."""
    if not fits:
        return 100.0
    if have < fits:
        return 100.0 * have / fits
    if have <= reserve:
        return 100.0
    return 100.0 * (1 - OVERSIZE_PENALTY * (1 - reserve / have))


def assess(spec, data):
    """How well `spec` matches the history: per dimension and as one percentage, with a verdict."""
    tiers = data["tiers"]
    need = {t["tier"]: t["need"] for t in tiers}
    low, fits, reserve = need["just enough"], need["fits"], need["with reserve"]
    now_multi = data["machine"].get("multi")
    now_gpu = spec.get("now_gpu")
    have = {"ram": spec["ram_gb"], "ssd": spec["ssd_gb"], "cpu": spec["multi"], "gpu": spec["gpu"]}
    dims = []
    for key, weight in CANDIDATE_WEIGHTS:
        field = {"ram": "ram_gb", "ssd": "ssd_gb", "cpu": "multi", "gpu": "gpu"}[key]
        if have[key] is None or not fits.get(field):
            continue
        dims.append({"key": key, "weight": weight, "have": have[key], "low": low[field], "fits": fits[field],
                     "reserve": reserve[field], "score": dimension_score(have[key], fits[field], reserve[field])})
    total = sum(d["weight"] for d in dims) or 1
    percent = sum(d["score"] * d["weight"] for d in dims) / total
    short = [d["key"] for d in dims if d["have"] < d["low"]]
    tight = [d["key"] for d in dims if d["low"] <= d["have"] < d["fits"]]
    roomy = all(d["have"] >= d["reserve"] for d in dims)
    form = spec.get("form", "laptop")
    best = tiers[2].get(form) if len(tiers) > 2 else None               # cheapest of the same kind "with reserve"
    cheaper = next((s for s in spec["steps"] if s["price_eur"] < spec["price_eur"]
                    and s["ram_gb"] >= reserve["ram_gb"] and s["ssd_gb"] >= reserve["ssd_gb"]), None)
    same = bool(best and cheaper and best["chip"] == spec["chip"] and spec["name"] == f'{best["vendor"]} {best["name"]}')
    if same:                        # the same machine: compare offer with offer, not with the list price
        best = {**best, **cheaper}
    extra = spec["price_eur"] - best["price_eur"] if best else None
    if short:
        verdict, worth = "nein", "Nein: zu knapp bei " + ", ".join(DIM_DE[k] for k in short) + "."
    elif tight:
        verdict, worth = "eher nicht", ("Eher nicht: er reicht nur knapp bei " + ", ".join(DIM_DE[k] for k in tight)
                                        + ". Für diesen Preis sollte er mindestens „passt“ erfüllen.")
    elif roomy and (extra is None or extra <= WORTH_EXTRA_SHARE * best["price_eur"]):
        verdict, worth = "ja", "Ja: er deckt den gemessenen Bedarf mit Reserve, ohne nennenswert mehr zu kosten als nötig."
    elif roomy:
        verdict, worth = "ja, mit Aufpreis", (f'Ja, wenn dir die Extras {euro(extra)} wert sind: den Bedarf mit Reserve deckt schon '
                                              f'{BEST_DE[form][0]} für {euro(best["price_eur"])}.')
    else:
        verdict, worth = "ja", "Ja: er erfüllt die Stufe „passt“; für die volle Reserve fehlt wenig."
    return {"percent": percent, "dims": dims, "verdict": verdict, "worth": worth, "best": best, "extra": extra, "same": same,
            "cheaper": cheaper, "now_multi": now_multi, "now_gpu": now_gpu, "ready": data.get("ready", True),
            "days": data.get("history", {}).get("days"), "short_now": data["machine"].get("short", [])}


BEST_DE = {"laptop": ("das günstigste passende MacBook", "Günstigstes MacBook"),
           "desktop": ("der günstigste passende Desktop", "Günstigster Desktop")}
DIM_DE = {"ram": "Arbeitsspeicher", "ssd": "Datenträger", "cpu": "Prozessor", "gpu": "Grafik"}


def candidate_lines(spec, a):
    """The verdict on the wished-for machine as text lines - one source for mail, HTML and PDF."""
    head = (f'{spec["name"]} – {spec["chip"]}, {spec["ram_gb"]} GB Speicher, {size(spec["ssd_gb"])} SSD – '
            f'{euro(spec["price_eur"])}' + (f' ({spec["note"]})' if spec["note"] else ""))
    rows = []
    for d in a["dims"]:
        if d["key"] == "ram":
            have, need = f'{d["have"]} GB', f'„passt“ {de(d["fits"], 0)} GB, „mit Reserve“ {de(d["reserve"], 0)} GB'
        elif d["key"] == "ssd":
            have, need = size(d["have"]), f'„passt“ {de(d["fits"], 0)} GB, „mit Reserve“ {de(d["reserve"], 0)} GB'
        else:
            base = a["now_multi"] if d["key"] == "cpu" else a["now_gpu"]
            if base:
                have = f'{de(100 * d["have"] / base, 0)} % des jetzigen Chips'
                need = f'„passt“ {de(100 * d["fits"] / base, 0)} %, „mit Reserve“ {de(100 * d["reserve"] / base, 0)} %'
            else:
                have = f'{d["have"]:,}'.replace(",", ".") + " Punkte"
                need = (f'„passt“ {d["fits"]:,.0f}, „mit Reserve“ {d["reserve"]:,.0f} Punkte').replace(",", ".")
        rows.append((DIM_DE[d["key"]], f'{have} – verlangt: {need}', d["score"]))
    notes = []
    if a["cheaper"]:
        c = a["cheaper"]
        notes.append(f'Dieselbe Ausführung mit {c["ram_gb"]} GB und {size(c["ssd_gb"])} erfüllt ebenfalls „mit Reserve“ '
                     f'und kostet {euro(c["price_eur"])} ({euro(spec["price_eur"] - c["price_eur"])} weniger).')
    if a["best"] and a["extra"] is not None and a["extra"] > 0 and not a["same"]:
        b = a["best"]
        notes.append(f'{BEST_DE[spec["form"]][1]} „mit Reserve“: {b["vendor"]} {b["name"]} – {b["chip"]}, {b["ram_gb"]} GB, '
                     f'{size(b["ssd_gb"])} – {euro(b["price_eur"])}; dieses Gerät kostet {euro(a["extra"])} mehr'
                     + (f', dafür: {", ".join(a["extras"])}.' if a.get("extras") else "."))
    if spec["price_eur"] != spec["list_eur"]:
        gap = spec["price_eur"] - spec["list_eur"]
        notes.append(f'Gerechnet mit deinem Preis; der Katalog nennt {euro(spec["list_eur"])} ({euro(abs(gap))} {"weniger" if gap > 0 else "mehr"}).')
    return head, rows, notes


def common_notes(a):
    """What holds for every machine judged - said once, however many there are."""
    notes = []
    if a["short_now"]:
        notes.append("Ein neuer Rechner lohnt sich überhaupt: der jetzige ist zu knapp bei "
                     + ", ".join(SHORT_DE.get(k, k) for k in a["short_now"]) + ".")
    if not a["ready"]:
        notes.append(f'Vorläufig: erst {a["days"]} von 14 Tagen aufgezeichnet, Bedarf und Prozentwert können sich noch ändern.')
    notes.append("Übereinstimmung: je Bereich 100 %, wenn das Gerät zwischen „passt“ und „mit Reserve“ liegt; darunter anteilig weniger, "
                 "darüber ein milder Abzug für Leistung, die der Verlauf nicht braucht. Gewichtet: Speicher 35 %, Prozessor 25 %, "
                 "Datenträger und Grafik je 20 %.")
    return notes


def mobile_text(spec, wishes):
    if spec["form"] == "laptop":
        return "Gerät selbst"
    return "per Fernzugriff" if wishes["remote_from"] else "nein"


def budget_text(spec, budget):
    if not budget:
        return ""
    free = budget - spec["total_eur"]
    return f"{euro(free)} frei" if free >= 0 else f"{euro(-free)} drüber"


def favourite(wishes):
    """The best match among the machines that are worth it and within the budget."""
    fit = [(s, a) for s, a in wishes["items"] if a["verdict"].startswith("ja")
           and (not wishes["budget"] or s["total_eur"] <= wishes["budget"])
           and (s["form"] == "laptop" or wishes["remote_from"] or not any(o["form"] == "laptop" for o, _a in wishes["items"]))]
    return max(fit, key=lambda x: (round(x[1]["percent"]), -x[0]["total_eur"])) if fit else None


def overview(wishes):
    """Table (header, rows) and sentences that compare the machines."""
    header = ["Gerät", "Passt", "Lohnt sich", "Rechner", "Monitor", "Gesamt"] + (["Budget"] if wishes["budget"] else []) + ["Unterwegs"]
    rows = [[f'{s["name"]}, {s["chip"]}, {s["ram_gb"]} GB, {size(s["ssd_gb"])}', f'{de(a["percent"], 0)} %', a["verdict"], euro(s["price_eur"]),
             euro(s["display_eur"]) if s["display_eur"] else "–", euro(s["total_eur"])]
            + ([budget_text(s, wishes["budget"])] if wishes["budget"] else []) + [mobile_text(s, wishes)] for s, a in wishes["items"]]
    best, said = favourite(wishes), []
    limit = f' im Budget von {euro(wishes["budget"])}' if wishes["budget"] else ""
    if best:
        said.append(f'Beste Wahl{limit}: {best[0]["name"]} für {euro(best[0]["total_eur"])}, {de(best[1]["percent"], 0)} % Übereinstimmung.')
    else:
        said.append(f"Keines der Geräte passt{limit}.")
    if wishes["remote_from"] and any(s["form"] == "desktop" for s, _a in wishes["items"]):
        said.append(f'Unterwegs steuerst du die Desktops vom {wishes["remote_from"]} aus; ein zweiter Laptop ist dafür nicht eingerechnet. '
                    "Dafür muss der Desktop laufen und eine Internetverbindung bestehen; ohne Netz bleibt nur die Leistung des Laptops.")
    said += [f"Nicht bewertet, weil nicht im Katalog: {name}." for name in wishes["unknown"]]
    return header, rows, said


def current_gpu(catalogue, machine):
    """The graphics score of the chip the history was measured on (catalogue name "<chip> (<n> CPU …")."""
    chip, ncpu = machine.get("chip", ""), machine.get("ncpu")
    for entry in catalogue["chips"].values():
        if chip and entry["name"].startswith(chip + " (") and f"({ncpu} CPU" in entry["name"]:
            return entry.get("gpu")
    return None


def extras(catalogue, spec, best):
    """What the wished-for machine has beyond the cheapest MacBook "with reserve" - what the extra money buys."""
    device = next((d for d in catalogue["devices"] if d["id"] == best.get("device")), {})
    chip = next((c for c in catalogue["chips"].values() if c["name"] == best.get("chip")), {})
    out = []
    if spec.get("display_inch") and device.get("display_inch") and spec["display_inch"] > device["display_inch"]:
        out.append(f'{de(spec["display_inch"])} statt {de(device["display_inch"])} Zoll Bildschirm')
    if spec.get("multi") and chip.get("multi") and spec["multi"] > chip["multi"]:
        out.append(f'{de(100 * (spec["multi"] / chip["multi"] - 1), 0)} % mehr Mehrkernleistung')
    if spec.get("gpu") and chip.get("gpu") and spec["gpu"] > chip["gpu"]:
        out.append(f'{de(100 * (spec["gpu"] / chip["gpu"] - 1), 0)} % mehr Grafikleistung')
    if spec["ram_gb"] > best["ram_gb"]:
        out.append(f'{spec["ram_gb"]} statt {best["ram_gb"]} GB Speicher')
    if spec["ssd_gb"] > best["ssd_gb"]:
        out.append(f'{size(spec["ssd_gb"])} statt {size(best["ssd_gb"])} SSD')
    return out


def candidates(data):
    """The wished-for machines with their assessments; None when none is configured or can be judged."""
    path = candidate_path()
    if not data or not path.exists():
        return None
    try:
        catalogue = json.loads(catalogue_path().read_text(encoding="utf-8"))
        config = json.loads(path.read_text(encoding="utf-8"))
        items, unknown = [], []
        for wish in config.get("machines", [config]):
            spec = configure(catalogue, wish)
            if spec is None:
                unknown.append(" ".join(str(wish.get(k, "?")) for k in ("device", "chip", "ram_gb", "ssd_gb")))
                print(f"daily-report: {path}: not in the catalogue - no verdict: {unknown[-1]}", file=sys.stderr)
                continue
            spec["now_gpu"] = current_gpu(catalogue, data["machine"])
            verdict = assess(spec, data)
            verdict["extras"] = extras(catalogue, spec, verdict["best"]) if verdict["best"] and (verdict["extra"] or 0) > 0 else []
            items.append((spec, verdict))
        return {"items": items, "unknown": unknown, "budget": config.get("budget_eur"), "remote_from": config.get("remote_from")} if items else None
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
        print(f"daily-report: no verdict on the wished-for machine ({error})", file=sys.stderr)
        return None


def candidate_title(spec, a, several):
    return f'{spec["name"] if several else "Dein Wunschgerät"}: {de(a["percent"], 0)} % Übereinstimmung'


def candidates_plain(wishes):
    several, out = len(wishes["items"]) > 1, []
    if several:
        header, rows, said = overview(wishes)
        out += ["Deine Wunschgeräte im Vergleich", "-" * 60]
        for row in rows:
            out += [row[0]] + ["  " + " · ".join(f"{h}: {v}" for h, v in zip(header[1:], row[1:]))]
        out += [""] + said + [""]
    for spec, a in wishes["items"]:
        head, rows, notes = candidate_lines(spec, a)
        out += [f'{candidate_title(spec, a, several)} – lohnt sich: {a["verdict"]}', "-" * 60, head, "", a["worth"], ""]
        width = max(len(label) for label, _t, _s in rows) + 2
        out += [f"  {label + ':':<{width}}{de(score, 0):>4} %  {text}" for label, text, score in rows]
        out += [""] + notes + ([""] if notes else [])
    return "\n".join(out + common_notes(wishes["items"][0][1]))


# ----------------------------------------------------------------- tests and builds
#
# From the record of job_times.py: how long tests and builds kept you waiting, and what the
# wished-for machines would change. Nothing of it appears while that recorder has not run.

UPGRADE_DAYS = 14
UPGRADE_MIN_S = 3600          # less waiting on record than this says nothing about another machine


def span(seconds):
    minutes = int(round(seconds / 60))
    return f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 60 else f"{minutes} min" if minutes else f"{de(seconds, 0)} s"


def between(low, high, text):
    a, b = text(min(low, high)), text(max(low, high))
    if a == b:
        return a
    first, unit = (a.split(" ") + [""])[:2]
    return f"{first} bis {b}" if a.count(" ") == b.count(" ") == 1 and b.endswith(" " + unit) else f"{a} bis {b}"


def current_chip(catalogue, machine):
    chip, ncpu = machine.get("chip", ""), machine.get("ncpu")
    return next((c for c in catalogue["chips"].values() if chip and c["name"].startswith(chip + " (") and f"({ncpu} CPU" in c["name"]), None)


def times(value):
    return f"×{de(value)}"


def speedup(day, data, wishes):
    """How much faster tests and builds would be on each wished-for machine, from the last two weeks
    of runs; None while too little is on record. The runs since that day count only as long as
    the days before are not enough: the current day is a part of one."""
    if not (job_times and data and wishes):
        return None
    try:
        now = current_chip(json.loads(catalogue_path().read_text(encoding="utf-8")), data["machine"])
        history = [job_times.read_jobs(day - dt.timedelta(days=i)) for i in range(UPGRADE_DAYS)]
        so_far = sum(job_times.covered(jobs) for jobs in history) < UPGRADE_MIN_S
        if so_far:
            history.insert(0, job_times.read_jobs(day + dt.timedelta(days=1)))
        if sum(job_times.covered(jobs) for jobs in history) < UPGRADE_MIN_S or not (now and now.get("single") and now.get("multi")):
            return None
        items = [(spec, job_times.upgrade(history, now, spec, data["machine"]["ncpu"]))
                 for spec, _a in wishes["items"] if spec.get("single") and spec.get("multi")]
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"daily-report: no comparison of test and build times ({error})", file=sys.stderr)
        return None
    return {"items": items, "so_far": so_far, "days": items[0][1]["days"], "here": items[0][1]["here"]} if items else None


def speed_cards(speed):
    """Per machine: name, the factor, what becomes of ten minutes, and the gain over the whole day."""
    cards = []
    for spec, u in speed["items"]:
        low, high = sorted(u["factor"])
        cards.append((spec["name"].replace("Apple ", "").split(" (")[0] + ", " + spec["chip"].replace("Apple ", "").split(" (")[0],
                      between(low, high, times),
                      f"aus 10 min werden {between(10 / high, 10 / low, lambda v: de(v))} min",
                      f'Arbeit insgesamt {between(*(100 * g for g in u["gain"]), lambda v: "+" + de(v, 0))} %, wenn du auf jeden Lauf wartest'))
    return cards


SPEED_TITLE = "So viel schneller laufen Tests und Builds"
SPEED_NOTE = ("×2 heißt doppelt so schnell, also die halbe Laufzeit. Berechnet aus deinen gemessenen Läufen und Benchmarkwerten, nicht auf dem Gerät gemessen. "
              "Untere Zahl: nur das Rechnen wird schneller. Obere Zahl: auch der Stau löst sich schneller auf.")


def speed_note(speed):
    few = f' Erst {speed["days"]} {"Tag" if speed["days"] == 1 else "Tage"} mit Läufen: ein erster Anhalt.' if speed["days"] < 5 else ""
    return SPEED_NOTE + few


def speed_plain(speed):
    out = [SPEED_TITLE, "-" * 60]
    for name, factor, ten, gain in speed_cards(speed):
        out += [f"{factor}  {name}", f"  {ten} · {gain}"]
    return "\n".join(out + ["", speed_note(speed)])


def speed_html(speed, pdf=False):
    esc = html.escape
    if pdf:
        return (f'<section><h2>{esc(SPEED_TITLE)}</h2><div class="speed">'
                + "".join(f'<div class="tile"><span>{esc(name)}</span><b>{esc(factor)}</b><small>{esc(ten)}</small><small>{esc(gain)}</small></div>'
                          for name, factor, ten, gain in speed_cards(speed))
                + f'</div><p class="note">{esc(speed_note(speed))}</p></section>')
    cells = "".join('<tr><td style="padding:8px 18px 8px 0;border-bottom:1px solid #ddd;white-space:nowrap;font-size:24px;font-weight:700;color:#1b7a4f">'
                    f'{esc(factor)}</td><td style="padding:8px 0;border-bottom:1px solid #ddd"><b>{esc(name)}</b><br>'
                    f'<span style="color:#555;font-size:13px">{esc(ten)}<br>{esc(gain)}</span></td></tr>' for name, factor, ten, gain in speed_cards(speed))
    return (f'<h3 style="margin:0 0 4px">{esc(SPEED_TITLE)}</h3><table style="border-collapse:collapse;margin:0 0 6px">{cells}</table>'
            f'<p style="margin:0 0 18px;color:#555;font-size:12px">{esc(speed_note(speed))}</p>')


# From the transcripts of Claude Code (agent_time.py): what the sessions spent their time on, and
# how much of it a faster machine could take away.
AGENT_DAYS = 7
AGENT_LABELS = {"model": "KI denkt und schreibt", "test": "Tests und Builds", "check": "Eigene Prüf- und Messskripte", "await": "Warten auf Läufe im Hintergrund, oft Tests",
                "deploy": "Deployment und Server", "browser": "Browser-Prüfungen", "other": "Dateien und andere Befehle"}
AGENT_NOTE = ("Aus den Zeitstempeln der Claude-Code-Sitzungen. Parallele Sitzungen sind zusammengezählt, auch wenn du nicht am Rechner warst; "
              "die Zeit bis zu deiner nächsten Eingabe zählt nur, solange im Hintergrund noch ein Test, Build oder Prüflauf der Sitzung läuft. Die KI rechnet auf fremden Servern, das Deployment hängt am Netz: beides wird durch "
              "einen stärkeren Rechner nicht schneller. Untere Zahl: nur Tests und Builds. Obere Zahl: auch die übrigen Befehle.")


def agent(day, speed, wishes):
    """The section's content for the week up to `day`; None without sessions."""
    if not agent_time:
        return None
    try:
        days = agent_time.usage(day - dt.timedelta(days=AGENT_DAYS - 1), day)
    except (OSError, ValueError) as error:
        print(f"daily-report: no times of the sessions ({error})", file=sys.stderr)
        return None
    sums = agent_time.total(days)
    whole = sum(sums.values())
    if whole < 600:
        return None
    pick = speed and ((wishes and favourite(wishes)) or speed["items"][0])[0]
    factor = next((u["factor"] for spec, u in speed["items"] if spec is pick), None) if speed else None
    saved = agent_time.on_another(sums, factor) if factor else None
    rows = [(AGENT_LABELS[kind], sums[kind], sums[kind] / whole, saved and saved[kind]) for kind in AGENT_LABELS if sums[kind] >= 60]
    clock = [(d["waited"], d["there"]) for d in (days.get(day), *days.values()) if d and "waited" in d]
    out = {"rows": rows, "whole": whole, "title": f"Worauf die KI-Sitzungen warten ({day - dt.timedelta(days=AGENT_DAYS - 1):%d.%m.} bis {day:%d.%m.})", "gain": None,
           "clock": (clock[0], tuple(sum(c[i] for c in clock[1:]) for i in (0, 1))) if clock else None}
    if saved:
        low, high = (sum(s[i] for s in saved.values()) for i in (0, 1))
        out["gain"] = (f'Mit {pick["name"]}, {pick["chip"]}: {between(low, high, span)} weniger, '
                       f'also {between(100 * low / whole, 100 * high / whole, lambda v: de(v, 0))} % der gesamten Zeit.')
    return out


def agent_saving(saved):
    if not saved:
        return ""
    return "bleibt gleich" if saved[1] < 30 else f"spart {between(*saved, span)}" if saved[0] >= 30 else f"spart bis zu {span(saved[1])}"


CLOCK_NOTE = ("Nach der Uhr: mindestens eine KI-Sitzung stand still, weil ein Test, Build oder Prüflauf lief, auch im Hintergrund oder in der Warteschlange. "
              "Gleichzeitige Sitzungen zählen einmal. „Während du gearbeitet hast“ heißt: höchstens zehn Minuten vor oder nach einer Eingabe von dir.")


def clock_text(clock):
    (one, there), (week, week_there) = clock
    return (f"Sitzungen warteten auf Tests: {span(one)}, davon {span(there)}, während du gearbeitet hast. "
            f"In {AGENT_DAYS} Tagen: {span(week)}, davon {span(week_there)}.")


def clock_html(a):
    """The first thing in mail and PDF: how long tests really held up the work."""
    if not (a and a["clock"]):
        return ""
    (one, there), (week, week_there) = a["clock"]
    return (f'<p style="margin:0 0 14px;padding:10px 12px;border:1px solid #d9534f;border-radius:8px">Auf Tests gewartet, während du gearbeitet hast: '
            f'<b style="font-size:20px;color:#b52b27">{html.escape(span(there))}</b><br>über den ganzen Tag <b>{html.escape(span(one))}</b>, '
            f'in {AGENT_DAYS} Tagen <b>{html.escape(span(week))}</b>, davon {html.escape(span(week_there))}, während du gearbeitet hast'
            f'<br><span style="color:#555;font-size:12px">{html.escape(CLOCK_NOTE)}</span></p>')


def agent_plain(a):
    out = [a["title"], "-" * 60]
    if a["clock"]:
        out += [clock_text(a["clock"]), CLOCK_NOTE, ""]
    for label, seconds, share, saved in a["rows"]:
        out.append(f"  {label}: {span(seconds)} ({de(100 * share, 0)} %)" + (f", {agent_saving(saved)}" if saved else ""))
    return "\n".join(out + ([a["gain"]] if a["gain"] else []) + ["", AGENT_NOTE])


def agent_html(a, pdf=False):
    """Bars made of table cells: they survive every mail program, and the PDF."""
    esc, longest, body = html.escape, max(row[1] for row in a["rows"]), ""
    for label, seconds, share, saved in a["rows"]:
        sure, maybe = saved or (0.0, 0.0)
        cells, used = "", 0
        for value, colour in ((seconds - maybe, "#4a7fd4"), (maybe - sure, "#a5d8b8"), (sure, "#2e9e5b")):
            width = round(100 * value / longest)
            if width:
                used += width
                cells += f'<td bgcolor="{colour}" width="{width}%" style="background:{colour};height:18px;padding:0;border:0;font-size:1px">&nbsp;</td>'
        if used < 100:
            cells += f'<td width="{100 - used}%" style="padding:0;border:0;font-size:1px">&nbsp;</td>'
        body += (f'<div style="margin:7px 0 2px">{esc(label)} <b>{esc(span(seconds))}</b> ({de(100 * share, 0)} %)'
                 + (f' <span style="color:#1b7a4f">{esc(agent_saving(saved))}</span>' if saved else "")
                 + f'</div><table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;table-layout:fixed"><tr>{cells}</tr></table>')
    legend = ('<p style="margin:8px 0 0;font-size:12px"><span style="color:#4a7fd4">&#9632;</span> bleibt &nbsp; <span style="color:#2e9e5b">&#9632;</span> fällt weg &nbsp; '
              '<span style="color:#a5d8b8">&#9632;</span> fällt bestenfalls weg</p>') if a["gain"] else ""
    gain = f'<p style="margin:8px 0"><b>{esc(a["gain"])}</b></p>' if a["gain"] else ""
    note = f'<p class="note">{esc(AGENT_NOTE)}</p>' if pdf else f'<p style="margin:6px 0 18px;color:#555;font-size:12px">{esc(AGENT_NOTE)}</p>'
    head = f'<h2>{esc(a["title"])}</h2>' if pdf else f'<h3 style="margin:22px 0 4px">{esc(a["title"])}</h3>'
    inner = head + body + legend + gain + note
    return f"<section>{inner}</section>" if pdf else f'<div style="max-width:640px">{inner}</div>'


def waited_text(day):
    """The counter of the time really spent waiting: (that day, in total); None without one."""
    found = job_times.waited(day) if job_times else None
    if not found:
        return None
    today, total, since = found
    return span(today), f"{span(total)} seit {since:%d.%m., %H:%M} Uhr"


WAITED_NOTE = "Untergrenze: zählt nur, wenn ein Test oder Build lief und du in den letzten zwei Minuten Maus oder Tastatur benutzt hast. Gleichzeitige Läufe zählen einmal."


def waited_html(day):
    found = waited_text(day)
    if not found:
        return ""
    return (f'<p style="margin:0 0 14px;padding:10px 12px;border:1px solid #d9534f;border-radius:8px">Auf Tests gewartet: '
            f'<b style="font-size:20px;color:#b52b27">{html.escape(found[0])}</b><br>insgesamt <b>{html.escape(found[1])}</b>'
            f'<br><span style="color:#555;font-size:12px">{html.escape(WAITED_NOTE)}</span></p>')


def waiting(day, data, wishes, speed=None):
    """The section's content; None without a record of runs for that day."""
    jobs = job_times.read_jobs(day) if job_times else []
    if not jobs:
        return None
    s, since = job_times.summary(jobs), job_times.since()
    longest = s["longest"]
    first = since and since.date() == day
    facts = [
        ("Läufe", f'{s["runs"]}, davon {s["tests"]} Tests und {s["runs"] - s["tests"]} Builds' + (f' (erfasst seit {since:%H:%M} Uhr)' if first else "")),
        ("Laufzeit", f'{span(s["covered"])}, in denen mindestens ein Test oder Build lief'),
        ("Aufsummiert", f'{span(s["wall"])} über alle Sitzungen (Tests {span(s["wall_test"])}, Builds {span(s["wall"] - s["wall_test"])}); bis zu {s["most"]} gleichzeitig'),
        ("Stau", f'{de(100 * s["crowded"], 0)} % dieser Zeit wollten mehr Prozesse rechnen, als Kerne da sind'),
        ("Rechenzeit", f'{span(s["cpu"])}, im Mittel {de(s["cpu"] / s["wall"])} Kerne je Lauf'),
        ("Längster Lauf", f'{span(longest["wall_s"])}: {longest["tool"]} in {longest["project"]}'),
        ("Projekte", ", ".join(f"{name} {span(sec)}" for name, sec in s["projects"])),
        ("Werkzeuge", ", ".join(f"{name} {span(sec)}" for name, sec in s["tools"])),
    ]
    counter = waited_text(day)
    if counter:
        facts.insert(1, ("Gewartet", f"{counter[0]} an diesem Tag, insgesamt {counter[1]}. {WAITED_NOTE}"))
    queued = job_times.read_waits(day)
    if queued:
        facts.insert(4, ("Warteschlange", f'{len(queued)} Läufe warteten auf einen freien Platz, zusammen {span(sum(queued))}, höchstens {span(max(queued))} '
                                          "(nicht in den Zeiten oben)"))
    if s["stuck"]:
        facts.insert(4, ("Hänger", f'{s["stuck"]} Läufe standen fast still ({span(s["stuck_s"])}); daran ändert ein schnellerer Rechner nichts'))
    rows, notes = [], []
    if wishes and not speed:
        facts.append(("Anderer Rechner", "Der Vergleich folgt, sobald eine Stunde Laufzeit erfasst ist."))
    if speed:
        for spec, u in speed["items"]:
            rows.append([f'{spec["name"]}, {spec["chip"]}, {spec["ram_gb"]} GB', between(*u["factor"], times), between(*u["there"], span), between(*u["saved"], span),
                         between(*u["saved_all"], span), between(*(100 * g for g in u["gain"]), lambda v: f"+{de(v, 0)} %")])
        notes = [f'Mittel aus {speed["days"]} {"Tag" if speed["days"] == 1 else "Tagen"} mit Läufen; auf diesem Rechner {span(speed["here"])} Laufzeit je Tag.'
                 + (" Die Läufe des Folgetags bis zu diesem Bericht zählen mit." if speed["so_far"] else ""),
                 "Dass mehr Speicher das Auslagern erspart, ist nicht eingerechnet.",
                 "Produktiver: so viel mehr Arbeit passt in dieselbe Zeit, wenn du auf jeden Lauf wartest. Arbeitest du währenddessen weiter, ist es weniger."]
    return {"facts": facts, "header": ["Gerät", "Tempo", "Laufzeit je Tag", "Gespart je Tag", "Gespart über alle Sitzungen", "Produktiver"], "rows": rows, "notes": notes,
            "jobs": jobs, "summary": s}


def waiting_plain(w):
    width = max(len(label) for label, _ in w["facts"]) + 2
    out = ["Tests und Builds", "-" * 60] + [f"  {label + ':':<{width}}{text}" for label, text in w["facts"]]
    if w["rows"]:
        out += ["", "Mit einem anderen Rechner"]
        for row in w["rows"]:
            out += [row[0], "  " + " · ".join(f"{h}: {v}" for h, v in zip(w["header"][1:], row[1:]))]
        out += [""] + w["notes"]
    return "\n".join(out)


def waiting_html(w, day=None):
    """For the mail; with `day` for the PDF, where a chart of the day comes along."""
    esc = html.escape
    cell = "" if day else ' style="padding:4px 14px 4px 0;vertical-align:top;border-bottom:1px solid #e4e4e4;text-align:left"'
    table = '<table class="{}">' if day else '<table style="border-collapse:collapse;font-size:13px">'
    out = "<h2>Tests und Builds</h2>" if day else '<h3 style="margin:22px 0 6px">Tests und Builds</h3>'
    if day:
        start = dt.datetime.combine(day, dt.time()).timestamp()
        minutes = [{"ts": start + 60 * m, "gap_s": 0, "test": 0, "build": 0} for m in range(1440)]
        for job in w["jobs"]:
            for m in range(max(0, int((job["start"] - start) // 60)), min(1439, int((job["end"] - start) // 60)) + 1):
                minutes[m][job["kind"]] += 1
        top = max(max(m["test"], m["build"]) for m in minutes)
        out += ('<p class="note">Läufe gleichzeitig, je Minute.</p>'
                + line_chart(minutes, [("test", "Tests", BLUE, 1, True), ("build", "Builds", ORANGE, 1, False)], "", y_max=4 * max(1, -(-top // 4)), height=100))
    out += table.format("facts") + "".join(f"<tr><td{cell}>{esc(label)}</td><td{cell}>{esc(text)}</td></tr>" for label, text in w["facts"]) + "</table>"
    if w["rows"]:
        out += ("<h3>Mit einem anderen Rechner</h3>" if day else '<p style="margin:12px 0 4px"><b>Mit einem anderen Rechner</b></p>') + table.format("wishes")
        out += "<tr>" + "".join(f"<th{cell}>{esc(h)}</th>" for h in w["header"]) + "</tr>"
        out += "".join("<tr>" + "".join(f"<td{cell}>{esc(v)}</td>" for v in row) + "</tr>" for row in w["rows"]) + "</table>"
        out += "".join(f'<p class="note">{esc(n)}</p>' if day else f'<p style="margin:6px 0 0;color:#555;font-size:12px">{esc(n)}</p>' for n in w["notes"])
    return f'<section class="flow">{out}</section>' if day else out


CSS = """
@page { size: A4; margin: 14mm 14mm 15mm; }
* { box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body { margin: 0; font-family: -apple-system, "Helvetica Neue", "Segoe UI", Arial, sans-serif; font-size: 10.5pt; color: #0b0b0b; background: #fff; }
h1 { font-size: 19pt; margin: 0 0 2px; letter-spacing: -0.01em; }
.sub { color: #52514e; margin: 0 0 14px; }
h2 { font-size: 12pt; margin: 15px 0 2px; }
h3 { font-size: 10.5pt; margin: 12px 0 3px; break-after: avoid; }
table.picks { table-layout: fixed; }
table.picks th:nth-child(1) { width: 18%; } table.picks th:nth-child(2) { width: 27%; } table.picks th:nth-child(3) { width: 29%; }
table.picks th:nth-child(4) { width: 10%; } table.picks th:nth-child(5) { width: 7%; } table.picks th:nth-child(6) { width: 9%; }
section p { margin: 3px 0; }
.note { color: #52514e; font-size: 9pt; margin: 0 0 6px; }
.tiles { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin: 0 0 6px; }
.tile { border: 1px solid #e4e3dd; border-radius: 8px; padding: 9px 11px; }
.speed { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin: 5px 0 6px; }
.speed .tile { border-color: #1b7a4f; }
.speed .tile b { font-size: 21pt; color: #1b7a4f; margin: 2px 0; }
.tile b { display: block; font-size: 17pt; font-weight: 650; letter-spacing: -0.02em; }
.tile span { color: #52514e; font-size: 8.5pt; }
.tile small { display: block; color: #52514e; font-size: 8.5pt; margin-top: 2px; }
section { break-inside: avoid; }
section.flow { break-inside: auto; }
.legend { font-size: 9pt; color: #52514e; margin: 2px 0 2px 0; }
.legend span { margin-right: 16px; white-space: nowrap; }
.legend i { display: inline-block; width: 10px; height: 10px; border-radius: 3px; margin-right: 5px; vertical-align: -1px; }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
table { border-collapse: collapse; width: 100%; font-size: 9.5pt; }
th { text-align: left; color: #52514e; font-weight: 600; border-bottom: 1px solid #c9c8c0; padding: 5px 8px 5px 0; }
td { border-bottom: 1px solid #e4e3dd; padding: 6px 8px 6px 0; vertical-align: top; }
td.r, th.r { text-align: right; padding: 6px 0 6px 14px; white-space: nowrap; font-variant-numeric: tabular-nums; }
td.n { white-space: nowrap; }
tr.has td { border-bottom: 0; padding-bottom: 1px; }
table.wishes { font-size: 9pt; margin: 6px 0 8px; break-inside: avoid; }
table.wishes td:first-child { width: 31%; }
table.wishes td, table.wishes th { padding-right: 8px; }
td.why { color: #52514e; font-size: 8.5pt; padding-top: 0; }
.lead { margin: 6px 0 8px; }
.facts td.score { text-align: right; white-space: nowrap; font-weight: 650; font-variant-numeric: tabular-nums; padding-right: 14px; width: 1%; }
.facts td:first-child { color: #52514e; white-space: nowrap; width: 1%; padding-right: 16px; }
.warn { border: 1px solid #e4e3dd; border-left: 4px solid #eda100; border-radius: 6px; padding: 7px 10px; font-size: 9.5pt; margin: 6px 0 8px; }
pre { font-family: Menlo, Consolas, monospace; font-size: 7pt; line-height: 1.45; white-space: pre-wrap; background: #f6f6f3; border-radius: 6px; padding: 9px 10px; margin: 6px 0 0; }
.none { color: #52514e; font-size: 9.5pt; }
footer { color: #8a897f; font-size: 8pt; margin-top: 16px; }
"""


def report_html(day, machine, rows, summary, pairs, report, g, wish=None, wait=None, speed=None, sessions=None):
    gb = 1024.0
    esc = html.escape
    installed_gb = (summary["installed"] or 0) / gb
    hours, minutes = divmod(summary["minutes"], 60)
    disk_pct = 100 * summary["disk_used"] / summary["disk_total"] if summary["disk_used"] and summary["disk_total"] else None
    tiles = [
        (de(summary["cpu_avg"], 0, " %"), "Prozessor im Mittel", f'Spitze {de(summary["cpu_max"], 0)} %'),
        (de(summary["demand_max"] / gb if summary["demand_max"] else None, 1, " GB"), "Speicherbedarf, Spitze", f'verbaut {de(installed_gb, 0)} GB'),
        (de(disk_pct, 0, " %"), "Datenträger belegt", f'{de(summary["disk_used"], 0)} von {de(summary["disk_total"], 0)} GB'),
        (f"{hours} h {minutes:02d}", "erfasste Zeit", f'{summary["first"]:%H:%M} bis {summary["last"]:%H:%M} Uhr'),
    ]
    out = [f'<!doctype html><html lang="de"><head><meta charset="utf-8"><title>termstats {day.isoformat()}</title><style>{CSS}</style></head><body>',
           f'<h1>Ressourcenverbrauch am {day:%d.%m.%Y}</h1>',
           f'<p class="sub">{esc(machine.get("host", ""))} · {esc(machine.get("model", "?"))} · {esc(machine.get("chip", "?"))} · {esc(str(machine.get("ncpu", "?")))} Kerne · {de(installed_gb, 0)} GB</p>',
           '<div class="tiles">' + "".join(f'<div class="tile"><span>{esc(label)}</span><b>{esc(value)}</b><small>{esc(extra)}</small></div>' for value, label, extra in tiles) + "</div>"]

    out.append(clock_html(sessions))
    if speed:
        out.append(speed_html(speed, pdf=True))
    if wish:
        out.append(candidates_pdf_html(wish))
    if wait:
        out.append(waiting_html(wait, day))
    if sessions:
        out.append(agent_html(sessions, pdf=True))
    out.append('<section><h2>Prozessor</h2><p class="note">Auslastung aller Kerne in Prozent, je Minute. Lücken sind Ruhezustand.</p>'
               + line_chart(rows, [("cpu_avg", "Mittel der Minute", BLUE, 1, True), ("cpu_max", "Spitze der Minute", ORANGE, 1, False)], "%", y_max=100) + "</section>")
    out.append('<section><h2>Arbeitsspeicher</h2><p class="note">Belegt ist, was im Speicher lag. Gebraucht ist, was der Rechner ohne Komprimieren und Auslagern belegt hätte.</p>'
               + line_chart(rows, [("mem_avg_mb", "belegt", BLUE, 1 / gb, True), ("demand_mb", "gebraucht", ORANGE, 1 / gb, False)], "GB",
                            reference=(f"verbaut {de(installed_gb, 0)} GB", installed_gb) if installed_gb else None) + "</section>")
    if summary["gpu_avg"] is not None:
        out.append('<section><h2>Grafik</h2><p class="note">Auslastung in Prozent, Spitze je Minute.</p>'
                   + line_chart(rows, [("gpu_max", "Spitze der Minute", AQUA, 1, True)], "%", y_max=100, height=112) + "</section>")
    out.append('<section><h2>Datenträger und Netz</h2><div class="two"><div><p class="note">Datenträger, Megabyte je Minute</p>'
               + line_chart(rows, [("read_mb", "gelesen", BLUE, 1, False), ("write_mb", "geschrieben", ORANGE, 1, False)], "MB", height=136, width=HALF_W)
               + '</div><div><p class="note">Netz, Megabyte je Minute</p>'
               + line_chart(rows, [("rx_mb", "empfangen", BLUE, 1, False), ("tx_mb", "gesendet", ORANGE, 1, False)], "MB", height=136, width=HALF_W)
               + "</div></div></section>")
    out.append('<section><h2>Größte Verbraucher</h2><div class="two"><div><p class="note">CPU-Zeit an diesem Tag, in Minuten</p>'
               + bar_chart([(name, sec / 60) for name, sec in summary["top_cpu"]], "min")
               + '</div><div><p class="note">Speicher, höchster Stand in GB</p>'
               + bar_chart([(name, mb / gb) for name, mb in summary["top_mem"]], "GB", value_text=lambda v: de(v))
               + "</div></div></section>")

    days = earlier_days(day)
    if len(days) >= 2:
        out.append(f'<section><h2>Die letzten {len(days)} Tage</h2><div class="two"><div><p class="note">Speicherbedarf (99. Perzentil) in GB</p>'
                   + day_columns([(d, ram) for d, ram, _cpu in days], "ram", "GB", ORANGE,
                                 reference=(f"verbaut {de(installed_gb, 0)} GB", installed_gb) if installed_gb else None)
                   + '</div><div><p class="note">Prozessor im Tagesmittel in Prozent</p>'
                   + day_columns([(d, cpu) for d, _ram, cpu in days], "cpu", "%", BLUE) + "</div></div></section>")

    out.append('<section><h2>Der Tag in Zahlen</h2><table class="facts">'
               + "".join(f"<tr><td>{esc(label)}</td><td>{esc(text)}</td></tr>" for label, text in pairs[1:]) + "</table></section>")

    out.append('<section><h2>Empfehlung</h2><p class="note">Aus dem gesamten Verlauf (höchstens vier Wochen), nicht nur aus diesem Tag.</p>')
    if not g:
        out.append(f'<pre>{esc(unfold(report))}</pre></section>')
    else:
        if g["provisional"]:
            out.append(f'<div class="warn"><b>Vorläufig.</b> {esc(g["provisional"].split(": ", 1)[1][:1].upper() + g["provisional"].split(": ", 1)[1][1:])}</div>')
        out.append(f'<p class="lead">{esc(g["verdict"])} {esc(g["form"])}</p>')
        for kind, title in SETUP_DE:
            out.append(f'<h3>{esc(title)}</h3><table class="picks"><tr><th>Stufe</th><th>Gerät</th><th>Chip</th><th class="r">Speicher</th><th class="r">SSD</th>'
                       '<th class="r">Preis</th></tr>')
            for label, pick in g["setups"][kind]:
                if pick:
                    out.append(f'<tr><td class="n"><b>{esc(label)}</b></td><td>{esc(pick["vendor"] + " " + pick["name"])}</td><td>{esc(pick["chip"])}</td>'
                               f'<td class="r">{pick["ram_gb"]} GB</td><td class="r">{size(pick["ssd_gb"])}</td><td class="r">{esc(euro(pick["price_eur"]))}'
                               + ("" if pick.get("verified", True) else " *") + '</td></tr>')
                else:
                    out.append(f'<tr><td class="n"><b>{esc(label)}</b></td><td colspan="5">nichts im Katalog erfüllt das</td></tr>')
            out.append("</table>")
        if any(pick and not pick.get("verified", True) for kind in g["setups"] for _label, pick in g["setups"][kind]):
            out.append('<p class="note">* Preis nicht beim Hersteller bestätigt.</p>')
        out.append('<h3>Was jede Stufe verlangt</h3><p class="note">Für beide Aufbauten gleich.</p><table class="facts">'
                   + "".join(f"<tr><td>{esc(label)}</td><td>{esc(why)}</td></tr>" for label, why in g["tiers"]) + "</table>")
        out.append('<h3>Die beiden Aufbauten im Vergleich</h3>' + "".join(f"<p>{esc(line)}</p>" for line in g["compare"]) + "</section>")
        out.append('<section><h2>Was der Verlauf sagt</h2><table class="facts">'
                   + "".join(f"<tr><td>{esc(label)}</td><td>{esc(text)}</td></tr>" for label, text in g["facts"]) + "</table>"
                   + "".join(f'<p class="note">{esc(note)}</p>' for note in g["notes"]) + "</section>")
    out.append(f'<footer>Erzeugt von termstats am {dt.datetime.now():%d.%m.%Y %H:%M} auf diesem Rechner aus dem lokalen Verlauf.</footer></body></html>')
    return "".join(out)


VERDICT_COLOUR = {"ja": "#1b7a4f", "ja, mit Aufpreis": "#1b7a4f", "eher nicht": "#9a6200", "nein": "#b3261e"}


def candidates_mail_html(wishes):
    """The verdicts at the top of the mail, before the day's numbers."""
    esc, several, out = html.escape, len(wishes["items"]) > 1, []
    small = "".join(f'<p style="margin:6px 0 0;color:#555;font-size:12px">{esc(n)}</p>' for n in common_notes(wishes["items"][0][1]))
    if several:
        header, rows, said = overview(wishes)
        cell = "padding:5px 12px 5px 0;border-bottom:1px solid #ddd;vertical-align:top"
        out.append('<h3 style="margin:0 0 6px">Deine Wunschgeräte im Vergleich</h3>'
                   '<table style="border-collapse:collapse;font-size:13px;margin:0 0 8px"><tr>'
                   + "".join(f'<th style="{cell};text-align:left;color:#555">{esc(h)}</th>' for h in header) + "</tr>"
                   + "".join("<tr>" + "".join(f'<td style="{cell}">{esc(v)}</td>' for v in row) + "</tr>" for row in rows) + "</table>"
                   + f'<p style="margin:0 0 6px"><b>{esc(said[0])}</b></p>' + "".join(f'<p style="margin:0 0 6px">{esc(x)}</p>' for x in said[1:]))
    for spec, a in wishes["items"]:
        head, rows, notes = candidate_lines(spec, a)
        colour = VERDICT_COLOUR.get(a["verdict"], "#333")
        cells = "".join(f'<tr><td style="padding:3px 12px 3px 0;color:#555;white-space:nowrap">{esc(label)}</td>'
                        f'<td style="padding:3px 12px 3px 0;text-align:right;font-variant-numeric:tabular-nums"><b>{de(score, 0)} %</b></td>'
                        f'<td style="padding:3px 0">{esc(text)}</td></tr>' for label, text, score in rows)
        out.append(f'<div style="border:1px solid #ddd;border-left:4px solid {colour};border-radius:8px;padding:12px 14px;margin:0 0 12px">'
                   f'<div style="font-size:18px;font-weight:650;margin:2px 0">{esc(candidate_title(spec, a, several))} '
                   f'<span style="color:{colour}">· lohnt sich: {esc(a["verdict"])}</span></div>'
                   f'<div style="margin:2px 0 8px">{esc(head)}</div><p style="margin:0 0 8px"><b>{esc(a["worth"])}</b></p>'
                   f'<table style="border-collapse:collapse;font-size:13px">{cells}</table>'
                   + "".join(f'<p style="margin:6px 0 0;color:#555;font-size:12px">{esc(n)}</p>' for n in notes) + "</div>")
    return "".join(out) + f'<div style="margin:0 0 18px">{small}</div>'


def candidates_pdf_html(wishes):
    esc, several, out = html.escape, len(wishes["items"]) > 1, []
    if several:
        header, rows, said = overview(wishes)
        money = {"Passt", "Rechner", "Monitor", "Gesamt", "Budget"}
        right = [' class="r"' if h in money else "" for h in header]
        out.append('<section><h2>Deine Wunschgeräte im Vergleich</h2><table class="wishes"><tr>'
                   + "".join(f"<th{c}>{esc(h)}</th>" for h, c in zip(header, right)) + "</tr>"
                   + "".join("<tr>" + "".join(f"<td{c}>{esc(v)}</td>" for v, c in zip(row, right)) + "</tr>" for row in rows) + "</table>"
                   + f"<p><b>{esc(said[0])}</b></p>" + "".join(f"<p>{esc(x)}</p>" for x in said[1:]) + "</section>")
    for spec, a in wishes["items"]:
        head, rows, notes = candidate_lines(spec, a)
        out.append(f'<section><h2>{esc(candidate_title(spec, a, several))} · lohnt sich: {esc(a["verdict"])}</h2>'
                   f'<p class="lead">{esc(head)}</p><p><b>{esc(a["worth"])}</b></p><table class="facts">'
                   + "".join(f'<tr><td>{esc(label)}</td><td class="score">{de(score, 0)} %</td><td>{esc(text)}</td></tr>' for label, text, score in rows)
                   + "</table>" + "".join(f'<p class="note">{esc(n)}</p>' for n in notes) + "</section>")
    return "".join(out) + "<section>" + "".join(f'<p class="note">{esc(n)}</p>' for n in common_notes(wishes["items"][0][1])) + "</section>"


def subject_part(wishes, speed=None):
    if len(wishes["items"]) == 1:
        a = wishes["items"][0][1]
        return f' - Wunschgerät {de(a["percent"], 0)} %, lohnt sich: {a["verdict"]}'
    best = favourite(wishes)
    faster = next((", Tests " + between(*u["factor"], times) for spec, u in speed["items"] if best and spec is best[0]), "") if speed else ""
    return f' - beste Wahl: {best[0]["name"]} ({de(best[1]["percent"], 0)} %{faster})' if best else " - kein Wunschgerät passt"


BROWSERS = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"]


# Under launchd the browser otherwise waits on the keychain and background services; with
# these it prints in about half the time. The timeout is generous because a background job
# runs throttled - a PDF a few minutes late is better than a mail without one.
QUIET_BROWSER = ("--use-mock-keychain", "--password-store=basic", "--disable-background-networking",
                 "--disable-component-update", "--disable-sync", "--no-service-autorun")
PDF_TIMEOUT_S = 300


def browser():
    choice = os.environ.get("TERMSTATS_REPORT_BROWSER")
    for candidate in ([choice] if choice else BROWSERS):
        path = candidate if os.path.isabs(candidate) else shutil.which(candidate)
        if path and os.access(path, os.X_OK):
            return path
    return None


def to_pdf(page):
    """The page printed to PDF by a headless browser; None when there is none or it fails."""
    binary = browser()
    if not binary:
        return None
    with tempfile.TemporaryDirectory(prefix="termstats-report-") as work:
        source, target = os.path.join(work, "report.html"), os.path.join(work, "report.pdf")
        pathlib.Path(source).write_text(page, encoding="utf-8")
        try:
            subprocess.run([binary, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                            f"--user-data-dir={os.path.join(work, 'profile')}", "--no-pdf-header-footer", *QUIET_BROWSER,
                            f"--print-to-pdf={target}", pathlib.Path(source).as_uri()],
                           capture_output=True, timeout=PDF_TIMEOUT_S)
        except (OSError, subprocess.SubprocessError):
            return None
        data = pathlib.Path(target).read_bytes() if os.path.exists(target) else b""
        return data if data.startswith(b"%PDF") else None


def build(day):
    machine, rows = read_day(day)
    if not rows:
        return None
    summary = summarise(machine, rows)
    pairs = lines_of(summary, machine)
    report, short, data = recommendation()
    try:
        g = german(data) if data else None
    except (KeyError, TypeError, IndexError, ValueError):
        g = None                        # an older termstats-native: its own (English) text is used
    if g:
        report = german_plain(g)
    wish = candidates(data)
    wish_text = candidates_plain(wish) if wish else ""
    speed = speedup(day, data, wish)
    wait = waiting(day, data, wish, speed)
    sessions = agent(day, speed, wish)
    title = f"Ressourcenverbrauch am {day:%d.%m.%Y}"
    width = max(len(label) for label, _ in pairs)
    plain = "\n".join([title, "=" * len(title), ""] + [f"{label + ':':<{width + 2}}{text}" for label, text in pairs]
                      + (["", speed_plain(speed)] if speed else [])
                      + (["", wish_text] if wish_text else [])
                      + (["", waiting_plain(wait)] if wait else [])
                      + (["", agent_plain(sessions)] if sessions else [])
                      + ["", "Empfehlung (aus dem gesamten Verlauf, höchstens vier Wochen)", "-" * 60, report, "",
                         "Erzeugt von termstats auf diesem Rechner. Abbestellen: den täglichen Auftrag entfernen."])
    table = "".join(f'<tr><td style="padding:4px 14px 4px 0;vertical-align:top;white-space:nowrap;color:#555"><b>{html.escape(label)}</b></td>'
                    f'<td style="padding:4px 0">{html.escape(text)}</td></tr>' for label, text in pairs)
    rich = (f'<div style="font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;font-size:14px;color:#1a1a1a;max-width:860px">'
            f'<h2 style="margin:0 0 12px">{html.escape(title)}</h2>'
            + (clock_html(sessions) or waited_html(day))
            + (speed_html(speed) if speed else "")
            + (candidates_mail_html(wish) if wish else "")
            + f'<table style="border-collapse:collapse;font-size:14px">{table}</table>'
            + (waiting_html(wait) if wait else "") + (agent_html(sessions) if sessions else "") +
                        f'<h3 style="margin:22px 0 8px">Empfehlung <span style="font-weight:normal;color:#555">(aus dem gesamten Verlauf, höchstens vier Wochen)</span></h3>'
            f'<pre style="font-family:Menlo,Consolas,monospace;font-size:12px;line-height:1.45;background:#f4f4f6;color:#1a1a1a;padding:12px;border-radius:8px;white-space:pre-wrap">{html.escape(report)}</pre>'
            f'<p style="color:#555;font-size:12px">Erzeugt von termstats auf diesem Rechner. Abbestellen: den täglichen Auftrag entfernen.</p></div>')
    subject = (f'termstats {day:%d.%m.}: CPU Ø {de(summary["cpu_avg"], 0)} %, '
               f'RAM-Bedarf bis {de(summary["demand_max"] / 1024 if summary["demand_max"] else None)} GB'
               + (subject_part(wish, speed) if wish
                  else f' - passt: {short}' if short else ""))
    pdf = to_pdf(report_html(day, machine, rows, summary, pairs, report, g, wish, wait, speed, sessions))
    attached = ("Der Bericht mit Diagrammen hängt als PDF an." if pdf
                else "Ohne PDF: auf diesem Rechner wurde kein Browser gefunden, der es drucken kann.")
    plain = plain.replace("\n\n", f"\n\n{attached}\n\n", 1)
    rich = rich.replace("</h2>", f'</h2><p style="margin:0 0 12px;color:#555">{html.escape(attached)}</p>', 1)
    return subject, plain, rich, pdf, f"termstats-{day.isoformat()}.pdf"


def send(subject, plain, rich, pdf=None, pdf_name="termstats.pdf"):
    to, host = os.environ.get("TERMSTATS_REPORT_TO"), os.environ.get("TERMSTATS_REPORT_SSH")
    if not to or not host:
        sys.exit("daily-report: set TERMSTATS_REPORT_TO and TERMSTATS_REPORT_SSH (or use --print)")
    message = EmailMessage()
    message["To"], message["Subject"] = to, subject
    if os.environ.get("TERMSTATS_REPORT_FROM"):
        message["From"] = os.environ["TERMSTATS_REPORT_FROM"]
    message.set_content(plain)
    message.add_alternative(rich, subtype="html")
    if pdf:
        message.add_attachment(pdf, maintype="application", subtype="pdf", filename=pdf_name)
    command = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20"]
    if os.environ.get("TERMSTATS_REPORT_SSH_KEY"):
        command += ["-o", "IdentitiesOnly=yes", "-i", os.path.expanduser(os.environ["TERMSTATS_REPORT_SSH_KEY"])]
    command += [host, "msmtp", "-t"]
    done = subprocess.run(command, input=message.as_bytes(), capture_output=True, timeout=120)
    if done.returncode != 0:
        sys.exit(f"daily-report: sending failed ({done.returncode}): {done.stderr.decode(errors='replace').strip()}")


def main(argv):
    day, explicit, just_print, pdf_path = dt.date.today() - dt.timedelta(days=1), False, False, None
    args = iter(argv)
    for arg in args:
        if arg == "--date":
            day, explicit = dt.date.fromisoformat(next(args, "")), True
        elif arg == "--print":
            just_print = True
        elif arg == "--pdf":
            pdf_path = next(args, None) or sys.exit(__doc__)
        else:
            sys.exit(__doc__)
    marker = state_dir() / "daily-report.sent"
    if not explicit and not just_print and not pdf_path and marker.exists() and marker.read_text().strip() >= day.isoformat():
        print(f"daily-report: {day} was already sent")
        return
    built = build(day)
    if built is None:
        print(f"daily-report: no history for {day} - nothing to send")
        return
    subject, plain, rich, pdf, pdf_name = built
    if pdf_path:
        if not pdf:
            sys.exit("daily-report: no PDF - no Chrome, Chromium, Edge or Brave found (TERMSTATS_REPORT_BROWSER)")
        pathlib.Path(pdf_path).write_bytes(pdf)
        print(f"daily-report: wrote {pdf_path} ({len(pdf) // 1024} KB)")
        return
    if just_print:
        print(subject + "\n\n" + plain)
        return
    send(subject, plain, rich, pdf, pdf_name)
    if not explicit:
        marker.write_text(day.isoformat() + "\n")
    print(f"daily-report: sent {day} to {os.environ['TERMSTATS_REPORT_TO']} "
          + (f"with PDF ({len(pdf) // 1024} KB)" if pdf else "WITHOUT PDF"))


if __name__ == "__main__":
    main(sys.argv[1:])
