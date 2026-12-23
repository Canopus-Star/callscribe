"""CallScribe 启动入口（DESIGN §5.4）。

用法：
    .venv\\Scripts\\python.exe run.py [--host 127.0.0.1] [--port 8765] [--no-browser]
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
import webbrowser


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="run.py",
        description="启动 CallScribe 通话录音转写工作台（本机 Web 服务）",
    )
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1，仅本机可访问）")
    parser.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开默认浏览器")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if not (1 <= args.port <= 65535):
        print(f"端口不合法：{args.port}（应为 1–65535）", file=sys.stderr)
        return 2

    try:
        import uvicorn

        from app import __version__, config
        from app.main import app
    except ImportError as exc:
        print("缺少运行依赖，请先安装：", file=sys.stderr)
        print("  .venv\\Scripts\\python.exe -m pip install -r requirements.txt", file=sys.stderr)
        print(f"详细信息：{exc}", file=sys.stderr)
        return 1

    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::", "0:0:0:0:0:0:0:0") else args.host
    url = f"http://{display_host}:{args.port}/"
    data_dir = config.resolve_data_dir(app.state.data_dir if hasattr(app, "state") else None)

    print("=" * 60)
    print(f"  {config.APP_NAME} v{__version__} —— 通话录音转写工作台")
    print(f"  本机访问地址：{url}")
    print(f"  数据目录：{data_dir}")
    print("  提示：默认使用离线演示引擎（生成演示数据，非真实语音识别结果）；")
    print("        可在「设置」中配置本地 faster-whisper 或云端 ASR。")
    print("  按 Ctrl+C 停止服务。")
    print("=" * 60)
    sys.stdout.flush()

    if not args.no_browser:

        def _open_browser() -> None:
            time.sleep(1.0)
            try:
                webbrowser.open(url)
            except Exception:  # pragma: no cover - 打开浏览器失败不影响服务
                pass

        threading.Thread(target=_open_browser, name="open-browser", daemon=True).start()

    try:
        # 单进程单 worker（队列与轮询均在进程内，不可使用多 worker）
        uvicorn.run(app, host=args.host, port=args.port, log_level="info", access_log=True)
    except KeyboardInterrupt:  # pragma: no cover
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
