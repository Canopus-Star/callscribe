"""任务列表、搜索、分页与统计契约测试（API.md §3.5 / §3.11，DESIGN.md §8 搜索规则）。"""

from __future__ import annotations

from cs_helpers import (
    CORRUPT_WAV,
    LIST_RESPONSE_KEYS,
    STATS_KEYS,
    assert_completed_demo,
    assert_error,
    assert_iso_z,
    assert_list_item_shape,
    assert_validation_error,
    synth_wav,
    upload_and_wait,
    upload_job,
    wait_terminal,
)


def _seed_dataset(client):
    """5 条任务：4 条已完成 demo（dual/mono 混合）+ 1 条失败（损坏音频）。"""
    jobs = {}
    specs = [
        ("A", synth_wav(6.0, 2, 16000), "01-alpha-call.wav", "ALPHA 退款咨询"),
        ("B", synth_wav(3.0, 1, 16000), "02-bravo-call.wav", "bravo 宽带报修"),
        ("C", synth_wav(5.0, 2, 16000), "03-under_score.wav", "下划线_样本"),
        ("D", synth_wav(4.0, 1, 16000), "04-percent.wav", "折扣100%_活动"),
    ]
    for key, wav, filename, title in specs:
        _created, detail = upload_and_wait(client, wav, filename, title=title)
        assert detail["status"] == "completed", f"{key} 应完成：{detail.get('error_code')}"
        jobs[key] = detail
    resp = upload_job(client, CORRUPT_WAV, "05-broken.wav", title="损坏文件样本")
    assert resp.status_code == 202
    failed = wait_terminal(client, resp.json()["id"])
    assert failed["status"] == "failed"
    jobs["E"] = failed
    return jobs


def _get_list(client, **params):
    resp = client.get("/api/jobs", params=params)
    assert resp.status_code == 200, f"GET /api/jobs {params} -> {resp.status_code}: {resp.text[:300]}"
    body = resp.json()
    assert set(body.keys()) == LIST_RESPONSE_KEYS
    assert isinstance(body["items"], list)
    for item in body["items"]:
        assert_list_item_shape(item)
    return body


def _all_details(client):
    items = _get_list(client, page=1, page_size=50)["items"]
    details = {}
    for item in items:
        resp = client.get(f"/api/jobs/{item['id']}")
        assert resp.status_code == 200
        details[item["id"]] = resp.json()
    return items, details


def _expected_search_ids(details, q):
    needle = q.strip().lower()
    hits = set()
    for jid, d in details.items():
        transcript = "\n".join(s["text"] for s in d["segments"]) if d["status"] == "completed" else ""
        if (
            needle in d["title"].lower()
            or needle in d["original_filename"].lower()
            or needle in transcript.lower()
        ):
            hits.add(jid)
    return hits


def _expected_stats(details):
    st = {
        "total_jobs": 0, "queued_jobs": 0, "processing_jobs": 0, "completed_jobs": 0, "failed_jobs": 0,
        "total_duration_ms": 0, "completed_duration_ms": 0, "total_segments": 0,
        "demo_jobs": 0, "local_jobs": 0, "cloud_jobs": 0, "summary_rule": 0, "summary_llm": 0,
    }
    for d in details.values():
        st["total_jobs"] += 1
        st[f"{d['status']}_jobs"] += 1
        if d["duration_ms"] is not None:
            st["total_duration_ms"] += d["duration_ms"]
            if d["status"] == "completed":
                st["completed_duration_ms"] += d["duration_ms"]
        st["total_segments"] += d["segment_count"]
        if d["engine_used"] == "demo":
            st["demo_jobs"] += 1
        elif d["engine_used"] == "local":
            st["local_jobs"] += 1
        elif d["engine_used"] == "cloud":
            st["cloud_jobs"] += 1
        if d["status"] == "completed" and d.get("summary"):
            src = d["summary"].get("source")
            if src == "rule":
                st["summary_rule"] += 1
            elif src == "llm":
                st["summary_llm"] += 1
    return st


def test_empty_library_list_and_stats(client):
    body = _get_list(client)
    assert body == {"items": [], "total": 0, "page": 1, "page_size": 10, "pages": 0}

    stats_resp = client.get("/api/stats")
    assert stats_resp.status_code == 200
    stats = stats_resp.json()
    assert set(stats.keys()) == STATS_KEYS
    assert_iso_z(stats["generated_at"], "generated_at")
    empty = {k: 0 for k in STATS_KEYS if k != "generated_at"}
    assert {k: v for k, v in stats.items() if k != "generated_at"} == empty


def test_list_sorting_pagination_and_shape(client):
    jobs = _seed_dataset(client)
    all_items = _get_list(client, page=1, page_size=50)
    assert all_items["total"] == 5 and all_items["pages"] == 1 and len(all_items["items"]) == 5
    ids = [it["id"] for it in all_items["items"]]
    assert set(ids) == {d["id"] for d in jobs.values()}
    # 排序固定：created_at DESC, id DESC
    assert ids == [it["id"] for it in sorted(all_items["items"], key=lambda it: (it["created_at"], it["id"]), reverse=True)]

    # 默认 page_size=10
    default_page = _get_list(client)
    assert default_page["page"] == 1 and default_page["page_size"] == 10 and default_page["total"] == 5

    # 分页：page_size=2 → 3 页，逐页拼接等于全量
    collected = []
    for page in (1, 2, 3):
        page_body = _get_list(client, page=page, page_size=2)
        assert page_body["total"] == 5
        assert page_body["page"] == page and page_body["page_size"] == 2
        assert page_body["pages"] == 3
        expected_len = 2 if page < 3 else 1
        assert len(page_body["items"]) == expected_len
        collected.extend(it["id"] for it in page_body["items"])
    assert collected == ids

    # 超出范围的 page 返回空 items 与正确 total（不报错，API §0）
    beyond = _get_list(client, page=99, page_size=2)
    assert beyond["items"] == [] and beyond["total"] == 5 and beyond["pages"] == 3 and beyond["page"] == 99

    # page_size=1 边界
    one = _get_list(client, page=2, page_size=1)
    assert one["total"] == 5 and one["pages"] == 5 and len(one["items"]) == 1
    assert one["items"][0]["id"] == ids[1]


def test_list_status_filter(client):
    jobs = _seed_dataset(client)
    completed_ids = {jobs[k]["id"] for k in ("A", "B", "C", "D")}
    failed_ids = {jobs["E"]["id"]}

    body = _get_list(client, status="completed", page_size=50)
    assert body["total"] == 4 and body["pages"] == 1
    assert {it["id"] for it in body["items"]} == completed_ids
    assert all(it["status"] == "completed" for it in body["items"])

    body = _get_list(client, status="failed", page_size=50)
    assert body["total"] == 1 and body["items"][0]["id"] in failed_ids
    assert body["items"][0]["status"] == "failed"
    assert body["items"][0]["error_code"] == jobs["E"]["error_code"]

    for empty_status in ("queued", "processing"):
        body = _get_list(client, status=empty_status)
        assert body["items"] == [] and body["total"] == 0 and body["pages"] == 0

    # status 缺省或空串 = 全部
    assert _get_list(client)["total"] == 5
    assert _get_list(client, status="")["total"] == 5

    # status + 分页
    paged = _get_list(client, status="completed", page=2, page_size=3)
    assert paged["total"] == 4 and paged["pages"] == 2 and len(paged["items"]) == 1


def test_list_search_matches_title_filename_and_transcript(client):
    _jobs = _seed_dataset(client)
    all_items, details = _all_details(client)

    for q in ("alpha", "ALPHA", "bravo", "退款", "宽带", "under_score", "04-percent", "样本"):
        expected = _expected_search_ids(details, q)
        assert expected, f"测试数据应至少命中一条：{q}"
        body = _get_list(client, q=q, page_size=50)
        got = {it["id"] for it in body["items"]}
        assert got == expected, f"q={q!r} 期望命中 {expected}，实际 {got}"
        assert body["total"] == len(expected)
        assert body["pages"] == (1 if expected else 0)

    # 仅转写文本命中的关键词：从已完成任务的正文中取一个不在标题/文件名中的片段
    completed = next(d for d in details.values() if d["status"] == "completed")
    transcript = "\n".join(s["text"] for s in completed["segments"])
    fragment = next(
        transcript[i : i + 5]
        for i in range(0, max(1, len(transcript) - 5))
        if all(ch not in "，。？！；、 \t\r\n" for ch in transcript[i : i + 5])
        and transcript[i : i + 5] not in completed["title"]
        and transcript[i : i + 5] not in completed["original_filename"]
    )
    expected = _expected_search_ids(details, fragment)
    assert completed["id"] in expected
    body = _get_list(client, q=fragment, page_size=50)
    assert {it["id"] for it in body["items"]} == expected

    # 空白 q 等同不传
    assert _get_list(client, q="   ")["total"] == 5
    assert _get_list(client, q="")["total"] == 5

    # q + status 组合：「损坏文件」只在失败任务的标题中出现
    body = _get_list(client, q="损坏文件", status="failed", page_size=50)
    assert {it["id"] for it in body["items"]} == {d["id"] for d in details.values() if d["title"] == "损坏文件样本"}
    body = _get_list(client, q="损坏文件", status="completed", page_size=50)
    assert body["items"] == [] and body["total"] == 0

    # q 命中结果也受分页约束
    expected_all = sorted(_expected_search_ids(details, "退款"))
    paged = _get_list(client, q="退款", page=1, page_size=1)
    assert paged["total"] == len(expected_all)
    assert paged["pages"] == len(expected_all)
    assert len(paged["items"]) == 1


def test_list_search_like_wildcards_are_escaped(client):
    """q 中 `%`、`_`、`\\` 按字面匹配（LIKE 转义，API §3.5 / DESIGN §8）。"""
    jobs = _seed_dataset(client)
    _items, details = _all_details(client)

    # "%" 只应命中标题含字面 % 的 D（其余标题/文件名/正文均无 %）
    expected_percent = _expected_search_ids(details, "%")
    assert expected_percent == {jobs["D"]["id"]}, f"预期仅 D 命中字面 %：{expected_percent}"
    body = _get_list(client, q="%", page_size=50)
    assert {it["id"] for it in body["items"]} == {jobs["D"]["id"]}
    assert body["total"] == 1

    # "_" 只应命中原名/标题含字面下划线的 C 与 D
    body = _get_list(client, q="_", page_size=50)
    assert {it["id"] for it in body["items"]} == {jobs["C"]["id"], jobs["D"]["id"]}
    assert body["total"] == 2

    # 组合字面量 "100%_"
    body = _get_list(client, q="100%_", page_size=50)
    assert {it["id"] for it in body["items"]} == {jobs["D"]["id"]}

    # 反斜杠按字面匹配：测试数据中不含 "\"，应 0 命中
    body = _get_list(client, q="\\", page_size=50)
    assert body["items"] == [] and body["total"] == 0 and body["pages"] == 0

    # "_" + status 过滤
    body = _get_list(client, q="_", status="failed", page_size=50)
    assert body["items"] == [] and body["total"] == 0


def test_search_excludes_speaker_names(client):
    """搜索只覆盖 title / original_filename / transcript_text；说话人改名不影响搜索（DESIGN §8 说明）。"""
    _created, detail = upload_and_wait(client, synth_wav(4.0, 2, 16000), "no_name_hit.wav", title="普通标题")
    assert detail["status"] == "completed"
    job_id = detail["id"]
    rename = client.patch(f"/api/jobs/{job_id}/speakers", json={"speakers": [{"speaker_id": "spk0", "name": "超独特坐席名"}]})
    assert rename.status_code == 200
    body = _get_list(client, q="超独特坐席名", page_size=50)
    assert body["items"] == [] and body["total"] == 0
    # 标题仍可搜到
    assert {it["id"] for it in _get_list(client, q="普通标题")["items"]} == {job_id}


def test_list_query_validation(client):
    _seed_dataset(client)

    err = assert_validation_error(client.get("/api/jobs", params={"page": 0}), field="page", reason_contains="1")
    assert err["details"]
    assert_validation_error(client.get("/api/jobs", params={"page": -1}), field="page")
    assert_validation_error(client.get("/api/jobs", params={"page": "abc"}), field="page")
    assert_validation_error(client.get("/api/jobs", params={"page": 1.5}), field="page")
    assert_validation_error(client.get("/api/jobs", params={"page_size": 0}), field="page_size")
    assert_validation_error(client.get("/api/jobs", params={"page_size": 51}), field="page_size")
    assert_validation_error(client.get("/api/jobs", params={"page_size": "abc"}), field="page_size")

    resp = client.get("/api/jobs", params={"status": "bad"})
    err = assert_validation_error(resp, field="status", reason_contains="queued")
    assert any("completed" in d["reason"] and "failed" in d["reason"] for d in err["details"])

    # q 长度：100 合法、101 → 422（strip 后）
    assert client.get("/api/jobs", params={"q": "字" * 100}).status_code == 200
    resp = client.get("/api/jobs", params={"q": "字" * 101})
    assert_validation_error(resp, field="q")
    # 超长空白不算超长（strip 后为空）
    assert client.get("/api/jobs", params={"q": " " * 150}).status_code == 200

    # 校验失败不影响数据
    assert _get_list(client, page_size=50)["total"] == 5


def test_stats_consistent_with_jobs(client):
    jobs = _seed_dataset(client)
    stats_resp = client.get("/api/stats")
    assert stats_resp.status_code == 200
    stats = stats_resp.json()
    assert set(stats.keys()) == STATS_KEYS
    assert_iso_z(stats["generated_at"], "generated_at")

    _items, details = _all_details(client)
    expected = _expected_stats(details)
    got = {k: v for k, v in stats.items() if k != "generated_at"}
    assert got == expected

    # 明确的关键数值（与已知数据集对应）
    assert stats["total_jobs"] == 5
    assert stats["completed_jobs"] == 4
    assert stats["failed_jobs"] == 1
    assert stats["queued_jobs"] == 0 and stats["processing_jobs"] == 0
    assert stats["completed_jobs"] + stats["failed_jobs"] + stats["queued_jobs"] + stats["processing_jobs"] == stats["total_jobs"]
    assert stats["total_duration_ms"] == 6000 + 3000 + 5000 + 4000
    assert stats["completed_duration_ms"] == stats["total_duration_ms"]
    assert stats["demo_jobs"] == 4
    assert stats["local_jobs"] == 0 and stats["cloud_jobs"] == 0
    assert stats["summary_rule"] == 4 and stats["summary_llm"] == 0
    assert stats["total_segments"] == sum(d["segment_count"] for d in jobs.values())
    assert stats["total_segments"] == sum(d["segment_count"] for d in details.values())

    # 删除一条后统计即时变化
    assert client.delete(f"/api/jobs/{jobs['A']['id']}").status_code == 200
    stats2 = client.get("/api/stats").json()
    assert stats2["total_jobs"] == 4 and stats2["completed_jobs"] == 3
    assert stats2["total_duration_ms"] == stats["total_duration_ms"] - 6000
    assert stats2["total_segments"] == stats["total_segments"] - jobs["A"]["segment_count"]

    # 删除失败任务后 failed_jobs 归零
    assert client.delete(f"/api/jobs/{jobs['E']['id']}").status_code == 200
    stats3 = client.get("/api/stats").json()
    assert stats3["failed_jobs"] == 0 and stats3["total_jobs"] == 3


def test_stats_counts_engine_used_even_for_failed_jobs(client):
    """engine_used 已写入后失败的任务（如 ENGINE_UNAVAILABLE）仍按 engine_used 计入对应引擎计数（API §3.11）。"""
    health = client.get("/api/health").json()
    if health["engines"]["local"]["available"]:
        import pytest

        pytest.skip("环境已安装可用的 faster-whisper，无法构造 local 不可用场景")
    assert client.put("/api/settings", json={"default_engine": "local"}).status_code == 200
    resp = upload_job(client, synth_wav(1.5, 1, 16000), "local_unavailable.wav")
    assert resp.status_code == 202
    detail = wait_terminal(client, resp.json()["id"])
    assert detail["status"] == "failed" and detail["error_code"] == "ENGINE_UNAVAILABLE"
    assert detail["engine_used"] == "local" and detail["is_demo"] is False
    stats = client.get("/api/stats").json()
    assert stats["total_jobs"] == 1 and stats["failed_jobs"] == 1
    assert stats["local_jobs"] == 1 and stats["demo_jobs"] == 0 and stats["cloud_jobs"] == 0
    assert stats["summary_rule"] == 0 and stats["summary_llm"] == 0


def test_unknown_list_query_param_does_not_break(client):
    """未知查询参数被忽略（契约未定义为错误），列表仍正常返回。"""
    _seed_dataset(client)
    body = _get_list(client, page=1, page_size=10, unknown_param="x")
    assert body["total"] == 5
