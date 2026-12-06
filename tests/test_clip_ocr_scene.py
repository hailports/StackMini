"""Screen OCR (Zoom/Teams) must prepare a draftable scene even with no selection/blocks."""

from hailports.clip.scene import prepare, scene_from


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
