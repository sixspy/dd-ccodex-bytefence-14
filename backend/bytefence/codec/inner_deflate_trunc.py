"""切口 4：内层压缩流截断禁写正式块。"""

from backend.bytefence.pending import cut_response

CUT_NO = 4
TITLE = "内层压缩流截断禁写正式块"
PATH = "/api/fence/codec/inner-deflate/trunc-drop"


def drop_deflate_trunc(conn, session_code: str, hex_body: str, *, operator: str) -> dict:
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
