@echo off
chcp 65001 >nul
title BLOG LAB STUDIO
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo [BLOG LAB STUDIO] 처음 실행: 가상환경을 만들고 무료 패키지를 설치합니다...
  python -m venv .venv || goto :nopython
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt || goto :fail
)
echo [BLOG LAB STUDIO] http://127.0.0.1:8765 에서 실행합니다. 이 창을 닫으면 종료됩니다.
".venv\Scripts\python.exe" run.py %*
pause
exit /b 0
:nopython
echo Python 3.11 이상이 필요합니다. https://www.python.org 에서 설치 후 다시 실행하세요.
pause
exit /b 1
:fail
echo 패키지 설치에 실패했습니다. 인터넷 연결을 확인하고 다시 실행하세요.
pause
exit /b 1
