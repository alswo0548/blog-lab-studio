"""BLOG LAB STUDIO 실행: python run.py  (127.0.0.1 전용, 외부 공개 안 함)"""
import json
import socket
import sys
import threading
import urllib.request
import webbrowser

import uvicorn

from app.config import HOST, PORT


def already_running() -> str:
    """'yes' = 이미 BLOG LAB STUDIO 실행 중, 'other' = 다른 프로그램이 포트 사용 중, 'no' = 비어 있음"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        if s.connect_ex((HOST, PORT)) != 0:
            return "no"
    try:
        with urllib.request.urlopen(f"http://{HOST}:{PORT}/api/health", timeout=2) as r:
            return "yes" if json.loads(r.read()).get("app") == "bloglab" else "other"
    except Exception:  # noqa: BLE001
        return "other"


if __name__ == "__main__":
    from app import trial
    if trial.is_trial():  # v0.9.3 TRIAL-01: 실사용 테스트 복사본은 검사를 통과해야 시작(불완전·무결성 실패·운영 경로 잔존이면 중지)
        try:
            trial.verify()
        except trial.TrialInvalid as e:
            print(f"[실사용 테스트] 시작하지 않습니다: {e}")
            sys.exit(3)
    url = f"http://{HOST}:{PORT}/"
    state = already_running()
    if state == "yes":
        print(f"BLOG LAB STUDIO가 이미 실행 중입니다. 브라우저에서 엽니다: {url}")
        if "--no-browser" not in sys.argv:
            webbrowser.open(url)
        sys.exit(0)
    if state == "other":
        print(f"포트 {PORT}을(를) 다른 프로그램이 사용 중입니다. 그 프로그램을 끄거나 BLOGLAB_PORT 환경변수로 다른 포트를 지정하세요.")
        sys.exit(1)
    if "--no-browser" not in sys.argv:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    print(f"BLOG LAB STUDIO 실행 중: {url}  (종료: 화면 왼쪽 아래 '프로그램 종료' 또는 Ctrl+C)")
    uvicorn.run("app.main:app", host=HOST, port=PORT, log_level="warning")
