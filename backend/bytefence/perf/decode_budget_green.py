"""切口 15：解码内存预算越阈禁标齐套绿。"""

from backend.bytefence.pending import cut_response

CUT_NO = 15
TITLE = "解码内存预算越阈禁标齐套绿"
PATH = "/api/fence/perf/decode-budget/block-green"


def block_budget_green(conn, *, operator: str) -> dict:
    return cut_response(CUT_NO, TITLE, "待写", observation={"operator": operator})
