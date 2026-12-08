"""切口 8：合法帧后尾随垃圾禁吞并入册。"""

from backend.bytefence.pending import cut_response

CUT_NO = 8
TITLE = "合法帧后尾随垃圾禁吞并入册"
PATH = "/api/fence/codec/trailing-garbage/reject"


def reject_trailing_garbage(conn, session_code: str, hex_body: str, *, operator: str) -> dict:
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
