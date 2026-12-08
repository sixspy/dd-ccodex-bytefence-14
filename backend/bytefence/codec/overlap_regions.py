"""切口 7：区间重叠声明禁双写正式区。"""

from backend.bytefence.pending import cut_response

CUT_NO = 7
TITLE = "区间重叠声明禁双写正式区"
PATH = "/api/fence/codec/overlap-regions/block"


def block_overlap(conn, session_code: str, hex_body: str, *, operator: str) -> dict:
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
