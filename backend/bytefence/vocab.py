"""BF02 编解码台业务词汇与读数文案。"""

SESSION_RAIL = ("初检投喂", "批量解码", "隔离复核", "封卷归档")

SESSION_NOTE = {
    "初检投喂": "十六进制与 Base64 样本先过解码预览，勿直写正式册",
    "批量解码": "多路流式缓冲并行时须盯半标签残留",
    "隔离复核": "畸形样本只进隔离草稿，复核后再决定是否重解码",
    "封卷归档": "正式记录册锁行后只读，勿再追加同会话块",
}

SAMPLE_KIND_LABEL = {
    "valid": "合法 BF02",
    "malformed": "畸形样本",
    "stress": "压测夹具",
    "nested": "深嵌套树",
    "deflate": "内层压缩",
}

REJECT_REASON_LABEL = {
    "魔数不是 BF02": "容器头不是 BF02 四字节",
    "声明长度超出缓冲": "长度字段大于剩余字节",
    "嵌套深度超限": "嵌套 TLV 过深",
    "压缩块无法展开": "deflate 内层截断或损坏",
    "CRC32 与载荷不符": "CRC 区覆盖范围与载荷不一致",
    "字典引用越界": "字典引用 id 超出表长",
    "帧后仍有尾随字节": "合法帧后仍有多余垃圾字节",
    "标签或长度截断": "流在 tag 或 len 半包处断开",
    "找不到 BF02 魔数": "缓冲内无法定位帧头",
    "载荷非合法 JSON": "0x0001 载荷不是 JSON",
    "解码日志半写残帧": "WAL 尾部半截帧（进程掐断残留），已隔离且不参与块号",
}


def session_phase_rail(status: str) -> list[dict]:
    if status == "closed":
        cur = len(SESSION_RAIL) - 1
    else:
        cur = 1
    steps: list[dict] = []
    for idx, name in enumerate(SESSION_RAIL):
        if idx < cur:
            state = "已过"
        elif idx == cur:
            state = "当段"
        else:
            state = "未到"
        steps.append({"name": name, "state": state, "note": SESSION_NOTE.get(name, "")})
    return steps


def session_badge(status: str) -> str:
    if status == "closed":
        return "已封卷"
    return "解码中"


def sample_kind_badge(kind: str) -> str:
    return SAMPLE_KIND_LABEL.get(kind, kind)


def reject_reason_label(reason: str) -> str:
    return REJECT_REASON_LABEL.get(reason, reason)


def tag_label(tag: int) -> str:
    table = {
        0x0001: "载荷 JSON",
        0x0002: "嵌套容器",
        0x0003: "压缩块",
        0x0004: "字典项",
        0x0005: "字典引用",
        0x0006: "CRC32",
        0x0007: "对齐填充",
    }
    return table.get(tag, f"标签 0x{tag:04X}")


def ingest_status_text(frames_ok: int, rejects: int, buffer_len: int) -> str:
    parts: list[str] = []
    if frames_ok:
        parts.append(f"落成 {frames_ok} 帧正式记录")
    if rejects:
        parts.append(f"拒收 {rejects} 段")
    if buffer_len:
        parts.append(f"缓冲剩 {buffer_len} 字节")
    return "，".join(parts) if parts else "尚无投喂字节"


def budget_banner(flags: dict) -> str:
    ok = flags.get("heap_ok") and flags.get("peak_ok") and flags.get("ttfb_ok")
    if ok and flags.get("budget_green"):
        return "齐套绿已亮，但请核对内存尖峰是否真在阈内"
    if ok:
        return "内存与首包延迟在阈内"
    return "预算有项越阈，齐套绿勿信"


def cut_title_short(title: str, max_len: int = 26) -> str:
    if len(title) <= max_len:
        return title
    return title[: max_len - 1] + "…"


def format_hex_preview(hex_text: str, max_pairs: int = 24) -> str:
    clean = (hex_text or "").replace(" ", "")
    if len(clean) <= max_pairs * 2:
        return clean
    return clean[: max_pairs * 2] + "…"


def format_percent(value: float, places: int = 1) -> str:
    return f"{round(value, places)}%"


def format_kb(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{round(value, 1)} KB"


def decode_window_lines(buffer_len: int, stream_id: str) -> list[str]:
    lines = [f"流 {stream_id} 缓冲 {buffer_len} 字节"]
    if buffer_len == 0:
        lines.append("窗内无半标签残留")
    elif buffer_len < 6:
        lines.append("可能停在 tag 半包，勿升正式记录")
    elif buffer_len < 10:
        lines.append("长度域可能未齐，等待完整 TLV 头")
    else:
        lines.append("已有 TLV 头，等待值区或下一帧魔数")
    return lines


def record_headline(record_id: str, title: str) -> str:
    return f"{record_id} · {title}"


def isolation_severity(byte_len: int) -> str:
    if byte_len < 32:
        return "轻量畸形"
    if byte_len < 256:
        return "中等畸形"
    return "大块畸形"


def stability_tone(score: float) -> str:
    if score >= 0.75:
        return "稳定"
    if score >= 0.45:
        return "波动"
    return "风险"


def bench_lane_label(lane: str) -> str:
    lanes = {
        "A": "甲台 · 整包解码",
        "B": "乙台 · 流式重放",
        "C": "丙台 · 压测隔离",
    }
    return lanes.get(lane, lane)


def orthogonality_note() -> str:
    return "本台专攻嵌套 TLV 容器 BF02，与 siloflux 筒仓探头分片机理正交，不考仓温与切流窗。"


def tlv_count_hint(count: int) -> str:
    if count == 0:
        return "空容器"
    if count == 1:
        return "单 TLV 浅树"
    if count < 6:
        return f"{count} 个 TLV 节点"
    return f"深树 {count} 节点"


def memory_bar_percent(heap_kb: float, limit_kb: float) -> float:
    if limit_kb <= 0:
        return 0.0
    return min(100.0, round((heap_kb / limit_kb) * 100.0, 1))


def official_row_tone(official: int) -> str:
    return "正式" if official else "旁路"


def list_session_codes(rows: list[dict]) -> list[str]:
    return [str(r.get("session_code", "")) for r in rows if r.get("session_code")]


def merge_reason_lines(reasons: list[dict], limit: int = 6) -> list[str]:
    lines: list[str] = []
    for item in reasons[:limit]:
        lines.append(f"{item.get('label', item.get('reason', ''))} ×{item.get('count', 0)}")
    return lines