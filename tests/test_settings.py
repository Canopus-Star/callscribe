"""GET/PUT /api/settings 契约测试（API.md §1.4 / §3.2 / §3.3，DESIGN.md §8.1 / §8.2）。"""

from __future__ import annotations

import pytest

from cs_helpers import (
    OPTIONS_EXPECTED,
    SETTINGS_KEYS,
    all_json_keys,
    assert_cache_no_store,
    assert_error,
    assert_iso_z,
    assert_no_secret,
    assert_validation_error,
)

CLOUD_KEY = "sk-test-cloud-1234567890abcd"
LLM_KEY = "sk-test-llm-1234567890wxyz"


def _get(client):
    resp = client.get("/api/settings")
    assert resp.status_code == 200
    assert_cache_no_store(resp)
    return resp.json()


def _strip_updated(settings):
    data = dict(settings)
    data.pop("updated_at", None)
    return data


def test_defaults_structure_and_mask_fields(client):
    body = _get(client)
    assert set(body.keys()) == SETTINGS_KEYS
    assert body["default_engine"] == "auto"
    assert body["language"] == "auto"
    assert body["local_model"] == "small"
    assert body["cloud_asr"] == {
        "base_url": "",
        "model": "whisper-1",
        "api_key_set": False,
        "api_key_masked": None,
    }
    assert body["llm"] == {
        "enabled": False,
        "base_url": "",
        "model": "gpt-4o-mini",
        "api_key_set": False,
        "api_key_masked": None,
    }
    assert body["max_upload_mb"] == 200
    assert_iso_z(body["updated_at"], "updated_at")
    assert body["options"] == OPTIONS_EXPECTED
    assert set(body["engine_status"].keys()) == {"local", "cloud", "demo"}
    assert body["engine_status"]["demo"]["available"] is True

    # 不包含任何 api_key 明文字段
    assert "api_key" not in all_json_keys(body)
    assert set(body["cloud_asr"].keys()) == {"base_url", "model", "api_key_set", "api_key_masked"}
    assert set(body["llm"].keys()) == {"enabled", "base_url", "model", "api_key_set", "api_key_masked"}


def test_put_empty_object_is_noop(client):
    before = _get(client)
    resp = client.put("/api/settings", json={})
    assert resp.status_code == 200
    assert_cache_no_store(resp)
    after = resp.json()
    assert set(after.keys()) == SETTINGS_KEYS
    assert _strip_updated(before) == _strip_updated(after)


def test_put_partial_update_only_touches_present_fields(client):
    before = _get(client)
    resp = client.put("/api/settings", json={"language": "zh"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["language"] == "zh"
    expected = _strip_updated(before)
    expected["language"] = "zh"
    assert _strip_updated(body) == expected
    assert _strip_updated(_get(client)) == expected

    # 再改一个远端字段，之前的值保持
    resp = client.put("/api/settings", json={"local_model": "base", "max_upload_mb": 100})
    assert resp.status_code == 200
    body = resp.json()
    assert body["language"] == "zh" and body["local_model"] == "base" and body["max_upload_mb"] == 100
    assert body["default_engine"] == "auto" and body["cloud_asr"]["model"] == "whisper-1"
    assert body["llm"]["model"] == "gpt-4o-mini"

    for engine in ("local", "cloud", "demo", "auto"):
        assert client.put("/api/settings", json={"default_engine": engine}).status_code == 200
        assert client.get("/api/settings").json()["default_engine"] == engine
    for lang in ("auto", "zh", "en", "ja", "ko", "yue"):
        assert client.put("/api/settings", json={"language": lang}).status_code == 200
    for model in ("tiny", "base", "small", "medium", "large-v3"):
        assert client.put("/api/settings", json={"local_model": model}).status_code == 200
    for mb in (1, 1024):
        assert client.put("/api/settings", json={"max_upload_mb": mb}).status_code == 200
        assert client.get("/api/settings").json()["max_upload_mb"] == mb


def test_put_normalizes_base_url_and_model(client):
    resp = client.put(
        "/api/settings",
        json={
            "cloud_asr": {"base_url": "  https://api.example.com/v1///  ", "model": "  whisper-x  "},
            "llm": {"base_url": "http://127.0.0.1:9000/v1/", "model": " gpt-x "},
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["cloud_asr"]["base_url"] == "https://api.example.com/v1"
    assert body["cloud_asr"]["model"] == "whisper-x"
    assert body["llm"]["base_url"] == "http://127.0.0.1:9000/v1"
    assert body["llm"]["model"] == "gpt-x"

    # 空 base_url 合法（表示未配置）；空模型非法
    assert client.put("/api/settings", json={"cloud_asr": {"base_url": ""}}).status_code == 200
    assert client.get("/api/settings").json()["cloud_asr"]["base_url"] == ""

    assert_validation_error(client.put("/api/settings", json={"cloud_asr": {"model": ""}}), field="cloud_asr.model")
    assert_validation_error(client.put("/api/settings", json={"llm": {"model": " "}}), field="llm.model")


@pytest.mark.parametrize("section", ["cloud_asr", "llm"])
def test_api_key_tristate_and_masking(client, section):
    plaintext = CLOUD_KEY if section == "cloud_asr" else LLM_KEY
    masked = f"{plaintext[:3]}****{plaintext[-4:]}"
    new_plaintext = "sk-test-rotated-key-9876543210zz"
    new_masked = f"{new_plaintext[:3]}****{new_plaintext[-4:]}"
    other = "llm" if section == "cloud_asr" else "cloud_asr"

    # 初始未设置
    s = _get(client)
    assert s[section]["api_key_set"] is False and s[section]["api_key_masked"] is None

    # 1) 非空 → 保存并掩码（前 3 + **** + 后 4）
    resp = client.put("/api/settings", json={section: {"api_key": plaintext}})
    assert resp.status_code == 200
    assert_no_secret(resp, [plaintext])
    s = resp.json()
    assert s[section]["api_key_set"] is True
    assert s[section]["api_key_masked"] == masked
    assert plaintext not in resp.text
    # 另一段 Key 不受影响
    assert s[other]["api_key_set"] is False and s[other]["api_key_masked"] is None

    # 2) 字段缺省 → 保持
    resp = client.put("/api/settings", json={section: {"model": "whisper-2"}})
    assert resp.status_code == 200
    s = resp.json()
    assert s[section]["api_key_set"] is True and s[section]["api_key_masked"] == masked
    assert s[section]["model"] == "whisper-2"

    # 3) 显式 null → 保持
    resp = client.put("/api/settings", json={section: {"api_key": None}})
    assert resp.status_code == 200
    s = resp.json()
    assert s[section]["api_key_set"] is True and s[section]["api_key_masked"] == masked

    # 4) 新值覆盖旧值
    resp = client.put("/api/settings", json={section: {"api_key": "  " + new_plaintext + "  "}})
    assert resp.status_code == 200
    assert_no_secret(resp, [new_plaintext])
    s = resp.json()
    assert s[section]["api_key_set"] is True and s[section]["api_key_masked"] == new_masked

    # 5) 空串 "" → 清除
    resp = client.put("/api/settings", json={section: {"api_key": ""}})
    assert resp.status_code == 200
    s = resp.json()
    assert s[section]["api_key_set"] is False and s[section]["api_key_masked"] is None

    # PUT 响应结构 == GET 结构（键集合一致），GET 也不含明文
    get_resp = client.get("/api/settings")
    assert_no_secret(get_resp, [plaintext, new_plaintext])
    assert "api_key" not in all_json_keys(get_resp.json())


@pytest.mark.parametrize(
    "key,expected_mask",
    [
        ("sk-test-1234567890abcd", "sk-****abcd"),  # len >= 8: 前 3 + **** + 后 4
        ("sk-test8", "sk-****est8"),  # len == 8 边界
        ("sk-test", "****"),  # len == 7 < 8
        ("short", "****"),
        ("a", "****"),
    ],
)
def test_api_key_mask_rules(client, key, expected_mask):
    resp = client.put("/api/settings", json={"cloud_asr": {"api_key": key}})
    assert resp.status_code == 200
    if len(key) >= 4:  # 单字符 Key 无法用子串检查判定泄漏，仅校验掩码规则
        assert_no_secret(resp, [key])
    s = resp.json()
    assert s["cloud_asr"]["api_key_set"] is True
    assert s["cloud_asr"]["api_key_masked"] == expected_mask


def test_api_key_trimmed_and_independent_sections(client):
    resp = client.put(
        "/api/settings",
        json={
            "cloud_asr": {"api_key": "  " + CLOUD_KEY + "  "},
            "llm": {"api_key": LLM_KEY},
        },
    )
    assert resp.status_code == 200
    assert_no_secret(resp, [CLOUD_KEY, LLM_KEY])
    s = resp.json()
    assert s["cloud_asr"]["api_key_masked"] == "sk-****abcd"
    assert s["llm"]["api_key_masked"] == "sk-****wxyz"

    # 清除其中一个不影响另一个
    s = client.put("/api/settings", json={"llm": {"api_key": ""}}).json()
    assert s["llm"]["api_key_set"] is False and s["llm"]["api_key_masked"] is None
    assert s["cloud_asr"]["api_key_set"] is True and s["cloud_asr"]["api_key_masked"] == "sk-****abcd"


INVALID_PAYLOADS = [
    ("unknown_top", {"foo": 1}, "foo"),
    ("unknown_nested_cloud", {"cloud_asr": {"nope": "x"}}, "cloud_asr.nope"),
    ("unknown_nested_llm", {"llm": {"enable": True}}, "llm.enable"),
    ("bad_default_engine", {"default_engine": "gpt"}, "default_engine"),
    ("bad_language", {"language": "fr"}, "language"),
    ("bad_local_model", {"local_model": "large"}, "local_model"),
    ("max_upload_zero", {"max_upload_mb": 0}, "max_upload_mb"),
    ("max_upload_too_big", {"max_upload_mb": 1025}, "max_upload_mb"),
    ("max_upload_str", {"max_upload_mb": "100"}, "max_upload_mb"),
    ("max_upload_float", {"max_upload_mb": 100.5}, "max_upload_mb"),
    ("max_upload_bool", {"max_upload_mb": True}, "max_upload_mb"),
    ("bad_cloud_scheme", {"cloud_asr": {"base_url": "ftp://api.example.com/v1"}}, "cloud_asr.base_url"),
    ("bad_cloud_no_scheme", {"cloud_asr": {"base_url": "api.example.com/v1"}}, "cloud_asr.base_url"),
    ("cloud_url_too_long", {"cloud_asr": {"base_url": "https://" + "a" * 300 + ".com"}}, "cloud_asr.base_url"),
    ("cloud_model_empty", {"cloud_asr": {"model": ""}}, "cloud_asr.model"),
    ("cloud_model_spaces", {"cloud_asr": {"model": "   "}}, "cloud_asr.model"),
    ("cloud_model_too_long", {"cloud_asr": {"model": "m" * 101}}, "cloud_asr.model"),
    ("cloud_key_spaces", {"cloud_asr": {"api_key": "   "}}, "cloud_asr.api_key"),
    ("cloud_key_newline", {"cloud_asr": {"api_key": "sk-test\nnewline"}}, "cloud_asr.api_key"),
    ("cloud_key_control", {"cloud_asr": {"api_key": "sk-test\x07bell"}}, "cloud_asr.api_key"),
    ("cloud_key_too_long", {"cloud_asr": {"api_key": "k" * 513}}, "cloud_asr.api_key"),
    ("llm_bad_scheme", {"llm": {"base_url": "ws://x"}}, "llm.base_url"),
    ("llm_model_empty", {"llm": {"model": ""}}, "llm.model"),
    ("llm_key_tab", {"llm": {"api_key": "sk-test\tabc"}}, "llm.api_key"),
    ("llm_key_too_long", {"llm": {"api_key": "k" * 513}}, "llm.api_key"),
    ("llm_enabled_bad_type", {"llm": {"enabled": ["x"]}}, "llm.enabled"),
    ("cloud_not_object", {"cloud_asr": "not-an-object"}, "cloud_asr"),
]


@pytest.mark.parametrize("name,payload,field", INVALID_PAYLOADS, ids=[p[0] for p in INVALID_PAYLOADS])
def test_put_invalid_payload_returns_422_and_keeps_settings(client, name, payload, field):
    # 先写入一个已知合法状态，确认 422 后无副作用
    seed = client.put(
        "/api/settings",
        json={"language": "en", "max_upload_mb": 77, "cloud_asr": {"model": "whisper-1"}},
    )
    assert seed.status_code == 200
    before = _get(client)

    resp = client.put("/api/settings", json=payload)
    assert_validation_error(resp, field=field)
    assert "api_key" not in all_json_keys(resp.json())
    assert _strip_updated(_get(client)) == _strip_updated(before)


def test_put_413_detail_reason_for_max_upload(client):
    resp = client.put("/api/settings", json={"max_upload_mb": 9999})
    err = assert_validation_error(resp, field="max_upload_mb")
    assert any("1024" in d["reason"] for d in err["details"])


def test_put_non_object_body_is_422(client):
    before = _get(client)
    resp = client.put("/api/settings", json=["not", "an", "object"])
    assert_validation_error(resp)
    assert _strip_updated(_get(client)) == _strip_updated(before)


def test_settings_error_body_never_echoes_api_key(client):
    """即使请求中携带 Key 且校验失败，错误体也不得回显明文 Key（API §2 / DESIGN §8.2）。"""
    secret = "sk-test-should-not-leak-123456"
    # 在嵌套对象中混入未知字段，触发 422，同时携带 api_key
    resp = client.put("/api/settings", json={"cloud_asr": {"api_key": secret, "unknown_field": 1}})
    assert resp.status_code == 422
    assert_error(resp, 422, "VALIDATION_ERROR")
    assert secret not in resp.text
