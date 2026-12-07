@echo off
chcp 65001 >nul
title BLOG LAB STUDIO v0.9.x 실사용 테스트 (8777)
cd /d "%~dp0"
rem 개발자 전용(2026-12-07~). 매일 사용은 start.bat(운영 8765, data) 하나입니다. 이 창의 프로그램은 data_trial 폴더 안에만 쓰고, 그 내용은 운영에 자동 반영되지 않습니다.
rem data_trial 이 없으면 운영 data 를 읽기 전용으로 복사해 새로 만듭니다(tools\trial_env.py). 합칠 때는 tools\trial_merge.py(앱 종료 후).
rem v0.9.3: 복사본 안 운영 경로는 복사할 때 복사본 경로로 바꾸고, 실행 중에도 복사본 밖 쓰기(운영·블로그 연결 폴더 등)는 프로그램이 막습니다.
if not exist ".venv\Scripts\python.exe" (
  echo 가상환경이 없습니다. 이 폴더에서 start.bat 대신 아래를 먼저 실행하세요:
  echo   python -m venv .venv  ^&^&  .venv\Scripts\python.exe -m pip install -r requirements.txt
  pause
  exit /b 1
)
if not exist "data_trial\" (
  echo [실사용 테스트] data_trial 이 없습니다. 운영 데이터를 읽기 전용으로 복사해 만듭니다...
  ".venv\Scripts\python.exe" tools\trial_env.py || goto :fail
)
if not exist "data_trial\TRIAL_INFO.json" (
  echo [실사용 테스트] data_trial 이 완성된 복사본이 아닙니다^(이전 방식이거나 복사가 끝나지 않음^).
  echo   아래를 실행해 다시 만드세요^(기존 폴더는 지우지 않고 이름만 바꿔 보관^):
  echo   .venv\Scripts\python.exe tools\trial_env.py --refresh
  goto :fail
)
set "BLOGLAB_DATA=%~dp0data_trial"
set "BLOGLAB_PORT=8777"
set "BLOGLAB_TRIAL=1"
set "BLOGLAB_PRODUCTION_SPEC="
set "BLOGLAB_SF_PRESET="
echo [실사용 테스트] http://127.0.0.1:8777 에서 실행합니다. 운영 앱(8765)과 데이터가 섞이지 않습니다. 이 창을 닫으면 종료됩니다.
".venv\Scripts\python.exe" run.py %* || goto :fail
pause
exit /b 0
:fail
echo 실사용 테스트를 시작하지 않았습니다. 위 메시지를 확인하세요(운영 데이터는 바뀌지 않았습니다).
pause
exit /b 1
