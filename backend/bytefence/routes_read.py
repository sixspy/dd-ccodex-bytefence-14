"""读接口与样本投喂主链路。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.bytefence.auth import enter, leave, user_dep
from backend.bytefence.codec.frame import body_from_text, preview_tree
from backend.bytefence.cut_registry import all_cuts
from backend.bytefence.db import session
from backend.bytefence.lookup import Missing
from backend.bytefence.perf.snapshot import latest_snapshot
from backend.bytefence.persist.decode_journal_wal import get_journal_state
from backend.bytefence.records import list_records, record_stats, session_record_summary
from backend.bytefence.samples import list_decode_sessions, list_samples
from backend.bytefence.shadow import draft_board, list_drafts
from backend.bytefence.stream.decode_ingest import append_chunk, buffer_state, one_shot_ingest, preview_bytes
from backend.bytefence.vocab import session_badge, session_phase_rail

router = APIRouter(prefix="/api/fence", tags=["编解码读"])


class LoginIn(BaseModel):
    username: str
    password: str


class IngestIn(BaseModel):
    session_code: str
    stream_id: str = Field(min_length=1, default="default")
    body: str = ""
    encoding: str = "hex"


class PreviewIn(BaseModel):
    session_code: str
    body: str = ""
    encoding: str = "hex"


def _read(fn, *args, **kwargs):
    try:
        with session() as conn:
            return fn(conn, *args, **kwargs)
    except Missing as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/health")
def health():
    return {"ok": True, "service": "畸形字节流对抗编解码台"}


@router.post("/session/enter")
def session_enter(body: LoginIn):
    with session() as conn:
        found = enter(conn, body.username, body.password)
    if found is None:
        raise HTTPException(status_code=401, detail="工号或口令不对")
    return found


@router.post("/session/leave")
def session_leave(user: dict = Depends(user_dep)):
    with session() as conn:
        leave(conn, user["token"])
    return {"ok": True}


@router.get("/cuts")
def cuts(_user: dict = Depends(user_dep)):
    return {"cuts": all_cuts()}


@router.get("/samples")
def samples(_user: dict = Depends(user_dep)):
    return _read(list_samples)


@router.get("/sessions")
def decode_sessions(open_only: bool = False, _user: dict = Depends(user_dep)):
    rows = _read(list_decode_sessions, open_only)
    for row in rows:
        row["badge"] = session_badge(row.get("status", "open"))
        row["phase_rail"] = session_phase_rail(row.get("status", "open"))
    return rows


@router.get("/sessions/{session_code}/summary")
def session_summary(session_code: str, _user: dict = Depends(user_dep)):
    return _read(session_record_summary, session_code)


@router.get("/records")
def records(session_code: str | None = None, _user: dict = Depends(user_dep)):
    return _read(list_records, session_code)


@router.get("/records/stats")
def records_stats(_user: dict = Depends(user_dep)):
    return _read(record_stats)


@router.get("/isolated")
def isolated(session_code: str | None = None, _user: dict = Depends(user_dep)):
    return _read(list_drafts, session_code)


@router.get("/isolated/board")
def isolated_board(_user: dict = Depends(user_dep)):
    return _read(draft_board)


@router.get("/buffers")
def buffers(session_code: str | None = None, _user: dict = Depends(user_dep)):
    return _read(buffer_state, session_code)


@router.post("/ingest/chunk")
def ingest_chunk(body: IngestIn, user: dict = Depends(user_dep)):
    try:
        chunk = body_from_text(body.body, body.encoding)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    def _ingest(conn):
        result = append_chunk(conn, body.session_code, body.stream_id, chunk)
        result["operator"] = user["display_name"]
        return result

    return _read(_ingest)


@router.post("/ingest/oneshot")
def ingest_oneshot(body: PreviewIn, user: dict = Depends(user_dep)):
    try:
        raw = body_from_text(body.body, body.encoding)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    def _one(conn):
        result = one_shot_ingest(conn, body.session_code, raw)
        result["operator"] = user["display_name"]
        return result

    return _read(_one)


@router.post("/decode/preview")
def decode_preview(body: PreviewIn, user: dict = Depends(user_dep)):
    try:
        raw = body_from_text(body.body, body.encoding)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    def _preview(conn):
        tree = preview_bytes(conn, body.session_code, raw)
        tree["operator"] = user["display_name"]
        if raw:
            tree["raw_len"] = len(raw)
        return tree

    return _read(_preview)


@router.post("/decode/preview-raw")
def decode_preview_raw(body: PreviewIn, _user: dict = Depends(user_dep)):
    try:
        raw = body_from_text(body.body, body.encoding)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return preview_tree(raw)


@router.get("/perf/snapshot")
def perf_snapshot(_user: dict = Depends(user_dep)):
    return _read(latest_snapshot)


@router.get("/persist/journal/{session_code}")
def journal_state(session_code: str, _user: dict = Depends(user_dep)):
    return _read(get_journal_state, session_code)