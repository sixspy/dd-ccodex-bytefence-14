"""隔离草稿台。"""

from backend.bytefence.vocab import reject_reason_label


def list_drafts(conn, session_code: str | None = None, limit: int = 200) -> list[dict]:
    if session_code:
        rows = conn.execute(
            """
            SELECT id, session_code, reason, hex_preview, isolated_at, byte_len
            FROM isolated_drafts WHERE session_code = ?
            ORDER BY id DESC LIMIT ?
            """,
            (session_code, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT id, session_code, reason, hex_preview, isolated_at, byte_len
            FROM isolated_drafts ORDER BY id DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["reason_label"] = reject_reason_label(item["reason"])
        out.append(item)
    return out


def draft_board(conn) -> dict:
    rows = conn.execute(
        """
        SELECT reason, COUNT(*) AS c FROM isolated_drafts GROUP BY reason ORDER BY c DESC
        """
    ).fetchall()
    reasons = [{"reason": r["reason"], "label": reject_reason_label(r["reason"]), "count": r["c"]} for r in rows]
    total = sum(r["count"] for r in reasons)
    return {"total": total, "by_reason": reasons}