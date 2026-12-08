"""切口 2：负长度或下溢长度禁推进游标。"""

from backend.bytefence.pending import cut_response

CUT_NO = 2
TITLE = "负长度或下溢长度禁推进游标"
PATH = "/api/fence/codec/len-underflow/block"


def block_len_underflow(conn, session_code: str, hex_body: str, *, operator: str) -> dict:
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
