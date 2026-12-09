#!/usr/bin/env python3
"""对已在运行的 bytefence 服务做 bytefence-14 收工巡检（只读 + 面板动作）。

默认打 http://127.0.0.1:14711 （README 的本地开发端口），
可用 ``python scripts/live_check_14.py http://127.0.0.1:14724`` 指向 Compose 端口。

它会：登录 → 看启动自恢复后的三面状态 → 点“演练”重布半写现场 →
甲口径恢复(末块6) → 回退小 hint(3) 被拒 → 八路争用 → 看板快照 → 前端资源。
任一硬断言失败退出码 1。
"""

from __future__ import annotations

import json
import sys
import time
import urllib.request
import urllib.error

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:14711").rstrip("/")
SESSION = "SMP-WAL-RESUME-14"
TORN_REASON = "解码日志半写残帧"
failures: list[str] = []


def call(method: str, path: str, *, token: str | None = None, body: dict | None = None,
         raw: bool = False):
    url = f"{BASE}{path}"
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            text = resp.read().decode("utf-8", errors="replace")
            return resp.status, (text if raw else json.loads(text))
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(text)
        except json.JSONDecodeError:
            return exc.code, {"detail": text[:300]}


def expect(name: str, ok: bool, detail: str = "") -> None:
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail and not ok else ""))
    if not ok:
        failures.append(name)


def main() -> int:
    print(f"== live check bytefence-14 @ {BASE} ==")
    st, health = call("GET", "/api/fence/health")
    expect("健康检查", st == 200 and health.get("ok") is True, str(health))

    st, login = call("POST", "/api/fence/session/enter",
                     body={"username": "fence01", "password": "fence01"})
    expect("登录 fence01/fence01", st == 200 and bool(login.get("token")), str(login)[:200])
    token = login.get("token", "")
    H = token

    st, sessions = call("GET", "/api/fence/sessions?open_only=true", token=H)
    codes = [s["session_code"] for s in sessions]
    expect("会话选择器含 SMP-WAL-RESUME-14 且排在最前（最新 opened_at）",
           st == 200 and codes and codes[0] == SESSION, str(codes))

    st, state0 = call("GET", f"/api/fence/persist/journal/{SESSION}", token=H)
    expect("启动自恢复后状态可读", st == 200, str(state0)[:200])
    print(f"  启动自恢复：green={state0.get('green')} status={state0.get('status')} "
          f"confirmed={state0.get('confirmed_block')} recover_count="
          f"{(state0.get('hwm') or {}).get('recover_count')} "
          f"torn_draft={(state0.get('hwm') or {}).get('torn_draft_id')}")
    expect("冷启动预置现场经启动恢复后冻结 6 且绿",
           state0.get("confirmed_block") == 6 and state0.get("green") is True,
           f"green={state0.get('green')} confirmed={state0.get('confirmed_block')}")

    # 面板①：重新布置半写现场
    st, drill = call("POST", "/api/fence/persist/decode-journal/drill", token=H,
                     body={"session_code": SESSION, "confirmed": 6, "reset": True})
    expect("演练接口重布半写现场", st == 200 and drill.get("known_last_block") == 6
           and drill["arm"]["torn_block"] == 7, str(drill)[:300])
    st, armed = call("GET", f"/api/fence/persist/journal/{SESSION}", token=H)
    expect("重布后残帧声明块=7 且权威灯暂红（未恢复不抢绿）",
           (armed.get("scan", {}).get("torn") or {}).get("declared_block") == 7
           and armed.get("green") is False,
           f"torn={armed.get('scan', {}).get('torn')} green={armed.get('green')}")

    # 面板②：甲口径恢复
    t0 = time.perf_counter()
    st, rep = call("POST", "/api/fence/persist/decode-journal/recover", token=H,
                   body={"session_code": SESSION, "last_block": 6})
    ms = (time.perf_counter() - t0) * 1000
    expect("恢复 200 / 甲口径 / 冻结 6 / 三面绿",
           st == 200 and rep.get("policy") == "A_freeze_monotonic"
           and rep.get("confirmed_block") == 6 and rep.get("green") is True
           and all(rep["surfaces"][k]["ok"] for k in
                   ("confirmation_persistence", "official_registry", "recovery_complete")),
           json.dumps(rep.get("surfaces"), ensure_ascii=False)[:300])
    expect(f"恢复墙钟 {rep.get('recovery_wall_ms')}ms（HTTP 全程 {ms:.0f}ms）在 5000ms 预算内",
           float(rep.get("recovery_wall_ms") or 9e9) <= 5000)
    expect("残帧已隔离（草稿 id 存在）", rep.get("quarantined_draft_id") is not None)

    # 回退班次小 hint
    st, small = call("POST", "/api/fence/persist/decode-journal/recover", token=H,
                     body={"session_code": SESSION, "last_block": 3})
    expect("回退 hint=3 被拒，块号仍 6 且绿",
           small.get("confirmed_block") == 6 and small.get("green") is True
           and any(h["sent_last_block"] == 3 for h in small.get("refused_hints", [])),
           str(small.get("refused_hints")))

    # 面板③：争用
    st, cont = call("POST", "/api/fence/persist/decode-journal/contend", token=H,
                    body={"session_code": SESSION, "workers": 8})
    expect("八路争用 passed 且终值 6 / 6 行",
           st == 200 and cont.get("passed") is True and cont.get("final_confirmed_block") == 6
           and cont.get("official_row_count") == 6
           and all(c["confirmed_block"] == 6 for c in cont.get("calls", [])),
           cont.get("detail", str(cont)[:300]))

    # 五个可见页面的数据面
    st, records = call("GET", f"/api/fence/records?session_code={SESSION}", token=H)
    blocks = sorted(r.get("block_no") for r in records if r.get("block_no") is not None)
    expect("正式记录册含块号列 1..6 且行稳定", st == 200 and blocks == [1, 2, 3, 4, 5, 6], str(blocks))

    st, drafts = call("GET", f"/api/fence/isolated?session_code={SESSION}", token=H)
    torn = [d for d in drafts if d.get("reason") == TORN_REASON]
    expect("隔离草稿台含半写残帧痕迹（1 条，指纹去重）", st == 200 and len(torn) == 1,
           f"torn_count={len(torn)}")

    st, samples = call("GET", "/api/fence/samples", token=H)
    expect("样本投喂台目录含 SMP-WAL-RESUME-14 夹具",
           st == 200 and any(s["sample_code"] == SESSION for s in samples))

    st, perf = call("GET", "/api/fence/perf/snapshot", token=H)
    canon = (perf.get("journal_recovery") or {}).get("canonical") or {}
    expect("内存与稳定看板携带恢复齐套绿横幅数据",
           st == 200 and canon.get("green") is True and canon.get("confirmed_block") == 6,
           json.dumps(canon, ensure_ascii=False)[:200])

    for path, marker in (
        ("/", "畸形字节流对抗编解码台"),
        ("/js/shell.js", "journal_resume.js"),
        ("/js/journal_resume.js", "A_freeze_monotonic"),
        ("/css/fence.css", "jr-panel"),
    ):
        st, text = call("GET", path, raw=True)
        expect(f"静态页面资源 {path} 含 {marker!r}", st == 200 and marker in text, f"status={st}")

    print("\n== 巡检结论 ==")
    if failures:
        print(f"失败 {len(failures)} 项：{failures}")
        return 1
    print("全部通过：五个可见页面数据面 + 甲口径恢复 + 拒回缩 + 争用 + 预算均达标。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
