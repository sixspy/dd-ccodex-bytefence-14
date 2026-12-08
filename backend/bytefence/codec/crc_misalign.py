"""切口 5：CRC 区与载荷错位禁入册。"""

from backend.bytefence.pending import cut_response

CUT_NO = 5
TITLE = "CRC 区与载荷错位禁入册"
PATH = "/api/fence/codec/crc-misalign/block"


def block_crc_misalign(conn, session_code: str, hex_body: str, *, operator: str) -> dict:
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
