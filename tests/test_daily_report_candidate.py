"""The daily mail's verdict on a wished-for machine (examples/daily-report.example.py)."""
import importlib.machinery
import importlib.util
import json
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
_loader = importlib.machinery.SourceFileLoader("daily_report", str(ROOT / "examples" / "daily-report.example.py"))
dr = importlib.util.module_from_spec(importlib.util.spec_from_loader("daily_report", _loader))
_loader.exec_module(dr)
CATALOGUE = json.loads((ROOT / "catalog" / "hardware.json").read_text(encoding="utf-8"))


def report(ram=(25.3, 29.9, 41.4), ssd=(1078, 1293, 1724), multi=(15289, 19459, 28041), gpu=(59735, 79647, 119470), ready=False):
    best = {"device": "macbook-pro-14", "vendor": "Apple", "name": 'MacBook Pro 14" (Liquid Retina XDR)',
            "chip": "Apple M5 Pro (15 CPU / 16 GPU)", "ram_gb": 48, "ssd_gb": 2048, "price_eur": 4109}
    tiers = [{"tier": name, "need": {"ram_gb": ram[i], "ssd_gb": ssd[i], "multi": multi[i], "gpu": gpu[i]},
              "laptop": best if i == 2 else None} for i, name in enumerate(("just enough", "fits", "with reserve"))]
    return {"ready": ready, "tiers": tiers, "history": {"days": 5},
            "machine": {"chip": "Apple M1 Pro", "ncpu": 10, "multi": 13899, "short": ["memory"]}}


def wish(**over):
    return dr.configure(CATALOGUE, {"device": "macbook-pro-16", "chip": "apple-m5-pro-18c", "ram_gb": 64, "ssd_gb": 2048, **over})


def test_the_price_is_base_plus_both_options():
    spec = wish()
    assert spec["price_eur"] == 3399 + 1100 + 550
    assert spec["multi"] == CATALOGUE["chips"]["apple-m5-pro-18c"]["multi"]


def test_an_unknown_configuration_is_no_guess():
    assert wish(ram_gb=32) is None
    assert dr.configure(CATALOGUE, {"device": "macbook-pro-16", "chip": "apple-m6-12c", "ram_gb": 24, "ssd_gb": 1024}) is None
    assert dr.configure(CATALOGUE, {"device": "nope", "chip": "apple-m5-pro-18c", "ram_gb": 64, "ssd_gb": 2048}) is None


@pytest.mark.parametrize("have, expected", [(30, 100.0), (41, 100.0), (15, 50.0), (82, 75.0)])
def test_dimension_score(have, expected):
    assert dr.dimension_score(have, 30, 41 if have != 82 else 41) == pytest.approx(expected, abs=0.5)


def test_more_than_needed_costs_less_than_too_little():
    assert dr.dimension_score(80, 30, 40) > dr.dimension_score(20, 30, 40)   # twice the reserve beats two thirds of the need
    assert dr.dimension_score(1000, 30, 40) >= 100 * (1 - dr.OVERSIZE_PENALTY)


def test_a_roomy_but_dearer_machine_is_worth_it_only_for_its_extras():
    a = dr.assess(wish(), report())
    assert a["verdict"] == "ja, mit Aufpreis"
    assert a["extra"] == 5049 - 4109
    assert 85 <= a["percent"] < 100              # 64 GB is far beyond the need: a mild discount
    assert a["cheaper"]["ram_gb"] == 48 and a["cheaper"]["price_eur"] == 4609


def test_a_machine_short_of_the_need_is_a_no():
    a = dr.assess(wish(ram_gb=24), report())
    assert a["verdict"] == "nein" and "Arbeitsspeicher" in a["worth"]
    assert a["percent"] < 90


def test_meeting_only_just_enough_is_not_recommended():
    a = dr.assess(wish(ram_gb=24), report(ram=(20, 26, 40)))
    assert a["verdict"] == "eher nicht"


def test_the_cheapest_roomy_machine_itself_is_a_plain_yes():
    spec = dr.configure(CATALOGUE, {"device": "macbook-pro-14", "chip": "apple-m5-pro-15c", "ram_gb": 48, "ssd_gb": 2048})
    a = dr.assess(spec, report())
    assert a["verdict"] == "ja" and a["percent"] > 90


def test_the_text_names_the_extras_and_the_cheaper_step():
    spec = wish()
    spec["now_gpu"] = dr.current_gpu(CATALOGUE, {"chip": "Apple M1 Pro", "ncpu": 10})
    a = dr.assess(spec, report())
    a["extras"] = dr.extras(CATALOGUE, spec, a["best"])
    text = dr.candidates_plain({"items": [(spec, a)], "unknown": [], "budget": None, "remote_from": None})
    assert "Übereinstimmung" in text and "lohnt sich: ja, mit Aufpreis" in text
    assert "16,2 statt 14,2 Zoll" in text and "64 statt 48 GB" in text
    assert "48 GB und 2 TB" in text and "440 € weniger" in text
    assert "Vorläufig" in text
    assert "% des jetzigen Chips" in text.split("Grafik:")[1].splitlines()[0]


def test_no_file_no_section(tmp_path, monkeypatch):
    monkeypatch.setenv("TERMSTATS_REPORT_CANDIDATE", str(tmp_path / "missing.json"))
    assert dr.candidates(report()) is None
    (tmp_path / "bad.json").write_text('{"device": "x"}')
    monkeypatch.setenv("TERMSTATS_REPORT_CANDIDATE", str(tmp_path / "bad.json"))
    assert dr.candidates(report()) is None


STUDIO = {"device": "mac-studio", "chip": "apple-m5-max-18c-40g", "ram_gb": 64, "ssd_gb": 2048, "price_eur": 4500, "display_eur": 600}
MINI = {"device": "mac-mini", "chip": "apple-m5-pro-18c", "ram_gb": 48, "ssd_gb": 1024, "display_eur": 600}
LAPTOP = {"device": "macbook-pro-16", "chip": "apple-m5-pro-18c", "ram_gb": 64, "ssd_gb": 2048}


def several(tmp_path, monkeypatch, *machines, data=None, **over):
    path = tmp_path / "wish.json"
    path.write_text(json.dumps({"budget_eur": 5000, "remote_from": "MacBook Air M2", "machines": list(machines), **over}))
    monkeypatch.setenv("TERMSTATS_REPORT_CANDIDATE", str(path))
    return dr.candidates(data or report())


def test_an_offer_replaces_the_list_price_and_shifts_the_cheaper_steps():
    listed = dr.configure(CATALOGUE, {**STUDIO, "price_eur": None})
    offer = dr.configure(CATALOGUE, STUDIO)
    assert (offer["price_eur"], offer["total_eur"], offer["list_eur"]) == (4500, 5100, listed["price_eur"])
    assert offer["steps"][0]["price_eur"] - listed["steps"][0]["price_eur"] == 4500 - listed["price_eur"]


def test_several_machines_are_compared_against_the_budget(tmp_path, monkeypatch):
    wishes = several(tmp_path, monkeypatch, LAPTOP, STUDIO, MINI, data=report(ssd=(400, 560, 750)))
    text = dr.candidates_plain(wishes)
    assert dr.favourite(wishes)[0]["name"] == "Apple Mac mini"           # the others are over the budget
    assert "100 € drüber" in text and "1.191 € frei" in text             # with the display: 5.100 and 3.809
    assert text.count("vom MacBook Air M2 aus") == 1
    assert text.count("Übereinstimmung: je Bereich") == 1                # said once, not per machine
    assert "Mac mini" in dr.subject_part(wishes)
    for page in (dr.candidates_mail_html(wishes), dr.candidates_pdf_html(wishes)):
        assert page.count("Apple Mac Studio") >= 2 and "per Fernzugriff" in page


def test_a_desktop_is_judged_against_desktops():
    data = report()
    data["tiers"][2]["desktop"] = {"device": "mac-studio", "vendor": "Apple", "name": "Mac Studio", "chip": "x",
                                   "ram_gb": 64, "ssd_gb": 1024, "price_eur": 4400}
    a = dr.assess(dr.configure(CATALOGUE, STUDIO), data)
    assert a["extra"] == 100 and a["verdict"] == "ja"


def test_the_same_machine_is_compared_offer_with_offer():
    data = report()
    spec = dr.configure(CATALOGUE, STUDIO)
    data["tiers"][2]["need"].update(ssd_gb=1000, ram_gb=53)
    data["tiers"][2]["desktop"] = {"device": "mac-studio", "vendor": "Apple", "name": "Mac Studio", "chip": spec["chip"],
                                   "ram_gb": 64, "ssd_gb": 1024, "price_eur": 4429}
    a = dr.assess(spec, data)
    assert a["extra"] == 550                                             # the SSD step, not 4500 - 4429
    assert "Günstigster Desktop" not in "".join(dr.candidate_lines(spec, a)[2])


def test_without_remote_access_a_desktop_does_not_beat_the_laptops(tmp_path, monkeypatch):
    wishes = several(tmp_path, monkeypatch, LAPTOP, MINI, data=report(ssd=(400, 560, 750)), remote_from=None, budget_eur=9000)
    assert dr.favourite(wishes)[0]["form"] == "laptop"
    assert dr.favourite(several(tmp_path, monkeypatch, LAPTOP, MINI, budget_eur=100)) is None


def test_an_unknown_machine_is_named_not_dropped(tmp_path, monkeypatch):
    wishes = several(tmp_path, monkeypatch, LAPTOP, {**MINI, "ram_gb": 7}, STUDIO)
    assert len(wishes["items"]) == 2
    assert "nicht im Katalog: mac-mini" in dr.candidates_plain(wishes)


def runs(monkeypatch, tmp_path, hours):
    import datetime as dt
    monkeypatch.setenv("TERMSTATS_STATE_DIR", str(tmp_path))
    day = dt.date(2026, 1, 5)
    start = dt.datetime(2026, 1, 5, 9).timestamp()
    dr.job_times.write(tmp_path / "jobs", [{"start": start, "end": start + hours * 3600, "wall_s": hours * 3600, "cpu_s": hours * 3600,
                                            "crowded": 0.5, "pid": 1, "kind": "test", "tool": "pytest", "project": "a<b"}])
    return day


def test_tests_and_builds_with_the_machines_compared(tmp_path, monkeypatch):
    day = runs(monkeypatch, tmp_path, 2)
    wishes = several(tmp_path, monkeypatch, LAPTOP, MINI)
    w = dr.waiting(day, report(), wishes, dr.speedup(day, report(), wishes))
    text = dr.waiting_plain(w)
    assert "2 h 00 min, in denen" in text and "Apple Mac mini" in text and "Produktiver: " in text
    assert len(w["rows"]) == 2 and " bis " in w["rows"][0][1]
    for page in (dr.waiting_html(w), dr.waiting_html(w, day)):
        assert "a&lt;b" in page and "a<b" not in page and "Apple Mac mini" in page
    assert "<svg" in dr.waiting_html(w, day) and "<svg" not in dr.waiting_html(w)


def test_a_few_minutes_on_record_give_no_comparison(tmp_path, monkeypatch):
    day = runs(monkeypatch, tmp_path, 0.1)
    wishes = several(tmp_path, monkeypatch, LAPTOP)
    assert dr.speedup(day, report(), wishes) is None
    w = dr.waiting(day, report(), wishes)
    assert w["rows"] == [] and "Der Vergleich folgt" in dr.waiting_plain(w)


def test_no_record_no_section(tmp_path, monkeypatch):
    import datetime as dt
    monkeypatch.setenv("TERMSTATS_STATE_DIR", str(tmp_path))
    assert dr.waiting(dt.date(2026, 1, 5), report(), None) is None


def test_the_factor_stands_in_front_everywhere(tmp_path, monkeypatch):
    day = runs(monkeypatch, tmp_path, 2)
    wishes = several(tmp_path, monkeypatch, LAPTOP, MINI, data=report(ssd=(400, 560, 750)))
    speed = dr.speedup(day, report(), wishes)
    # one core all the time, crowded for half of it: 3679/2201 at least, half of it at 33490/13899 at best
    low, high = 3679 / 2201, 1 / (0.5 * 13899 / 33490 + 0.5 * 2201 / 3679)
    assert speed["items"][1][1]["factor"] == pytest.approx((low, high))
    assert not speed["so_far"]
    for text in (dr.speed_plain(speed), dr.speed_html(speed), dr.speed_html(speed, pdf=True)):
        assert text.count("×1,7 bis ×2,0") == 2 and "Mac mini, M5 Pro" in text
        assert "aus 10 min werden 5,1 bis 6,0 min" in text
    assert "Tests ×1,7 bis ×2,0" in dr.subject_part(wishes, speed)
    assert dr.waiting(day, report(), wishes, speed)["rows"][1][1] == "×1,7 bis ×2,0"


def test_the_following_day_counts_only_while_the_record_is_short(tmp_path, monkeypatch):
    import datetime as dt
    day, wishes = runs(monkeypatch, tmp_path, 2), several(tmp_path, monkeypatch, MINI)
    before = dr.speedup(day - dt.timedelta(days=1), report(), wishes)
    assert before["so_far"] and before["days"] == 1
    assert dr.speedup(day - dt.timedelta(days=2), report(), wishes) is None


def test_a_range_names_its_unit_once():
    assert dr.between(1380, 1080, dr.span) == "18 bis 23 min" and dr.between(60, 60, dr.span) == "1 min"
    assert dr.between(3000, 4000, dr.span) == "50 min bis 1 h 07 min" and dr.between(30, 90, dr.span) == "30 s bis 2 min"


def test_axis_and_bar_labels_stay_inside_the_picture():
    assert dr.axis_text(100, "%", True) == "100 %" and dr.axis_text(800, "MB", True) == "800 MB"
    assert dr.axis_text(12000, "MB", True) == "12000" and dr.axis_text(75, "%", False) == "75"
    assert "Google Chrome Helper…" in dr.bar_chart([("Google Chrome Helper (Aperitif Renderer)", 3)], "min")


def test_the_time_of_the_sessions_and_what_a_machine_saves(tmp_path, monkeypatch):
    day = runs(monkeypatch, tmp_path, 2)
    wishes = several(tmp_path, monkeypatch, LAPTOP, MINI)
    hours = {"model": 7200.0, "test": 7200.0, "check": 0.0, "await": 0.0, "browser": 0.0, "deploy": 3600.0, "other": 0.0, "waited": 5400.0, "there": 1800.0}
    monkeypatch.setattr(dr.agent_time, "usage", lambda first, last: {last: hours})
    a = dr.agent(day, dr.speedup(day, report(), wishes), wishes)
    text = dr.agent_plain(a)
    assert "KI denkt und schreibt: 2 h 00 min (40 %), bleibt gleich" in text and "Deployment und Server: 1 h 00 min (20 %), bleibt gleich" in text
    assert "Tests und Builds: 2 h 00 min (40 %), spart " in text and "weniger, also " in text and "Browser" not in text
    for pdf in (False, True):
        assert "bleibt gleich" in dr.agent_html(a, pdf) and "#2e9e5b" in dr.agent_html(a, pdf)
    assert "warteten auf Tests: 1 h 30 min, davon 30 min" in text
    assert "während du gearbeitet hast: <b" in dr.clock_html(a) and ">30 min</b>" in dr.clock_html(a) and dr.clock_html(None) == ""
    without = dr.agent(day, None, wishes)
    assert without["gain"] is None and "spart" not in dr.agent_plain(without)


def test_the_counter_stands_in_mail_and_section(tmp_path, monkeypatch):
    day = runs(monkeypatch, tmp_path, 0.1)
    assert dr.waited_html(day) == ""
    dr.job_times.count_waited(tmp_path / "jobs", dt_noon(day), 600, 0.0)
    assert "10 min" in dr.waited_html(day)
    assert "Gewartet" in dr.waiting_plain(dr.waiting(day, report(), None))


def dt_noon(day):
    import datetime as dt
    return dt.datetime.combine(day, dt.time(12)).timestamp()
