"""Suggestion hold: dedupe, one-use token, edit, and no create without a click."""

from hailports.suggest import (
    allow,
    already_tracked,
    apply_form,
    apply_status,
    classify,
    confirm_html,
    decide,
    draft_from_source,
    edit_html,
    email_html,
    fuzzy_duplicate,
    grounded,
    idempotency_key,
    mark,
    pick,
    render_suggestion,
    thin_reason,
)


NOW = 1_700_000_000.0
ASK = "Quinn: class-pass cards cannot log in at the kiln desk, and the spare cards are not working."


def _story_item(dry=False, title="Class-pass cards are not working", desc=ASK):
    story = {
        "type": "Bug",
        "title": title,
        "description": desc,
        "acceptance": ["class-pass cards are not working"],
        "area": "Desk",
        "iteration": "Current",
        "parent": "",
        "source_url": "https://example.test/thread/1",
        "requester": "Quinn",
    }
    return {
        "status": "pending",
        "expires": NOW + 3600,
        "dry_run": dry,
        "source_key": "src-1",
        "idem_key": "idem-1",
        "action": {"payload": {"story": story, "dry_run": dry}},
    }


def test_classify_skips_weak_internal_and_known_ids():
    assert classify("Kiln desk access", ASK) == "access"
    assert classify("Hello", "can you both rinse the brushes and set them out") == ""
    assert classify("Legal file", "please fix this", "/legal/file") == ""
    internal = {
        "source": "mail",
        "ref": "prep-1",
        "title": "[LOCAL :8080 PREP] card",
        "body": "please fix the west kiln latch",
        "url": "",
        "who": "Quinn",
    }
    assert pick([internal], set(), {}, [], NOW) is None
    assert already_tracked("see 582917 in the note", {"582917"})
    assert not already_tracked("see 582917 in the note", {"111111"})
    row = {
        "source": "chat",
        "ref": "t-1",
        "title": "Kiln desk access request",
        "body": ASK,
        "url": "https://example.test/thread/1",
        "who": "thread_long",
    }
    own = dict(row)
    own["body"] = "Wren: can you fix the west kiln latch please"
    own["title"] = "West kiln latch"
    picked = pick([row, own], set(), {}, [], NOW, operator_names=("wren",))
    assert picked["kind"] == "access"
    assert picked["story"]["requester"] == "Quinn"
    assert pick([own], set(), {}, [], NOW, operator_names=("wren",)) is None
    assert pick([row], {"582917"}, {}, [], NOW) is None or "582917" not in ASK
    tracked = dict(row)
    tracked["body"] = ASK + "\nShelf card 582917"
    assert pick([tracked], {"582917"}, set(), [], NOW) is None


def test_dedupe_idem_fuzzy_and_daily_cap():
    title = "Kiln class-pass cards failing"
    key = idempotency_key("Quinn", title)
    assert key == idempotency_key("quinn", title)
    store = {}
    src = "source-a"
    ok, why = allow(store, src, key, NOW)
    assert ok and why == "ok"
    store = mark(store, src, key, NOW, "email")
    assert allow(store, src, "other", NOW)[1] == "source"
    assert allow(store, "other-source", key, NOW)[1] == "idem"
    store = mark(store, "gone", "gone-key", NOW, "dismiss")
    assert allow(store, "gone", "fresh", NOW)[0] is False
    only_never = {"never": ["gone"]}
    assert allow(only_never, "gone", "fresh", NOW)[1] == "never"
    capped = {"days": {__import__("time").strftime("%Y%m%d", __import__("time").localtime(NOW)): 10}}
    assert allow(capped, "fresh", "fresh-key", NOW)[1] == "cap"
    dup = fuzzy_duplicate(
        title,
        "class-pass cards are not working at the kiln desk",
        [{"title": "Kiln class-pass cards failing", "description": "class-pass cards are not working", "ref": "card-9", "ts": NOW - 100}],
        NOW,
    )
    assert dup["duplicate"] is True
    old = fuzzy_duplicate(
        title,
        "class-pass cards are not working at the kiln desk",
        [{"title": "Kiln class-pass cards failing", "description": "class-pass cards are not working", "ref": "card-9", "ts": NOW - 20 * 86400}],
        NOW,
    )
    assert old["duplicate"] is False
    assert grounded({"title": "Nineteen glaze jars fired", "description": "fired nineteen glaze jars"}, ASK)[0] is False


def test_preview_and_dry_token_do_not_create_and_token_is_single_use():
    calls = {"n": 0, "sent": 0}

    def search_fn(_story):
        return {"ok": True, "ids": []}

    def create_fn(_story):
        calls["n"] += 1
        return {"ok": True, "work_item_id": "55"}

    def sender(*_args):
        calls["sent"] += 1

    item = _story_item(dry=False)
    preview = decide(item, None, "get", search_fn, create_fn, NOW)
    assert preview["created"] is False and preview["preview"] is True and calls["n"] == 0
    page = render_suggestion(item["action"]["payload"]["story"], "/approve", "/edit", "/dismiss")
    assert "Approve &amp; Post" in page and "Edit" in page and "Dismiss" in page
    assert calls["sent"] == 0 and calls["n"] == 0
    email_html(item["action"]["payload"]["story"], "/approve", "/edit", "/dismiss")
    assert calls["sent"] == 0

    dry = _story_item(dry=True)
    first = decide(dry, None, "approve", search_fn, create_fn, NOW)
    assert first["dry_run"] is True and first["created"] is False and calls["n"] == 0
    assert "Test only" in confirm_html(first)
    dry = apply_status(dry, first)
    second = decide(dry, None, "approve", search_fn, create_fn, NOW)
    assert second["error"] == "status_approved" and calls["n"] == 0

    live = _story_item(dry=False)
    posted = decide(live, None, "approve", search_fn, create_fn, NOW)
    assert posted["created"] is True and calls["n"] == 1
    live = apply_status(live, posted)
    again = decide(live, None, "post", search_fn, create_fn, NOW)
    assert again["created"] is False and again["error"] == "status_approved" and calls["n"] == 1


def test_edit_cancel_dismiss_and_fail_closed():
    calls = {"n": 0}

    def search_ok(_story):
        return {"ok": True, "ids": []}

    def search_dup(_story):
        return {"ok": True, "ids": ["9"]}

    def search_down(_story):
        raise RuntimeError("down")

    def create_fn(story):
        calls["n"] += 1
        return {"ok": True, "work_item_id": "77"}

    item = _story_item()
    form = edit_html(item["action"]["payload"]["story"], "/edit", "sig")
    assert "textarea" in form and "Save &amp; Post" in form and "Class-pass cards are not working" in form
    assert "Cancel" in form
    edited = decide(
        item,
        {"title": "Class-pass cards are not working today", "description": ASK, "type": "Bug"},
        "post",
        search_ok,
        create_fn,
        NOW,
    )
    assert edited["created"] is True and calls["n"] == 1
    assert edited["story"]["title"] == "Class-pass cards are not working today"
    cancelled = decide(item, {"title": "ignored"}, "cancel", search_ok, create_fn, NOW)
    assert cancelled["cancelled"] is True and cancelled["created"] is False and calls["n"] == 1
    dismissed = decide(_story_item(), None, "dismiss", search_ok, create_fn, NOW)
    assert dismissed["dismissed"] is True and calls["n"] == 1
    dup = decide(_story_item(), None, "approve", search_dup, create_fn, NOW)
    assert dup["error"] == "duplicate" and dup["created"] is False and calls["n"] == 1
    assert "Not created" in confirm_html(dup)
    closed = decide(_story_item(), None, "approve", search_down, create_fn, NOW)
    assert closed["error"] == "fail_closed" and calls["n"] == 1
    shaped = apply_form({"title": "old", "type": "note"}, {"type": "bug", "acceptance": "one; two"})
    assert shaped["type"] == "Bug" and shaped["acceptance"] == ["one", "two"]
    draft = draft_from_source("Kiln desk access", ASK, "thread_abc", "https://example.test/thread/1")
    assert draft["grounded"] is True
    assert draft["type"] == "Bug"


def test_mailed_title_blocks_a_new_source_and_thin_titles_drop():
    title = "Class pass login for the evening wheel"
    body = "please add access so the evening wheel can log in and reserve a seat"
    row = {
        "source": "mail",
        "ref": "msg-1",
        "title": title,
        "body": body,
        "url": "https://example.test/1",
        "who": "Quinn",
    }
    first = pick([row], set(), {}, [], NOW)
    assert first is not None
    assert first["story"]["title"] == title
    store = mark({}, first["source_key"], first["idem_key"], NOW, "email", title=first["story"]["title"])
    same = dict(row, ref="msg-2", url="https://example.test/2", who="Pim")
    similar = dict(row, ref="msg-3", title="Class pass login for the morning wheel", url="https://example.test/3")
    assert pick([same, similar], set(), store, [], NOW + 10) is None
    assert allow(store, "src-new", "idem-new", NOW + 10, title=title)[1] == "title"
    assert allow(store, "src-new2", "idem-new2", NOW + 10, title=similar["title"])[1] == "title_fuzzy"
    other = dict(
        row,
        ref="msg-ok",
        title="Glaze jar column on the shelf page",
        body="please fix the glaze jar column. it is broken and not working on the shelf page",
        url="https://example.test/4",
    )
    picked = pick([same, similar, other], set(), store, [], NOW + 10)
    assert picked is not None
    assert "glaze" in picked["story"]["title"].lower()
    thin = {
        "source": "mail",
        "ref": "msg-thin",
        "title": "shelf jammed?",
        "body": "the kiln shelf is broken and not working",
        "url": "",
        "who": "Quinn",
    }
    assert pick([thin], set(), {}, [], NOW) is None
    assert allow({}, "src-thin", "idem-thin", NOW, title="shelf jammed?")[1] == "thin_title"
    assert thin_reason("shelf jammed?", ["none", "none"]) == "thin_title"
    assert thin_reason(title, ["none none"]) == "thin_acceptance"
    assert thin_reason(title, ["They can reserve a seat"]) == ""
    aged = mark({}, "src-old", "idem-old", NOW - 20 * 86400, "email", title=title)
    assert allow(aged, "src-later", "idem-later", NOW, title=title)[0] is True
