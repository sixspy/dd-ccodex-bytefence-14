"""十五个切口名册。"""

from backend.bytefence.codec import (
    crc_misalign,
    depth_bomb,
    dict_oob_ref,
    endian_len_trap,
    inner_deflate_trunc,
    len_over_buffer,
    len_underflow,
    overlap_regions,
    pad_lie,
    trailing_garbage,
)
from backend.bytefence.gates import unknown_version
from backend.bytefence.perf import decode_budget_green
from backend.bytefence.persist import decode_journal_wal
from backend.bytefence.stream import dual_decoder_race, mid_tag_break

MODULES = (
    len_over_buffer,
    len_underflow,
    depth_bomb,
    inner_deflate_trunc,
    crc_misalign,
    endian_len_trap,
    overlap_regions,
    trailing_garbage,
    dict_oob_ref,
    unknown_version,
    pad_lie,
    mid_tag_break,
    dual_decoder_race,
    decode_journal_wal,
    decode_budget_green,
)


def all_cuts() -> list[dict]:
    found = [
        {"cut": mod.CUT_NO, "title": mod.TITLE, "path": mod.PATH, "method": "POST"}
        for mod in MODULES
    ]
    found.sort(key=lambda item: item["cut"])
    return found