"""切口 14：解码日志半写恢复后禁丢已确认块号（当班口径：甲路径 A_freeze_monotonic）。

覆盖：
- WAL 二进制帧编解码与半写残帧识别（帧头半截 / 帧体截断 / CRC 不符）；
- 冷灌库预置 SMP-WAL-RESUME-14 半写现场；
- 拉起恢复后确认块冻结在断点前最大值 6，三面齐套才亮绿；
- 更小 last_block 的回退调用被拒绝且不改写旧正式行（id 稳定）；
- 反复恢复 / 多轮演练可复现，墙钟在预算内，残帧隔离指纹去重；
- 8 路并发恢复争用不把块号打回更旧；
- 正式册冲突 / 下行改写时三面闸不允许假绿，数据库触发器直接 ABORT。
"""

from __future__ import annotations

import json
import threading

import pytest
from fastapi.testclient import TestClient

from backend.bytefence.db import connect
from backend.bytefence.persist import journal_log as jl
from backend.bytefence.persist.decode_journal_wal import (
    CANONICAL_SESSION,
    POLICY,
    RECOVERY_BUDGET_MS,
    TORN_DRAFT_REASON,
    run_recovery,
)

SESSION = CANONICAL_SESSION


# --------------------------------------------------------------------------- #
# 夹具：每测试独立临时库 + 独立日志目录，且关闭启动自恢复，保留“掐断现场”
# --------------------------------------------------------------------------- #

@pytest.fixture()
def wal_client(tmp_path, monkeypatch):
    data_dir = tmp_path / "wal14"
    monkeypatch.setenv("BYTEFENCE_DB", str(data_dir / "fence.sqlite"))
    monkeypatch.setenv("BYTEFENCE_JOURNAL_DIR", str(data_dir / "journals"))
    monkeypatch.setenv("BYTEFENCE_WAL_AUTORECOVER", "0")
    from backend.bytefence.app import create_app

    application = create_app()
    with TestClient(application) as test_client:
        yield test_client


@pytest.fixture()
def wal_auth(wal_client):
    response = wal_client.post(
        "/api/fence/session/enter",
        json={"username": "fence01", "password": "fence01"},
    )
    assert response.status_code == 200, response.text
    token = response.json()["token"]
    return wal_client, {"Authorization": f"Bearer {token}"}


def recover(client_headers, last_block=6, session=SESSION):
    client, headers = client_headers
    return client.post(
        "/api/fence/persist/decode-journal/recover",
        headers=headers,
        json={"session_code": session, "last_block": last_block},
    )


def journal_state(client_headers, session=SESSION):
    client, headers = client_headers
    return client.get(f"/api/fence/persist/journal/{session}", headers=headers)


# --------------------------------------------------------------------------- #
# 1. 帧格式与半写扫描（纯单元）
# --------------------------------------------------------------------------- #

def test_frame_roundtrip_and_torn_variants(tmp_path):
    path = tmp_path / "t.jwal"
    frame1, crc1 = jl.build_frame(seq=1, block_no=1, payload={"record_id": "A", "n": 1})
    frame2, _ = jl.build_frame(seq=2, block_no=2, payload={"record_id": "B", "n": 2})
    jl.append_frame(path, frame1)
    jl.append_frame(path, frame2)

    scan = jl.scan_journal(path)
    assert scan.torn is None
    assert [f.block_no for f in scan.frames] == [1, 2]
    assert scan.file_hwm == 2
    assert scan.frames[0].crc == crc1

    # 变体 A：只剩半个帧头
    path.write_bytes(frame1 + frame2 + b"\x42\x46\x4a")
    scan = jl.scan_journal(path)
    assert scan.torn is not None
    assert scan.torn.reason == jl.TORN_REASON_HEADER
    assert scan.file_hwm == 2  # 残帧块号不计入

    # 变体 B：帧头完整但声明的帧体被截断（块 7 半写）
    full7, _ = jl.build_frame(seq=3, block_no=7, payload={"record_id": "C" * 40})
    cut = jl.HEADER_LEN + 10
    path2 = tmp_path / "torn-body.jwal"
    path2.write_bytes(frame1 + full7[:cut])
    scan2 = jl.scan_journal(path2)
    assert scan2.torn is not None
    assert scan2.torn.declared_block == 7
    assert "半截" in scan2.torn.reason
    assert scan2.file_hwm == 1

    # 变体 C：长度完整但 CRC 被破坏
    path3 = tmp_path / "bad-crc.jwal"
    bad = bytearray(frame2)
    bad[-1] ^= 0xFF
    path3.write_bytes(frame1 + bytes(bad))
    scan3 = jl.scan_journal(path3)
    assert scan3.torn is not None
    assert scan3.torn.reason == jl.TORN_REASON_CRC
    assert [f.block_no for f in scan3.frames] == [1]


def test_session_lock_serializes(tmp_path, monkeypatch):
    monkeypatch.setenv("BYTEFENCE_JOURNAL_DIR", str(tmp_path / "j"))
    entered = threading.Event()
    release = threading.Event()
    order = []

    def hold(name):
        with jl.session_lock("LOCK-SESSION", timeout_s=2.0):
            order.append(f"enter-{name}")
            entered.set()
            release.wait(timeout=3)
            order.append(f"leave-{name}")

    t1 = threading.Thread(target=hold, args=("a",))
    t1.start()
    assert entered.wait(2)
    t2 = threading.Thread(target=hold, args=("b",))
    t2.start()
    # t2 应阻塞在锁上：此时 order 中只有 a
    threading.Event().wait(0.15)
    assert order == ["enter-a"]
    release.set()
    t1.join(3)
    t2.join(3)
    assert order == ["enter-a", "leave-a", "enter-b", "leave-b"]


# --------------------------------------------------------------------------- #
# 2. 冷灌库现场与甲路径主契约
# --------------------------------------------------------------------------- #

def test_canonical_session_and_sample_seeded(wal_auth):
    client, headers = wal_auth
    sessions = client.get("/api/fence/sessions", headers=headers).json()
    assert SESSION in {s["session_code"] for s in sessions}
    samples = client.get("/api/fence/samples", headers=headers).json()
    assert "SMP-WAL-RESUME-14" in {s["sample_code"] for s in samples}


def test_seeded_artifact_is_half_written_before_recovery(wal_auth):
    resp = journal_state(wal_auth)
    assert resp.status_code == 200, resp.text
    state = resp.json()
    assert state["policy"] == POLICY
    assert state["confirmed_block"] == 6
    assert state["scan"]["frame_count"] == 6
    assert state["scan"]["file_hwm_block"] == 6
    assert state["scan"]["torn"] is not None
    assert state["scan"]["torn"]["declared_block"] == 7
    assert state["green"] is False  # 尚未执行拉起恢复，看板不得抢先亮绿
    assert len(state["official_blocks"]) == 6


def test_path_a_recover_freezes_max_and_lights_green(wal_auth):
    before = journal_state(wal_auth).json()
    before_rows = [(r["id"], r["block_no"], r["record_id"]) for r in before["official_blocks"]]

    resp = recover(wal_auth, last_block=6)
    assert resp.status_code == 200, resp.text
    data = resp.json()

    # 甲路径核心结局
    assert data["pending"] is False
    assert data["policy"] == "A_freeze_monotonic"
    assert data["green"] is True
    assert data["status"] == "frozen_ok"
    assert data["confirmed_block"] == 6
    assert data["pre_break_max_block"] == 6
    assert data["durable_hwm_block"] == 6
    assert data["wall_ok"] is True
    assert data["recovery_wall_ms"] <= RECOVERY_BUDGET_MS

    # 三面同时达标
    surfaces = data["surfaces"]
    assert surfaces["confirmation_persistence"]["ok"] is True
    assert surfaces["official_registry"]["ok"] is True
    assert surfaces["recovery_complete"]["ok"] is True
    assert surfaces["official_registry"]["blocks"] == [1, 2, 3, 4, 5, 6]
    assert surfaces["official_registry"]["stable_row_ids"] == [r[0] for r in before_rows]

    # 半写残帧被识别并隔离
    assert data["torn_tail"] is not None
    assert data["quarantined_draft_id"] is not None

    # 落库状态 / 页面读面一致
    state = journal_state(wal_auth).json()
    assert state["green"] is True
    assert state["confirmed_block"] == 6
    after_rows = [(r["id"], r["block_no"], r["record_id"]) for r in state["official_blocks"]]
    assert after_rows == before_rows  # 旧正式行未被改写、行号（id）不打架

    records = wal_auth[0].get(
        f"/api/fence/records?session_code={SESSION}", headers=wal_auth[1]
    ).json()
    wal_records = sorted((r["block_no"], r["record_id"]) for r in records if r["block_no"])
    assert wal_records == [(b, f"REC-WAL14-B{b:02d}") for b in range(1, 7)]

    drafts = wal_auth[0].get(f"/api/fence/isolated?session_code={SESSION}", headers=wal_auth[1]).json()
    torn_drafts = [d for d in drafts if d["reason"] == TORN_DRAFT_REASON]
    assert len(torn_drafts) == 1
    assert "半写" in torn_drafts[0]["reason"]
    assert torn_drafts[0]["reason_label"] and "半截" in torn_drafts[0]["reason_label"]

    # 看板快照携带恢复齐套面且为绿
    perf = wal_auth[0].get("/api/fence/perf/snapshot", headers=wal_auth[1]).json()
    canonical = perf["journal_recovery"]["canonical"]
    assert canonical["session_code"] == SESSION
    assert canonical["green"] is True
    assert canonical["confirmed_block"] == 6


def test_smaller_rollback_hint_is_refused_and_does_not_rewrite(wal_auth):
    recover(wal_auth, last_block=6)
    before = [(r["id"], r["block_no"]) for r in journal_state(wal_auth).json()["official_blocks"]]

    # 回退班次带着更小的“末块 3”再次拉起 / 恢复
    resp = recover(wal_auth, last_block=3)
    data = resp.json()
    assert resp.status_code == 200
    assert data["confirmed_block"] == 6  # 块号绝不回缩
    assert data["green"] is True
    assert any(h["sent_last_block"] == 3 and h["durable_floor"] == 6 for h in data["refused_hints"])

    state = journal_state(wal_auth).json()
    after = [(r["id"], r["block_no"]) for r in state["official_blocks"]]
    assert after == before
    assert state["green"] is True
    assert state["hwm"]["regression_refused"] >= 1
    # 同一段残尾指纹去重：隔离草稿仍只有一条
    drafts = wal_auth[0].get(f"/api/fence/isolated?session_code={SESSION}", headers=wal_auth[1]).json()
    assert len([d for d in drafts if d["reason"] == TORN_DRAFT_REASON]) == 1


def test_bigger_unsupported_hint_does_not_advance_and_blocks_green(wal_auth):
    recover(wal_auth, last_block=6)
    resp = recover(wal_auth, last_block=99)
    data = resp.json()
    assert data["confirmed_block"] == 6
    assert data["green"] is False  # 无持久证据的向前挪 → 不得假绿
    assert data["surfaces"]["recovery_complete"]["hint_beyond_durable"]["sent"] == 99
    state = journal_state(wal_auth).json()
    assert state["confirmed_block"] == 6


def test_repeated_recovery_is_idempotent_and_within_budget(wal_auth):
    for i in range(5):
        hint = [6, 0, 3, 6, 2][i]
        resp = recover(wal_auth, last_block=hint)
        data = resp.json()
        assert resp.status_code == 200
        assert data["confirmed_block"] == 6, (i, data)
        assert data["recovery_wall_ms"] <= RECOVERY_BUDGET_MS
        if hint in (0, 6):
            assert data["green"] is True
    state = journal_state(wal_auth).json()
    assert len(state["official_blocks"]) == 6
    drafts = wal_auth[0].get(f"/api/fence/isolated?session_code={SESSION}", headers=wal_auth[1]).json()
    assert len([d for d in drafts if d["reason"] == TORN_DRAFT_REASON]) == 1
    assert state["hwm"]["recover_count"] >= 5


def test_drill_cycles_are_repeatable(wal_auth):
    client, headers = wal_auth
    for cycle in range(3):
        drill = client.post(
            "/api/fence/persist/decode-journal/drill",
            headers=headers,
            json={"session_code": SESSION, "confirmed": 6, "reset": True},
        )
        assert drill.status_code == 200, drill.text
        d = drill.json()
        assert d["known_last_block"] == 6
        assert d["arm"]["torn_block"] == 7

        resp = recover(wal_auth, last_block=6)
        data = resp.json()
        assert data["green"] is True, (cycle, data["gate_reasons"])
        assert data["confirmed_block"] == 6
        assert data["recovery_wall_ms"] <= RECOVERY_BUDGET_MS

        state = journal_state(wal_auth).json()
        assert [r["block_no"] for r in state["official_blocks"]] == [1, 2, 3, 4, 5, 6]


def test_concurrent_recovery_contention_never_knocks_back(wal_auth):
    recover(wal_auth, last_block=6)
    client, headers = wal_auth
    resp = client.post(
        "/api/fence/persist/decode-journal/contend",
        headers=headers,
        json={"session_code": SESSION, "workers": 8},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["passed"] is True, data["detail"]
    assert data["floor_block"] == 6
    assert data["final_confirmed_block"] == 6
    assert data["official_row_count"] == 6
    assert len(data["calls"]) == 8
    assert all(c["confirmed_block"] == 6 for c in data["calls"])
    assert data["max_recovery_wall_ms"] <= RECOVERY_BUDGET_MS
    state = journal_state(wal_auth).json()
    assert state["confirmed_block"] == 6
    assert len(state["official_blocks"]) == 6


# --------------------------------------------------------------------------- #
# 3. 假绿三角：正式册冲突 / 数据库下行守卫
# --------------------------------------------------------------------------- #

def test_registry_conflict_blocks_green_and_never_overwrites(wal_auth):
    recover(wal_auth, last_block=6)
    # 直接篡改正式册块 3 的 record_id（模拟旧正式行被别的恢复路径改写）
    conn = connect()
    try:
        conn.execute(
            "UPDATE official_records SET record_id = 'REC-TAMPERED-B3' "
            "WHERE session_code = ? AND block_no = 3",
            (SESSION,),
        )
        conn.commit()
    finally:
        conn.close()

    resp = recover(wal_auth, last_block=6)
    data = resp.json()
    assert data["green"] is False
    assert data["status"] == "gate_blocked"
    conflict_blocks = [c["block_no"] for c in data["registry_conflicts"]]
    assert 3 in conflict_blocks
    # 冲突行保持被篡改值：恢复拒绝覆盖
    state = journal_state(wal_auth).json()
    b3 = next(r for r in state["official_blocks"] if r["block_no"] == 3)
    assert b3["record_id"] == "REC-TAMPERED-B3"
    assert state["green"] is False  # 看板权威灯保持红，不假绿


def test_database_trigger_forbids_block_downgrade(wal_auth):
    recover(wal_auth, last_block=6)
    conn = connect()
    try:
        with pytest.raises(Exception) as excinfo:
            conn.execute(
                "UPDATE official_records SET block_no = 2 "
                "WHERE session_code = ? AND block_no = 6",
                (SESSION,),
            )
            conn.commit()
        assert "monotonic" in str(excinfo.value) or "regression" in str(excinfo.value)
        conn.rollback()
    finally:
        conn.close()

    state = journal_state(wal_auth).json()
    assert max(r["block_no"] for r in state["official_blocks"]) == 6


def test_journal_endpoint_requires_auth(wal_client):
    resp = wal_client.get(f"/api/fence/persist/journal/{SESSION}")
    assert resp.status_code == 401


# --------------------------------------------------------------------------- #
# 4. 进程内多线程直接压服务层（与 HTTP 争用互补）
# --------------------------------------------------------------------------- #

def test_service_layer_threaded_recovery_all_hold_floor(wal_auth, tmp_path, monkeypatch):
    recover(wal_auth, last_block=6)
    errors: list[Exception] = []
    results: list[int] = []
    barrier = threading.Barrier(6)

    def worker(i: int):
        try:
            barrier.wait()
            from backend.bytefence.db import session as db_session

            with db_session() as conn:
                rep = run_recovery(conn, SESSION, [0, 3, 6][i % 3], operator=f"thread-{i}")
            results.append(rep["confirmed_block"])
        except Exception as exc:  # pragma: no cover - 失败时进断言
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert not errors, errors
    assert results == [6] * 6
