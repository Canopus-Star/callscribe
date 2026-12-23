"""scripts/make_sample_call.py 样例音频生成脚本测试。"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import wave
from array import array
from pathlib import Path

from cs_helpers import assert_completed_demo, upload_and_wait

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "make_sample_call.py"


def _run_script(*args: str, cwd: Path, timeout: int = 120):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
    )


def _read_wav(path: Path):
    with wave.open(str(path), "rb") as wav:
        params = {
            "channels": wav.getnchannels(),
            "sampwidth": wav.getsampwidth(),
            "rate": wav.getframerate(),
            "frames": wav.getnframes(),
        }
        data = wav.readframes(wav.getnframes())
    return params, data


def test_script_exists_documents_synthetic_and_uses_only_stdlib():
    assert SCRIPT.is_file(), "scripts/make_sample_call.py 必须存在"
    source = SCRIPT.read_text(encoding="utf-8")
    assert "合成测试音频，不含真实人声" in source, "脚本顶部注释需注明「合成测试音频，不含真实人声」"
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported.add(node.module.split(".")[0])
    assert imported, "脚本应导入标准库模块"
    third_party = sorted(name for name in imported if name not in sys.stdlib_module_names)
    assert third_party == [], f"脚本只允许使用标准库，发现非标准库导入：{third_party}"
    for expected in ("argparse", "wave", "math"):
        assert expected in imported
    assert "random" not in imported, "合成音频应确定性（无需 random）"


def test_script_help_lists_options(tmp_path):
    result = _run_script("--help", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    out = result.stdout
    for flag in ("--out", "--duration", "--mode", "--sample-rate"):
        assert flag in out, f"--help 应包含 {flag}：{out}"
    assert "dual" in out and "mono" in out
    assert "16000" in out
    assert "合成测试音频" in out and "不含真实人声" in out
    assert list(tmp_path.iterdir()) == []


def test_script_generates_dual_and_mono_wav(tmp_path):
    dual_path = tmp_path / "nested" / "dual_3s.wav"
    result = _run_script("--out", str(dual_path), "--duration", "3", "--mode", "dual", "--sample-rate", "16000", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert dual_path.is_file()
    params, data = _read_wav(dual_path)
    assert params == {"channels": 2, "sampwidth": 2, "rate": 16000, "frames": 48000}
    samples = array("h")
    samples.frombytes(data)
    assert len(samples) == 48000 * 2
    left = samples[0::2]
    right = samples[1::2]
    assert any(s != 0 for s in left) and any(s != 0 for s in right)
    assert left != right, "双声道左右声道应写入不同的合成信号"
    assert max(abs(s) for s in left) < 32768 and max(abs(s) for s in right) < 32768
    assert sorted(p.name for p in tmp_path.iterdir()) == ["nested"]

    mono_path = tmp_path / "mono_2s.wav"
    result = _run_script("--out", str(mono_path), "--duration", "2", "--mode", "mono", "--sample-rate", "8000", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    params, data = _read_wav(mono_path)
    assert params == {"channels": 1, "sampwidth": 2, "rate": 8000, "frames": 16000}
    assert any(b != 0 for b in data), "单声道输出不应为静音"
    assert len(data) == 16000 * 2

    # 仅 --out：默认 dual / 16000 Hz / 6 秒
    default_path = tmp_path / "default.wav"
    result = _run_script("--out", str(default_path), cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    params, _data = _read_wav(default_path)
    assert params == {"channels": 2, "sampwidth": 2, "rate": 16000, "frames": 6 * 16000}
    # 输出信息为中文且声明合成
    assert "合成测试音频" in result.stdout and "不含真实人声" in result.stdout
    assert "dual" in result.stdout and "16000" in result.stdout


def test_script_rejects_invalid_arguments(tmp_path):
    cases = [
        (["--out", str(tmp_path / "a.wav"), "--mode", "stereo"], "invalid choice"),
        (["--out", str(tmp_path / "b.wav"), "--duration", "0"], "duration"),
        (["--out", str(tmp_path / "c.wav"), "--duration", "-2"], "duration"),
        (["--out", str(tmp_path / "d.wav"), "--sample-rate", "100"], "sample-rate"),
        (["--out", str(tmp_path / "e.mp3")], ".wav"),
    ]
    for args, fragment in cases:
        result = _run_script(*args, cwd=tmp_path)
        assert result.returncode != 0, f"{args} 应失败，实际 rc=0：{result.stdout}"
        assert fragment in (result.stderr + result.stdout), f"{args} 错误信息应包含 {fragment!r}：{result.stderr}"
    assert [p.name for p in tmp_path.iterdir()] == [], "非法参数不得产生输出文件"


def test_script_refuses_to_write_repo_data_dir(tmp_path):
    target = REPO_ROOT / "data" / "should_not_be_created_by_script.wav"
    result = _run_script("--out", str(target), "--duration", "1", cwd=tmp_path)
    assert result.returncode != 0, "脚本不得写入仓库 data/ 目录"
    assert "data" in result.stderr
    assert not target.exists(), "仓库 data/ 下不应被脚本写入文件"
    assert [p.name for p in tmp_path.iterdir()] == []


def test_script_output_is_accepted_by_upload_pipeline(client, tmp_path):
    out = tmp_path / "sample_for_upload.wav"
    result = _run_script("--out", str(out), "--duration", "4", "--mode", "dual", "--sample-rate", "16000", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    wav_bytes = out.read_bytes()

    _created, detail = upload_and_wait(client, wav_bytes, "sample_for_upload.wav", title="脚本样例音频")
    assert_completed_demo(detail, duration_ms=4000, audio_mode="dual")
    assert detail["channels"] == 2 and detail["sample_rate"] == 16000
    assert detail["segment_count"] >= 1
    assert {seg["speaker_id"] for seg in detail["segments"]} <= {"spk0", "spk1"}
