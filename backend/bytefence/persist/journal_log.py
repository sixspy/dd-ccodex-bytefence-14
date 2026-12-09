"""切口 14：解码日志（decode journal / WAL）二进制帧与半写残帧扫描。

日志是“确认序持久面”的物理载体：每个完整帧代表一个已确认块，帧格式大端：

    magic   4 字节  b"BFJW"
    version u8      = 1
    flags   u8      保留 = 0
    seq     u64     日志内单调序号（追加序）
    block   u32     已确认块号（只许单调向前）
    plen    u32     载荷字节数
    payload plen 字节 UTF-8 JSON（record_id/title/body ...）
    crc32   u32     覆盖 magic..payload（CRC 之前的全部字节）

进程在追加下一帧时被掐断，文件尾部会留下“半截帧”：帧头不足、声明长度超出
剩余字节，或 CRC 不符。扫描器把尾部残帧整体识别为 ``TornTail``，交由上层
隔离，绝不把残帧里的块号当作已确认值参与高水位计算。
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import struct
import time
import zlib
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from backend.bytefence.db import ROOT

MAGIC = b"BFJW"
VERSION = 1
HEADER_STRUCT = struct.Struct(">4sBBQII")
HEADER_LEN = HEADER_STRUCT.size  # 22
CRC_STRUCT = struct.Struct(">I")

TORN_REASON_HEADER = "解码日志帧头半截（进程掐断）"
TORN_REASON_BODY = "解码日志帧体/CRC 区半截（进程掐断）"
TORN_REASON_CRC = "解码日志 CRC32 不符（半写或损坏）"
TORN_REASON_MAGIC = "解码日志魔数错位（尾部截断）"
TORN_REASON_JSON = "解码日志载荷 JSON 损坏（半写）"


class JournalLockBusy(RuntimeError):
    """拿不到会话级恢复锁（另一路恢复正在进行）。"""


def journal_dir() -> Path:
    """日志目录：``BYTEFENCE_JOURNAL_DIR`` > ``$BYTEFENCE_DB 同级/journals`` > 本地 data/journals。"""
    raw = os.environ.get("BYTEFENCE_JOURNAL_DIR")
    if raw:
        return Path(raw)
    db_raw = os.environ.get("BYTEFENCE_DB")
    if db_raw:
        return Path(db_raw).resolve().parent / "journals"
    return ROOT / "data" / "journals"


def safe_session_name(session_code: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", (session_code or "unknown"))[:96]


def journal_path(session_code: str) -> Path:
    return journal_dir() / f"{safe_session_name(session_code)}.jwal"


def lock_path(session_code: str) -> Path:
    return journal_dir() / "locks" / f"{safe_session_name(session_code)}.lock"


@contextmanager
def session_lock(session_code: str, timeout_s: float = 5.0) -> Iterator[None]:
    """同一会话的追加/恢复互斥锁（flock 跨进程；线程间因各自 open 描述符也互斥）。"""
    path = lock_path(session_code)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+")
    deadline = time.monotonic() + timeout_s
    try:
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise JournalLockBusy(f"会话 {session_code} 的日志锁被占用超过 {timeout_s:.0f}s")
                time.sleep(0.01)
        yield
    finally:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


def build_frame(*, seq: int, block_no: int, payload: dict) -> tuple[bytes, int]:
    payload_b = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    header = HEADER_STRUCT.pack(
        MAGIC,
        VERSION,
        0,
        int(seq) & 0xFFFFFFFFFFFFFFFF,
        int(block_no) & 0xFFFFFFFF,
        len(payload_b),
    )
    crc = zlib.crc32(header + payload_b) & 0xFFFFFFFF
    return header + payload_b + CRC_STRUCT.pack(crc), crc


def append_frame(path: Path, frame: bytes, *, fsync: bool = True) -> None:
    """追加完整帧并落盘（write 全量 + fsync），这是“已确认”的持久点。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        view = memoryview(frame)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError("short write to journal")
            view = view[written:]
        if fsync:
            os.fsync(fd)
    finally:
        os.close(fd)


def append_raw_tail(path: Path, raw: bytes) -> None:
    """只追加原始字节、不 fsync：模拟写了一半被掐断的残尾（页缓存中仍可被后续扫描读到）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "ab") as handle:
        handle.write(raw)
        handle.flush()


@dataclass
class JournalFrame:
    seq: int
    block_no: int
    payload: dict
    crc: int


@dataclass
class TornTail:
    offset: int
    available: int
    expected_frame_len: int | None
    reason: str
    partial: bytes
    declared_block: int | None = None

    def fingerprint(self) -> str:
        return hashlib.sha256(self.partial).hexdigest()[:16]

    def to_dict(self) -> dict:
        return {
            "offset": self.offset,
            "available_bytes": self.available,
            "expected_frame_len": self.expected_frame_len,
            "reason": self.reason,
            "partial_hex": self.partial[:120].hex(),
            "partial_len": len(self.partial),
            "declared_block": self.declared_block,
            "fingerprint": self.fingerprint(),
        }


@dataclass
class JournalScan:
    path: str
    size: int
    valid_bytes: int
    frames: list[JournalFrame] = field(default_factory=list)
    torn: TornTail | None = None

    @property
    def file_hwm(self) -> int:
        return max((f.block_no for f in self.frames), default=0)

    @property
    def max_seq(self) -> int:
        return max((f.seq for f in self.frames), default=0)

    def block_set(self) -> set[int]:
        return {f.block_no for f in self.frames}


def scan_journal(path: Path | str) -> JournalScan:
    """顺序扫描日志；遇到第一个不可完整校验的尾部即判定半写残帧并停止。"""
    path = Path(path)
    if not path.exists():
        return JournalScan(path=str(path), size=0, valid_bytes=0)
    data = path.read_bytes()
    pos = 0
    frames: list[JournalFrame] = []
    torn: TornTail | None = None

    while pos < len(data):
        start = pos
        remaining = len(data) - pos
        if remaining < HEADER_LEN:
            torn = TornTail(
                offset=start,
                available=remaining,
                expected_frame_len=HEADER_LEN,
                reason=TORN_REASON_HEADER,
                partial=data[pos:],
            )
            break

        magic, version, _flags, seq, block_no, plen = HEADER_STRUCT.unpack_from(data, pos)
        if magic != MAGIC:
            torn = TornTail(
                offset=start,
                available=remaining,
                expected_frame_len=None,
                reason=TORN_REASON_MAGIC,
                partial=data[pos : pos + 64],
                declared_block=None,
            )
            break
        if version != VERSION:
            torn = TornTail(
                offset=start,
                available=remaining,
                expected_frame_len=HEADER_LEN + plen + CRC_STRUCT.size,
                reason=f"解码日志版本未知 v{version}（按半写残帧隔离）",
                partial=data[pos : pos + 64],
                declared_block=block_no,
            )
            break

        frame_len = HEADER_LEN + plen + CRC_STRUCT.size
        if start + frame_len > len(data):
            torn = TornTail(
                offset=start,
                available=len(data) - start,
                expected_frame_len=frame_len,
                reason=TORN_REASON_BODY,
                partial=data[pos:],
                declared_block=block_no,
            )
            break

        crc_stored = CRC_STRUCT.unpack_from(data, start + frame_len - CRC_STRUCT.size)[0]
        crc_calc = zlib.crc32(data[start : start + frame_len - CRC_STRUCT.size]) & 0xFFFFFFFF
        if crc_stored != crc_calc:
            torn = TornTail(
                offset=start,
                available=frame_len,
                expected_frame_len=frame_len,
                reason=TORN_REASON_CRC,
                partial=data[start : start + min(frame_len, 256)],
                declared_block=block_no,
            )
            break

        payload_b = data[pos + HEADER_LEN : pos + HEADER_LEN + plen]
        try:
            payload = json.loads(payload_b.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("payload is not an object")
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            torn = TornTail(
                offset=start,
                available=frame_len,
                expected_frame_len=frame_len,
                reason=TORN_REASON_JSON,
                partial=data[start : start + min(frame_len, 256)],
                declared_block=block_no,
            )
            break

        frames.append(JournalFrame(seq=seq, block_no=block_no, payload=payload, crc=crc_stored))
        pos = start + frame_len

    return JournalScan(
        path=str(path),
        size=len(data),
        valid_bytes=pos,
        frames=frames,
        torn=torn,
    )


def list_journal_session_codes() -> list[str]:
    """列出磁盘上存在日志文件的会话码（文件名即安全化会话码）。"""
    directory = journal_dir()
    if not directory.exists():
        return []
    return sorted(p.stem for p in directory.glob("*.jwal") if p.is_file())
