# CLAUDE.md

Guidance for Claude Code when working in this repository.

## What this is

`termstats` — a single-command terminal system dashboard (CPU, RAM, swap, disk, network, top
processes, live history charts). Pure Python, no server, no config file; the only state on disk is the optional history (0.10.0).
Repo `pepperonas/termstats` (public, MIT). **Current version 0.12.0**, 1561 pytest tests + 171 `cargo test` in `native/` (one ignored: the frame dumper).
Runtime dependencies: psutil and rich - **no plotext since 0.8.0** (see "Resource use").

## The rename (2026-08-30) — read this first

The project was called **`stats`** and had to surrender that name to an unrelated project (the
celox VPS security monitor, now `pepperonas/stats`). Renamed in one pass:

| | before | now |
|---|---|---|
| Repo | `pepperonas/stats` | `pepperonas/termstats` |
| Command | `stats` | `termstats` |
| Package dir | `stats/` | `termstats/` |
| Dist name | `stats-dashboard` | `termstats` |
| Screenshot | `stats.png` | `termstats.png` |

⚠️ **There is intentionally no `stats` alias console script.** Adding one back would restore
exactly the ambiguity the rename removed. If a `stats` command is ever wanted again, it needs a
deliberate decision, not a convenience commit.

⚠️ **Neither `stats-dashboard` nor `termstats` was ever actually published to PyPI** (verified
via the PyPI JSON API on 2026-08-30 — both return `{"message": "Not Found"}`). Install docs
point at the git URL. Do not re-add PyPI badges or `pip install termstats` until a release is
actually uploaded — `pypi.org/project/<name>/` returns **200 for everything** through this
network path, so a status code is not proof; query `https://pypi.org/pypi/<name>/json`.

## The version reset (2026-09-05)

`1.1.4` became **`0.1.0`** when live mode became the default: nothing downstream could break
(never on a package index), and 1.x claimed a stability the command line had not earned.
0.x → 0.4.0 in one day: live default + badges (0.1.0), first visual pass (0.2.x), area charts
(0.3.0), the full visual-polish programme S1–S10 (0.4.0). Every release is a git tag `vX.Y.Z`.

## Layout

```
termstats/
├── termstats/
│   ├── __init__.py   # __version__ — the single source the header and --version read
│   ├── __main__.py   # python -m termstats
│   ├── cli.py        # collectors, meters, charts, layout budget, run modes, arg parsing, main()
│   ├── theme.py      # EVERY colour and glyph: GlyphSets, spacing/format tokens, OKLab, 6 themes
│   ├── demo.py       # --demo: a deterministic psutil stand-in with a scripted story
│   ├── audio.py      # -eq/-bpm/-db DSP: dBFS, log bands, peak hold, tempo, demo synth (numpy)
│   ├── capture.py    # the microphone via sounddevice, lazy import, actionable errors
│   └── motion.py     # time-based easing, trails, peaks, beat envelope, metronome phase (no numpy)
├── tests/            # 1548 pytest tests, pure unit tests, ~3 s (three real-process DoD checks)
├── native/           # termstats-native: the dashboard in Rust (Cargo.toml, src/{main,ui,screen,color,themes}.rs, src/sys/{macos,linux}.rs)
│                     #   also a library: src/lib.rs, src/ffi.rs + include/termstats_core.h (C interface, ABI 2),
│                     #   src/audio/{mod,fft,spectrum,bpm}.rs, src/motion.rs, src/audio_ui.rs, src/compose.rs
├── tools/badges.py   # writes .github/badges/{version,loc,tests}.json (shields endpoint)
├── tools/gen_native_themes.py  # theme.py -> native/src/themes.rs (GENERATED, a test checks it is current)
├── tools/screenshots.py  # renders every README picture from --demo (importable, tested)
├── docs/screenshots/     # the PNGs the README embeds (compact, no-border, narrow, snapshot, list-themes, glyphs, colours, help)
├── tools/demo.tape   # VHS script: `vhs tools/demo.tape` -> termstats-demo.gif
├── .github/workflows/tests.yml   # Linux/macOS/Windows + py3.9; badges.yml refreshes the JSON
├── examples/celox-health-report.example.py   # server health report template, NOT packaged
├── termstats.png / termstats-themes.png       # README images, rendered from --demo
└── pyproject.toml    # metadata + [project.scripts] termstats = "termstats.cli:main"
```

`cli.py` is one flat module (collectors return `(text, *values)` tuples that `render_dashboard()`
composes into rich `Panel`s / `Layout`s). **It names tokens and never a colour or a drawing
character** — `tests/test_dod.py` reads its source and refuses any `#rrggbb` or any character
from `theme.GLYPH_PROBE`. If you need a new glyph or colour, add it to `theme.py` first.

## Version bumps

The version lives in **three** places and all must move together:

- `pyproject.toml` → `version = "X.Y.Z"`
- `termstats/__init__.py` → `__version__ = "X.Y.Z"`
- `native/Cargo.toml` → `version = "X.Y.Z"` (`test_native` is red otherwise; then `cargo build` so `Cargo.lock` follows)

Then: CHANGELOG entry (top released heading must equal the version), README `# -> termstats X.Y.Z`
line, the two versioned wheel URLs + `TERMSTATS_VERSION=vX.Y.Z` in the README's Installation section, `python tools/badges.py` (the committed `version.json` must match — `test_badges` is red
otherwise), `git tag vX.Y.Z`. The three headline README badges are **generated JSON**, never
typed; the test count on the badge comes from `pytest --collect-only`.

## Local install / running

```bash
pipx install --editable .    # dev: edits take effect immediately, no reinstall
termstats                    # live (default in a terminal), Ctrl+C exits 0
termstats --once             # snapshot; automatic when stdout is not a tty
termstats --demo             # scripted machine — screenshots, trying themes
termstats --theme nord --no-border --compact
```

Installed on this Mac via `pipx install --editable /Users/martin/claude/termstats`
→ `~/.local/bin/termstats`; the shell alias **`ts`** (`~/.zshrc`) runs it. ⚠️ Because it is
**editable**, moving or deleting this checkout breaks the installed command.
`python3 -m termstats` with the *system* Python fails (`No module named 'psutil'`) — expected.

## Testing

```bash
~/.local/pipx/venvs/termstats/bin/pytest -q      # the venv the command itself uses
```

pytest is injected into the pipx venv (`pipx inject termstats pytest`), so the suite runs against
the same resolved dependency set as the command — the point, given that two past bugs were a
dependency resolve and an argument parser.

`tests/conftest.py` carries the one fixture everything depends on: **`clean_module_state` is
autouse** and resets the four history deques, the steal globals, `sample_interval`, the
glyph level, the theme, `SMOOTHING`, `LIVE`, the frame mode (`set_frame`), the demo source
(`set_demo(None)`), the resize event, the smoother, the peak tracker, the net unit hysteresis
and the disk/net rate attributes. Rate state survives between calls by design; without the
reset a collector test passes or fails depending on what ran before it.

⚠️ **Assert a COLOUR, never an escape sequence.** rich caches a Style's rendered bytes on
the instance, so whichever console rendered that style first in the session decides the form
— a 256-colour console earlier in the suite leaves `\x1b[38;5;242m` where a truecolor one
would have written `\x1b[38;2;108;108;108m`, and a pin matching the literal then passes or
fails by TERM and test ORDER. Two pins did exactly that and went red in CI on all four cells
while staying green locally (my shell exports `COLORTERM`). Render to segments and compare
`seg.style.color.get_truecolor()`; the triplet is the same whichever depth was used.

⚠️ **A mutation batch needs a timeout, a cache purge and a `git` check.** Three ways a probe
has already gone wrong in this repo: a mutation that removes a loop's exit condition makes
pytest run FOREVER (use `subprocess.run(..., timeout=90)`, and bound the fake `Live` in the
test so a broken break fails fast); a mutation of the SAME LENGTH written in the same second
leaves Python's `.pyc` valid, so the interpreter keeps executing the mutant after the source
is restored (`PYTHONDONTWRITEBYTECODE=1`, and `find . -name __pycache__ -prune -exec rm -rf
{} +` afterwards); and a run that dies mid-batch leaves the mutant in the working tree — so
after every batch, check `git diff` rather than trusting the harness's own checksum.

⚠️ **Mutation-test every new pin.** Every stage of the S1–S10 programme ran 7–13 mutations
against its new tests (border in accent, unit in ramp tone, chrome() ignoring --no-border,
budget forgetting the footer, hasattr guard removed, seed ignored, …) and watched each go red.
Several pins were grün-blind on the first try and had to be rewritten: a "rows on screen"
count that also matched chart ticks, a gutter check that a too-narrow body also satisfied, a
compact check that a right-aligned label always passed, a relayout check that could not tell
"render now" from "render after the wait". **A test you have not watched fail is not a guarantee.**

⚠️ **The fixture PINS the capabilities** (`cli.CAPS = Capabilities("truecolor", "braille",
False)` + `set_theme("default", color="truecolor")`), it does not detect them. The first CI
run of 0.4.0 went red in all four cells because `set_theme("default")` took the colour level
`detect()` found at import — 256/16 on a runner without `COLORTERM` — and `ramp()` returned
`color(242)` / `cyan` where the pins expected hex. The same suite was green on the Mac, whose
shell exports `COLORTERM`. Reproduce locally with `env -u COLORTERM TERM=dumb pytest`; the
suite must now pass under `TERM=dumb`, `TERM=xterm`, `TERM=xterm-256color` and `NO_COLOR=1`.
Any test that reads the real environment (`detect_capabilities()`, `_color_from_env()`)
sets `TERM` itself via `monkeypatch.setenv` — and since 0.4.1 a test that pins a silent
environment to 16 colours must also pin the platform (`monkeypatch.setattr(T,
"_windows_build", lambda: None)`): on the Windows runner `detect()` consults the real build
and a silent environment IS truecolor there. Reproduce locally with a one-file pytest
plugin that fakes `sys.getwindowsversion`. Two more CI-only lessons: **rich honours
`NO_COLOR` and `legacy_windows` from the real environment even on a Console built with
`color_system="truecolor"`** — a test Console that wants colour passes `force_terminal=True,
no_color=False, legacy_windows=False` (on a Windows pipe rich otherwise renders through the
win32 API and swaps `╭` for `┌`); and how much slack the `--no-border` sweep may leave at
the bottom is a property of the MACHINE (cores, mounts, swap), not of the frame mode — a
4-core Linux runner drops the disk section at 60×20 and leaves five rows, so the sweep pins
"no blank line inside the picture", not a row count.

Traps hit while writing these (all real): `f"p{i}" in output` matched `p2` inside `p29` — count
rows; an anchor string whose indentation did not match "proved" nothing; `KeyboardInterrupt`
escaping a test aborts pytest with rc 2 and no `FAILED` line — convert it to `pytest.fail`;
a bare `io.StringIO()` has no `encoding` and reads as "cannot draw" in `theme.detect()`; and
**rich caches a Style's rendered escape string on the instance** (`Style._ansi`) while
`Style.parse` hands out the same instance for the same text — one process never switches
colour systems, but the suite does, so `test_dod.fresh_styles()` clears the lru caches, and
three subprocess tests check the real thing (`FORCE_COLOR=1` stands in for the tty; skipped
on Windows, where rich renders a pipe in legacy mode through the win32 API and no ANSI
reaches the parent).

CI (`.github/workflows/tests.yml`) runs Linux/macOS/Windows plus Python 3.9 and prints the
resolved psutil/rich versions — a fresh resolve is how the plotext 6.0.0 break arrived in 1.1.x.

Manual checks the suite deliberately leaves out:

```bash
termstats --version && termstats --help && termstats --list-themes
COLUMNS=100 LINES=30 termstats --demo --once           # every panel, full charts, no tty needed
```

Driving live mode under a pty (resize + Ctrl+C) is scripted in the session scratchpad pattern:
`pty.fork()`, `TIOCSWINSZ`, **keep draining the master fd while waiting** — a full pty buffer
blocks the child in `write()` during rich's screen teardown and looks like Ctrl+C is ignored.
Never measure widths from a pty capture (`screen=True` repositions the cursor; rows concatenate).
Two shell traps: zsh does not word-split unquoted parameters, and `wait %1` returns 127
non-interactively — drive multi-step process tests from Python.

## Design tokens and themes (S1–S2)

- `theme.py` owns: `GLYPH_SETS` (braille/block/ascii, each a `GlyphSet` NamedTuple incl.
  `rule` and `copyright`), `GLYPH_PROBE` (every non-ASCII glyph the dashboard can draw — **add
  any new glyph here**, `test_dashboard` collects drawn characters and requires them in it),
  `Capabilities` + `detect()` (`NO_COLOR` > `TERM=dumb` > `COLORTERM` > `TERM`; glyphs via
  `TERMSTATS_GLYPHS` / `TERM=dumb` / stream encoding probe; `TERMSTATS_NERD_FONT`), spacing
  constants (`LABEL_W`, `VALUE_W`, `RATE_W`, `SPARK_W`, `PEAK_WINDOW`, `SMOOTH_ALPHA`,
  `CHART_*`, `PROC_MIN_H`, `PANEL_*`/`COMPACT_*`/`RULE_*` chrome), fixed-width formatters
  (`fmt_pct` 6 cells, `fmt_gb` 6, `fmt_rate` 8, `fmt_uptime` 8, …), OKLab (`rgb_to_oklab`,
  `oklab_to_rgb_in_gamut` by chroma bisection, `Ramp`, `dim_hex`, `BandedRamp`, `bands()`),
  `contrast_ratio()` (WCAG), and `THEMES`.
- A `Theme` is: `stops` (4–5 OKLab-interpolated stops), text/soft/dim/muted/faint, `track`
  (the empty part of a meter — between bg and dim), `border` (ONE frame tone), `accent`
  (panel titles), wordmark colours, `bg` (what the contrast tests measure against), `bands16`.
- Every theme must stay **monotone in lightness** (a test checks; viridis is exempt as a fixed
  scientific map) and survive **256/16 quantisation** without folding bands. Contrast floors in
  `test_dod.py` come from the measured table of all six themes: text/soft/accent ≥ 4.5, dim ≥ 3,
  muted ≥ 2.2, faint ≥ 1.5, border ≥ 1.5, track ≥ 1.2, **ramp t < 0.4 ≥ 2.0, t ≥ 0.4 ≥ 3.0** —
  the ramp colours the value digits, so its idle end must read as text (nord's `#4c566a` and
  viridis' `#440154` failed that at 1.69 / 1.19 and were raised to `#616e88` / `#414487`).
- Red is darker than yellow at usable sRGB chroma; the warm stops were lowered so "hot" still
  rises in lightness. Ramp lookups are cached on millionths (thousandths shifted channels ±1).

## Layout, stability, chrome (S3, S6, S7)

- `render_dashboard(width, height)` budgets **`body_h = th - 2`** (header + footer are fixed
  rows), decides `chrome()` → `(rows, cols)` per panel in ONE place (`PANEL_CHROME`,
  `--compact` = border only, `--no-border` = a title `Rule` + one gutter column per side —
  without the gutter two columns of meters run into each other), computes the CPU panel
  height **exactly** from `cpu_section_rows()` (a packed 2-column panel used one row fewer
  than the cap), `proc_min = ch + 3`, drops sections from the bottom, gives the last section
  `ratio=1`, then appends the footer.
- ⚠️ In the narrow stack `core_rows` derives from `cpu_wanted`, in the wide row from `top_h`.
  Deriving from `top_h` in both cases (the 0.1.0–0.3.0 code) laid the cores out for the whole
  stack's height and the Layout **cropped** the panel — at 60×20 `cpu8`, `cpu9`, `TOTAL` were
  missing. Every geometry sweep now pins `TOTAL`.
- In `--no-border` mode the budget's slack is visible: it may sit at the bottom of the body
  above the footer (≤ 3 rows), never inside the picture; chart plot rows are exempt from the
  "no blank line" invariant (a curve that does not reach the top leaves the row empty).
- Nothing may change width on a value change: fixed-width formats, header fields fixed, tail
  tiers by width alone (sparkline centred + clock / clock / none), net unit hysteresis
  (KB→MB→GB), stable process sort `(-cpu, pid)`. `test_stability` runs a 20-frame stormy
  sweep with 2 warm-up frames (frame 1 is "collecting").
- Value digits bold in the ramp tone, the **unit in its own dim span** (`meter(unit_w=…)`, the
  chart subtitle the same) — tests that match value text must match the digits, not `"32.0%"`.
- Footer: `Ctrl+C to exit` (LIVE only) + `© <year> Martin Pfeffer | celox.io`, year via
  `_current_year()` (patchable). The old `(bottled 🍻 …)` header branding is gone since 0.1.0;
  the brand test pins `TERMSTATS` + version in the header.

## Meters, peaks, charts (S4–S5)

- `bar()` = gradient cells + eighth partials + dimmed secondary (cache) + **peak hairline**
  (`GLYPHS.peak`) at `PeakTracker`'s 30-sample high-water mark, drawn only if `peak_cell >
  filled`. Live mode eases the *fill* (`Smoother`, EMA, `SMOOTHING` True only in `run_live`);
  numbers and the hairline are always raw. Snapshot mode never smooths.
- Charts: `_render_chart` → `_dot_chart` (0.8.0, own rasteriser - see "Resource use"), fixed-width
  `fmt_axis` ticks, `axis_w` passed per chart (`AXIS_W_PCT` / `AXIS_W_RATE` — deriving it from
  the value range made the rate chart jump), vertical gradient via `_vertical_gradient`
  (matches spans by the fill's hex, so chart cells must carry `Style(color=hex)` objects, not
  style strings), `_collecting()` skeleton (`⠒⠒⠒…` + `collecting · 2 samples needed`,
  height-aware). The ASCII chart fades by row too.

## Lifecycle (S8)

- `run_live`: cursor hidden **before** the priming pause, whole session in
  `try/except KeyboardInterrupt/finally` (Ctrl+C in the first 0.5 s used to print a traceback),
  `finally` restores cursor + the previous `SIGWINCH` handler. rich's `Live(screen=True)`
  restores the alternate screen itself. Ctrl+C → exit 0; interrupted `--once` → exit 130.
- Resize: `_on_resize` sets `_resized` (Event); `_sleep_until(deadline)` sleeps in
  `RESIZE_SLICE_S = 0.1` slices and returns True when set; the loop then relayouts at once and
  **resyncs the cadence from that frame** (`next_tick = monotonic()`), rather than rendering an
  extra frame on the old grid. `hasattr(signal, "SIGWINCH")` guard for Windows.
- The timing harness (`test_timing.live_harness`) charges `RENDER_COST` **per render** and
  interrupts at the sixth render so every recorded (sliced) wait is whole; `per_frame()` adds
  the slices back up.

## --demo (S9)

`demo.DemoSource(seed, interval)` carries the psutil surface `cli.py` uses (`test_demo`
extracts every `psutil.<name>` from the source and requires it), advances one frame per
`cpu_percent(percpu=True)`, and has **its own clock** (`now()`); `cli._now()` returns it in
demo mode so the rate collectors and uptime are wall-clock independent — `_prefill_history()`
plays 60 frames in a tight loop before the first visible one. Story period 150: burst 22–42,
spike 46–74, disk fills, processes react; the first visible frame (63) lands on the spike.
`set_demo(source)` rebinds the module-level `psutil`. A **DEMO** badge sits in the header's
fixed fields. Snapshots set the demo interval to 1 s (the chart title says `last 60s`).

## Microphone modes (0.5.0)

`-eq` / `--equalizer`, `-bpm`, `-db`, plus `-d/--device NAME` and `--list-devices`. Three files:

- **`termstats/audio.py`** — pure DSP, numpy only, no I/O, no rich. `dbfs()` (RMS, clamped to
  `DB_FLOOR = -80`; a quiet room on the MacBook mic measured median −67 / p90 −63 — at the
  earlier −60 floor the level meter sat pinned in a quiet room), `Spectrum` (28 log bands
  40 Hz–16 kHz from a ROLLING 4096-sample Hann window hopped by one 1024 block — a 1024-point
  FFT has 43 Hz bins and bands below 200 Hz would share one; peak bin per band in dB; a 60 dB
  window under a slow GLOBAL ceiling so quiet and loud both fill the panel while bands keep
  their proportions; attack .55 / release .18; peak hold 6 blocks then −0.012/block),
  `BpmAnalyzer` (the inspector-rust/disco estimator: kick band 30–110 Hz, onset = energy >
  1.4× 3 s average AND > peak of a lagged window ×1.04 [SuperFlux], 0.30 s refractory, IOI
  median folded into 60–200, octave snap, 4 s display mean; **stale = no ONSET for 4 s once
  the window thinned** — counting from the last estimate kept a stopped track's tempo on
  screen 8 s+), `Analyzer` (one `feed(block, now)` per block; `music` = smoothed dB > −45
  gates onsets; db/bpm histories as deques; ONE FFT serves bands and kick band), `DemoAudio`
  (deterministic synth: kick 55 Hz decaying sine on the beat, off-beat hi-hat noise, two-bar
  bass, pad, room noise, tanh soft clip; own clock `now()`).
- **`termstats/capture.py`** — `MicSource(device)` (mono float32, `audio.BLOCK`, the DEVICE's
  own sample rate, callback errors swallowed — the PortAudio thread must never die),
  `resolve_device` (case-insensitive substring, else the system default input),
  `list_devices`, `AudioUnavailable` with three actionable messages (no numpy/sounddevice →
  the install line; PortAudio missing → `apt install libportaudio2`; no match → the inputs).
  sounddevice is imported lazily; the Linux wheel does not bundle PortAudio.
- **`cli.py`** — `render_audio(mode, an, now, w, h)` (header with badge via
  `header_line(width, badge=)`, ONE `_panel`, footer, in a `Layout`), `eq_body` (columns =
  `eq_columns(width, bands)`: 2 cells + 1 gap, bands FOLDED into fewer columns when narrow so
  the range stays 40 Hz–16 kHz; top cell from `GLYPHS.spark` eighths, `GLYPHS.vpeak` marker
  only when the peak cell is above the bar; frequency axis via band edges), `db_body`
  (`meter()` with `peak_of("audio.db")`, `_audio_chart` from `db_history` when ≥ 6 rows are
  left), `bpm_body` (`---` before a tempo, `GLYPHS.beat_on` for `BEAT_LIT_S` = 120 ms after an
  onset), `audio_hud` shared by all three, `run_audio(mode, interval, source, once)` — push
  (mic thread + lock) or pull (`DemoAudio.read` pumped `interval` seconds per frame after an
  8 s prefill), `AUDIO_INTERVAL` = 0.05, `--once`/pipe = listen 1.5 s and print one frame.

Tests pin the DSP with phase-CONTINUOUS tones (`Tone` in `test_audio.py`): restarting the
phase every block puts a click at each boundary — broadband energy that lit every band and
hid the tone, which looked like a resolution bug and was the test's fault. The audio suites
`importorskip("numpy")`; CI installs `.[dev]`, which carries numpy and sounddevice.
Live-checked: pty run of `--demo -eq` (98 frames/3 s, alt screen once, exit 0 on Ctrl+C), real
mic `-db --once` and `-bpm --once --device MacBook`, the wrong-device message.

## Motion (0.6.0)

`termstats/motion.py` sits between the analyzer (one set of numbers per audio block, ~43/s)
and the screen (30 frames/s). Everything it hands the renderer is a function of ELAPSED TIME,
never of the frame count: bars ease with `ATTACK_TAU` 0.02 / `RELEASE_TAU` 0.12 s, a trail
falls under `TRAIL_G` and never sinks below the bar, peaks hold `PEAK_HOLD_S` 0.4 then fall
under `PEAK_G`, the meter has VU ballistics (0.03 up / 0.35 down), `beat_env` is an impulse
decaying with `BEAT_TAU` 0.25 s and snapped to 0 below `ENV_FLOOR` (an e^-8 tail is a
different colour from 0.75 - the "cool" tone was never exact until that snap), `phase` is
`(now - last_beat) / period % 1`. `MAX_DT` clamps a frame gap to 0.25 s (suspended laptop).
numpy-free on purpose: the floor comes in as a parameter, `DEFAULT_DB_FLOOR` is pinned equal
to `audio.DB_FLOOR`.

In cli.py: `View` is what a screen draws from; `_audio_view(an, now)` returns the motion
layer's eased quantities when `SMOOTHING` is on and the analyzer's raw numbers otherwise, and
`render_audio` computes it ONCE per frame and hands it to hud and body. Trails are drawn in
`GLYPHS.bar_secondary` (DIM) above the bar, the metronome head is `GLYPHS.metro_head`
(`◆`/`>`), the beat dot goes hot → warm → rest by envelope (`beat_dot`), `tempo_tone` is
`ramp(0.75 + 0.25·env)`. **`AUDIO_INTERVAL` is 1/30** and the audio `Live` runs with
`auto_refresh=False` - with rich's refresh thread on as well, a pty counted ~50 paints/s at 30
planned: every frame painted about twice.

⚠️ **plotext cost ~37 ms per chart** (measured; bucketing is 0.4 ms) - more than a whole
33 ms frame. The level screen ran at ~10 fps because it paid that every frame (87 ms median).
(Since 0.8.0 a chart costs ~1 ms; the worker machinery below stayed - it is correct and
rebuilding thirty times a second would show nothing two rebuilds do not.)
Live, `_cached_chart` builds the first chart synchronously and every later one on a worker
thread every `CHART_REFRESH_S` = 0.5 s (`_build_chart_later`); the frame draws the last
finished one. ⚠️ The worker must never touch the analyzer: the audio thread appends to
`db_history` and a deque mutated during iteration raises - `db_body` takes `level_history(an)`
as a finished list ON THE RENDER THREAD and the lambda closes over that (a pin checks the
thread `level_history` runs on). `wait_for_chart_workers()` joins them at session end and in
tests. Snapshot: synchronous build every render, nothing eased, two renders identical.

⚠️ Testing the motion layer: step frames REALISTICALLY (1/30 s). A test that jumps the clock
1.7 s in one `render_audio` hits the `MAX_DT` clamp and sees a half-faded envelope - two pins
did that and failed on the fade they meant to prove; `advance()` in test_audio_motion.py
renders every frame in between. The screenshot tool renders the audio views as LIVE frames
(`SMOOTHING = LIVE = True`, 12 frames of music first), so the pictures show trail, metronome
and the live footer; a pin requires both glyphs in the SVGs.

## Level and tempo together (0.7.0)

`-x` / `--x` / `--mix` and the `x` key: mode `"mix"`, badge `DB+BPM` (`audio_badge()` - the
one badge that is not the mode's name upper-cased), panel `level & tempo`. `db_body` and
`bpm_body` were split into `_level_block` / `_tempo_block` (the rows under the HUD: number,
meters) and `_level_chart` / `_tempo_chart`, and are composed from them unchanged; `mix_body`
composes the same blocks twice over. Wide (`mix_columns(width)` - two columns of
`MIX_MIN_COLUMN_W` = 40 plus `MIX_GAP` = 4, i.e. from 84 inner cells / about 90 columns): a
`Table.grid` with two fixed-width columns, each block under `_column_heading` (the tempo's
carries the beat dot), NO hud. **The heads are padded to equal height BEFORE the two meter
rows** - live, the metronome makes the tempo head one row taller, and padding at the end
would have put the level meter beside a blank and the extremes beside the confidence. Charts
are asked for with the same height and start on the same row. Narrow: `_mix_stacked` - hud,
level block, tempo block, both big only from `MIX_STACK_BIG_ROWS` = 23 body rows (never one
big and one small), level chart with what is left, tempo chart too when two fit
(`2 * AUDIO_CHART_MIN_H + 2`), and below `MIX_STACK_GAP_ROWS` = 9 the breathing lines go
before the kick band does (80×11 still shows every number). Chart cache keys carry the
width, so the column charts never collide with the single screens' cache entries.
⚠️ `-x` used to be the canonical *unknown* option in `test_args.py`; it is `-z` now. A test that
runs `main()` with `-x` and no `run_audio` patch opens the microphone and hangs the suite -
that is how it was found (the full run stalled with no output, because pytest's dots were
block-buffered into the pipe; running file by file under a timeout located it in seconds).
Pins: `tests/test_mix.py` (41).

## Resource use (0.8.0)

User report 2026-11-14: a bare `termstats` in iTerm2 took ~11 % of a core. Measured first
(cProfile + `time.process_time()` per part + a 20 s pty run with `RUSAGE_CHILDREN`), then
fixed in cost order. 140×42, ~700 processes, 0.5 s: **14.7 % → 5.4 % of a core, 73 → 21 ms
per frame, 145 → 74 KB/s to the terminal, 45 → 36 MB RSS**. The README section "Resource
use" carries the table; keep it honest if any of this changes.

- **Charts: plotext is gone.** It needed 20-50 ms per chart (line interpolation into ~11 000
  points + dot-by-dot fill) - more than the rest of the frame. `_dot_chart` rasterises one
  pass over the dot columns: `_dot_heights` (linear interpolation, clamp), fill = floor..y,
  line = y joined vertically to the previous column, `masks`/`owner` per cell (a LINE's
  colour wins over the fill's), glyphs from **`theme.CHART_CELLS`** (`braille` 2x4,
  `hd` 2x2 quadrants - cli.py still names no glyph; the quadrants are in `GLYPH_PROBE`).
  An empty cell is a space, never U+2800. `_time_axis` puts `now` at the right edge, the
  window start at the left, and DROPS a label that would touch its neighbour.
  ⚠️ `_CHART_STYLES` caches one `Style` per colour and **`set_theme` clears it** - rich caches
  the rendered escape on the Style instance, so without the clear a 256-colour render after a
  truecolor one emitted `38;2;` (test_dod caught it; one process never switches, the suite does).
- **Process table: two phases.** `_scan_processes` asks `process_iter(['pid','cpu_percent'])`
  only; `_proc_details` reads name/memory for the rows drawn (`as_dict`), skipping a process
  that vanished since the scan. ⚠️ Test fakes whose `.info` already carries `name` never have
  `as_dict` called - that is how the old `FakeProc` stubs keep working; `RealisticProc` in
  `tests/test_resources.py` is the fake that behaves like psutil.
- **`_live_cached(key, ttl, read)`**: process table 1 s (`PROC_SCAN_S`, with 50 ms slack so
  `-i 1` still scans every frame), partitions 5 s, connection count 2 s. **Only when `LIVE`
  and not `DEMO`** - snapshots, the demo, the screenshot tool and nearly every test always
  read. `conftest` clears `_live_cache`.
- **`Live(auto_refresh=False)` for the dashboard too** - the 0.6.0 audio lesson had never been
  applied here: 3.9 paints/s at 2 planned.

What is left: rich layout + styling ~11 ms/frame (1300+ `Text.render` calls; fewer, bigger
Texts would be the next lever, at the price of the layout code), one syscall per process per
second (~9 ms), full repaint every frame (rich has no diffing). ⚠️ Measuring traps: profile
with `process_time`, not wall time (this Mac often runs at load 80+); cProfile inflates psutil
loops ~8x, so rank with it and measure with plain timers; the pty harness must count
start-up in (0.35 s of the 20 s run).

**0.9.2 - pictures re-rendered, and what they showed:** all 18 README pictures were rendered
again (`tools/screenshots.py` → `python3 -m http.server` → Playwright element screenshots,
`scale: 'css'`; same pixel sizes as before). Comparing the new hero with the old one found a
regression of the 0.8.0 rasteriser: a LINE over a filled area kept the area's dots in its
cells and coloured them like the line - the tx line became rows of solid yellow blocks.
A cell a line crosses now shows the line's dots only (`lined[]` in `_dot_chart`, the same in
`native/src/ui.rs`). **Lesson: after replacing a renderer, look at the rendered picture
beside the old one** - the tests pinned "the line's colour is there", which was true.

## The native core (0.9.0)

User, right after 0.8.0: "can another technology go further than Python? check exactly,
research, deliver the maximum". Measured before building: a C loop over `proc_pidinfo` scans
the process table in 0.5 ms where psutil needs 8.9; rich's layout was 11 of the remaining
21 ms. So: **`native/` = `termstats-native`, Rust, one dependency (`libc`)**. 0.35 % of a core
and 7 MB at 140×42 against 5.4 % / 36 MB; ~0.7 ms CPU per frame; ~9 KB/s to the terminal.

- `src/sys/{macos,linux}.rs` - collectors. macOS: `host_processor_info`, `host_statistics64`,
  `vm.swapusage`, `getfsstat`, `NET_RT_IFLIST2`, IOKit for disk throughput (`extern "C"`,
  CFString keys made once), `proc_listallpids` + `proc_pidinfo(PROC_PIDTASKINFO)`; names via
  `proc_pidpath` for DRAWN rows only. Linux: `/proc/{stat,meminfo,mounts,net/dev,diskstats}`,
  `/proc/<pid>/stat`. Same arithmetic as psutil so both dashboards agree to the digit.
  ⚠️ **APFS: "blocks minus free blocks" is the same for every volume of a container** - an
  empty volume read 97 % full; the per-volume figure is `getattrlist(ATTR_VOL_SPACEUSED)`
  (what psutil does on macOS too). ⚠️ `pti_total_user/system` are mach ticks: multiply by
  the timebase (125/3 on Apple silicon). ⚠️ Linux pids have seven digits (pid column widens).
- `src/screen.rs` - `Screen` (cells) and `Painter`: `diff()` writes only changed runs (runs
  closer than 4 cells are joined), one write, inside `CSI ?2026 h/l`; `lines()` for snapshots.
- `src/ui.rs` - `State` (samples, histories, eased fills, peaks) and the layout: a PORT of
  `render_dashboard()`. `tests/test_native.py` compares 23 constants between the two
  programs and requires `themes.rs` to be exactly what the generator prints.
  One deliberate difference: `core_columns` knows the width and the cores are never laid
  out for more rows than the panel got - `TOTAL` is never cropped (Python crops below 80×24).
- `src/main.rs` - args (same spellings), cbreak + alternate screen, `poll()` until the next
  tick (signals WITHOUT `SA_RESTART`, so SIGWINCH/SIGINT interrupt it), panic hook that
  restores the terminal (release builds abort on panic - no destructor runs).
- Hand-over: `cli.native_core()` / `hand_over_to_native()` in `main()`'s view loop -
  `os.execv`, only for the live dashboard, never for demo / block+ascii glyphs / 16 colours /
  nerd titles / no tty / Windows. The native core gets `--python <termstats>` and, after
  `--`, the device args; `b`/`d`/`x` exec Python again. ⚠️ **`conftest` sets
  `TERMSTATS_NATIVE=0` for every test** - with the core installed, a test that reaches the
  live loop would replace pytest with it.
- Build/install here: `cd native && cargo install --path . --force` → `~/.cargo/bin/termstats-native`
  (installed on this Mac since 2026-11-14, so `termstats`/`ts` hand over). Linux static:
  `rustup target add aarch64-unknown-linux-musl` + `RUSTFLAGS="-C linker=rust-lld -C
  link-self-contained=yes" cargo build --release --target …` - no cross gcc needed; the
  aarch64 binary was run once on raspi5 (`--once`, `--bench`) and removed again.
- Verification harnesses (session scratchpad pattern): a pty runner that sets `TIOCSWINSZ`,
  drains the master, reads `RUSAGE_CHILDREN`; a key script (q / Esc / Ctrl+C / arrow key must
  NOT quit / x with a fake `--python` / resize). `termstats-native --bench` prints the
  per-part costs. ⚠️ zsh: `echo ======` is an error (`=word` expansion) - quote it.
- Mutation batch (32, both programs): 27 caught at once, 5 blind and each for a different
  reason worth remembering - an EQUIVALENT mutant (the off-switch list is only reachable when
  a file is literally named "0": the pin now creates one), a mutant that only cost
  efficiency (the run joiner: now a cursor-move count is pinned), a pin that measured the
  wrong column (names stayed aligned while the pid touched them), a hysteresis test that
  never approached the threshold from below, and a merge test whose new pid sat at the END
  of the list where no neighbour could lend it a past.
- Not ported, on purpose: connection count, `--demo`, audio, ASCII/block glyphs, Windows.
  ⚠️ `mac-screen-agent`'s "Last" view calls the PYTHON `render_dashboard` (another session
  maintains that) - `--size`/`--samples` exist so a service can ask the native core for a
  frame instead.

## Audio in the native core (desktop-core branch, ABI 2)

The equalizer, level and tempo screens exist in the core too, for the wallpaper app that
links it: the app captures the microphone and feeds samples in, the core analyses and draws
them into the same cell grid as the dashboard. A PORT of the Python originals, which stay the
specification - `audio.py`, `motion.py` and the audio bodies of `cli.py`.

- `native/src/audio/` - `fft.rs` (iterative radix-2, magnitudes of bins 0..=n/2, checked
  against a naive DFT), `spectrum.rs` (rolling 4096 window, symmetric Hann, 28 log bands with
  numpy's exact `logspace` edges, global ceiling, peak hold), `bpm.rs` (the onset + IOI-median
  estimator, stale counted from the last ONSET), `mod.rs` (`Analyzer::feed(block, rate, now)`:
  any block length, re-chunked to 1024 with the remainder carried; each block stamped with the
  time its last sample arrived, so blocks drained in one call get increasing times ending at
  or before `now`; a new rate starts afresh; NaN samples become 0; rates outside
  4000...768000 Hz are ignored). `DemoAudio` is the synth for tests and the bench.
- **Per-block constants are scaled to the real rate** (`Scale`, k = block duration / 1024 at
  44.1 kHz): rates `1-(1-c)^k`, decays `d^k`, block counts `n/k`, steps `s*k`. Identity at
  44.1 kHz, where `at_44_1_khz_the_numbers_are_pythons` holds db, smoothing, tempo, beats,
  confidence, kick band and all 28 bands to Python's printed numbers. Python itself does NOT
  scale (at 48 kHz it runs ~9 % faster); the time-based tempo constants need no scaling.
  ⚠️ The SuperFlux lag window (SF_LAG/SF_WIN) IS a block count and is scaled too (fix
  round 1: at 96 kHz it had shrunk to half its time span); pinned at 22.05/48/96 kHz.
- **The FFT runs only while `Views::EQ` is on.** Without it the kick band (what the tempo
  needs) is measured by Goertzel on the bass bins - the same magnitudes. ⚠️ One Goertzel
  chain per bin was SLOWER than the whole FFT (117 vs 52 µs); the bins now run in passes of
  16 side by side (25 µs). ⚠️ At low rates the kick band has 40+ bins - the first version
  capped them at 32 and kept stale magnitudes for the rest (pinned at 8 kHz).
- `native/src/motion.rs` - motion.py: eased bars, trails, peak hold with gravity, beat
  envelope snapped to 0 below ENV_FLOOR, VU meter, metronome phase, MAX_DT. Always on in the
  core (it is a live display); time only from `mono`.
- `native/src/audio_ui.rs` - every audio view is its own titled panel (`equalizer`,
  `level`, `tempo`): the equalizer on top stretches; level and tempo below, side by side when
  `mix_columns(body width)` holds two columns of MIX_MIN_COLUMN_W (no HUD there, the heads
  padded to equal height before the meters as in `mix_body`, the beat dot in the tempo
  title), stacked as two `db_body`/`bpm_body` panels otherwise; one view alone takes the
  region. Big digits only if the equalizer keeps EQ_MIN_ROWS. **The status line**
  (`●  BPM …  ·  dB  ·  conf`) is drawn at most ONCE: in the equalizer when it is on; else in
  the one level or tempo panel; with level AND tempo and no equalizer, nowhere (each shows
  its own number, the tempo title carries the beat dot) - pinned for all seven subsets.
  `ts_audio_state` 1/2 replaces every panel body with `microphone access is off` +
  `System Settings > Privacy > Microphone` or `no input device` and no bars; the level and
  tempo panels ALWAYS add `---` (big digits when they fit under the message, else one line,
  first when even that does not fit); the equalizer shows the message only. Never fed = the
  quiet state (`---`, the floor level), not an error.
- `BIG_FONT` (and its row/scale/gap constants, METRO_W) is GENERATED into `themes.rs` by
  `tools/gen_native_themes.py` - never edited by hand.
- `native/src/compose.rs` - header and footer stay the dashboard's. Audio only: the whole
  body. Both: from AUDIO_COLUMN_FROM = 190 columns a right column (40 %, 60...120), the
  dashboard drawn into a screen of the remaining width as if that were its terminal and
  copied in; narrower, full-width rows at the BOTTOM of the body (at most half), the
  dashboard's own budget giving up processes and charts first. The terminal program
  (`main.rs`) never sets audio bits and still calls `State::draw` directly.
- C interface, `TS_ABI 2`: `ts_feed_audio(core, mono, n, rate)` from ANY thread - locks a
  `Mutex` ring of 2 s, drops the oldest on overflow, a new rate clears it and RESERVES the
  two seconds (no later feed allocates); nothing else. The rate is stored as it survives
  `f32` - the one value the analyzer also sees, so a rate like 47999.99 is not a change on
  every draw. ⚠️ `ts_feed_audio` must not race `ts_free`: a documented contract (header
  note + prototype), the app stops and joins its audio feed first; no refcounting.
  `ts_draw` checks `core`/`out`/`mono` BEFORE it drains the ring.
  `ts_draw(core, w, h, mono, regions, out)` drains the ring on the drawing thread and
  analyses, then draws the asked-for regions (1 dashboard, 2 audio, 0 = both); a region not
  asked for keeps its cells from the previous frame; a size or options change draws both.
  `ts_audio_state(core, 0|1|2)`. ⚠️ Soundness: the drawing thread's part of `TsCore` lives in
  an `UnsafeCell<Inner>` and every function reaches the core through a SHARED reference -
  with `&mut TsCore` in `ts_draw`, the feed thread's `&core.feed` would alias it.
- `--bench` prints `audio block (1024, equalizer on/off)`; measured on this Mac (load ~40):
  **~52 µs with the FFT, ~25 µs without** - 43 blocks a second at 44.1 kHz is ~0.2 % of a
  core with the equalizer.
- Pins: `tests/test_native.py::test_the_audio_constants_agree_in_both_programs` (51
  constants plus the equalizer labels, read from the Rust sources); Rust tests in
  `audio/tests.rs`, `motion.rs`, `audio_ui/tests.rs`, `compose/tests.rs`, `ffi/tests.rs`.
  `cargo test --lib dump_frames -- --ignored --nocapture` prints a composed 200x60 and an
  audio-only 120x36 frame.
- Mutation batch (34): 25 caught at once; of the 9 blind, 8 were closed with new pins (peak hold,
  symmetric vs periodic Hann, a tempo dropped while beats still come - the stale rule is
  only visible when onsets get too FEW but not too OLD -, the SuperFlux gate - only a slow
  crescendo shows it -, the afterglow glyph, a lower part taller than its rect, a label past
  the edge, a rate that changes and changes back between two draws), 1 equivalent (the
  dashboard's x offset in the blit is always 0). ⚠️ The first rerun failed to COMPILE: the
  harness's `git checkout` of a mutated file took an uncommitted change along - commit
  before every batch (the old lesson, met again).
- Ported as it is (a Python quirk, listed rather than fixed): `eq_columns` subtracts the
  panel chrome from a width that is already the body width (fewer bars than fit).
- **Deliberate difference:** before the first block the level panel says
  `min  --   max  --`; Python prints its starting values `min 100.0 max 20.0`.

## History and recommendation (0.10.0)

User 2026-11-15: record the load as sparingly as possible and, after two weeks, recommend a
computer (focus Apple, plus hardware that runs Linux). Decided by question: background
service with autostart; program NAMES may be logged; three tiers from the data.

- **`native/src/record.rs`** - `termstats-native record [install|uninstall|status|purge]
  [--keep-days N]`. 5 s readings, process scan every 30 s, `Aggregate` → one `Minute` line,
  flushed five at a time (and on SIGTERM) to `~/.local/state/termstats/history/YYYY-MM-DD.tsv`
  (0600; `TERMSTATS_STATE_DIR` > `XDG_STATE_HOME`). Format `termstats-history v1`, 28
  tab-separated columns, header names the machine. Empty field = not reported, never 0.
  `Aggregate::watched(slept)` turns sleep into `gap_s` instead of idle. flock = one instance.
  Service: launchd agent `io.celox.termstats.recorder` / systemd user unit
  `termstats-recorder.service`. One-time notification after `READY_DAYS` = 14.
  **Demand** = used + (uncompressed − compressed), at least used + swap: what the machine
  wanted, not what it had.
- **Measured (ten minutes, this Mac): 0.024 % of a core, 6.2 MB.** The plan's 4 MB target was
  wrong: `termstats-native --version` alone has 5.5 MB RSS (dyld + system frameworks).
- **`native/src/recommend.rs`** - `profile()` (percentiles over the minutes) → `need()` per
  `Tier` (ram ×1.10/1.30/1.80, cpu target 80/60/40 %, ssd ×1.25/1.5/2.0 after 1/2/4 years of
  damped growth) → `pick()` = cheapest configuration that meets it; `text()` / `json()`.
  Load is converted through the score of the chip it was measured on (`current_chip`: the
  longest brand the machine's name contains, then the core count).
- **`catalog/hardware.json`** is the source; `tools/gen_native_catalog.py` writes
  `native/src/catalog.rs` (GENERATED; `tests/test_catalog.py` requires it current). Chips
  without scores and variants without a price are left out by the generator, not guessed.
  Apple: every Mac on apple.com/de on 2026-11-15 with each RAM/SSD step. Linux side:
  Framework, TUXEDO, ThinkPad, mini PCs; machines sold with Windows carry `os: "Linux"` plus
  `preinstalled`. ⚠️ Linux GPU scores are OpenCL, Apple's Metal. Refresh the catalogue with a
  release; the report warns when it is older than 120 days.
- Python: `termstats record …` / `termstats recommend …` are passed through before any
  parsing (`run_native_command`); `TERMSTATS_NATIVE=0` does NOT hide them (`native_binary`).
- Linux checked once on raspi5 (static aarch64, two minutes, files removed).
- Mutation batch (25): 4 blind at first - the tight storage factor (test only bounded the
  middle tier), an EQUIVALENT exact-brand branch (removed), "demand is the minute's highest"
  (never fed a falling value), and the gap check, which sat in the I/O loop (moved into
  `Aggregate::watched`). The loop's own call site has no unit test; the live run covers it.
- **Daily mail (2026-11-15, user request):** `examples/daily-report.example.py` (stdlib, Python
  3.9 - it runs under `/usr/bin/python3`). On this Mac the launchd agent
  `io.celox.termstats.daily-report` (08:00 + RunAtLoad, plist only local - it holds the
  recipient and the ssh target, which do not belong in this public repo) mails YESTERDAY via
  `ssh root@VPS msmtp -t`; marker `~/.local/state/termstats/daily-report.sent`, log
  `~/Library/Logs/termstats-daily-report.log`. No history for a day = no mail.
  The mail carries a PDF (charts as inline SVG, printed by headless Chrome with its own
  `--user-data-dir`; `--pdf out.pdf` writes it without sending). Look at it after changes:
  `gs -sDEVICE=png16m -r85 -sOutputFile=pg-%d.png` - the Read tool calls Chrome's PDF
  password-protected, and this Mac's `pdftoppm` is xpdf's (no `-png`).
  ⚠️ **Under launchd the PDF went missing (found 2026-11-22):** the agent ran with
  `ProcessType Background`, headless Chrome took minutes there and the mails went out without the
  attachment (18 KB instead of ~360 KB, msmtp log). Now `ProcessType Standard` in the local plist,
  `QUIET_BROWSER` flags (mock keychain etc.), `PDF_TIMEOUT_S` 300, and the log line says
  `with PDF (N KB)` / `WITHOUT PDF`. Test from launchd: `launchctl submit … -- env … --date <day>`.
- The recorder runs on this Mac since 2026-11-15 (`termstats record status`); the first real
  recommendation is due 2026-11-29.
- **Wished-for machine (2026-11-20, user request):** the daily mail opens with a verdict on ONE
  configuration named in `~/.config/termstats/candidate.json` (local, not in the repo: a purchase
  plan is personal; `TERMSTATS_REPORT_CANDIDATE` overrides, `TERMSTATS_CATALOG` points at another
  catalogue). Price and scores come from `catalog/hardware.json` - a configuration the catalogue
  does not list gives no verdict, never a guessed price. Match per area = 100 between "fits" and
  "with reserve", `have/fits` below, `1 - 0.5·(1 - reserve/have)` above; weights memory .35,
  processor .25, storage/graphics .20. Verdict: "nein" (below "just enough"), "eher nicht" (below
  "fits"), "ja" (with reserve, at most 10 % over the cheapest MacBook "with reserve"), "ja, mit
  Aufpreis" (with reserve, dearer: the extras are listed). Pins: `tests/test_daily_report_candidate.py`
  (13, five mutations caught). Which machine is configured stays local - it is a personal plan.
  **Several machines (2026-12-22, user request):** `{"budget_eur": …, "remote_from": …, "machines": [...]}`;
  a single object still works. `price_eur` = the user's own offer (all steps shift by the same
  amount, the catalogue price is named beside it), `display_eur` counts towards the budget only.
  `favourite()` = best match among "ja…" within the budget; a desktop counts as mobile only with
  `remote_from` (an existing laptop reaches it from the road). If the cheapest "with reserve"
  is the SAME machine, its price comes from the offer too - offer against list price contradicted itself.
- **Test and build times (2026-12-22, user request):** `examples/job_times.py record`, launchd agent
  `io.celox.termstats.jobs` (plist local, log `~/Library/Logs/termstats-jobs.log`), record in
  `~/.local/state/termstats/jobs/YYYY-MM-DD.tsv`; after editing the file
  `launchctl kickstart -k gui/$(id -u)/io.celox.termstats.jobs`. The daily report imports it for the
  section "Tests und Builds"; no record = no section. Pins: `tests/test_job_times.py`.
  Processor time comes from `proc_pid_rusage` v1 INCLUDING finished children (`ps -S` does nothing on
  macOS; vitest forks one process per test file, so the live tree alone showed 6 s instead of 1200 s).
  Gradle works in a daemon that is nobody's child - its time is split among the running Gradle clients.
  `factors()` gives a range on purpose: cautious = only computing gets faster, hopeful = while
  load > cores the whole wait scales with the multi-core score. Stuck runs (>= 5 min, < 0.05 cores)
  gain nothing. `speedup()` puts `here/there` as a factor at the top of mail, PDF and subject (2026-12-23,
  user request); ×7 from the 88 s control below is what the JAM costs, not what a machine gains.
  `esbuild --service=` is a helper, never a build (118 of 308 recorded runs, 0 s processor time).
  Swapping is not modelled. Control: a 12 s test took 88 s at load ~100, recorded 85 s.
- **Really waited + session times (2026-12-23, user request: runs while they are away are no waiting):**
  the recorder keeps `jobs/waited.json` (run under way AND `HIDIdleTime` < `PRESENT_S` 120 s, counted
  from 2026-12-23 on; the past cannot be reconstructed, `pmset -g log` only knows display on/off).
  `examples/agent_time.py` reads the Claude Code transcripts (stamps and kind of command, never
  content), days that are over are kept as sums in `<state dir>/agent/` (bump `VERSION` when `kind_of`
  changes). `sleep …; tail log` is its own kind `await`: 413 of 755 "other" minutes were that.
  Pins: `tests/test_agent_time.py`.
  **Corrected 2026-12-29 (user: "tests must weigh more than the report says"):** 23-29 Dec held 2176
  minutes of tests, really 4770. A background run ended for the reader with its call (~2800 min; for
  2719 of 2846 min the process recorder saw a test or build too, a weak check on days when something
  nearly always runs), ~270 min of `for … sleep 6` loops and ~680 min of own scripts sat in "other".
  Now: idle session + own background test = waiting (ends at the `<tool-use-id>` notification, at most
  `BACKGROUND_S`, never during a question to the user; servers and plain `sleep N` alarms are out),
  kind `check`, and `waited`/`there` by the clock (`there` = within `THERE_S` of a prompt with
  `origin.kind == "human"`). `waited.json` misses everybody who reads or watches for two minutes, so
  it is only the lower bound in the table; `clock_html()` heads mail and PDF.
- **Queue for tests and builds (2026-12-23, user request):** `examples/job_slots.py`, PreToolUse hook
  in `~/.claude/settings.json` (backup `settings.json.bak-20261223`), reached running sessions within
  a minute. State `~/.local/state/termstats/slots.json` + `.lock`, limits `~/.config/termstats/slots.json`
  (`"off": true` switches it off for all sessions at once). The slot is tied to the pid of the shell
  (`take $$`), not to an inherited lock - the Gradle daemon would have kept that for ever. A zombie
  answers `kill(pid, 0)`: `alive()` asks libproc too (`proc_pid_rusage` succeeds for zombies,
  `proc_pidinfo` does not). The hook returns `updatedInput` WITHOUT a permission decision. Checked
  against 20,799 commands from real transcripts (3 ms at most). Pins: `tests/test_job_slots.py`.

## Releases (0.9.1)

User 2026-11-14: "the newest release should be downloadable on GitHub; adjust the install
commands". Before that, releases were made by hand (`gh release create`, last one 0.7.0) and
carried no files; 0.8.0 and 0.9.0 were tags only.

- **`.github/workflows/release.yml`**: a pushed `v*` tag (or `workflow_dispatch` with a tag)
  builds `termstats-native` for `aarch64-apple-darwin`, `x86_64-apple-darwin`,
  `x86_64-unknown-linux-musl`, `aarch64-unknown-linux-musl` (the Linux ones static, linked
  with rust-lld - no cross gcc), the wheel + sdist (`python -m build`), runs what the runner
  can run, and publishes all of it with `install.sh` and `SHA256SUMS` (`gh release create`,
  or `upload --clobber` when the release exists). It refuses a tag that is not the version in
  `native/Cargo.toml` and builds `--locked` (so `Cargo.lock` must follow a bump: `cargo build`).
- **Asset names carry no version** (`termstats-native-<target>.tar.gz`) so
  `releases/latest/download/<name>` stays valid; the wheel cannot (pip needs the version in
  the file name), hence the two versioned wheel URLs in the README that a test pins.
- **`install.sh`** (POSIX sh, also a release asset): `target_for` maps `uname`, download +
  `SHA256SUMS` check, write-beside-and-rename into `~/.local/bin`. `TERMSTATS_RELEASE_URL`
  points it at a mirror - the tests use a `file://` directory with a fake binary.
  `TERMSTATS_INSTALL_LIB=1` lets a test source it without running `main`.
- `tools/release_notes.py X.Y.Z` = that version's CHANGELOG section = the release text.
- Pins: `tests/test_release.py` (the four targets agree in workflow, script and README; the
  script end to end incl. tampered archive / unlisted archive / missing release; wheel URLs
  carry the version; lockfile follows). 8 mutations, all caught.
- ⚠️ A browser download on macOS is quarantined and the binary is not notarised
  (`xattr -d com.apple.quarantine`); `curl` downloads are not affected. No Apple signing
  identity is used.

## Leaving a session (0.5.0)

`Esc` and `q` end a live session; `Ctrl+C` still does. `KeyWatcher` puts the terminal into
**cbreak** for the session (`_set_cbreak`/`_restore_tty`, restored in the same `finally` as
the cursor) and `_read_ready` polls without blocking - `select` on POSIX, `msvcrt.kbhit` on
Windows. `_sleep_until` checks it once per 0.1 s slice, sets `_quit` and returns True; both
loops then `break` instead of drawing one more frame. ⚠️ **Esc is the first byte of every
arrow and function key**, so `is_quit_key` treats a lone `\x1b` as quit and `\x1b[`/`\x1bO`
as a sequence - the whole burst arrives in one read, which is the only reason they can be
told apart. Inactive when stdin is not a terminal (`--live < /dev/null`, a pipe), and
`stop()` is idempotent.

## The headline number (0.5.0)

`-db` and `-bpm` draw their value five rows tall from `theme.BIG_FONT` (3x5 per glyph,
`#`/`.`, scaled `BIG_DIGIT_SCALE = 2` wide because a terminal cell is half as wide as it is
tall - unscaled it reads as a scratch). `cli.big_digits` paints it in `GLYPHS.bar_full`, so
cli.py still names no glyph and ASCII degrades with everything else. Three behaviours:
`shown_level`/`shown_tempo` ease through the existing `Smoother` (a lost tempo calls
`Smoother.forget`, so the next one appears rather than counting up from the stale value),
`readout()` holds the drawn value for `AUDIO_READOUT_S` = 0.2 s (20 fps is right for a bar
and a blur for a digit), and `tempo_tone` flares on every beat. **Nothing is eased or held
when `SMOOTHING` is off**, so a snapshot still prints exactly what was measured, and the HUD
carries the raw sample in every mode.

⚠️ **Two seams here are invisible to a text search**: the headline is glyphs, not a number,
and the chart is plotted. Both mutation probes came back green until they got pins of their
own (`test_the_headline_digits_are_the_shown_value`, `cli.level_history` + its pin).

## The level scale (0.5.0)

The screens show **dBFS + `audio.SPL_OFFSET` (100)**: a quiet room ~40, loud music ~80, the
range a phone app shows. Measured on this machine to choose it: a quiet room is around
-67 dBFS, music at a normal level around -20. It is an **estimate, not a calibration** - the
README says so, and the panel subtitle says "uncalibrated estimate". ⚠️ **Only the display is
shifted.** The analysis, `db_history`, the extremes and the -45 dBFS music gate stay in dBFS,
because a shifted value is not dBFS any more (the same rule disco-controller follows). The
conversion sits in `_shown_db` and `level_history`; the x-axis labels stay negative on
purpose - they are seconds ago, not levels, and the pin that forbids negative numbers
excludes them explicitly.

## Docs sync (0.4.2)

`tests/test_docs_sync.py` ties README, `--help` and CHANGELOG to the code: every `--long`
flag in the `_*_FLAGS` tuples has an Options-table row and a help line (and every table row
names a real flag); every `TERMSTATS_*` name in the source and every key `_color_from_env`
reads is in the README; every theme has a table row, a Features mention and a place on the
`--theme` help line; every README `<img>` exists on disk and every PNG under `docs/screenshots/`
plus the root is shown (orphans are red); the `## Contents` TOC lists every h2 and every link
resolves (GitHub slug rule: lowercase, drop punctuation, spaces to hyphens — "Naming &
history" is `naming--history`); the changelog's released headings carry ISO dates, are unique
and descending, `[Unreleased]` comes first and `###` sections use Keep a Changelog names (the
folded 1.1.x history's version sub-headings are allowed). Adding a flag, env var, theme,
heading or picture without its documentation is a red test, not a reader's discovery.

## Windows (0.4.1)

Windows was "supported" by CI and never looked at in PowerShell. Two things came out of it:

- **Windows Terminal exports neither `TERM` nor `COLORTERM`, only `WT_SESSION`**
  (microsoft/terminal#11057, still open). `_color_from_env` read the empty `TERM` as a
  16-colour terminal and `configure_console()` forced rich onto `standard` — every theme ran
  in 16 bands on a terminal that draws 24-bit colour, and rich alone would have detected it.
  `WT_SESSION` now ranks with `COLORTERM`; a completely silent environment on Windows (bare
  conhost) is decided by `_windows_build()` (`sys.getwindowsversion().build`, ≥ 15063 =
  Windows 10 1703 = truecolor). `NO_COLOR` and `TERM=dumb` still win. `detect()` passes the
  build in; `_color_from_env(env, windows_build=None)` stays a pure function for the tests.
- The Windows CI step runs under **Git Bash** (`defaults: run: shell: bash`). A second step
  under `pwsh` now redirects `termstats --once` to a file and requires the bar glyph back in
  UTF-8 — that proves `_ensure_console_encoding()` AND PowerShell 7.4's byte-preserving
  redirection in one go, and a redirected bare `termstats` must still print and exit.

Things that stay Windows-shaped and are documented, not worked around: PowerShell 5.1 and
7.0–7.3 decode native output through `[Console]::OutputEncoding` (OEM code page) and write
mojibake for braille/blocks (user fix: set it to UTF-8, or `TERMSTATS_GLYPHS=ascii`); the
classic conhost fonts have no braille (`TERMSTATS_GLYPHS=block`); no `SIGWINCH`, so a resize
lands with the next tick; `psutil.getloadavg()` is emulated there and reads `0.00` for its
first five seconds — `_prime_measurements()` asks for it early so that clock starts before
the first frame (the README used to blame "Python 3.12+", which was wrong); `net_connections()`
does not need admin on Windows — it needs **root on macOS**, where the row is omitted.
Pins: `tests/test_windows.py` (7 mutations caught on the first run).

## Screenshots

Every README picture is rendered from `--demo`, never captured — with ONE exception:
`docs/banner.png`, the artwork at the very top of the README (added 2026-09-15 at the user's
request, not produced by the tool; it depicts an imagined product, not a real frame). **`tools/screenshots.py OUT_DIR
[--only view,view]`** (run with the pipx venv python) is importable — `render(out_dir, names)`,
`write_index(out_dir)`, `main(argv)` — and `tests/test_screenshots_tool.py` drives it. Views:
`hero` (140×42), `theme-<name>` (100×16 tiles — 16 rows fill the tile without empty panels
and the 2×3 grid keeps roughly the hero's 5:3 aspect), `compact` (80×24), `no-border` and
`snapshot` (120×36; the snapshot is the un-prefilled first frame with the collecting skeleton,
sampled at 1 s like `run_once`), `narrow` (100×26 — the charts are dropped whole),
`list-themes`, `glyph-{braille,block,ascii}` (100×34 — the glyph levels differ in the CHARTS,
which the budget only fits from 32 rows on), `color-{truecolor,256,16,mono}` (100×16),
`help` (at its natural width), the microphone screens `eq` / `bpm` / `db` (120×36, fed eight
seconds of `DemoAudio` so a tempo is locked), and the four 0.5.1 additions: `db-small`
(80×12, the one-line fallback), `eq-ascii` (the `ascii` glyph level), `bpm-quiet`
(`seconds=0` — silence, so the screen shows `---` / `quiet` / `waiting for music`) and
`devices`. ⚠️ **`devices` feeds `cli.print_devices` an INVENTED sound card** (`DEMO_DEVICES`):
rendering the real one would publish whatever audio software this machine has and change with
every install; a test asserts the private names are absent. `write_index` lays them out under
`#hero #grid #compact #no-border #narrow #snapshot #list-themes #glyphs #colours #eq #bpm #db #mix
#db-small #eq-ascii #bpm-quiet #devices #help`.

Rasterise that page in a real browser: `python3 -m http.server 8901` in OUT_DIR, then Playwright
element screenshots (`locator('#hero').screenshot({scale:'css'})`); `file://` is blocked in the
MCP browser, and ImageMagick's SVG renderer is not to be trusted with these. PNG destinations:
`termstats.png` (hero), `termstats-themes.png` (grid), `docs/screenshots/{compact,no-border,
narrow,snapshot,list-themes,glyphs,colours,help}.png`. `test_docs_sync` requires every README
image to exist AND every PNG on disk to be shown — an orphan or a dangling link is red.

Three things the tool had to learn (all found by its tests):
- **Each frame comes from a PRIVATE copy of `termstats.cli`** (`spec_from_file_location`), not
  `importlib.reload` — reloading re-executes the module the whole test suite holds.
- **The header clock is the demo clock** (`time.localtime(_now())` in `header_line`, 0.4.1+),
  and the tool pins `source.T0 = SHOT_T0`. Before, the header read wall time and two renders
  straddling a second boundary differed — the "reproducible" claim was false by one field.
- **The `mono` tile is recorded from plain text.** rich strips colour at the terminal, but
  `export_svg` reads the *recorded* styles, colours and all — a `color_system=None` console
  exported a fully coloured picture. Render to a plain console first, record THAT.
- The tool's demo interval and `cli.sample_interval` must agree (0.5 live, 1.0 snapshot) or the
  header says `0.5s` under a chart titled `last 60s`.

⚠️ Testing SVG text: rich writes spaces as `&#160;` and escapes `<>&`, so `"last 30s" in svg`
is ALWAYS false — a pin built on it passed vacuously. `svg_text()` in the tool tests joins the
`<text>` nodes, unescapes, and maps NBSP to space. ⚠️ Run the tool AFTER the version bump — the
header carries the version, and a stale one shipped once. The celox.io project page consumes
the four original PNGs (`website/scripts/projekt-bilder.sh termstats`). Remove
`.playwright-mcp/` before committing.

## Gotchas (older, still true)

- **Windows redirects stdout as cp1252 — widen it before printing.** `_ensure_console_encoding()`
  runs first in `main()` and reconfigures only a stream that cannot carry `GLYPH_PROBE`.
- **Rates need two samples — and the collectors keep the previous one in FUNCTION ATTRIBUTES**
  (`get_network_section._last/_last_time`, `get_disk_section._last_io/_last_time`).
  `_prime_measurements()` seeds exactly those (0.4.2) and then the snapshot sleeps 1 s / live
  0.5 s before the first render. Until 0.4.1 priming only *read* the counters, so the single
  render of a snapshot was the collectors' first call: every `--once` printed `0.0B/s` and
  `n/a` — found only because the screenshot tool rendered a first frame and the caption
  claimed otherwise. Seeding must NOT touch the history deques (a 2-point chart is not a chart). `HISTORY_LEN = 60` is a sample
  count; the chart title computes the window from the interval.
- **Steal time is Linux-only** (`/proc/stat` field 8 delta); elsewhere the bar is not drawn.
- **Never let a collector raise.** An unreadable partition is skipped; `AccessDenied` on
  `net_connections()` omits the row.
- **Argument handling is a hand-rolled `sys.argv` loop** — every token must match a `_*_FLAGS`
  tuple (long options also with one dash), unknown input exits 2 via `_fail()`. Adding a flag
  means: tuple + parse branch + `print_help()` + README options table.
- Snapshot mode always shows the collecting skeleton in both charts — correct, do not "fix".
- Below ~50 columns the 2-column CPU packing crops values (`core_columns` knows rows, not
  width); 80×24 is the readability floor and holds.

## Deploy

None. It is a local CLI: "shipping" is `git push origin main --follow-tags`; users install from
the git URL. The one server-side artefact is `examples/celox-health-report.example.py` — a
template that needs SMTP credentials, is excluded from the package, and must **never** be
committed with real credentials filled in.

## Project page and Windows download (0.10.1)

- **<https://termstats.celox.io>** is built with the product-page kit
  (`~/claude/_templates/apps/product-page`) from `website/site.json` (five languages):
  `python3 $K/build.py website/site.json website --hero docs/website/hero.png --icon docs/website/mark.svg --force`,
  then `./website/deploy.sh` (`server` also installs the timer and the vhost; `"tls": "wildcard"`,
  so no DNS or certbot step). `tools/website_art.py` renders `docs/website/hero.png` and `docs/website/mark.svg`;
  the gallery pictures in `website/assets/gallery/` are the README screenshots framed to 1120x800.
- A timer on the VPS mirrors the newest GitHub release every 15 minutes into `latest.json`,
  `/files/` and `/download[/<target>]` - **a release updates the page by itself**. The six
  targets match asset names by regex (`site.json` `targets`): renaming a release asset breaks
  the page, not only the README (`tests/test_release.py` pins the names in the workflow).
- **Windows** gets `termstats-windows-x86_64.zip`: the Python program frozen by PyInstaller
  (`--onefile`, with the audio extra) in the `windows` job of `release.yml`, started on the
  runner before publishing. The native core, `record` and `recommend` stay macOS/Linux only.
  The exe is unsigned (SmartScreen may ask) and was never run on a real Windows desktop -
  only on the CI runner (`--version`, `--demo --once`, `--list-devices`).
- The `recommend --json` fields the daily report's German text needs (`machine.fits`,
  `machine.short`, `machine.multi`, `catalogue_age_days`) are released with 0.10.1.

## Recommendation: always a laptop and a desktop (0.11.0)

`recommend` no longer lets time on battery choose the form (user decision 2026-11-15: the
current job being done at the socket says nothing about the next one). `recommend::Form`
(`Laptop` / `Desktop`, the latter = every form that is not `laptop`, so the iMac counts)
is a parameter of `pick`; `Report` carries `laptops`, `desktops` (three tiers each) and
`linux: [Option<Choice>; 2]` in the order of `FORMS`. `Need.portable` is gone - do not bring
it back as a filter; battery and display shares are printed under "The two set-ups" only.
A tier may have a laptop and no desktop (or the reverse): that is said as "nothing in the
catalogue meets this", never filled with the other form. The JSON changed with it
(`tiers[].laptop` / `.desktop`, `linux.laptop` / `.desktop`); the daily-report example
reads exactly these and prints one table per set-up.
