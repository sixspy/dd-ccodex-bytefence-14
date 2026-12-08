"""切口 11：对齐填充谎称禁跳游标。"""

from backend.bytefence.pending import cut_response

CUT_NO = 11
TITLE = "对齐填充谎称禁跳游标"
PATH = "/api/fence/codec/pad-lie/block"


def block_pad_lie(conn, session_code: str, hex_body: str, *, operator: str) -> dict:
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
