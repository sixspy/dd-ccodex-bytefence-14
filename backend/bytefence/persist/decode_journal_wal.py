"""切口 14：解码日志半写恢复后禁丢已确认块号。"""

from backend.bytefence.pending import cut_response

CUT_NO = 14
TITLE = "解码日志半写恢复后禁丢已确认块号"
PATH = "/api/fence/persist/decode-journal/recover"


def recover_journal(conn, session_code: str, last_block: int, *, operator: str) -> dict:
    return cut_response(
        CUT_NO,
        TITLE,
        "待写",
        observation={
            "session_code": session_code,
            "last_block": last_block,
            "operator": operator,
        },
    )
