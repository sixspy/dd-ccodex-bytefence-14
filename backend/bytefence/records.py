"""正式记录册查询。"""

from backend.bytefence.db import num


def list_records(conn, session_code: str | None = None, limit: int = 200) -> list[dict]:
    if session_code:
        rows = conn.execute(
            """
            SELECT id, session_code, record_id, title, body, decoded_at, container_version,
                   official, block_no, journal_seq
            FROM official_records WHERE session_code = ?
            ORDER BY id DESC LIMIT ?
            """,
            (session_code, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT id, session_code, record_id, title, body, decoded_at, container_version,
                   official, block_no, journal_seq
            FROM official_records ORDER BY id DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["body_preview"] = (item["body"] or "")[:160]
        out.append(item)
    return out


def record_stats(conn) -> dict:
    row = conn.execute(
        """
        SELECT COUNT(*) AS total,
               SUM(CASE WHEN official = 1 THEN 1 ELSE 0 END) AS official_cnt
        FROM official_records
        """
    ).fetchone()
    sessions = conn.execute("SELECT COUNT(*) AS c FROM decode_sessions WHERE status = 'open'").fetchone()
    return {
        "record_total": int(row["total"] or 0),
        "official_total": int(row["official_cnt"] or 0),
        "open_sessions": int(sessions["c"] or 0),
    }


def session_record_summary(conn, session_code: str) -> dict:
    row = conn.execute(
        """
        SELECT COUNT(*) AS c FROM official_records WHERE session_code = ?
        """,
        (session_code,),
    ).fetchone()
    reject_row = conn.execute(
        "SELECT COUNT(*) AS c FROM ingest_rejects WHERE session_code = ?",
        (session_code,),
    ).fetchone()
    draft_row = conn.execute(
        "SELECT COUNT(*) AS c FROM isolated_drafts WHERE session_code = ?",
        (session_code,),
    ).fetchone()
    return {
        "session_code": session_code,
        "official_count": int(row["c"] or 0),
        "reject_count": int(reject_row["c"] or 0),
        "isolated_count": int(draft_row["c"] or 0),
        "ratio_ok": num(
            (int(row["c"] or 0) / max(1, int(row["c"] or 0) + int(draft_row["c"] or 0))) * 100,
            1,
        ),
    }