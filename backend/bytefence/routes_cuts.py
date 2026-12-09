"""十五个切口 POST 入口。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.bytefence.auth import user_dep
from backend.bytefence.codec.crc_misalign import block_crc_misalign
from backend.bytefence.codec.depth_bomb import limit_depth_bomb
from backend.bytefence.codec.dict_oob_ref import block_dict_oob
from backend.bytefence.codec.endian_len_trap import trap_endian_len
from backend.bytefence.codec.inner_deflate_trunc import drop_deflate_trunc
from backend.bytefence.codec.len_over_buffer import enforce_len_over_buffer
from backend.bytefence.codec.len_underflow import block_len_underflow
from backend.bytefence.codec.overlap_regions import block_overlap
from backend.bytefence.codec.pad_lie import block_pad_lie
from backend.bytefence.codec.trailing_garbage import reject_trailing_garbage
from backend.bytefence.db import session
from backend.bytefence.gates.unknown_version import block_unknown_version
from backend.bytefence.lookup import Missing
from backend.bytefence.perf.decode_budget_green import block_budget_green
from backend.bytefence.persist.decode_journal_wal import (
    journal_contend,
    journal_drill,
    recover_journal,
)
from backend.bytefence.stream.dual_decoder_race import race_dual_decoder
from backend.bytefence.stream.mid_tag_break import block_mid_tag

router = APIRouter(prefix="/api/fence", tags=["编解码空桩"])


class SessionHexIn(BaseModel):
    session_code: str
    hex_body: str = ""


class SessionStreamIn(BaseModel):
    session_code: str
    stream_id: str = "default"


class SessionIn(BaseModel):
    session_code: str


class JournalIn(BaseModel):
    session_code: str
    last_block: int = 0


class JournalDrillIn(BaseModel):
    session_code: str
    confirmed: int = 6
    reset: bool = True


class JournalContendIn(BaseModel):
    session_code: str
    workers: int = 8


def _finish(fn, *args, **kwargs):
    try:
        with session() as conn:
            return fn(conn, *args, **kwargs)
    except Missing as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/codec/len-over-buffer/enforce")
def len_over_buffer_route(body: SessionHexIn, user: dict = Depends(user_dep)):
    return _finish(
        enforce_len_over_buffer,
        body.session_code,
        body.hex_body,
        operator=user["display_name"],
    )


@router.post("/codec/len-underflow/block")
def len_underflow_route(body: SessionHexIn, user: dict = Depends(user_dep)):
    return _finish(
        block_len_underflow,
        body.session_code,
        body.hex_body,
        operator=user["display_name"],
    )


@router.post("/codec/depth-bomb/limit")
def depth_bomb_route(body: SessionHexIn, user: dict = Depends(user_dep)):
    return _finish(limit_depth_bomb, body.session_code, body.hex_body, operator=user["display_name"])


@router.post("/codec/inner-deflate/trunc-drop")
def inner_deflate_route(body: SessionHexIn, user: dict = Depends(user_dep)):
    return _finish(drop_deflate_trunc, body.session_code, body.hex_body, operator=user["display_name"])


@router.post("/codec/crc-misalign/block")
def crc_misalign_route(body: SessionHexIn, user: dict = Depends(user_dep)):
    return _finish(block_crc_misalign, body.session_code, body.hex_body, operator=user["display_name"])


@router.post("/codec/endian-len/trap")
def endian_trap_route(body: SessionHexIn, user: dict = Depends(user_dep)):
    return _finish(trap_endian_len, body.session_code, body.hex_body, operator=user["display_name"])


@router.post("/codec/overlap-regions/block")
def overlap_route(body: SessionHexIn, user: dict = Depends(user_dep)):
    return _finish(block_overlap, body.session_code, body.hex_body, operator=user["display_name"])


@router.post("/codec/trailing-garbage/reject")
def trailing_route(body: SessionHexIn, user: dict = Depends(user_dep)):
    return _finish(reject_trailing_garbage, body.session_code, body.hex_body, operator=user["display_name"])


@router.post("/codec/dict-oob/block")
def dict_oob_route(body: SessionHexIn, user: dict = Depends(user_dep)):
    return _finish(block_dict_oob, body.session_code, body.hex_body, operator=user["display_name"])


@router.post("/gates/unknown-version/block")
def unknown_version_route(body: SessionIn, user: dict = Depends(user_dep)):
    return _finish(block_unknown_version, body.session_code, operator=user["display_name"])


@router.post("/codec/pad-lie/block")
def pad_lie_route(body: SessionHexIn, user: dict = Depends(user_dep)):
    return _finish(block_pad_lie, body.session_code, body.hex_body, operator=user["display_name"])


@router.post("/stream/mid-tag/block")
def mid_tag_route(body: SessionStreamIn, user: dict = Depends(user_dep)):
    return _finish(
        block_mid_tag,
        body.session_code,
        body.stream_id,
        operator=user["display_name"],
    )


@router.post("/stream/dual-decoder/race")
def dual_decoder_route(body: SessionStreamIn, user: dict = Depends(user_dep)):
    return _finish(
        race_dual_decoder,
        body.session_code,
        body.stream_id,
        operator=user["display_name"],
    )


@router.post("/persist/decode-journal/recover")
def journal_route(body: JournalIn, user: dict = Depends(user_dep)):
    return _finish(
        recover_journal,
        body.session_code,
        body.last_block,
        operator=user["display_name"],
    )


@router.post("/persist/decode-journal/drill")
def journal_drill_route(body: JournalDrillIn, user: dict = Depends(user_dep)):
    return _finish(
        journal_drill,
        body.session_code,
        confirmed=body.confirmed,
        reset=body.reset,
        operator=user["display_name"],
    )


@router.post("/persist/decode-journal/contend")
def journal_contend_route(body: JournalContendIn, user: dict = Depends(user_dep)):
    return _finish(
        journal_contend,
        body.session_code,
        workers=body.workers,
        operator=user["display_name"],
    )


@router.post("/perf/decode-budget/block-green")
def budget_green_route(user: dict = Depends(user_dep)):
    return _finish(block_budget_green, operator=user["display_name"])