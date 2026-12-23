"""PATCH /api/jobs/{id}/speakers 说话人改名契约测试（API.md §3.9，DESIGN.md §8）。"""

from __future__ import annotations

import io

import pytest
from docx import Document

from cs_helpers import (
    CORRUPT_WAV,
    assert_error,
    assert_validation_error,
    synth_wav,
    upload_and_wait,
    upload_job,
    wait_terminal,
)

SPEAKER_RESPONSE_KEYS = {"job_id", "speakers"}


def _rename(client, job_id, speakers):
    return client.patch(f"/api/jobs/{job_id}/speakers", json={"speakers": speakers})


def _detail(client, job_id):
    resp = client.get(f"/api/jobs/{job_id}")
    assert resp.status_code == 200
    return resp.json()


def test_rename_speakers_updates_detail_list_and_exports(client):
    wav = synth_wav(12.0, 2, 16000)
    _created, before = upload_and_wait(client, wav, "rename-flow.wav", title="改名测试通话")
    job_id = before["id"]
    assert before["status"] == "completed"
    old_spk0_count = before["speakers"][0]["segment_count"]
    old_spk1_count = before["speakers"][1]["segment_count"]
    assert old_spk0_count >= 1 and old_spk1_count >= 1, "12s 双声道应覆盖两个说话人"
    old_texts = [s["text"] for s in before["segments"]]

    # 只改 spk0：允许首尾空白（strip 后保存）
    resp = _rename(client, job_id, [{"speaker_id": "spk0", "name": "  张顾问  "}])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body.keys()) == SPEAKER_RESPONSE_KEYS
    assert body["job_id"] == job_id
    assert len(body["speakers"]) == 2
    spk0, spk1 = body["speakers"]
    assert spk0 == {
        "speaker_id": "spk0",
        "name": "张顾问",
        "default_name": "坐席",
        "role": "agent",
        "channel": 0,
        "renamed": True,
        "segment_count": old_spk0_count,
    }
    assert spk1 == {
        "speaker_id": "spk1",
        "name": "客户",
        "default_name": "客户",
        "role": "customer",
        "channel": 1,
        "renamed": False,
        "segment_count": old_spk1_count,
    }

    # 详情：speakers 与全部 segment.speaker_name 即时生效
    after = _detail(client, job_id)
    assert after["speakers"] == body["speakers"]
    for old_seg, new_seg in zip(before["segments"], after["segments"]):
        expected_name = "张顾问" if new_seg["speaker_id"] == "spk0" else "客户"
        assert new_seg["speaker_name"] == expected_name
        assert new_seg["speaker_id"] == old_seg["speaker_id"]
        assert new_seg["role"] == old_seg["role"]
        assert new_seg["channel"] == old_seg["channel"]
        assert new_seg["text"] == old_seg["text"]
    assert [s["text"] for s in after["segments"]] == old_texts
    assert old_spk0_count == sum(1 for s in after["segments"] if s["speaker_id"] == "spk0")

    # 列表项计数不受影响
    item = client.get("/api/jobs").json()["items"][0]
    assert item["id"] == job_id and item["speaker_count"] == 2 and item["segment_count"] == after["segment_count"]

    # 导出即时反映新名（TXT / SRT / MD / DOCX / JSON）
    def export(fmt):
        r = client.get(f"/api/jobs/{job_id}/export?format={fmt}")
        assert r.status_code == 200, f"{fmt}: {r.status_code}"
        return r

    txt = export("txt").content.decode("utf-8")
    assert "] 张顾问：" in txt and "] 客户：" in txt
    assert "坐席：" not in txt

    srt = export("srt").content.decode("utf-8")
    assert "张顾问：" in srt and "客户：" in srt
    assert "坐席：" not in srt

    md = export("md").content.decode("utf-8")
    assert "] 张顾问**：" in md and "] 客户**：" in md  # 格式：**[{ts}] {speaker_name}**：{text}
    assert "] 坐席**：" not in md

    json_body = export("json").json()
    assert json_body["job"]["speakers"] == body["speakers"]
    assert {s["speaker_name"] for s in json_body["job"]["segments"] if s["speaker_id"] == "spk0"} == {"张顾问"}

    docx_doc = Document(io.BytesIO(export("docx").content))
    docx_text = "\n".join(p.text for p in docx_doc.paragraphs)
    assert "张顾问" in docx_text and "坐席" in docx_text  # 「坐席」仍作为 default_name/元信息外的摘要词可能出现
    spk0_paras = [p.text for p in docx_doc.paragraphs if "张顾问：" in p.text]
    assert len(spk0_paras) == old_spk0_count
    assert all(p.startswith("[") for p in spk0_paras)

    # 一次请求改两个说话人
    resp = _rename(client, job_id, [{"speaker_id": "spk0", "name": "李顾问"}, {"speaker_id": "spk1", "name": "王先生"}])
    assert resp.status_code == 200
    both = resp.json()["speakers"]
    assert [(s["speaker_id"], s["name"], s["renamed"]) for s in both] == [
        ("spk0", "李顾问", True),
        ("spk1", "王先生", True),
    ]
    assert both[0]["default_name"] == "坐席" and both[1]["default_name"] == "客户"
    d_both = _detail(client, job_id)
    assert all(s["speaker_name"] in ("李顾问", "王先生") for s in d_both["segments"])
    txt2 = client.get(f"/api/jobs/{job_id}/export?format=txt").content.decode("utf-8")
    assert "李顾问：" in txt2 and "王先生：" in txt2

    # 改回默认名 → renamed=false，default_name 不变
    resp = _rename(client, job_id, [{"speaker_id": "spk0", "name": "坐席"}])
    assert resp.status_code == 200
    back = resp.json()["speakers"]
    assert back[0]["name"] == "坐席" and back[0]["default_name"] == "坐席" and back[0]["renamed"] is False
    assert back[1]["name"] == "王先生" and back[1]["renamed"] is True

    # 允许与另一说话人同名（不做唯一性限制，API §3.9）
    resp = _rename(client, job_id, [{"speaker_id": "spk1", "name": "坐席"}])
    assert resp.status_code == 200
    same = resp.json()["speakers"]
    assert same[0]["name"] == "坐席" and same[1]["name"] == "坐席"
    assert same[1]["renamed"] is True  # 客户 → 坐席

    # 20 字边界允许；21 字 → 422 INVALID_SPEAKER
    name20 = "名" * 20
    resp = _rename(client, job_id, [{"speaker_id": "spk0", "name": name20}])
    assert resp.status_code == 200
    assert resp.json()["speakers"][0]["name"] == name20

    resp = _rename(client, job_id, [{"speaker_id": "spk0", "name": "名" * 21}])
    err = assert_error(resp, 422, "INVALID_SPEAKER")
    assert err["details"] is None
    assert "1–20" in err["message"] or "控制字符" in err["message"]
    assert _detail(client, job_id)["speakers"][0]["name"] == name20


INVALID_SPEAKER_CASES = [
    ("unknown_speaker", [{"speaker_id": "spk9", "name": "新名字"}], "spk9"),
    ("unknown_speaker_spk2", [{"speaker_id": "spk2", "name": "新名字"}], "spk2"),
    ("duplicate_id", [{"speaker_id": "spk0", "name": "甲"}, {"speaker_id": "spk0", "name": "乙"}], None),
    ("empty_name", [{"speaker_id": "spk0", "name": ""}], None),
    ("spaces_name", [{"speaker_id": "spk0", "name": "   "}], None),
    ("too_long_name", [{"speaker_id": "spk0", "name": "超" * 21}], None),
    ("newline_name", [{"speaker_id": "spk0", "name": "张\n顾问"}], None),
    ("tab_name", [{"speaker_id": "spk0", "name": "张\t顾问"}], None),
    ("control_char_name", [{"speaker_id": "spk0", "name": "张\x07顾问"}], None),
]


@pytest.mark.parametrize("name,speakers,message_fragment", INVALID_SPEAKER_CASES, ids=[c[0] for c in INVALID_SPEAKER_CASES])
def test_rename_invalid_speaker_or_name_returns_422(client, name, speakers, message_fragment):
    _created, detail = upload_and_wait(client, synth_wav(4.0, 2, 16000), "rename-invalid.wav")
    job_id = detail["id"]
    baseline = detail["speakers"]

    resp = _rename(client, job_id, speakers)
    err = assert_error(resp, 422, "INVALID_SPEAKER")
    assert err["details"] is None
    if message_fragment:
        assert message_fragment in err["message"]
    else:
        assert err["message"].strip()

    # 非法请求不产生任何部分修改
    after = _detail(client, job_id)
    assert after["speakers"] == baseline
    assert [s["speaker_name"] for s in after["segments"]] == [s["speaker_name"] for s in detail["segments"]]


SCHEMA_INVALID_CASES = [
    ("empty_array", {"speakers": []}, "speakers"),
    ("three_items", {"speakers": [{"speaker_id": "spk0", "name": "甲"}, {"speaker_id": "spk1", "name": "乙"}, {"speaker_id": "spk0", "name": "丙"}]}, "speakers"),
    ("missing_speakers", {}, "speakers"),
    ("speakers_not_array", {"speakers": "spk0"}, "speakers"),
    ("item_missing_name", {"speakers": [{"speaker_id": "spk0"}]}, "speakers.0.name"),
    ("item_missing_speaker_id", {"speakers": [{"name": "甲"}]}, "speakers.0.speaker_id"),
    ("item_name_not_string", {"speakers": [{"speaker_id": "spk0", "name": 123}]}, "speakers.0.name"),
    ("item_speaker_id_not_string", {"speakers": [{"speaker_id": 0, "name": "甲"}]}, "speakers.0.speaker_id"),
    ("item_unknown_field", {"speakers": [{"speaker_id": "spk0", "name": "甲", "extra": 1}]}, "speakers.0.extra"),
    ("top_unknown_field", {"speakers": [{"speaker_id": "spk0", "name": "甲"}], "extra": 1}, "extra"),
]


@pytest.mark.parametrize("name,payload,field", SCHEMA_INVALID_CASES, ids=[c[0] for c in SCHEMA_INVALID_CASES])
def test_rename_request_validation_422(client, name, payload, field):
    _created, detail = upload_and_wait(client, synth_wav(4.0, 2, 16000), "rename-schema.wav")
    job_id = detail["id"]
    resp = client.patch(f"/api/jobs/{job_id}/speakers", json=payload)
    assert_validation_error(resp, field=field)
    assert _detail(client, job_id)["speakers"] == detail["speakers"]


def test_rename_non_completed_job_returns_409(client):
    # failed 任务不可改名
    resp = upload_job(client, CORRUPT_WAV, "rename-failed.wav")
    assert resp.status_code == 202
    job_id = resp.json()["id"]
    failed = wait_terminal(client, job_id)
    assert failed["status"] == "failed"
    resp = _rename(client, job_id, [{"speaker_id": "spk0", "name": "甲"}])
    assert_error(resp, 409, "JOB_NOT_EDITABLE", "任务完成后才能修改说话人名称")


def test_rename_unknown_job_returns_404(client):
    valid_body = {"speakers": [{"speaker_id": "spk0", "name": "甲"}]}
    resp = client.patch(f"/api/jobs/{'a' * 32}/speakers", json=valid_body)
    assert_error(resp, 404, "JOB_NOT_FOUND", "任务不存在或已被删除")
    resp = client.patch("/api/jobs/not-a-valid-id/speakers", json=valid_body)
    assert_error(resp, 404, "JOB_NOT_FOUND")


def test_rename_mono_speakers(client):
    _created, detail = upload_and_wait(client, synth_wav(4.0, 1, 16000), "rename-mono.wav")
    job_id = detail["id"]
    assert detail["audio_mode"] == "mono" and [s["speaker_id"] for s in detail["speakers"]] == ["spk0"]

    # 单声道仅有 spk0：spk1 不存在 → 422 INVALID_SPEAKER
    resp = _rename(client, job_id, [{"speaker_id": "spk1", "name": "客户"}])
    err = assert_error(resp, 422, "INVALID_SPEAKER")
    assert "spk1" in err["message"]

    resp = _rename(client, job_id, [{"speaker_id": "spk0", "name": "接线员小陈"}])
    assert resp.status_code == 200
    body = resp.json()
    assert body["job_id"] == job_id and len(body["speakers"]) == 1
    assert body["speakers"][0] == {
        "speaker_id": "spk0",
        "name": "接线员小陈",
        "default_name": "说话人 1",
        "role": "speaker",
        "channel": 0,
        "renamed": True,
        "segment_count": detail["segment_count"],
    }
    after = _detail(client, job_id)
    assert all(s["speaker_name"] == "接线员小陈" for s in after["segments"])
    txt = client.get(f"/api/jobs/{job_id}/export?format=txt").content.decode("utf-8")
    assert "] 接线员小陈：" in txt and "说话人 1：" not in txt
