"""解码统计、内存估计与预算旗标。"""

from __future__ import annotations

import math

from backend.bytefence.clock import minutes_between


def tlv_byte_estimate(tlv_count: int, avg_value: int = 48) -> int:
    return tlv_count * (6 + avg_value)


def depth_weighted_cost(depth: int, nodes: int) -> float:
    if depth < 1:
        depth = 1
    return round(nodes * math.log(depth + 1, 2) * 1.6, 2)


def rolling_decode_rate(counts: list[int], window: int = 4) -> list[float | None]:
    if window < 1:
        raise ValueError("window 须 >= 1")
    out: list[float | None] = []
    for idx in range(len(counts)):
        if idx + 1 < window:
            out.append(None)
            continue
        slice_ = counts[idx + 1 - window : idx + 1]
        out.append(round(sum(slice_) / len(slice_), 2))
    return out


def reject_histogram(rows: list[dict]) -> dict:
    hist: dict[str, int] = {}
    for row in rows:
        reason = str(row.get("reason", "未知"))
        hist[reason] = hist.get(reason, 0) + 1
    return hist


def heap_estimate_kb(raw_bytes: int, tlv_count: int, depth: int) -> float:
    base = raw_bytes / 1024.0
    tree = tlv_count * (24 + depth * 4)
    return round(base + tree / 1024.0, 2)


def session_span_minutes(sessions: list[dict]) -> int:
    if len(sessions) < 2:
        return 0
    ordered = sorted(sessions, key=lambda s: s.get("opened_at", ""))
    return minutes_between(ordered[0]["opened_at"], ordered[-1]["opened_at"])


def official_ratio(official: int, isolated: int) -> float:
    total = official + isolated
    if total == 0:
        return 100.0
    return round((official / total) * 100.0, 1)


def stability_score(heap_kb: float, peak_kb: float, rejects: int) -> float:
    load = min(1.0, heap_kb / max(1.0, peak_kb))
    penalty = min(0.5, rejects * 0.03)
    return round(max(0.0, (1.0 - load) * 0.7 + (0.3 - penalty)), 3)


def decode_budget_flags(snapshot: dict) -> dict:
    heap_ok = snapshot.get("decode_heap_kb", 9999) <= snapshot.get("heap_limit_kb", 8192)
    peak_ok = snapshot.get("peak_heap_kb", 9999) <= snapshot.get("peak_limit_kb", 12288)
    ttfb_ok = snapshot.get("ttfb_ms", 999) <= 340
    green = bool(snapshot.get("budget_green"))
    return {
        "heap_ok": heap_ok,
        "peak_ok": peak_ok,
        "ttfb_ok": ttfb_ok,
        "all_ok": heap_ok and peak_ok and ttfb_ok and not (green and not heap_ok),
        "budget_green": green,
    }


def summarize_memory_log(rows: list[dict]) -> dict:
    if not rows:
        return {"samples": 0, "avg_heap_kb": 0, "max_peak_kb": 0}
    heaps = [float(r.get("decode_heap_kb", 0)) for r in rows]
    peaks = [float(r.get("peak_heap_kb", 0)) for r in rows]
    return {
        "samples": len(rows),
        "avg_heap_kb": round(sum(heaps) / len(heaps), 2),
        "max_peak_kb": round(max(peaks), 2),
    }