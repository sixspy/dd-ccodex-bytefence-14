from backend.bytefence.cut_registry import MODULES, all_cuts


def test_fifteen_cuts_registered():
    book = all_cuts()
    assert len(book) == 15
    assert [item["cut"] for item in book] == list(range(1, 16))


def test_each_cut_pending(authed):
    client, headers = authed
    for mod in MODULES:
        if mod.CUT_NO == 15:
            response = client.post(mod.PATH, headers=headers, json={})
        elif mod.CUT_NO == 10:
            response = client.post(mod.PATH, headers=headers, json={"session_code": "DEC-2508A"})
        elif mod.CUT_NO == 14:
            # 切口 14 已按甲路径真实接通（见 tests/test_wal_resume_14.py），不再是空桩。
            response = client.post(
                mod.PATH,
                headers=headers,
                json={"session_code": "DEC-2508A", "last_block": 2},
            )
            assert response.status_code == 200, mod.PATH
            data = response.json()
            assert data.get("pending") is False
            assert data.get("policy") == "A_freeze_monotonic"
            assert isinstance(data.get("confirmed_block"), int)
            continue
        elif mod.CUT_NO in (12, 13):
            response = client.post(
                mod.PATH,
                headers=headers,
                json={"session_code": "DEC-2508A", "stream_id": "cut-test"},
            )
        elif mod.CUT_NO == 2:
            response = client.post(
                mod.PATH,
                headers=headers,
                json={"session_code": "DEC-2508A", "hex_body": "42414430"},
            )
        else:
            response = client.post(
                mod.PATH,
                headers=headers,
                json={"session_code": "DEC-2508A", "hex_body": "424630320100"},
            )
        assert response.status_code == 200, mod.PATH
        data = response.json()
        assert data.get("pending") is True
        assert data.get("wrote") is False