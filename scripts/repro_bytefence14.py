#!/usr/bin/env python3
"""bytefence-14（SMP-WAL-RESUME-14）终端复现 / 验收探针。

做什么（全部真实跑，不做静态阅读交差）：
  1. 每个周期拉起独立“投喂台写手”子进程：确认块 1..6 落 WAL，块 7 写半截帧；
     探针读到 READY 后用 SIGKILL 掐断写手（真实进程死亡 + 半截日志留存）。
  2. 用独立临时库 / 日志目录拉起真实 uvicorn 服务（“再起”），登录后：
     - 恢复前读面：持久高水位=6、尾部残帧声明块=7；
     - POST /persist/decode-journal/recover last_block=6：甲口径冻结 6、三面全绿、
       残帧隔离、墙钟 <= 预算；
     - 旧正式行 (id,block_no,record_id) 恢复前后完全一致（不覆盖、行号不打架）；
     - 回退班次带 last_block=3：被拒绝为权威，块号仍 6；
     - POST /contend 八路并发恢复：所有 worker 确认 6，无回缩、无超时；
     - /perf/snapshot 的 journal_recovery 规范会话为绿；
     - 前端 /js/journal_resume.js 与首页由同一服务正常供给。
  3. SIGKILL 服务进程后在同一数据目录再次拉起（第二次“掐断再起”），
     再恢复：仍冻结 6、残帧隔离草稿指纹去重只有 1 条、正式行 id 不变。
  4. 多周期重复（默认 3），并跑一个“旧算法负面对照模型”，
     显式复现失败现象甲（回缩+改写旧行）、乙（回退却亮绿）、争用（双路打回旧值）。

退出码：真实修复链路任一硬断言失败 → 1；全部通过 → 0。
报告写入 data/repro-bytefence14-report.json。
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SESSION = "SMP-WAL-RESUME-14"
TORN_REASON = "解码日志半写残帧"


# --------------------------------------------------------------------------- #
# 极简 HTTP 客户端（仅标准库）
# --------------------------------------------------------------------------- #

def http_request(method: str, url: str, *, token: str | None = None,
                 body: dict | None = None, timeout: float = 10.0):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"detail": raw[:300]}
    except Exception as exc:  # 连接拒绝等
        return 0, {"_transport_error": f"{type(exc).__name__}: {exc}"}


def wait_health(port: int, timeout_s: float = 35.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        status, _ = http_request("GET", f"http://127.0.0.1:{port}/api/fence/health", timeout=2.0)
        if status == 200:
            return True
        time.sleep(0.3)
    return False


def wait_port_down(port: int, timeout_s: float = 8.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        status, _ = http_request("GET", f"http://127.0.0.1:{port}/api/fence/health", timeout=1.0)
        if status == 0:
            return
        time.sleep(0.2)


def login(port: int) -> str:
    status, data = http_request(
        "POST", f"http://127.0.0.1:{port}/api/fence/session/enter",
        body={"username": "fence01", "password": "fence01"},
    )
    assert status == 200, f"登录失败 status={status} data={data}"
    return data["token"]


class Checks:
    def __init__(self, cycle: int):
        self.cycle = cycle
        self.items: list[dict] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.items.append({"name": name, "ok": bool(ok), "detail": str(detail)[:500]})
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail and not ok else ""))
        return bool(ok)

    @property
    def passed(self) -> bool:
        return all(i["ok"] for i in self.items)


# --------------------------------------------------------------------------- #
# 旧算法负面对照：在无守卫的遗留模型上复现三类失败现象
# --------------------------------------------------------------------------- #

def negative_control() -> dict:
    print("\n== 负面对照：旧版朴素恢复模型（无冻结高水位 / 无册守卫 / 无锁 CAS） ==")
    run_dir = Path(tempfile.mkdtemp(prefix="bytefence14-neg-"))
    db = run_dir / "legacy.sqlite"
    conn = sqlite3.connect(str(db))
    conn.executescript(
        """
        CREATE TABLE hwm(session TEXT PRIMARY KEY, block INTEGER, green INTEGER);
        CREATE TABLE book(id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT, block_no INTEGER, rid TEXT);
        CREATE TABLE checkpoint(session TEXT PRIMARY KEY, block INTEGER);
        """
    )
    conn.execute("INSERT INTO hwm VALUES (?, 6, 0)", (SESSION,))
    for b in range(1, 7):
        conn.execute("INSERT INTO book(session, block_no, rid) VALUES (?, ?, ?)",
                     (SESSION, b, f"REC-B{b:02d}"))
    conn.execute("INSERT INTO checkpoint VALUES (?, 3)", (SESSION,))
    conn.commit()
    row6_id = conn.execute(
        "SELECT id FROM book WHERE session=? AND block_no=6", (SESSION,)
    ).fetchone()[0]
    conn.close()

    def legacy_path(write_block: int) -> int:
        c = sqlite3.connect(str(db), timeout=5)
        try:
            c.execute("UPDATE hwm SET block=?, green=1 WHERE session=?", (write_block, SESSION))
            c.commit()
            return c.execute("SELECT block FROM hwm WHERE session=?", (SESSION,)).fetchone()[0]
        finally:
            c.close()

    # 现象甲 + 乙：checkpoint 回退路径把高水位打成 3，并用小块号覆盖原块 6 的旧正式行；
    # 恢复跑完无条件把看板置绿。
    c = sqlite3.connect(str(db))
    c.execute("UPDATE hwm SET block=?, green=1 WHERE session=?", (3, SESSION))
    c.execute("UPDATE book SET block_no=?, rid=? WHERE id=?", (3, "REC-REPLAY-3", row6_id))
    c.commit()
    hwm_after = c.execute("SELECT block, green FROM hwm WHERE session=?", (SESSION,)).fetchone()
    row6_after = c.execute("SELECT block_no, rid FROM book WHERE id=?", (row6_id,)).fetchone()
    c.close()
    phenomenon_a = hwm_after[0] == 3 and row6_after[0] == 3 and row6_after[1] == "REC-REPLAY-3"
    phenomenon_b = hwm_after[1] == 1 and hwm_after[0] != 6
    print(f"  [复现甲] 块号 6→{hwm_after[0]}，旧正式行 id={row6_id} 被改写为 "
          f"block={row6_after[0]} rid={row6_after[1]}: {phenomenon_a}")
    print(f"  [复现乙] 回退班次看板 green={hwm_after[1]}（真实值仅 {hwm_after[0]}）: {phenomenon_b}")

    # 争用：WAL 路径写 6、checkpoint 路径写 3，无锁无 CAS，20 轮并发对打。
    knock_rounds = 0
    rounds = 20
    for _ in range(rounds):
        barrier = threading.Barrier(2)

        def wal_path():
            barrier.wait()
            legacy_path(6)

        def ckpt_path():
            barrier.wait()
            legacy_path(3)

        t1 = threading.Thread(target=wal_path)
        t2 = threading.Thread(target=ckpt_path)
        t1.start(); t2.start(); t1.join(10); t2.join(10)
        final = sqlite3.connect(str(db)).execute(
            "SELECT block FROM hwm WHERE session=?", (SESSION,)
        ).fetchone()[0]
        sqlite3.connect(str(db)).close()
        if final < 6:
            knock_rounds += 1
    phenomenon_contend = knock_rounds > 0
    print(f"  [复现争用] {rounds} 轮双路并发恢复中 {knock_rounds} 轮高水位被打回 <6: "
          f"{phenomenon_contend}")

    reproduced = bool(phenomenon_a and phenomenon_b and phenomenon_contend)
    print(f"  负面对照结论：三类失败现象均可在旧算法模型上复现 = {reproduced}")
    return {
        "run_dir": str(run_dir),
        "phenomenon_a_regression_overwrite": phenomenon_a,
        "phenomenon_b_false_green": phenomenon_b,
        "phenomenon_contention_knockback_rounds": knock_rounds,
        "phenomenon_contention": phenomenon_contend,
        "reproduced": reproduced,
    }


# --------------------------------------------------------------------------- #
# 单周期：写手被 SIGKILL → 服务拉起 → 全套断言 → 服务再被 SIGKILL → 再拉起
# --------------------------------------------------------------------------- #

def run_cycle(idx: int, python_bin: str, port: int, budget_ms: float,
              base_dir: Path) -> dict:
    checks = Checks(idx + 1)
    run_dir = base_dir / f"cycle-{idx + 1:02d}"
    (run_dir / "db").mkdir(parents=True, exist_ok=True)
    (run_dir / "journals").mkdir(parents=True, exist_ok=True)
    db_path = run_dir / "db" / "fence.sqlite"
    journal_dir = run_dir / "journals"
    env = os.environ.copy()
    env.update(
        BYTEFENCE_DB=str(db_path),
        BYTEFENCE_JOURNAL_DIR=str(journal_dir),
        BYTEFENCE_WAL_AUTORECOVER="0",  # 恢复由探针显式触发并计时
        PYTHONPATH=str(ROOT) + (os.pathsep + env.get("PYTHONPATH", "") if env.get("PYTHONPATH") else ""),
    )

    print(f"\n== 周期 {idx + 1}：run_dir={run_dir} port={port} ==")

    # 1) 写手子进程 + 真实 SIGKILL
    writer_log = open(run_dir / "writer.log", "wb")
    writer = subprocess.Popen(
        [
            python_bin, str(ROOT / "scripts" / "wal14_kill_writer.py"),
            "--db", str(db_path), "--journal-dir", str(journal_dir),
            "--session", SESSION, "--confirmed", "6",
        ],
        cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=writer_log, text=True,
    )
    ready_line = ""
    try:
        ready_line = writer.stdout.readline().strip() if writer.stdout else ""
    except Exception as exc:
        checks.check("写手 READY", False, str(exc))
    checks.check("写手产出 READY 并报告半写", ready_line.startswith("READY"), ready_line)
    time.sleep(0.25)
    writer.kill()  # SIGKILL
    writer_rc = writer.wait(timeout=15)
    writer_log.close()
    checks.check("写手被 SIGKILL 掐断（returncode=-9）", writer_rc == -int(signal.SIGKILL),
                f"rc={writer_rc}")

    journal_file = journal_dir / f"{SESSION}.jwal"
    checks.check("半截解码日志文件留存且非空",
                 journal_file.exists() and journal_file.stat().st_size > 0,
                 f"exists={journal_file.exists()} size={journal_file.stat().st_size if journal_file.exists() else 0}")

    # 2) 拉起真实服务（第一次）
    server_log1 = open(run_dir / "server1.log", "wb")
    server = subprocess.Popen(
        [python_bin, "-m", "uvicorn", "backend.bytefence.app:app",
         "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ROOT), env=env, stdout=server_log1, stderr=subprocess.STDOUT,
    )
    server2 = None
    server_log2 = None
    writer_log = None  # 写手日志已在 SIGKILL 等待后关闭
    try:
        if not checks.check("服务首次拉起并通过健康检查", wait_health(port)):
            return {"cycle": idx + 1, "passed": False, "checks": checks.items, "run_dir": str(run_dir)}
        token = login(port)
        checks.check("登录 fence01 取得令牌", bool(token))

        base = f"http://127.0.0.1:{port}"
        st, pre_state = http_request("GET", f"{base}/api/fence/persist/journal/{SESSION}", token=token)
        checks.check("恢复前读面 200", st == 200, f"status={st} {pre_state}")
        pre = pre_state if st == 200 else {}
        checks.check("恢复前持久高水位=6（拉起前末确认块已知）",
                     pre.get("confirmed_block") == 6, f"got={pre.get('confirmed_block')}")
        torn_pre = (pre.get("scan") or {}).get("torn") or {}
        checks.check("恢复前扫描到块 7 半写残帧", torn_pre.get("declared_block") == 7,
                     json.dumps(torn_pre, ensure_ascii=False)[:200])

        st, recs_before = http_request(
            "GET", f"{base}/api/fence/records?session_code={SESSION}", token=token)
        mapping_before = {
            r["id"]: (r.get("block_no"), r.get("record_id"))
            for r in recs_before if r.get("block_no") is not None
        } if st == 200 else {}
        checks.check("恢复前正式册有块 1..6 共 6 行",
                     sorted(v[0] for v in mapping_before.values()) == [1, 2, 3, 4, 5, 6],
                     str(mapping_before))

        # 3) 甲口径恢复（带已知末块 6），计时
        t0 = time.perf_counter()
        st, rep = http_request(
            "POST", f"{base}/api/fence/persist/decode-journal/recover",
            token=token, body={"session_code": SESSION, "last_block": 6}, timeout=30)
        client_ms = (time.perf_counter() - t0) * 1000
        checks.check("恢复接口 200", st == 200, f"status={st} body={rep}")
        checks.check("口径为甲路径 A_freeze_monotonic", rep.get("policy") == "A_freeze_monotonic",
                     rep.get("policy"))
        checks.check("拉起后确认块冻结在断点前最大值 6", rep.get("confirmed_block") == 6,
                     f"got={rep.get('confirmed_block')}")
        checks.check("三面核对全达标且齐套绿",
                     rep.get("green") is True
                     and rep["surfaces"]["confirmation_persistence"]["ok"]
                     and rep["surfaces"]["official_registry"]["ok"]
                     and rep["surfaces"]["recovery_complete"]["ok"],
                     json.dumps(rep.get("surfaces"), ensure_ascii=False)[:400])
        wall_ms = float(rep.get("recovery_wall_ms") or 0)
        checks.check(f"恢复墙钟 {wall_ms:.1f}ms <= 预算 {budget_ms:.0f}ms（服务端）",
                     wall_ms <= budget_ms, f"wall={wall_ms} client={client_ms:.1f}")
        checks.check(f"客户端观测耗时 {client_ms:.1f}ms <= 预算（含 HTTP）",
                     client_ms <= budget_ms * 2, f"client={client_ms:.1f}")
        checks.check("半写残帧被识别并进入隔离草稿",
                     bool(rep.get("torn_tail")) and rep.get("quarantined_draft_id") is not None,
                     str(rep.get("torn_tail"))[:200])

        st, state_after = http_request("GET", f"{base}/api/fence/persist/journal/{SESSION}", token=token)
        mapping_after_state = {
            r["id"]: (r.get("block_no"), r.get("record_id"))
            for r in state_after.get("official_blocks", [])
        } if st == 200 else {}
        checks.check("恢复后正式行 (id→块号,记录) 与恢复前完全一致（不覆盖/行号不打架）",
                     mapping_after_state == mapping_before,
                     f"before={mapping_before} after={mapping_after_state}")
        checks.check("读面权威绿灯为真", state_after.get("green") is True)

        st, drafts = http_request(
            "GET", f"{base}/api/fence/isolated?session_code={SESSION}", token=token)
        torn_drafts = [d for d in drafts if d.get("reason") == TORN_REASON] if st == 200 else []
        checks.check("隔离草稿台可见 1 条半写残帧痕迹", len(torn_drafts) == 1,
                     f"count={len(torn_drafts)}")

        # 4) 回退班次带更小末块 3
        st, rep_small = http_request(
            "POST", f"{base}/api/fence/persist/decode-journal/recover",
            token=token, body={"session_code": SESSION, "last_block": 3}, timeout=30)
        checks.check("回退调用 last_block=3 仍冻结 6", rep_small.get("confirmed_block") == 6,
                     f"got={rep_small.get('confirmed_block')}")
        checks.check("更小上报被记为拒绝权威（refused_hints）",
                     any(h.get("sent_last_block") == 3 and h.get("durable_floor") == 6
                         for h in rep_small.get("refused_hints", [])),
                     str(rep_small.get("refused_hints")))
        checks.check("回退调用后看板仍为真绿（无回缩事实）", rep_small.get("green") is True)

        # 5) 八路并发争用
        t0 = time.perf_counter()
        st, contend = http_request(
            "POST", f"{base}/api/fence/persist/decode-journal/contend",
            token=token, body={"session_code": SESSION, "workers": 8}, timeout=60)
        contend_ms = (time.perf_counter() - t0) * 1000
        checks.check("争用接口 200", st == 200, f"status={st} {contend}")
        checks.check("8 路恢复争抢后块号仍为 6 且全部 worker=6",
                     contend.get("passed") is True
                     and contend.get("final_confirmed_block") == 6
                     and all(c["confirmed_block"] == 6 for c in contend.get("calls", [])),
                     contend.get("detail", str(contend)[:300]))
        checks.check("争用后正式册仍恰 6 行", contend.get("official_row_count") == 6,
                     f"count={contend.get('official_row_count')}")
        checks.check(f"争用单路最大墙钟 {contend.get('max_recovery_wall_ms')}ms <= 预算",
                     float(contend.get("max_recovery_wall_ms") or 9e9) <= budget_ms,
                     f"total={contend_ms:.0f}ms")

        # 6) 内存与稳定看板的恢复齐套面
        st, perf = http_request("GET", f"{base}/api/fence/perf/snapshot", token=token)
        canon = ((perf or {}).get("journal_recovery") or {}).get("canonical") or {}
        checks.check("内存与稳定看板挂出 bytefence-14 恢复齐套且为绿",
                      canon.get("session_code") == SESSION and canon.get("green") is True
                      and canon.get("confirmed_block") == 6,
                      json.dumps(canon, ensure_ascii=False)[:300])

        # 7) 前端页面与新面板资源由同一服务供给
        try:
            with urllib.request.urlopen(f"{base}/", timeout=10) as resp:
                home_html = resp.read().decode("utf-8", errors="replace")
            home_ok = resp.status == 200 and "畸形字节流对抗编解码台" in home_html
        except Exception as exc:
            home_ok = False
            home_html = f"home fetch error: {exc}"
        checks.check("首页 / 200 且含台名", home_ok, home_html[:120])
        with urllib.request.urlopen(f"{base}/js/journal_resume.js", timeout=10) as resp:
            js_text = resp.read().decode("utf-8", errors="replace")
        checks.check("journal_resume.js 可访问且含甲口径面板",
                     resp.status == 200 and "A_freeze_monotonic" in js_text
                     and "JournalResumePanel" in js_text)

        # 8) 第二次掐断服务 + 同目录再起
        server.kill()
        server.wait(timeout=15)
        wait_port_down(port)
        server_log2 = open(run_dir / "server2.log", "wb")
        server2 = subprocess.Popen(
            [python_bin, "-m", "uvicorn", "backend.bytefence.app:app",
             "--host", "127.0.0.1", "--port", str(port)],
            cwd=str(ROOT), env=env, stdout=server_log2, stderr=subprocess.STDOUT,
        )
        if not checks.check("服务第二次拉起并健康", wait_health(port)):
            return {"cycle": idx + 1, "passed": False, "checks": checks.items, "run_dir": str(run_dir)}
        token2 = login(port)
        st, rep2 = http_request(
            "POST", f"http://127.0.0.1:{port}/api/fence/persist/decode-journal/recover",
            token=token2, body={"session_code": SESSION, "last_block": 6}, timeout=30)
        checks.check("二次再起恢复仍冻结 6 且绿",
                     st == 200 and rep2.get("confirmed_block") == 6 and rep2.get("green") is True,
                     str(rep2)[:300])
        st, drafts2 = http_request(
            "GET", f"http://127.0.0.1:{port}/api/fence/isolated?session_code={SESSION}", token=token2)
        torn_drafts2 = [d for d in drafts2 if d.get("reason") == TORN_REASON] if st == 200 else []
        checks.check("二次恢复残帧隔离指纹去重（草稿仍 1 条）", len(torn_drafts2) == 1,
                     f"count={len(torn_drafts2)}")
        st, state2 = http_request("GET", f"http://127.0.0.1:{port}/api/fence/persist/journal/{SESSION}",
                                  token=token2)
        mapping2 = {r["id"]: (r.get("block_no"), r.get("record_id"))
                    for r in state2.get("official_blocks", [])} if st == 200 else {}
        checks.check("二次再起后正式行 id/块号/记录仍与最初一致", mapping2 == mapping_before,
                     f"mapping2={mapping2}")

    finally:
        for proc in (server, server2):
            if proc is not None and proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=10)
                except Exception:
                    pass
        for handle in (server_log1, server_log2):
            if handle is not None:
                try:
                    handle.close()
                except Exception:
                    pass

    return {
        "cycle": idx + 1,
        "passed": checks.passed,
        "checks": checks.items,
        "run_dir": str(run_dir),
    }


# --------------------------------------------------------------------------- #
# 主入口
# --------------------------------------------------------------------------- #

def main() -> int:
    parser = argparse.ArgumentParser(description="bytefence-14 半写 WAL 恢复终端复现探针")
    parser.add_argument("--cycles", type=int, default=3, help="半写掐断→再起 重复周期数（默认 3）")
    parser.add_argument("--port-base", type=int, default=14814)
    parser.add_argument("--budget-ms", type=float, default=5000.0)
    parser.add_argument("--python", default="", help="拉起 uvicorn/写手使用的 Python（默认 .venv）")
    parser.add_argument("--keep-runs", action="store_true", default=True)
    args = parser.parse_args()

    python_bin = args.python or (str(ROOT / ".venv" / "bin" / "python")
                                 if (ROOT / ".venv" / "bin" / "python").exists() else sys.executable)
    print(f"bytefence-14 复现探针 | root={ROOT}")
    print(f"python={python_bin} | cycles={args.cycles} | budget={args.budget_ms}ms | session={SESSION}")

    base_dir = Path(tempfile.mkdtemp(prefix="bytefence14-runs-", dir="/tmp"))
    print(f"运行目录根：{base_dir}")

    neg = negative_control()

    cycle_results = []
    for i in range(args.cycles):
        try:
            result = run_cycle(i, python_bin, args.port_base + i, args.budget_ms, base_dir)
        except Exception as exc:
            result = {
                "cycle": i + 1, "passed": False,
                "checks": [{"name": "周期异常", "ok": False, "detail": f"{type(exc).__name__}: {exc}"}],
                "run_dir": str(base_dir / f"cycle-{i+1:02d}"),
            }
            print(f"  [FAIL] 周期 {i+1} 抛出异常：{type(exc).__name__}: {exc}")
        cycle_results.append(result)

    all_cycles_passed = all(r["passed"] for r in cycle_results)
    report = {
        "task": "bytefence-14 / SMP-WAL-RESUME-14",
        "chosen_policy": "A_freeze_monotonic（甲路径，当班选定不改口）",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "python": python_bin,
        "cycles": args.cycles,
        "budget_ms": args.budget_ms,
        "negative_control": neg,
        "cycles_result": cycle_results,
        "all_cycles_passed": all_cycles_passed,
        "negative_reproduced": neg["reproduced"],
        "overall_passed": all_cycles_passed and neg["reproduced"],
    }
    report_path = ROOT / "data" / "repro-bytefence14-report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n==================== 汇总 ====================")
    for r in cycle_results:
        passed_n = sum(1 for c in r["checks"] if c["ok"])
        total_n = len(r["checks"])
        print(f"周期 {r['cycle']}: {'PASS' if r['passed'] else 'FAIL'} "
              f"({passed_n}/{total_n} 断言)  run={r['run_dir']}")
        for c in r["checks"]:
            if not c["ok"]:
                print(f"    ✗ {c['name']} — {c['detail']}")
    print(f"负面对照复现三类失败现象：{neg['reproduced']}")
    print(f"报告：{report_path}")
    print(f"总体结论：{'✅ 甲路径三面达标、反复复现且在预算内' if report['overall_passed'] else '❌ 存在未达标项'}")
    return 0 if report["overall_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
