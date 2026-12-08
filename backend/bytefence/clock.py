"""时间戳与耗时格式化。"""

from datetime import datetime, timezone


def now_text() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(text: str) -> datetime:
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return datetime.fromisoformat(text)


def age_seconds(from_iso: str) -> float:
    try:
        start = parse_iso(from_iso)
        now = datetime.now(timezone.utc)
        return max(0.0, (now - start).total_seconds())
    except ValueError:
        return 0.0


def format_duration_ms(ms: float) -> str:
    if ms < 1:
        return f"{ms:.2f} 毫秒"
    if ms < 1000:
        return f"{ms:.1f} 毫秒"
    return f"{ms / 1000:.2f} 秒"


def minutes_between(left_iso: str, right_iso: str) -> int:
    try:
        delta = parse_iso(right_iso) - parse_iso(left_iso)
        return max(0, int(delta.total_seconds() // 60))
    except ValueError:
        return 0