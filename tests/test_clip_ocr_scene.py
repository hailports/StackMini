"""Screen OCR (Zoom/Teams) must prepare a draftable scene even with no selection/blocks."""

from hailports.clip.scene import (
    latest_chat_message,
    meta_reply,
    prepare,
    scene_blob,
    scene_from,
    trim_overreach,
)


def test_window_ocr_alone_is_enough_to_prepare():
    doc = {
        "app": "Zoom",
        "title": "Zoom Meeting",
        "selection": "",
        "field_text": "",
        "window_ocr": "Katie: can you send the dealer list after this call?\nYou: yeah I will",
        "blocks": [],
    }
    scene = scene_from(doc)
    assert any(b.role == "ocr" for b in scene.blocks)
    out = prepare(doc)
    assert out["ok"] is True
    assert out["kind"] in {"above", "selection"}
    assert "dealer list" in (out.get("ask") or out.get("subject_text") or "") or "dealer" in str(out.get("messages"))


def test_scene_blob_includes_window_ocr():
    doc = {
        "field_text": "",
        "selection": "",
        "window_ocr": "Katie: can you join at 3?\nYou: yes",
        "blocks": [],
    }
    blob = scene_blob(doc)
    assert "Katie: can you join at 3?" in blob
    assert "You: yes" in blob


def test_latest_chat_message_reads_colon_ocr_headers():
    text = "Team Chat\nKatie: can you send the dealer list?\nYou: on it"
    who, body = latest_chat_message(text, me=["Alex"])
    assert who == "Katie"
    assert "dealer list" in body


def test_colon_headers_do_not_span_newlines():
    text = "Zoom Team Chat\nMouli Raman: can we sync tomorrow?\nYou: sure"
    who, body = latest_chat_message(text, me=["Alex"])
    assert who == "Mouli"
    assert "sync tomorrow" in body


def test_trailing_colon_line_beats_earlier_stamped_header():
    text = (
        "Claessens, Katie Today 1:02 PM\n"
        "can you send the dealer list after this call?\n"
        "You Today 1:03 PM\n"
        "yeah I will\n"
        "Katie: actually also include the midwest region"
    )
    who, body = latest_chat_message(text, me=["Alex"])
    assert who == "Katie"
    assert "midwest" in body



def test_latest_chat_message_skips_own_colon_lines():
    text = "You: already sent it\nKatie: thanks"
    who, body = latest_chat_message(text, me=["Alex"])
    assert who == "Katie"
    assert body == "thanks"


def test_meta_hold_off_and_nothing_open_are_rejected():
    assert meta_reply("nothing is open right now")
    assert meta_reply("I'd hold off on a reply")
    assert meta_reply("the newest message is yours")
    assert meta_reply("I also found no sign for a reply")
    cleaned = trim_overreach("hey Katie,\nnothing is open\ni'll send the list.")
    assert "nothing is open" not in cleaned.lower()
    assert "send the list" in cleaned.lower()
