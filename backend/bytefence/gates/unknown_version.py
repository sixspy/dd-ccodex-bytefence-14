"""切口 10：版本未登记禁升正式记录。"""

from backend.bytefence.pending import cut_response

CUT_NO = 10
TITLE = "版本未登记禁升正式记录"
PATH = "/api/fence/gates/unknown-version/block"


def block_unknown_version(conn, session_code: str, *, operator: str) -> dict:
    return cut_response(
        CUT_NO,
        TITLE,
        "待写",
        observation={"session_code": session_code, "operator": operator},
    )
