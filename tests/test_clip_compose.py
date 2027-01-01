"""Full-context paisty drafts: thread reading, attachments, computed facts, the check, the retry.

The band case is invented: the draft said the rule was missing, asked for the file that was
already attached, and answered an ask that was already settled.
"""

import json
from pathlib import Path

from hailports.clip import attach, compose, datafacts, rulenotes, thread

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "paisty_eval"
CASES = {c["id"]: c for c in json.loads((ROOT / "scripts" / "paisty_eval" / "cases.json").read_text())}
ME = "Rowan Ellis, Rowan"

import sys
sys.path.insert(0, str(ROOT / "scripts" / "paisty_eval"))
import run_eval  # noqa: E402

BAD = ("hey mira --\n\nthe hour math does not build in the footnote for band 2. if you need that change, "
       "please send the updated file and i will reload it.\n\nned -- i have the hour cards from mira and lila. if you can "
       "send over the glaze notes, i can post the cards once we have them.")


def _ctx(case_id):
    case = CASES[case_id]
    doc = run_eval.chat_doc(case) if case.get("chat") else run_eval.email_doc(case)
    cfg = {"paiste": {"me": ME}}
    return compose.gather(doc, cfg, extra_dirs=[FIX], code_roots=[FIX / "repo" / "src", FIX / "repo" / "docs"])


def test_thread_newest_first_and_settled():
    ctx = _ctx("hour_band")
    t = ctx.thread
    assert t.ok and t.newest_other().first == "Mira"
    assert [m.first for m in t.open_messages()] == ["Mira"]
    assert "Ned" in ctx.settled_people
    assert ctx.people == ["Mira"]
    assert "already handled" in ctx.thread_block


def test_outlook_names_flip_and_cc():
    addr = "mira.sol" + "@" + "example.com"
    name, email = thread.person(f"Sol, Mira <{addr}>")
    assert name == "Mira Sol" and email == addr
    t = thread.parse(run_eval.email_doc(CASES["hour_band"])["field_text"], ME.split(", "))
    assert t.messages[0].cc == ["Ned Calder", "Lila Quill"]


def test_attachment_found_by_subject_and_read():
    ctx = _ctx("hour_band")
    assert "Kiln Hours - Spring.xlsx" in ctx.files
    assert "RULE IS IN THE NOTES" in ctx.facts_block
    assert "Moss Wheel ($1.8k)" in ctx.facts_block
    assert "Clay Nest at $4k -> $6k" in ctx.facts_block


def test_rule_parse_from_code_and_prose():
    code = "band 2 = ROUND(goal + 2000, 0)\n when 4000 <= goal <= 12000\n = ROUND(goal * 1.15, 0) otherwise"
    prose = "* Band 2: goals $4K-$12K = goal + $2K; goals over $12K = 115% of goal"
    for text in (code, prose):
        rule = datafacts.parse_rule(text)
        assert rule["offset"] == 2000 and rule["low"] == 4000 and rule["high"] == 12000 and rule["mult"] == 1.15


def test_rulenotes_prefers_formula():
    hits = rulenotes.search("does the hour math include the footnote for band 2?", [FIX / "repo" / "docs"])
    assert "2000" in hits


def test_check_rejects_the_original_bad_draft():
    ctx = _ctx("hour_band")
    issues = compose.check(BAD, ctx)
    text = " ".join(issues)
    assert "not built in" in text or "missing" in text
    assert "already attached" in text
    assert "Ned" in text
    assert run_eval.score(BAD, CASES["hour_band"]["rubric"])["score"] < 5


def test_check_passes_the_reference():
    ctx = _ctx("hour_band")
    assert compose.check(CASES["hour_band"]["reference"], ctx) == []


def test_check_flags_invented_number():
    ctx = _ctx("hour_band")
    issues = compose.check("hey Mira -- yes, it's built in. moss wheel would land at $9.4k.", ctx)
    assert any("9.4k" in i for i in issues)


def test_draft_retries_until_clean():
    case = CASES["hour_band"]
    doc = run_eval.email_doc(case)
    replies = iter(['{"asks": []}', BAD, case["reference"]])
    seen = []

    def fake(messages):
        seen.append(messages)
        return next(replies)

    text, ctx, attempts = compose.draft(doc, {"paiste": {"me": ME}}, "rules", fake, extra_dirs=[FIX],
                                        code_roots=[FIX / "repo" / "docs"])
    from hailports.clip import shape
    assert text == shape.finish(case["reference"], "email", ME.split(", "))
    assert text.startswith("hey Mira,") and "best," not in text
    assert len(attempts) == 2 and attempts[0]["issues"]
    roles = [m["role"] for m in seen[-1]]
    assert roles == ["system", "user", "assistant", "user"]  # strictly alternating for local servers


def test_two_people_both_addressed_and_filtered():
    ctx = _ctx("two_people")
    assert ctx.people == ["Soren", "Cora"]
    assert "4 of 6 rows have Status = Paused" in ctx.facts_block
    assert "$7,500" in ctx.facts_block
    issues = compose.check("hey Soren -- 4 holds, $7,500 total.", ctx)
    assert any("Cora" in i for i in issues)


def test_chat_holding_reply_keeps_ask_open():
    ctx = _ctx("chat_dupes")
    assert ctx.people == ["Odette"]
    assert "n.pell (2x)" in ctx.facts_block


def test_readers_cover_each_type():
    assert "studio pass" in attach.extract(FIX / "Class Page Note.docx").text
    assert "June 30, 2028" in attach.extract(FIX / "Kiln Room Lease.pdf").text
    tabs = attach.extract(FIX / "Class Budgets.xlsx").tables
    assert [t.name for t in tabs] == ["Spring", "Fall"]
    facts = datafacts.facts(tabs, "totals for spring and fall", "", "Class Budgets")
    assert "total $3.1k" in facts and "total $2.7k" in facts
    assert attach.extract(FIX / "paused_holds_2026-03-11.csv").tables[0].rows


def test_image_without_ocr_goes_to_vision(monkeypatch):
    monkeypatch.setattr(attach, "ocr_image", lambda path: "")
    ctx = _ctx("image_table")
    assert ctx.images and ctx.images[0].startswith("data:image/png;base64,")
    msgs = compose.messages(ctx, "rules")
    assert isinstance(msgs[1]["content"], list) and msgs[1]["content"][1]["type"] == "image_url"


def test_wants_full_for_threads_files_and_shots():
    assert compose.wants_full(run_eval.email_doc(CASES["stale_ask"]), {})
    assert compose.wants_full({"images": ["/x.png"]}, {})
    assert compose.wants_full({"field_text": "see report.xlsx"}, {})
    assert not compose.wants_full({"field_text": "lunch at noon?"}, {})


def test_references_score_full_marks():
    for case in CASES.values():
        assert run_eval.score(case["reference"], case["rubric"])["score"] == 10.0, case["id"]


def test_screenshot_scene_uses_transcript(tmp_path, monkeypatch):
    from hailports.clip import screenshot
    monkeypatch.setattr(attach, "ocr_image", lambda path: "ocr text")
    png = FIX / "hour_band.png"
    doc = screenshot.scene_for([png], lambda m: "From: Sol, Mira\nSent: Thursday\nTo: Ellis, Rowan\nSubject: RE: x\n\nbody?")
    assert doc["field_text"].startswith("From: Sol, Mira")
    assert doc["window_ocr"] == "ocr text" and doc["images"] == [str(png)]
