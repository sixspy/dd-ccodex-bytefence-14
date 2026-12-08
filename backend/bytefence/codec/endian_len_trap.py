"""切口 6：大小端长度误读禁并入确认窗。"""

from backend.bytefence.pending import cut_response

CUT_NO = 6
TITLE = "大小端长度误读禁并入确认窗"
PATH = "/api/fence/codec/endian-len/trap"


def trap_endian_len(conn, session_code: str, hex_body: str, *, operator: str) -> dict:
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
