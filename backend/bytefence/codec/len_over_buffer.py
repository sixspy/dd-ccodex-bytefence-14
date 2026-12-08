"""切口 1：声明长度大于缓冲禁出正式记录。"""

from backend.bytefence.pending import cut_response

CUT_NO = 1
TITLE = "声明长度大于缓冲禁出正式记录"
PATH = "/api/fence/codec/len-over-buffer/enforce"


def enforce_len_over_buffer(conn, session_code: str, hex_body: str, *, operator: str) -> dict:
    return cut_response(
        CUT_NO,
        TITLE,
        "待写",
        observation={
            "session_code": session_code,
            "hex_len": len(hex_body or ""),
            "operator": operator,
        },
    )
