"""前端资源体积与瀑布估算。"""

PAYLOAD_WEIGHT = {
    "fence-shell": 42000,
    "ingest-desk": 28000,
    "decode-preview": 31000,
    "official-registry": 24000,
    "isolate-desk": 22000,
    "stability-board": 36000,
}


def estimate_payload_bytes(*parts: str) -> int:
    total = 0
    for part in parts:
        total += PAYLOAD_WEIGHT.get(part, 18000)
    return total


def waterfall_score(request_count: int, serial_count: int) -> int:
    return request_count + serial_count * 2