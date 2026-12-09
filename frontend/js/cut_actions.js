export function buildCutBody(cut, sessionCode, streamId) {
  const base = { session_code: sessionCode, stream_id: streamId || "demo-stream" };
  if (cut === 10 || cut === 15) {
    if (cut === 15) {
      return {};
    }
    return { session_code: sessionCode };
  }
  if (cut === 12 || cut === 13) {
    return base;
  }
  if (cut === 14) {
    // 切口 14 由 shell  reroute 到 JournalResumePanel；这里仅保留会话级兜底体。
    return { session_code: sessionCode, last_block: 0 };
  }
  if (cut === 2) {
    return { session_code: sessionCode, hex_body: "42414430" };
  }
  return { session_code: sessionCode, hex_body: "424630320100" };
}