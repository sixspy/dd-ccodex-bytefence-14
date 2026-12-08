"""样本目录与投喂夹具。"""

from backend.bytefence.vocab import sample_kind_badge


def list_samples(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT sample_code, title, kind, note, hex_preview FROM sample_catalog ORDER BY id"
    ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["badge"] = sample_kind_badge(item["kind"])
        out.append(item)
    return out


def list_decode_sessions(conn, open_only: bool = False) -> list[dict]:
    if open_only:
        rows = conn.execute(
            """
            SELECT session_code, label, operator_name, opened_at, closed_at, status
            FROM decode_sessions WHERE status = 'open' ORDER BY opened_at DESC
            """
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT session_code, label, operator_name, opened_at, closed_at, status
            FROM decode_sessions ORDER BY opened_at DESC LIMIT 100
            """
        ).fetchall()
    return [dict(r) for r in rows]