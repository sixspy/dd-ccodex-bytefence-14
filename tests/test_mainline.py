from backend.bytefence.codec.frame import encode_payload_record, split_arbitrary


def test_health_and_page(client):
    health = client.get("/api/fence/health")
    assert health.status_code == 200
    assert health.json()["service"] == "畸形字节流对抗编解码台"
    page = client.get("/")
    assert page.status_code == 200
    assert "畸形字节流对抗编解码台" in page.text
    assert client.get("/css/fence.css").status_code == 200
    assert client.get("/js/shell.js").status_code == 200


def test_login_and_reject(client):
    bad = client.post("/api/fence/session/enter", json={"username": "fence01", "password": "nope"})
    assert bad.status_code == 401
    blocked = client.get("/api/fence/sessions")
    assert blocked.status_code == 401


def test_seeded_sessions_samples_records(authed):
    client, headers = authed
    sessions = client.get("/api/fence/sessions", headers=headers).json()
    assert len(sessions) >= 2
    codes = {s["session_code"] for s in sessions}
    assert "DEC-2508A" in codes

    samples = client.get("/api/fence/samples", headers=headers).json()
    assert len(samples) >= 5

    records = client.get("/api/fence/records", headers=headers).json()
    assert len(records) >= 2

    drafts = client.get("/api/fence/isolated", headers=headers).json()
    assert len(drafts) >= 1

    buffers = client.get("/api/fence/buffers?session_code=DEC-2508B", headers=headers).json()
    assert any(b["stream_id"] == "stream-partial-01" for b in buffers)

    perf = client.get("/api/fence/perf/snapshot", headers=headers).json()
    assert "decode_heap_kb" in perf
    assert "budget" in perf


def test_ingest_chunk_writes_official_record(authed):
    client, headers = authed
    frame = encode_payload_record("REC-PYTEST", "pytest 写入", "流式投喂")
    parts = split_arbitrary(frame, [7])
    stream_id = "pytest-stream"
    for part in parts:
        response = client.post(
            "/api/fence/ingest/chunk",
            headers=headers,
            json={
                "session_code": "DEC-2508A",
                "stream_id": stream_id,
                "body": part.hex(),
                "encoding": "hex",
            },
        )
        assert response.status_code == 200, response.text
    last = response.json()
    assert last["frames_ok"] >= 1
    records = client.get(
        "/api/fence/records?session_code=DEC-2508A",
        headers=headers,
    ).json()
    assert any(r["record_id"] == "REC-PYTEST" for r in records)


def test_malformed_ingest_no_crash(authed):
    client, headers = authed
    response = client.post(
        "/api/fence/ingest/chunk",
        headers=headers,
        json={
            "session_code": "DEC-2508A",
            "stream_id": "bad-magic-pytest",
            "body": "4241443044554d4d59",
            "encoding": "hex",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["frames_ok"] == 0
    assert body["rejects"]