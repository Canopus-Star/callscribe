"""pytest 公共配置：路径隔离、临时数据目录、TestClient 夹具（DESIGN §12）。

- 测试不读写仓库 `data/`：在导入 `app.main` 之前把 `CALLSCRIBE_DATA_DIR` 指向进程级临时目录
  （模块级 `app = create_app()` 的副作用也因此落在临时目录），每个用例再用各自的 `tmp_path / "data"`。
- 导入 `app.main` 前把项目根与 tests/ 目录加入 `sys.path`，因此可在任意工作目录一键运行。
"""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _path in (str(ROOT), str(HERE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

# 必须在导入 app.main 之前设置：避免模块级 `app = create_app()` 写入仓库 data/
_IMPORT_DATA_DIR = tempfile.mkdtemp(prefix="callscribe-import-")
os.environ["CALLSCRIBE_DATA_DIR"] = _IMPORT_DATA_DIR

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db as app_db  # noqa: E402
from app.main import create_app  # noqa: E402


def _cleanup_import_dir() -> None:
    try:
        app_db.close_all_keepers()
    except Exception:
        pass
    shutil.rmtree(_IMPORT_DATA_DIR, ignore_errors=True)


atexit.register(_cleanup_import_dir)


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    """每个用例独立的临时数据目录（不含仓库 data/）。"""
    return tmp_path / "data"


@pytest.fixture
def app(data_dir: Path):
    return create_app(data_dir)


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client
