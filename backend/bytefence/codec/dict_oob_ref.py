"""切口 9：字典引用越界禁解析。"""

from backend.bytefence.pending import cut_response

CUT_NO = 9
TITLE = "字典引用越界禁解析"
PATH = "/api/fence/codec/dict-oob/block"


def block_dict_oob(conn, session_code: str, hex_body: str, *, operator: str) -> dict:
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
