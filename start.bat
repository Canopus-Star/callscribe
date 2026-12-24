@echo off
rem NOTE: this file is GBK (cp936) encoded so cmd.exe parses Chinese text reliably.
setlocal EnableExtensions
chcp 936 >nul
cd /d "%~dp0"
title CallScribe
if not exist "requirements.txt" goto :missing_project
if not exist "app\main.py" goto :missing_project

set "PY=.venv\Scripts\python.exe"
set "PY_CMD="
set "PY_ARG="

echo [CallScribe] 正在检查运行环境...

if not exist "%PY%" goto :need_venv
rem 已有的 .venv 必须能运行且 Python >= 3.10，否则重建（例如从别的电脑拷贝过来）
"%PY%" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 goto :check_deps
echo [CallScribe] 检测到 .venv 但无法运行或 Python 版本低于 3.10，将删除并重新创建...
rmdir /s /q ".venv"

:need_venv
echo [CallScribe] 未检测到虚拟环境 .venv，正在查找可用的 Python（需要 3.10 及以上）...
call :find_python
if defined PY_CMD goto :do_create_venv
call :no_python
if not defined PY_CMD goto :fail

:do_create_venv
echo [CallScribe] 使用 Python：%PY_CMD% %PY_ARG%
echo [CallScribe] 正在创建虚拟环境 .venv ...
%PY_CMD% %PY_ARG% -m venv .venv
if not exist "%PY%" (
  echo [CallScribe] 创建虚拟环境失败：该 Python 可能缺少 venv 模块，或当前目录没有写入权限。
  echo             请重新安装 Python 3.12 / 3.13（安装时勾选 "Add python.exe to PATH"），然后重新双击 start.bat。
  goto :fail
)
"%PY%" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if errorlevel 1 (
  echo [CallScribe] 虚拟环境中的 Python 版本低于 3.10：请安装 Python 3.10 及以上版本，删除本目录下的 .venv 后重试。
  goto :fail
)

:check_deps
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
        goto :fail
      )
    )
  )
)

echo [CallScribe] 依赖就绪，正在启动服务（启动后会自动打开浏览器；关闭本窗口即停止服务）...
"%PY%" run.py %*
if errorlevel 1 (
  echo [CallScribe] 服务异常退出，请查看上方日志。
  goto :fail
)
endlocal
exit /b 0

rem ============ 子过程：查找可用的 Python ============

:find_python
rem 1) 用户显式指定：CALLSCRIBE_PYTHON=C:\path\to\python.exe
if not defined CALLSCRIBE_PYTHON goto :fp_launcher
if exist "%CALLSCRIBE_PYTHON%" call :try_python "%CALLSCRIBE_PYTHON%" ""
if defined PY_CMD exit /b 0
echo [CallScribe] 提示：环境变量 CALLSCRIBE_PYTHON 指向的路径不存在或版本低于 3.10：%CALLSCRIBE_PYTHON%

:fp_launcher
rem 2) py 启动器（多版本并存时优先选较新版本）
for %%V in (3.13 3.12 3.11 3.10 3) do if not defined PY_CMD call :try_python "py" "-%%V"
if defined PY_CMD exit /b 0

rem 3) PATH 中的 python / python3（会自动跳过 Microsoft Store 的空壳别名）
for %%C in (python python3) do if not defined PY_CMD call :try_python "%%C" ""
if defined PY_CMD exit /b 0

rem 4) 常见安装目录（python.org 安装包 / winget / 便携安装）
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do if not defined PY_CMD call :try_python "%%~D\python.exe" ""
for /d %%D in ("%ProgramFiles%\Python3*") do if not defined PY_CMD call :try_python "%%~D\python.exe" ""
for /d %%D in ("%ProgramFiles(x86)%\Python3*") do if not defined PY_CMD call :try_python "%%~D\python.exe" ""
for /d %%D in ("C:\Python3*") do if not defined PY_CMD call :try_python "%%~D\python.exe" ""

rem 5) conda / miniconda
for %%P in ("%USERPROFILE%\miniconda3\python.exe" "%USERPROFILE%\anaconda3\python.exe" "%LOCALAPPDATA%\miniconda3\python.exe" "%LOCALAPPDATA%\anaconda3\python.exe" "%ProgramData%\miniconda3\python.exe" "%ProgramData%\anaconda3\python.exe") do if not defined PY_CMD call :try_python "%%~P" ""
exit /b 0

rem try_python: arg1 = command or full path, arg2 = optional launcher arg (e.g. -3.12).
rem Do NOT put percent-argument references in rem lines here (cmd misparses them after chcp 65001).
:try_python
set "CAND=%~1"
set "CARG=%~2"
if not defined CAND exit /b 1
echo "%CAND%" | findstr /i /c:"\WindowsApps\" >nul
if not errorlevel 1 exit /b 1
if exist "%CAND%" goto :tp_probe
where "%CAND%" >nul 2>nul
if errorlevel 1 exit /b 1
:tp_probe
"%CAND%" %CARG% -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 2)" >nul 2>nul
if errorlevel 1 exit /b 1
set "PY_CMD=%CAND%"
if defined CARG set "PY_ARG=%CARG%"
exit /b 0

rem ============ 子过程：没有找到 Python 时的指引 ============

:no_python
echo.
echo [CallScribe] 未找到可用的 Python（需要 3.10 及以上）。已尝试：py 启动器、python、python3 以及常见安装目录。
echo.
echo   解决方法（任选其一）：
echo   1. 安装 Python 3.12 / 3.13：https://www.python.org/downloads/windows/
echo      安装界面务必勾选 "Add python.exe to PATH"，装完后重新双击 start.bat。
echo   2. 用 winget 安装（Windows 10/11）：打开命令提示符执行
echo        winget install -e --id Python.Python.3.12
echo      装完后重新双击 start.bat。
echo   3. 已安装但不在 PATH：设置环境变量 CALLSCRIBE_PYTHON 为 python.exe 的完整路径后重试。
echo.
where winget >nul 2>nul
if errorlevel 1 (
  echo [CallScribe] 本机未找到 winget，请按方法 1 手动安装。
  exit /b 0
)
set "ANS="
set /p "ANS=[CallScribe] 是否现在尝试用 winget 自动安装 Python 3.12？输入 Y 后回车确认，直接回车跳过："
if /i not "%ANS%"=="Y" exit /b 0
echo [CallScribe] 正在通过 winget 安装 Python 3.12（可能需要几分钟，并可能弹出权限确认）...
winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
if errorlevel 1 (
  echo [CallScribe] winget 安装失败，请按方法 1 手动安装 Python。
  exit /b 0
)
call :find_python
if defined PY_CMD exit /b 0
echo [CallScribe] winget 安装完成，但仍未找到 Python。请关闭本窗口后重新双击 start.bat。
exit /b 0

:missing_project
echo.
echo [CallScribe] 当前目录不是完整的 CallScribe 程序目录（缺少 requirements.txt 或 app 文件夹）。
echo             请不要把 start.bat 单独复制到桌面或其它文件夹运行。
echo             请双击项目文件夹里的 start.bat，或桌面上的 CallScribe 快捷方式。
echo.
pause
endlocal
exit /b 1

:fail
echo.
pause
endlocal
exit /b 1
