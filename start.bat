@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title CallScribe

set "PY=.venv\Scripts\python.exe"

echo [CallScribe] 正在检查运行环境...

if not exist "%PY%" (
  echo [CallScribe] 未检测到虚拟环境 .venv，正在创建...
  where py >nul 2>nul
  if not errorlevel 1 (
    py -3 -m venv .venv
  ) else (
    python -m venv .venv
  )
  if not exist "%PY%" (
    echo [CallScribe] 创建虚拟环境失败：请先安装 Python 3.10 及以上版本并加入 PATH，然后重新双击 start.bat。
    pause
    exit /b 1
  )
)

"%PY%" -c "import importlib.util as u, sys; mods=('fastapi','uvicorn','httpx','docx','imageio_ffmpeg','pydantic'); sys.exit(0 if all(u.find_spec(m) for m in mods) and (u.find_spec('python_multipart') or u.find_spec('multipart')) else 1)" >nul 2>nul
if errorlevel 1 (
  echo [CallScribe] 缺少运行依赖，正在安装（首次运行需要联网）...
  "%PY%" -m pip install --disable-pip-version-check -r requirements.txt
  if errorlevel 1 (
    echo [CallScribe] 默认源安装失败，改用清华镜像重试...
    "%PY%" -m pip install --disable-pip-version-check -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
    if errorlevel 1 (
      echo [CallScribe] 清华镜像安装失败，改用阿里云镜像重试...
      "%PY%" -m pip install --disable-pip-version-check -i https://mirrors.aliyun.com/pypi/simple -r requirements.txt
      if errorlevel 1 (
        echo [CallScribe] 依赖安装失败：请检查网络连接后重试，或手动执行：
        echo     .venv\Scripts\python.exe -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
        pause
        exit /b 1
      )
    )
  )
)

echo [CallScribe] 依赖就绪，正在启动服务（启动后会自动打开浏览器）...
"%PY%" run.py %*
if errorlevel 1 (
  echo [CallScribe] 服务异常退出，请查看上方日志。
  pause
)
endlocal
