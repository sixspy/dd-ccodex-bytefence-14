"""切口 14：解码日志半写恢复后禁丢已确认块号。

当班口径（选定即不改口）：**甲路径 ``A_freeze_monotonic``**

1. 拉起恢复后，已确认块号冻结在断点前最后一个“完整帧 + fsync”的最大值；
   半写残帧只被扫描识别、隔离到隔离草稿台，绝不参与高水位计算。
2. 高水位 ``journal_hwm`` 走单调 CAS（SQL + 会话级 flock，跨进程/线程串行），
   任何恢复路径（手动 / 启动自动 / 并发争用）都只能持平或向前。
3. 正式记录册以 ``(session_code, block_no)`` 部分唯一索引 + 下行改写触发器 +
   服务层核对三重守卫，拒绝用更小块号覆盖已成行；恢复只补缺失行，从不 UPDATE。
4. “恢复齐套绿”必须同时满足三面核对：确认序持久面（WAL 帧 == 高水位、块连续）、
   正式记录册（每块恰有一行、id 稳定、无冲突）、恢复面（墙钟在预算内、无越界提示）。
   任一面不达标只亮红，绝不假绿。

本模块**不**实现乙路径的“草稿记恢复意图 → 核对闸 → 正式块号向前挪”流程；
隔离草稿台在此只接收半写残帧痕迹（它本来就是畸形/残写的隔离面）。
"""

from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from backend.bytefence.clock import now_text
from backend.bytefence.db import session as db_session
from backend.bytefence.lookup import Missing, require_session
from backend.bytefence.persist import journal_log as jl

CUT_NO = 14
TITLE = "解码日志半写恢复后禁丢已确认块号"
PATH = "/api/fence/persist/decode-journal/recover"

POLICY = "A_freeze_monotonic"
POLICY_LABEL = "甲路径·断点前最大值冻结，正式册拒回缩覆盖"
CANONICAL_SESSION = "SMP-WAL-RESUME-14"

# 单次恢复墙钟预算（本地少量帧；含锁等待与三面核对）。第二轴硬指标。
RECOVERY_BUDGET_MS = 5000.0

TORN_DRAFT_REASON = "解码日志半写残帧"


class BlockRegressionError(RuntimeError):
    """试图把已确认块号向小改写（甲口径硬禁止）。"""


# --------------------------------------------------------------------------- #
# 基础读写
# --------------------------------------------------------------------------- #

def ensure_wal_session(conn, session_code: str, operator: str = "值班员") -> None:
    row = conn.execute(
        "SELECT session_code FROM decode_sessions WHERE session_code = ?",
        (session_code,),
    ).fetchone()
    if row is None:
        conn.execute(
            """
            INSERT INTO decode_sessions (session_code, label, operator_name, opened_at, status)
            VALUES (?, ?, ?, ?, 'open')
            """,
            (
                session_code,
                "bytefence-14 半写日志恢复会话（甲口径）",
                operator or "值班员",
                now_text(),
            ),
        )


def _hwm_row(conn, session_code: str):
    return conn.execute(
        "SELECT * FROM journal_hwm WHERE session_code = ?", (session_code,)
    ).fetchone()


def _event(
    conn,
    session_code: str,
    event_type: str,
    *,
    from_block: int | None = None,
    to_block: int | None = None,
    detail: str = "",
    wall_ms: float | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO journal_recovery_events
            (session_code, event_type, from_block, to_block, detail, wall_ms, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (session_code, event_type, from_block, to_block, detail, wall_ms, now_text()),
    )


def _official_rows(conn, session_code: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT id, session_code, record_id, title, block_no, journal_seq
        FROM official_records
        WHERE session_code = ? AND block_no IS NOT NULL
        ORDER BY block_no ASC, id ASC
        """,
        (session_code,),
    ).fetchall()
    return [dict(r) for r in rows]


# --------------------------------------------------------------------------- #
# 正向确认：投喂台把一个解码完成的块写入 WAL 并落正式册
# --------------------------------------------------------------------------- #

def confirm_block(
    conn,
    session_code: str,
    block_no: int,
    record: dict[str, Any],
    *,
    operator: str = "投喂台",
) -> dict:
    """确认一个块：先 fsync WAL 帧（持久点），再写确认序索引与正式记录册。

    块号必须严格大于当前高水位（单调向前）；否则抛 ``BlockRegressionError``，
    绝不写入更小的块号。
    """
    block_no = int(block_no)
    if block_no <= 0:
        raise BlockRegressionError(f"块号必须为正整数，收到 {block_no}")

    with jl.session_lock(session_code):
        ensure_wal_session(conn, session_code, operator)
        hwm = _hwm_row(conn, session_code)
        current = int(hwm["hwm_block"]) if hwm is not None else 0
        if block_no <= current:
            raise BlockRegressionError(
                f"块号回缩被拒：候选 {block_no} <= 已确认高水位 {current}（{session_code}）"
            )
        seq = int(hwm["hwm_seq"]) + 1 if hwm is not None else 1

        payload = dict(record or {})
        payload.setdefault("block_no", block_no)
        frame, crc = jl.build_frame(seq=seq, block_no=block_no, payload=payload)
        jl.append_frame(jl.journal_path(session_code), frame, fsync=True)

        record_id = str(record.get("record_id") or f"WAL-B{block_no}")
        title = str(record.get("title") or f"WAL 块 {block_no}")
        body = str(record.get("body") or "")
        payload_json = json.dumps(record, ensure_ascii=False)

        conn.execute(
            """
            INSERT INTO decode_journal_entries
                (session_code, seq, block_no, record_id, title, payload_json, frame_crc, state, written_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'confirmed', ?)
            """,
            (session_code, seq, block_no, record_id, title, payload_json, crc, now_text()),
        )
        cur = conn.execute(
            """
            INSERT INTO official_records
              (session_code, record_id, title, body, payload_json, decoded_at,
               container_version, official, block_no, journal_seq)
            VALUES (?, ?, ?, ?, ?, ?, 1, 1, ?, ?)
            """,
            (
                session_code,
                record_id,
                title,
                body,
                payload_json,
                now_text(),
                block_no,
                seq,
            ),
        )
        official_id = int(cur.lastrowid)

        if hwm is None:
            conn.execute(
                """
                INSERT INTO journal_hwm
                  (session_code, policy, hwm_block, hwm_seq, checkpoint_block,
                   status, recover_count, updated_at)
                VALUES (?, ?, ?, ?, 0, 'open', 0, ?)
                """,
                (session_code, POLICY, block_no, seq, now_text()),
            )
        else:
            conn.execute(
                """
                UPDATE journal_hwm
                   SET hwm_block = ?, hwm_seq = ?, status = 'open', updated_at = ?
                 WHERE session_code = ?
                """,
                (block_no, seq, now_text(), session_code),
            )
        _event(
            conn,
            session_code,
            "block_confirmed",
            to_block=block_no,
            detail=f"operator={operator} record={record_id} official_id={official_id} seq={seq}",
        )
        return {
            "ok": True,
            "session_code": session_code,
            "block_no": block_no,
            "seq": seq,
            "official_id": official_id,
            "hwm_block": block_no,
        }


# --------------------------------------------------------------------------- #
# 演练现场：布置“1..N 已确认 + checkpoint 滞后 + 下一帧半写掐断”
# --------------------------------------------------------------------------- #

def _canonical_record(block_no: int) -> dict:
    # 走真实 BF02 编码器/解码器，保证 WAL 载荷就是解码产物而非空壳。
    from backend.bytefence.codec.frame import decode_container, encode_payload_record

    rid = f"REC-WAL14-B{block_no:02d}"
    raw = encode_payload_record(
        rid,
        f"bytefence-14 第 {block_no} 块正式记录",
        f"会话 {CANONICAL_SESSION} 断点前第 {block_no} 个完整确认块",
    )
    parsed = decode_container(raw)
    rec = dict(parsed.records[0])
    rec["block_no"] = block_no
    return rec


def arm_scenario(
    conn,
    session_code: str,
    *,
    confirmed: int = 6,
    torn_block: int | None = None,
    checkpoint_block: int = 3,
    reset: bool = True,
    operator: str = "演练员",
) -> dict:
    """布置可反复复现的半写现场。

    reset=True 时先清空该会话的 WAL/高水位/带块号正式行/残帧隔离痕迹，
    再依次确认 1..confirmed，写入滞后 checkpoint（默认停在 3），
    最后把 torn_block（默认 confirmed+1）的完整帧只写前缀，模拟掐断半写。
    """
    confirmed = int(confirmed)
    torn_block = int(torn_block if torn_block is not None else confirmed + 1)
    checkpoint_block = min(int(checkpoint_block), confirmed)

    if reset:
        jl.journal_path(session_code).unlink(missing_ok=True)
        conn.execute("DELETE FROM journal_recovery_events WHERE session_code = ?", (session_code,))
        conn.execute("DELETE FROM decode_journal_entries WHERE session_code = ?", (session_code,))
        conn.execute("DELETE FROM journal_hwm WHERE session_code = ?", (session_code,))
        conn.execute(
            "DELETE FROM official_records WHERE session_code = ? AND block_no IS NOT NULL",
            (session_code,),
        )
        conn.execute(
            "DELETE FROM isolated_drafts WHERE session_code = ? AND reason = ?",
            (session_code, TORN_DRAFT_REASON),
        )

    ensure_wal_session(conn, session_code, operator)

    for b in range(1, confirmed + 1):
        confirm_block(conn, session_code, b, _canonical_record(b), operator=operator)

    # 周期性 checkpoint 滞后：checkpoint 记到 3，块 4..6 只在 WAL 里。
    conn.execute(
        """
        INSERT INTO journal_hwm (session_code, policy, hwm_block, hwm_seq, checkpoint_block,
                                  status, recover_count, updated_at)
        VALUES (?, ?, ?, ?, ?, 'armed', 0, ?)
        ON CONFLICT(session_code) DO UPDATE SET
          checkpoint_block = excluded.checkpoint_block,
          updated_at = excluded.updated_at
        """,
        (session_code, POLICY, confirmed, confirmed, checkpoint_block, now_text()),
    )

    # 半写残尾：构造块 torn_block 的完整帧，只落前 HEADER_LEN+10 字节即“被掐断”。
    torn_payload = _canonical_record(torn_block)
    torn_payload["block_no"] = torn_block
    full_frame, _crc = jl.build_frame(seq=confirmed + 1, block_no=torn_block, payload=torn_payload)
    cut = min(len(full_frame), jl.HEADER_LEN + 10)
    jl.append_raw_tail(jl.journal_path(session_code), full_frame[:cut])

    _event(
        conn,
        session_code,
        "drill_half_write",
        to_block=torn_block,
        detail=(
            f"已确认 1..{confirmed}（hwm={confirmed}，checkpoint={checkpoint_block}）；"
            f"块 {torn_block} 帧仅写入 {cut}/{len(full_frame)} 字节后进程掐断"
        ),
    )
    return {
        "armed": True,
        "session_code": session_code,
        "confirmed_blocks": confirmed,
        "pre_break_max_block": confirmed,
        "checkpoint_block": checkpoint_block,
        "torn_block": torn_block,
        "torn_prefix_len": cut,
        "torn_frame_len": len(full_frame),
        "journal_path": str(jl.journal_path(session_code)),
        "torn_offset_note": "以恢复扫描报告的 torn.offset 为准",
    }


def seed_canonical_wal14(conn) -> dict:
    """冷灌库时为 SMP-WAL-RESUME-14 预置“投喂台留下半截日志”的现场（仅首次）。"""
    if jl.journal_path(CANONICAL_SESSION).exists() or _hwm_row(conn, CANONICAL_SESSION) is not None:
        return {"seeded": False, "reason": "wal_state_present"}
    ensure_wal_session(conn, CANONICAL_SESSION, "seed")
    summary = arm_scenario(
        conn,
        CANONICAL_SESSION,
        confirmed=6,
        torn_block=7,
        checkpoint_block=3,
        reset=True,
        operator="seed",
    )
    return {"seeded": True, **summary}


# --------------------------------------------------------------------------- #
# 三面核对闸（只读投影；绿不绿由它说了算）
# --------------------------------------------------------------------------- #

def evaluate_gate(
    *,
    scan: jl.JournalScan,
    hwm,
    official_rows: list[dict],
    wall_ms: float | None,
    budget_ms: float = RECOVERY_BUDGET_MS,
    hint_beyond: dict | None = None,
) -> dict:
    frame_blocks = sorted(f.block_no for f in scan.frames)
    block_set = set(frame_blocks)
    file_hwm = max(frame_blocks, default=0)
    db_hwm = int(hwm["hwm_block"]) if hwm is not None else 0
    cp = int(hwm["checkpoint_block"]) if hwm is not None else 0
    frozen = max(file_hwm, db_hwm, cp)

    wal_missing = [b for b in range(1, file_hwm + 1) if b not in block_set]

    off_blocks = [int(r["block_no"]) for r in official_rows if r.get("block_no") is not None]
    off_set = set(off_blocks)
    book_missing = [b for b in range(1, frozen + 1) if b not in off_set]
    off_max = max(off_blocks, default=0)
    duplicates = sorted({b for b in off_blocks if off_blocks.count(b) > 1})

    rid_by_block = {int(r["block_no"]): str(r.get("record_id") or "") for r in official_rows}
    conflicts: list[dict] = []
    for frame in scan.frames:
        existing_rid = rid_by_block.get(frame.block_no)
        frame_rid = str(frame.payload.get("record_id") or f"WAL-B{frame.block_no}")
        if existing_rid is not None and existing_rid != frame_rid:
            conflicts.append(
                {
                    "block_no": frame.block_no,
                    "official_record_id": existing_rid,
                    "journal_record_id": frame_rid,
                    "action": "refuse_overwrite",
                }
            )

    persistence_ok = frozen > 0 and file_hwm == frozen and not wal_missing
    registry_ok = (
        frozen > 0
        and not book_missing
        and not duplicates
        and not conflicts
        and off_max == frozen
        and len(off_blocks) == frozen
    )
    wall_ok = wall_ms is None or wall_ms <= budget_ms
    complete_ok = frozen > 0 and wall_ok and hint_beyond is None

    reasons: list[str] = []
    if frozen == 0:
        reasons.append("尚无任何完整确认帧")
    if file_hwm != frozen:
        reasons.append(f"WAL 文件高水位 {file_hwm} 低于持久高水位 {frozen}")
    if wal_missing:
        reasons.append(f"确认序缺块 {wal_missing}")
    if book_missing:
        reasons.append(f"正式册缺块行 {book_missing}（恢复应补登）")
    if duplicates:
        reasons.append(f"正式册块号重复 {duplicates}")
    if conflicts:
        reasons.append(f"正式册与日志记录冲突 {[c['block_no'] for c in conflicts]}")
    if off_max != frozen and frozen > 0:
        reasons.append(f"正式册最大块 {off_max} 与冻结高水位 {frozen} 不一致")
    if not wall_ok:
        reasons.append(f"恢复墙钟 {wall_ms:.1f}ms 超过预算 {budget_ms:.0f}ms")
    if hint_beyond is not None:
        reasons.append(
            f"上报末块 {hint_beyond.get('sent')} 超出持久面 {hint_beyond.get('durable')}，"
            "无证据不得向前挪"
        )

    green = persistence_ok and registry_ok and complete_ok

    return {
        "green": green,
        "reasons": reasons,
        "frozen_block": frozen,
        "confirmation_persistence": {
            "ok": persistence_ok,
            "hwm_block": frozen,
            "file_hwm_block": file_hwm,
            "db_hwm_block": db_hwm,
            "checkpoint_block": cp,
            "frame_count": len(scan.frames),
            "seq_max": scan.max_seq,
            "wal_missing_blocks": wal_missing,
            "torn_detected": scan.torn is not None,
            "torn_reason": scan.torn.reason if scan.torn else "",
        },
        "official_registry": {
            "ok": registry_ok,
            "max_block": off_max,
            "row_count": len(off_blocks),
            "blocks": off_blocks,
            "missing_blocks": book_missing,
            "duplicate_blocks": duplicates,
            "conflicts": conflicts,
            "stable_row_ids": [int(r["id"]) for r in official_rows],
        },
        "recovery_complete": {
            "ok": complete_ok,
            "wall_ms": wall_ms,
            "budget_ms": budget_ms,
            "wall_ok": wall_ok,
            "hint_beyond_durable": hint_beyond,
        },
    }


# --------------------------------------------------------------------------- #
# 半写残帧隔离（指纹去重：同一段残尾反复恢复只留一条草稿）
# --------------------------------------------------------------------------- #

def _quarantine_torn(conn, session_code: str, torn: jl.TornTail) -> tuple[int | None, str, bool]:
    hwm = _hwm_row(conn, session_code)
    fingerprint = torn.fingerprint()
    if (
        hwm is not None
        and hwm["torn_fingerprint"] == fingerprint
        and hwm["torn_draft_id"] is not None
    ):
        return int(hwm["torn_draft_id"]), fingerprint, True

    preview = torn.partial[:120].hex()
    cur = conn.execute(
        """
        INSERT INTO isolated_drafts (session_code, reason, hex_preview, isolated_at, byte_len)
        VALUES (?, ?, ?, ?, ?)
        """,
        (session_code, TORN_DRAFT_REASON, preview, now_text(), len(torn.partial)),
    )
    draft_id = int(cur.lastrowid)
    conn.execute(
        """
        UPDATE journal_hwm
           SET torn_detected = 1, torn_offset = ?, torn_fingerprint = ?, torn_draft_id = ?
         WHERE session_code = ?
        """,
        (torn.offset, fingerprint, draft_id, session_code),
    )
    _event(
        conn,
        session_code,
        "torn_tail_quarantined",
        detail=f"{torn.reason}；offset={torn.offset}；残帧 {len(torn.partial)} 字节；"
        f"草稿 id={draft_id}；fp={fingerprint}",
    )
    return draft_id, fingerprint, False


# --------------------------------------------------------------------------- #
# 恢复主流程（甲口径）
# --------------------------------------------------------------------------- #

def run_recovery(
    conn,
    session_code: str,
    last_block: int = 0,
    *,
    operator: str = "值班员",
    budget_ms: float = RECOVERY_BUDGET_MS,
) -> dict:
    """执行一次恢复并返回三面核对报告。路由 / 启动自恢复 / 并发压测都走这里。"""
    started = time.perf_counter()
    require_session(conn, session_code)
    reported = int(last_block or 0)
    refused_hints: list[dict] = []
    hint_beyond: dict | None = None
    lock_waited_ms = 0.0
    lock_busy = False

    try:
        with jl.session_lock(session_code, timeout_s=5.0):
            lock_waited_ms = (time.perf_counter() - started) * 1000.0
            report = _recovery_locked(
                conn,
                session_code,
                reported,
                operator=operator,
                started=started,
                budget_ms=budget_ms,
                refused_hints=refused_hints,
                hint_beyond_holder={"value": None},
            )
            hint_beyond = report.pop("_hint_beyond", None)
    except jl.JournalLockBusy as exc:
        lock_busy = True
        wall_ms = round((time.perf_counter() - started) * 1000.0, 2)
        _event(conn, session_code, "recovery_lock_busy", detail=str(exc), wall_ms=wall_ms)
        report = {
            "pending": False,
            "implemented": True,
            "cut": CUT_NO,
            "title": TITLE,
            "policy": POLICY,
            "session_code": session_code,
            "operator": operator,
            "green": False,
            "status": "lock_busy",
            "recovery_wall_ms": wall_ms,
            "budget_limit_ms": budget_ms,
            "detail": "另一路恢复持有会话锁，本次未推进块号（争用被串行化）",
            "error": str(exc),
        }

    report["lock_wait_ms"] = round(lock_waited_ms, 2)
    report["lock_busy"] = lock_busy
    return report


def _recovery_locked(
    conn,
    session_code: str,
    reported: int,
    *,
    operator: str,
    started: float,
    budget_ms: float,
    refused_hints: list[dict],
    hint_beyond_holder: dict,
) -> dict:
    scan = jl.scan_journal(jl.journal_path(session_code))
    hwm = _hwm_row(conn, session_code)

    file_hwm = scan.file_hwm
    db_hwm = int(hwm["hwm_block"]) if hwm is not None else 0
    cp = int(hwm["checkpoint_block"]) if hwm is not None else 0
    frozen = max(file_hwm, db_hwm, cp)

    # 确保高水位行存在，随后做单调 CAS 推进（锁内读改写，不可能下行）。
    if hwm is None:
        conn.execute(
            """
            INSERT INTO journal_hwm
              (session_code, policy, hwm_block, hwm_seq, checkpoint_block,
               status, recover_count, updated_at)
            VALUES (?, ?, ?, ?, ?, 'recovering', 1, ?)
            """,
            (session_code, POLICY, frozen, scan.max_seq, cp, now_text()),
        )
        hwm = _hwm_row(conn, session_code)
        recover_count = 1
        regression_refused_total = 0
    else:
        recover_count = int(hwm["recover_count"] or 0) + 1
        regression_refused_total = int(hwm["regression_refused"] or 0)

    new_hwm_block = max(int(hwm["hwm_block"] or 0), frozen)
    new_hwm_seq = max(int(hwm["hwm_seq"] or 0), scan.max_seq)

    # 确认序索引按扫描结果幂等补登（UNIQUE(session,seq)）。
    for frame in scan.frames:
        conn.execute(
            """
            INSERT OR IGNORE INTO decode_journal_entries
              (session_code, seq, block_no, record_id, title, payload_json,
               frame_crc, state, written_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'confirmed', ?)
            """,
            (
                session_code,
                frame.seq,
                frame.block_no,
                str(frame.payload.get("record_id") or f"WAL-B{frame.block_no}"),
                str(frame.payload.get("title") or ""),
                json.dumps(frame.payload, ensure_ascii=False),
                frame.crc,
                now_text(),
            ),
        )

    # 半写残帧隔离（指纹去重）。
    draft_id: int | None = None
    torn_reused = False
    if scan.torn is not None:
        draft_id, _fp, torn_reused = _quarantine_torn(conn, session_code, scan.torn)

    # 正式记录册 reconcile：只为日志中已确认、册中缺失的块补行；已有行绝不 UPDATE。
    inserted_ids: list[int] = []
    for frame in sorted(scan.frames, key=lambda f: f.block_no):
        block = frame.block_no
        existing = conn.execute(
            "SELECT id, record_id FROM official_records WHERE session_code = ? AND block_no = ?",
            (session_code, block),
        ).fetchone()
        if existing is not None:
            continue
        rec = frame.payload
        cur = conn.execute(
            """
            INSERT INTO official_records
              (session_code, record_id, title, body, payload_json, decoded_at,
               container_version, official, block_no, journal_seq)
            VALUES (?, ?, ?, ?, ?, ?, 1, 1, ?, ?)
            """,
            (
                session_code,
                str(rec.get("record_id") or f"WAL-B{block}"),
                str(rec.get("title") or f"WAL 块 {block}"),
                str(rec.get("body") or ""),
                json.dumps(rec, ensure_ascii=False),
                now_text(),
                block,
                frame.seq,
            ),
        )
        inserted_ids.append(int(cur.lastrowid))

    # 操作者上报的“拉起前末确认块号”只作交叉核对，永远不是权威写入值。
    if reported > 0:
        if reported < new_hwm_block:
            refused_hints.append(
                {
                    "sent_last_block": reported,
                    "durable_floor": new_hwm_block,
                    "action": "rejected_smaller_authority",
                    "note": "更小末块不得覆盖断点前已确认最大值",
                }
            )
            regression_refused_total += 1
            _event(
                conn,
                session_code,
                "hint_regression_refused",
                from_block=reported,
                to_block=new_hwm_block,
                detail=f"operator={operator} 上报 {reported} 小于冻结高水位 {new_hwm_block}，已拒绝",
            )
        elif reported > new_hwm_block:
            hint_beyond_holder["value"] = {
                "sent": reported,
                "durable": new_hwm_block,
                "action": "do_not_advance_without_durable_evidence",
            }
            _event(
                conn,
                session_code,
                "hint_beyond_durable",
                from_block=new_hwm_block,
                to_block=reported,
                detail="上报末块超出持久面，禁止凭口头值向前挪",
            )
        else:
            _event(
                conn,
                session_code,
                "hint_matches_frozen",
                from_block=reported,
                to_block=reported,
                detail=f"operator={operator} 上报末块与冻结值一致",
            )

    wall_ms = round((time.perf_counter() - started) * 1000.0, 2)
    official_rows = _official_rows(conn, session_code)
    gate = evaluate_gate(
        scan=scan,
        hwm={**dict(hwm), "hwm_block": new_hwm_block, "hwm_seq": new_hwm_seq},
        official_rows=official_rows,
        wall_ms=wall_ms,
        budget_ms=budget_ms,
        hint_beyond=hint_beyond_holder["value"],
    )
    green = bool(gate["green"])
    status = "frozen_ok" if green else "gate_blocked"

    conn.execute(
        """
        UPDATE journal_hwm
           SET hwm_block = ?, hwm_seq = ?, status = ?, last_green = ?,
               recover_count = ?, regression_refused = ?,
               last_recover_ms = ?, last_recovered_at = ?, updated_at = ?
         WHERE session_code = ?
        """,
        (
            new_hwm_block,
            new_hwm_seq,
            status,
            1 if green else 0,
            recover_count,
            regression_refused_total,
            wall_ms,
            now_text(),
            now_text(),
            session_code,
        ),
    )
    _event(
        conn,
        session_code,
        "recovery_ok" if green else "gate_blocked",
        to_block=new_hwm_block,
        wall_ms=wall_ms,
        detail=(
            f"policy={POLICY} frozen={new_hwm_block} green={green} "
            f"frames={len(scan.frames)} torn={scan.torn is not None} "
            f"inserted_official={len(inserted_ids)} reasons={gate['reasons']}"
        ),
    )

    if green:
        detail = (
            f"甲口径恢复完成：确认块号冻结在断点前最大值 {new_hwm_block}，"
            f"半写残帧{'已隔离（草稿#' + str(draft_id) + '）' if draft_id else '无'}，"
            f"正式册 {len(official_rows)} 行块号对齐且未改写旧行，"
            f"三面核对齐套，耗时 {wall_ms:.1f}ms（预算 {budget_ms:.0f}ms）。"
        )
    else:
        detail = f"恢复未达三面齐套，看板不得亮绿：{'; '.join(gate['reasons'])}"

    return {
        "pending": False,
        "implemented": True,
        "cut": CUT_NO,
        "title": TITLE,
        "policy": POLICY,
        "policy_label": POLICY_LABEL,
        "session_code": session_code,
        "operator": operator,
        "recovered_at": now_text(),
        "reported_last_block": reported or None,
        "pre_break_max_block": new_hwm_block,
        "durable_hwm_block": new_hwm_block,
        "confirmed_block": new_hwm_block,
        "file_hwm_block": file_hwm,
        "db_hwm_block": db_hwm,
        "checkpoint_block": cp,
        "recovery_wall_ms": wall_ms,
        "budget_limit_ms": budget_ms,
        "wall_ok": wall_ms <= budget_ms,
        "torn_tail": scan.torn.to_dict() if scan.torn else None,
        "quarantined_draft_id": draft_id,
        "torn_quarantine_reused": torn_reused,
        "refused_hints": refused_hints,
        "registry_conflicts": gate["official_registry"]["conflicts"],
        "reconciled_official_ids": inserted_ids,
        "surfaces": {
            "confirmation_persistence": gate["confirmation_persistence"],
            "official_registry": gate["official_registry"],
            "recovery_complete": gate["recovery_complete"],
        },
        "gate_reasons": gate["reasons"],
        "green": green,
        "status": status,
        "detail": detail,
        "_hint_beyond": hint_beyond_holder["value"],
    }


# 路由保留的历史签名（routes_cuts 以位置参数调用）。
def recover_journal(conn, session_code: str, last_block: int = 0, *, operator: str = "值班员") -> dict:
    return run_recovery(conn, session_code, last_block, operator=operator)


# --------------------------------------------------------------------------- #
# 只读状态（供 GET 接口 / 看板 / 前端面板）
# --------------------------------------------------------------------------- #

def get_journal_state(conn, session_code: str) -> dict:
    require_session(conn, session_code)
    scan = jl.scan_journal(jl.journal_path(session_code))
    hwm = _hwm_row(conn, session_code)
    official_rows = _official_rows(conn, session_code)
    wall_ms = float(hwm["last_recover_ms"]) if hwm is not None and hwm["last_recover_ms"] else None
    gate = evaluate_gate(
        scan=scan,
        hwm=hwm,
        official_rows=official_rows,
        wall_ms=wall_ms,
    )
    events = [
        dict(r)
        for r in conn.execute(
            """
            SELECT id, event_type, from_block, to_block, detail, wall_ms, created_at
              FROM journal_recovery_events
             WHERE session_code = ?
             ORDER BY id DESC LIMIT 18
            """,
            (session_code,),
        ).fetchall()
    ]
    return {
        "session_code": session_code,
        "policy": POLICY,
        "policy_label": POLICY_LABEL,
        "budget_ms": RECOVERY_BUDGET_MS,
        "journal_file": str(jl.journal_path(session_code)),
        "journal_exists": jl.journal_path(session_code).exists(),
        "scan": {
            "size": scan.size,
            "valid_bytes": scan.valid_bytes,
            "frame_count": len(scan.frames),
            "file_hwm_block": scan.file_hwm,
            "max_seq": scan.max_seq,
            "torn": scan.torn.to_dict() if scan.torn else None,
        },
        "hwm": dict(hwm) if hwm is not None else None,
        "confirmed_block": int(hwm["hwm_block"]) if hwm is not None else scan.file_hwm,
        "green": bool(hwm is not None and hwm["last_green"] == 1),
        "status": hwm["status"] if hwm is not None else "not_initialized",
        "live_gate": gate,
        "official_blocks": official_rows,
        "events": events,
    }


def journal_board_summary(conn) -> dict:
    """内存与稳定看板用：所有 WAL 会话的三面状态摘要（权威绿灯取最近一次恢复落库值）。"""
    codes = {r["session_code"] for r in conn.execute("SELECT session_code FROM journal_hwm").fetchall()}
    codes.update(jl.list_journal_session_codes())
    items: list[dict] = []
    for code in sorted(codes):
        try:
            state = get_journal_state(conn, code)
        except Missing:
            continue
        hwm = state["hwm"] or {}
        items.append(
            {
                "session_code": code,
                "policy": POLICY,
                "status": state["status"],
                "confirmed_block": state["confirmed_block"],
                "green": state["green"],
                "live_green": state["live_gate"]["green"],
                "recovery_wall_ms": hwm.get("last_recover_ms"),
                "budget_ms": RECOVERY_BUDGET_MS,
                "recover_count": hwm.get("recover_count", 0),
                "regression_refused": hwm.get("regression_refused", 0),
                "torn_detected": bool(hwm.get("torn_detected")),
                "official_rows": len(state["official_blocks"]),
            }
        )
    canonical = next((i for i in items if i["session_code"] == CANONICAL_SESSION), None)
    return {
        "policy": POLICY,
        "policy_label": POLICY_LABEL,
        "budget_ms": RECOVERY_BUDGET_MS,
        "sessions": items,
        "canonical": canonical,
        "all_green": bool(items) and all(i["green"] for i in items),
    }


def autorecover_on_boot(conn, *, operator: str = "process-restart") -> dict:
    """进程拉起时对所有留有日志/高水位的会话执行一次甲口径恢复（启动即再起恢复）。"""
    if os.environ.get("BYTEFENCE_WAL_AUTORECOVER", "1") == "0":
        return {"skipped": True, "reason": "BYTEFENCE_WAL_AUTORECOVER=0"}
    codes = set(jl.list_journal_session_codes())
    codes.update(r["session_code"] for r in conn.execute("SELECT session_code FROM journal_hwm").fetchall())
    results: list[dict] = []
    for code in sorted(codes):
        exists = conn.execute(
            "SELECT 1 FROM decode_sessions WHERE session_code = ?", (code,)
        ).fetchone()
        if not exists:
            continue
        try:
            rep = run_recovery(conn, code, 0, operator=operator)
            results.append(
                {
                    "session_code": code,
                    "green": rep["green"],
                    "confirmed_block": rep["confirmed_block"],
                    "wall_ms": rep["recovery_wall_ms"],
                }
            )
        except Exception as exc:  # 启动恢复永不拖垮进程
            results.append({"session_code": code, "error": f"{type(exc).__name__}: {exc}"})
    return {"autorecovered": results}


# --------------------------------------------------------------------------- #
# 演练与争用压测入口（供 UI / 终端探测反复复现）
# --------------------------------------------------------------------------- #

def journal_drill(
    conn,
    session_code: str,
    *,
    confirmed: int = 6,
    reset: bool = True,
    operator: str = "演练员",
) -> dict:
    session_exists = conn.execute(
        "SELECT 1 FROM decode_sessions WHERE session_code = ?", (session_code,)
    ).fetchone()
    if session_exists is None:
        ensure_wal_session(conn, session_code, operator)
    summary = arm_scenario(
        conn, session_code, confirmed=confirmed, reset=reset, operator=operator
    )
    state = get_journal_state(conn, session_code)
    return {
        "pending": False,
        "implemented": True,
        "cut": CUT_NO,
        "title": TITLE,
        "drill": True,
        "policy": POLICY,
        "session_code": session_code,
        "arm": summary,
        "known_last_block": int(confirmed),
        "state": state,
        "detail": (
            f"半写现场已布置：块 1..{confirmed} 完整确认、checkpoint 滞后在 "
            f"{summary['checkpoint_block']}、块 {summary['torn_block']} 残帧半截；"
            "现在执行拉起恢复（甲口径）。"
        ),
    }


def journal_contend(
    conn,
    session_code: str,
    *,
    workers: int = 8,
    operator: str = "争用压测员",
) -> dict:
    """多路恢复争抢：线程各自开连接、抢同一把会话 flock，验证块号不被打回更旧。"""
    require_session(conn, session_code)
    workers = max(1, min(int(workers), 32))
    before = _hwm_row(conn, session_code)
    floor = int(before["hwm_block"]) if before is not None else 0

    # 混合：准确值 / 更小小号（回退班次）/ 0（不带上报）。
    hints = [floor, 3 if floor >= 3 else 0, floor, 2 if floor >= 2 else 0,
             floor, 1 if floor >= 1 else 0, 0, floor]

    def one(index: int) -> dict:
        hint = hints[index % len(hints)]
        with db_session() as worker_conn:
            rep = run_recovery(
                worker_conn, session_code, hint, operator=f"{operator}#w{index + 1}"
            )
        return {
            "worker": index + 1,
            "sent_last_block": hint or None,
            "confirmed_block": rep["confirmed_block"],
            "green": rep["green"],
            "wall_ms": rep["recovery_wall_ms"],
            "refused_hint": bool(rep["refused_hints"]),
            "lock_wait_ms": rep.get("lock_wait_ms"),
        }

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        calls = list(pool.map(one, range(workers)))
    total_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    with db_session() as final_conn:
        state = get_journal_state(final_conn, session_code)
    final_block = int(state["confirmed_block"])
    official_count = len(state["official_blocks"])
    max_call_ms = max(c["wall_ms"] or 0 for c in calls)
    passed = (
        final_block == floor
        and all(c["confirmed_block"] == floor for c in calls)
        and official_count == floor
        and max_call_ms <= RECOVERY_BUDGET_MS
    )
    return {
        "pending": False,
        "implemented": True,
        "cut": CUT_NO,
        "title": TITLE,
        "contention": True,
        "policy": POLICY,
        "session_code": session_code,
        "workers": workers,
        "floor_block": floor,
        "final_confirmed_block": final_block,
        "official_row_count": official_count,
        "calls": calls,
        "total_wall_ms": total_ms,
        "max_recovery_wall_ms": round(max_call_ms, 2),
        "budget_limit_ms": RECOVERY_BUDGET_MS,
        "passed": passed,
        "green": state["green"],
        "detail": (
            f"{workers} 路恢复争抢后高水位仍为 {final_block}（断点前最大值 {floor}），"
            f"正式册 {official_count} 行无重写；单路最大 {max_call_ms:.1f}ms 未超预算；"
            + ("争用守卫通过。" if passed else "争用守卫失败：出现回缩/超时/行数异常！")
        ),
    }
