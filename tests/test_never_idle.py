"""Unit tests for hailports.never_idle (no model calls)."""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

from hailports.never_idle import (
    CAPACITY_TOK_S,
    ENQUEUE_SKIP_DEPTH,
    LOW_WATER,
    PAUSE_WINDOW_N,
    blocked_text,
    claim_next,
    content_hash,
    deterministic_gate,
    dual_slot_allowed,
    effective_priority,
    enqueue,
    mark_done,
    needs_refill,
    open_queue,
    queue_depth,
    record_quality,
    repair_queue_indexes,
    should_run_background,
    should_scan_enqueue,
    soft_throttle_reason,
    synthesis_content_key,
    throttle_sleep_s,
    util_pct,
)


def test_blocked_text():
    assert blocked_text("normal ado card about portal") is False
    assert blocked_text("/Legal/contract.pdf") is True
    assert blocked_text("here is the password: hunter2") is True
    assert blocked_text("draft a linkedin caption") is True


def test_synthesis_hour_bucket():
    a = synthesis_content_key("week", "2026-W47", when=1_700_000_000.0)
    b = synthesis_content_key("week", "2026-W47", when=1_700_000_000.0 + 30.0)
    c = synthesis_content_key("week", "2026-W47", when=1_700_000_000.0 + 3600.0)
    assert a == b  # same hour
    assert a != c  # next hour gets a fresh key
    assert a != synthesis_content_key("sf_area", "warranty", when=1_700_000_000.0)


def test_repair_queue_indexes():
    with tempfile.TemporaryDirectory() as tmp:
        con = open_queue(Path(tmp) / "q.db")
        try:
            assert enqueue(con, "refresh", {"id": "r1", "text": "x"})
            assert repair_queue_indexes(con) is True
            assert queue_depth(con) == 1
        finally:
            con.close()


def test_backoff():
    normal = {"level": "normal", "rate": 1.0}
    assert (
        should_run_background(
            interactive=False,
            memory_pressure="normal",
            swap_mb=1000,
            ttft_p95_ms=100,
            throttle=normal,
        )
        is None
    )
    assert (
        should_run_background(
            interactive=True,
            memory_pressure="normal",
            swap_mb=1000,
            ttft_p95_ms=100,
            throttle=normal,
        )
        == "interactive"
    )
    # Sitting swap with a fresh healthy governor is not a hard stop.
    assert (
        should_run_background(
            interactive=False,
            memory_pressure="warning",
            swap_mb=4000,
            ttft_p95_ms=100,
            throttle={**normal, "ts": time.time(), "splash": "normal"},
        )
        is None
    )
    # Splash-healthy false critical stays soft so utilization does not drop to 0.
    assert (
        should_run_background(
            interactive=False,
            memory_pressure="normal",
            swap_mb=8000,
            throttle={"level": "critical", "rate": 0.0, "splash": "normal"},
        )
        == "throttle_warning_rate_0.9"
    )
    # Contended TTFT must not starve a non-empty queue (preemption owns TTFT).
    assert (
        should_run_background(
            interactive=False,
            memory_pressure="normal",
            swap_mb=1000,
            ttft_p95_ms=2500,
            throttle=normal,
        )
        is None
    )


def test_queue_dedupe_and_priority():
    with tempfile.TemporaryDirectory() as tmp:
        con = open_queue(Path(tmp) / "q.db")
        try:
            assert enqueue(con, "backfill", {"id": "a", "text": "hello"})
            assert not enqueue(con, "backfill", {"id": "a", "text": "hello"})
            assert enqueue(con, "pre_draft", {"id": "b", "text": "card", "fresh": True})
            job = claim_next(con)
            assert job is not None
            assert job[1] == "pre_draft"  # higher priority first
            mark_done(con, job[0], job[1], job[2])
            assert content_hash('{"fresh": true, "id": "b", "text": "card"}')
        finally:
            con.close()


def test_low_watermark_refill():
    with tempfile.TemporaryDirectory() as tmp:
        con = open_queue(Path(tmp) / "q.db")
        try:
            assert needs_refill(con, low_water=LOW_WATER) is True
            for i in range(LOW_WATER):
                assert enqueue(con, "sf_atlas", {"id": f"c{i}", "text": f"comp-{i}"})
            assert queue_depth(con) == LOW_WATER
            assert needs_refill(con, low_water=LOW_WATER) is False
        finally:
            con.close()


def test_fresh_outranks_backlog():
    assert effective_priority("refresh") > effective_priority("pre_draft", fresh=True)
    assert effective_priority("sf_atlas") > effective_priority("ado_prep")
    assert effective_priority("backfill", usefulness=0.1) > effective_priority(
        "backfill", usefulness=1.0
    )


def test_quality_pause():
    with tempfile.TemporaryDirectory() as tmp:
        con = open_queue(Path(tmp) / "q.db")
        try:
            # ONE pause path: rolling window of ≥30, threshold 20%.
            for _ in range(PAUSE_WINDOW_N - 1):
                record_quality(con, "pre_draft", False)
            record_quality(con, "pre_draft", False)  # window_n-th
            row = con.execute(
                "SELECT paused_until FROM quality WHERE producer='pre_draft'"
            ).fetchone()
            assert float(row[0]) > time.time()
        finally:
            con.close()


def test_util_pct_uses_measured_capacity():
    assert CAPACITY_TOK_S == 58.0
    # Continuous decode at capacity → ~100%.
    assert util_pct(58.0 * 60, 60) >= 99.0
    # Decode-seconds path.
    assert util_pct(0, 100, decode_seconds=60) == 60.0


def test_deterministic_gate_thin_draft():
    ok, reasons = deterministic_gate("pre_draft", "ok", "source thread about portal")
    assert ok is False
    assert "thin_draft" in reasons


def test_soft_throttle_keeps_producing():
    reason = should_run_background(
        interactive=False,
        memory_pressure="normal",
        swap_mb=1000,
        throttle={"level": "warning", "rate": 0.25},
    )
    assert reason == "throttle_warning_rate_0.25"
    assert soft_throttle_reason(reason) is True
    assert throttle_sleep_s(reason, depth=ENQUEUE_SKIP_DEPTH) <= 0.45
    assert should_scan_enqueue(ENQUEUE_SKIP_DEPTH) is False
    assert should_scan_enqueue(LOW_WATER - 1) is True


def test_dual_slot_gates():
    assert (
        dual_slot_allowed(
            throttle_rate=1.0,
            memory_pressure="normal",
            interactive=False,
            depth=100,
            ttft_p95_ms=200,
            n_slots=2,
        )
        is True
    )
    assert (
        dual_slot_allowed(
            throttle_rate=0.25,
            memory_pressure="warning",
            interactive=False,
            depth=100,
            ttft_p95_ms=200,
        )
        is False
    )
    assert (
        dual_slot_allowed(
            throttle_rate=1.0,
            memory_pressure="normal",
            interactive=False,
            depth=100,
            ttft_p95_ms=5000,
        )
        is False
    )


def test_rolling_ttft_ignores_hourly_poison():
    from hailports.never_idle import rolling_ttft_p95

    samples = [9000.0, 180.0, 190.0, 200.0, 210.0, 220.0]
    p95 = rolling_ttft_p95(samples, last_n=5)
    assert p95 is not None and p95 < 1000.0


def test_interactive_ignores_probe_and_priority_jobs():
    from hailports.never_idle import interactive_request_inflight

    assert interactive_request_inflight(chat_inflight=1) is True
    assert interactive_request_inflight(chat_inflight=0, priority_jobs=3) is False
    assert interactive_request_inflight(chat_inflight=1, probe_active=True) is False
    # Selfcons / plain benches must not starve the queue.
    assert (
        interactive_request_inflight(
            chat_inflight=1,
            holder_cmd="python llm_agent.py --selfcons --plain -- q",
        )
        is False
    )


def test_dual_slot_requires_two_server_slots():
    from hailports.never_idle import dual_slot_allowed

    assert (
        dual_slot_allowed(
            throttle_rate=1.0,
            memory_pressure="warning",
            interactive=False,
            depth=100,
            ttft_p95_ms=200.0,
            n_slots=1,
        )
        is False
    )
    assert (
        dual_slot_allowed(
            throttle_rate=1.0,
            memory_pressure="warning",
            interactive=False,
            depth=100,
            ttft_p95_ms=200.0,
            n_slots=2,
            throttle_level="normal",
        )
        is True
    )
