export function pairText(left, right) {
  return `${left}：${right ?? "—"}`;
}

export function shortTime(iso) {
  if (!iso) {
    return "—";
  }
  return iso.replace("T", " ").slice(0, 16);
}

export function bytesText(n) {
  const v = Number(n) || 0;
  if (v < 1024) {
    return `${v} B`;
  }
  if (v < 1024 * 1024) {
    return `${(v / 1024).toFixed(1)} KB`;
  }
  return `${(v / (1024 * 1024)).toFixed(2)} MB`;
}

export function msText(n) {
  return `${Number(n).toFixed(0)} ms`;
}

export function kbText(n) {
  if (n === null || n === undefined) {
    return "—";
  }
  return `${Number(n).toFixed(1)} KB`;
}

export function flagChip(ok, okLabel, badLabel) {
  return ok ? okLabel : badLabel;
}

export function hexPreview(text, max = 48) {
  const clean = (text || "").replace(/\s/g, "");
  if (clean.length <= max) {
    return clean;
  }
  return `${clean.slice(0, max)}…`;
}

export function recordLine(rec) {
  return `${rec.record_id} · ${rec.title}`;
}