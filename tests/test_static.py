"""静态资源托管契约测试（API.md §4，DESIGN.md §3.0 / §4.7 / §5.4）。"""

from __future__ import annotations

import re
from pathlib import Path

from cs_helpers import assert_cache_no_store

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = REPO_ROOT / "web"


def test_root_serves_web_index_html(client):
    index_file = WEB_DIR / "index.html"
    assert index_file.is_file(), "web/index.html 必须存在于 web/ 目录"

    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers["content-type"].lower().split(";")[0].strip() == "text/html"
    assert "charset=utf-8" in resp.headers["content-type"].lower()
    assert resp.headers.get("cache-control") == "no-cache"
    assert resp.content == index_file.read_bytes()

    html = resp.content.decode("utf-8")
    assert "<!DOCTYPE html>" in html
    assert 'href="/static/css/app.css"' in html
    assert 'src="/static/js/app.js"' in html
    assert 'type="module"' in html
    # 前端不得引用外部资源（DESIGN §4.7 / brief 约束）
    assert not re.search(r'''(?:src|href)\s*=\s*["']https?://''', html), "index.html 不得引用外部资源"
    assert "@import" not in html


def test_static_assets_are_served_from_web_static(client):
    cases = [
        ("/static/css/app.css", WEB_DIR / "static" / "css" / "app.css", "text/css"),
        ("/static/js/app.js", WEB_DIR / "static" / "js" / "app.js", "javascript"),
        ("/static/js/api.js", WEB_DIR / "static" / "js" / "api.js", "javascript"),
        ("/static/js/router.js", WEB_DIR / "static" / "js" / "router.js", "javascript"),
    ]
    for url, file_path, expected_type in cases:
        assert file_path.is_file(), f"{file_path} 应存在"
        resp = client.get(url)
        assert resp.status_code == 200, f"{url} -> {resp.status_code}"
        assert expected_type in resp.headers["content-type"].lower(), f"{url} content-type={resp.headers['content-type']!r}"
        assert resp.content == file_path.read_bytes()
        assert resp.content, f"{url} 不应为空"


def test_missing_static_files_return_404(client):
    for url in (
        "/static/nope.css",
        "/static/js/missing.js",
        "/static/css/",
        "/static/",
        "/static/%2e%2e/app/config.py",
        "/static/..%2fapp%2fconfig.py",
        "/static/..%5capp%5cconfig.py",
        "/static/%2e%2e/%2e%2e/app/main.py",
    ):
        resp = client.get(url)
        assert resp.status_code == 404, f"{url} 应 404，实际 {resp.status_code}"
        assert b"SCHEMA_SQL" not in resp.content and b"def create_app" not in resp.content


def test_static_responses_have_no_store_not_required_but_api_does(client):
    # 静态资源不强制 Cache-Control；但不得误加 API 的 no-store 到错误语义之外（此处仅确认 API 中间件不外溢）
    resp = client.get("/api/health")
    assert_cache_no_store(resp)
