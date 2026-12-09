#!/usr/bin/env python3
"""bytefence-14 复现探针的“投喂台写手”子进程。

它在独立进程里把 SMP-WAL-RESUME-14 的块 1..N 完整确认落盘，
再把块 N+1 的解码日志帧写一半（半截帧），打印 READY 后驻留；
外部探针随即 ``SIGKILL`` 本进程，真实模拟“投喂台留下半截解码日志，
进程被掐断”。进程被 kill 不影响已 write 到页缓存的残尾字节。

用法（由 repro_bytefence14.py 拉起，也可单独跑）：
    python wal14_kill_writer.py --db /tmp/.../f.sqlite \
        --journal-dir /tmp/.../journals --session SMP-WAL-RESUME-14 [--confirmed 6]
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True)
    parser.add_argument("--journal-dir", required=True)
    parser.add_argument("--session", default="SMP-WAL-RESUME-14")
    parser.add_argument("--confirmed", type=int, default=6)
    args = parser.parse_args()

    # 必须在导入读取环境的模块前设置（模块均为调用时读取，这里双保险）。
    os.environ["BYTEFENCE_DB"] = str(Path(args.db).resolve())
    os.environ["BYTEFENCE_JOURNAL_DIR"] = str(Path(args.journal_dir).resolve())
    os.environ["BYTEFENCE_WAL_AUTORECOVER"] = "0"

    from backend.bytefence.db import init_schema, connect, session
    from backend.bytefence.persist.decode_journal_wal import arm_scenario, ensure_wal_session

    conn = connect()
    try:
        init_schema(conn)
        conn.commit()
    finally:
        conn.close()

    with session() as conn:
        ensure_wal_session(conn, args.session, operator="kill-writer")
        summary = arm_scenario(
            conn,
            args.session,
            confirmed=args.confirmed,
            torn_block=args.confirmed + 1,
            checkpoint_block=min(3, args.confirmed),
            reset=True,
            operator="kill-writer",
        )

    print(
        f"READY journal={summary['journal_path']} "
        f"confirmed={summary['confirmed_blocks']} torn_block={summary['torn_block']} "
        f"torn_prefix={summary['torn_prefix_len']}/{summary['torn_frame_len']}",
        flush=True,
    )
    # 驻留等待被探针 SIGKILL；若没人杀，60s 后自行退出（避免孤儿）。
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        time.sleep(0.2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
