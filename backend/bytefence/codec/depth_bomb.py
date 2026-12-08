"""切口 3：嵌套 TLV 深度炸弹须拒解不崩。"""

from backend.bytefence.pending import cut_response

CUT_NO = 3
TITLE = "嵌套 TLV 深度炸弹须拒解不崩"
PATH = "/api/fence/codec/depth-bomb/limit"


def limit_depth_bomb(conn, session_code: str, hex_body: str, *, operator: str) -> dict:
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
