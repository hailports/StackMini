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
        "window_ocr": "Nia: can you send the glaze list after this class?\nYou: yeah I will",
        "blocks": [],
    }
    scene = scene_from(doc)
    assert any(b.role == "ocr" for b in scene.blocks)
    out = prepare(doc)
    assert out["ok"] is True
    assert out["kind"] in {"above", "selection"}
    assert "glaze list" in (out.get("ask") or out.get("subject_text") or "") or "glaze" in str(out.get("messages"))


def test_scene_blob_includes_window_ocr():
    doc = {
        "field_text": "",
        "selection": "",
        "window_ocr": "Nia: can you join at 3?\nYou: yes",
        "blocks": [],
    }
    blob = scene_blob(doc)
    assert "Nia: can you join at 3?" in blob
    assert "You: yes" in blob


def test_latest_chat_message_reads_colon_ocr_headers():
    text = "Team Chat\nNia: can you send the glaze list?\nYou: on it"
    who, body = latest_chat_message(text, me=["Rowan"])
    assert who == "Nia"
    assert "glaze list" in body


def test_colon_headers_do_not_span_newlines():
    text = "Class Chat\nPim Adler: can we glaze tomorrow?\nYou: sure"
    who, body = latest_chat_message(text, me=["Rowan"])
    assert who == "Pim"
    assert "glaze tomorrow" in body


def test_trailing_colon_line_beats_earlier_stamped_header():
    text = (
        "Pell, Nia Today 1:02 PM\n"
        "can you send the glaze list after this class?\n"
        "You Today 1:03 PM\n"
        "yeah I will\n"
        "Nia: actually also include the evening shelf"
    )
    who, body = latest_chat_message(text, me=["Rowan"])
    assert who == "Nia"
    assert "evening" in body



def test_latest_chat_message_skips_own_colon_lines():
    text = "You: already sent it\nNia: thanks"
    who, body = latest_chat_message(text, me=["Rowan"])
    assert who == "Nia"
    assert body == "thanks"


def test_meta_hold_off_and_nothing_open_are_rejected():
    assert meta_reply("nothing is open right now")
    assert meta_reply("I'd hold off on a reply")
    assert meta_reply("the newest message is yours")
    assert meta_reply("I also found no sign for a reply")
    cleaned = trim_overreach("hey Nia,\nnothing is open\ni'll send the list.")
    assert "nothing is open" not in cleaned.lower()
    assert "send the list" in cleaned.lower()
