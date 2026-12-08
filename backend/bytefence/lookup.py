"""主键与缺省处理。"""


class Missing(Exception):
    pass


def require_session(conn, session_code: str) -> dict:
    row = conn.execute(
        "SELECT session_code, label, operator_name, opened_at, closed_at, status FROM decode_sessions WHERE session_code = ?",
        (session_code,),
    ).fetchone()
    if row is None:
        raise Missing(f"解码会话 {session_code} 不存在")
    return dict(row)


def require_sample(conn, sample_code: str) -> dict:
    row = conn.execute(
        "SELECT sample_code, title, kind, note, hex_preview FROM sample_catalog WHERE sample_code = ?",
        (sample_code,),
    ).fetchone()
    if row is None:
        raise Missing(f"样本 {sample_code} 不存在")
    return dict(row)


def normalize_stream_id(stream_id: str) -> str:
    sid = (stream_id or "default").strip()
    if not sid:
        return "default"
    if len(sid) > 64:
        return sid[:64]
    return sid