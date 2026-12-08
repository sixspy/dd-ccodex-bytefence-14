"""切口 12：流式断在 tag 边界禁半标签入册。"""

from backend.bytefence.pending import cut_response

CUT_NO = 12
TITLE = "流式断在 tag 边界禁半标签入册"
PATH = "/api/fence/stream/mid-tag/block"


def block_mid_tag(conn, session_code: str, stream_id: str, *, operator: str) -> dict:
    return cut_response(
        CUT_NO,
        TITLE,
        "待写",
        observation={
            "session_code": session_code,
            "stream_id": stream_id,
            "operator": operator,
        },
    )
