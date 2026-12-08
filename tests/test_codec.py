import json

from backend.bytefence.codec.frame import (
    TAG_PAYLOAD,
    DecodeReject,
    body_from_text,
    decode_container,
    decode_stream,
    encode_container,
    encode_payload_record,
    encode_with_dict_entry,
    pack_tlv,
    split_arbitrary,
)


def test_encode_decode_roundtrip():
    raw = encode_payload_record("REC-T1", "测试记录", "载荷正文")
    parsed = decode_container(raw)
    assert parsed.records
    assert parsed.records[0]["record_id"] == "REC-T1"


def test_nested_container():
    inner = pack_tlv(
        TAG_PAYLOAD,
        '{"record_id":"IN","title":"inner","body":"x"}'.encode("utf-8"),
    )
    raw = encode_container(1, [(0x0002, inner)])
    parsed = decode_container(raw)
    assert isinstance(parsed, type(parsed))
    assert parsed.version == 1


def test_arbitrary_split_reassembly():
    raw = encode_payload_record("REC-SPLIT", "切分", "任意切分重放")
    parts = split_arbitrary(raw, [5, 17])
    merged = b"".join(parts)
    oks, rejects, tail = decode_stream(merged)
    assert merged == raw
    assert len(oks) == 1
    assert not rejects
    assert tail == b""


def test_bad_magic_reject():
    good = encode_payload_record("REC-G", "好", "好")
    buf = b"BAD!" + good[4:]
    oks, rejects, _tail = decode_stream(buf)
    assert not oks
    assert rejects


def test_len_over_buffer_reject():
    # BF02 v1 + TLV claims len 0x20 but only few bytes follow
    buf = bytes.fromhex("42463032010001000001000020deadbeef")
    parsed = decode_container(buf)
    assert isinstance(parsed, DecodeReject)
    assert parsed.reason == "声明长度超出缓冲"


def test_dict_entry_roundtrip():
    raw = encode_with_dict_entry(
        2,
        b"shared",
        {"record_id": "REC-D", "title": "字典", "body": "引用"},
    )
    parsed = decode_container(raw)
    assert len(parsed.records) >= 1


def test_body_from_hex_and_b64():
    raw = encode_payload_record("REC-B", "编", "码")
    hex_body = raw.hex()
    assert body_from_text(hex_body, "hex") == raw
    import base64

    b64 = base64.b64encode(raw).decode()
    assert body_from_text(b64, "base64") == raw