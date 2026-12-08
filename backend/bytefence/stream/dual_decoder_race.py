"""切口 13：双解码器同缓冲争用禁双成正式。"""

from backend.bytefence.pending import cut_response

CUT_NO = 13
TITLE = "双解码器同缓冲争用禁双成正式"
PATH = "/api/fence/stream/dual-decoder/race"


def race_dual_decoder(conn, session_code: str, stream_id: str, *, operator: str) -> dict:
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
