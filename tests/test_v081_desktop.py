"""v0.8.1 DT-01 바탕화면 캐릭터 — 창을 띄우지 않는 검사(설정·프로세스 관리·자동 시작·클릭 동작·전체 화면 판단·자산 선택).
실제 창 표시는 Windows PC에서 직접 확인(docs/실사용_검증_기록.md, 스크린샷)."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from test_backend import C  # noqa: F401
from test_v080 import sf  # noqa: F401
from app.desktop import character, manager


@pytest.fixture()
def clean_dt():
    for p in (manager.settings_path(), manager.status_path(), manager.command_path()):
        p.unlink(missing_ok=True)
    yield
    for p in (manager.settings_path(), manager.status_path(), manager.command_path()):
        p.unlink(missing_ok=True)


def test_defaults_all_off_and_clean(clean_dt):
    o = C.get("/api/desktop-character").json()
    s = o["settings"]
    assert s["enabled"] is False and s["autostart"] is False and s["start_with_app"] is False      # 기본 모두 꺼짐
    assert s["characters"] == ["아래", "요래", "그래", "몰래"] and s["count"] == 4
    assert o["status"]["state"] == "stopped"
    c = manager.clean({"characters": ["몰래", "없는캐릭터", "몰래"], "count": 9, "size": 5000, "position": "중앙"})
    assert c["characters"] == ["몰래"] and c["count"] == 1 and c["size"] == 320 and c["position"] == "bottom-right"


def test_save_settings_and_no_autostart_in_test_data(clean_dt, monkeypatch, tmp_path):
    monkeypatch.setenv("BLOGLAB_STARTUP_DIR", str(tmp_path / "startup"))
    r = C.put("/api/desktop-character/settings", json={"size": 180, "position": "top-left", "hidden": True, "characters": ["그래", "아래"]})
    assert r.status_code == 200
    s = json.loads(manager.settings_path().read_text(encoding="utf-8"))
    assert (s["size"], s["position"], s["hidden"], s["characters"]) == (180, "top-left", True, ["그래", "아래"])
    # 테스트 데이터 폴더로 실행 중이면 Windows 자동 시작 바로가기를 만들지 않는다
    r = C.put("/api/desktop-character/settings", json={"autostart": True})
    assert r.status_code == 400 and "자동 시작" in r.text and not (tmp_path / "startup").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows 바로가기")
def test_autostart_shortcut_only_on_explicit_choice(clean_dt, monkeypatch, tmp_path):
    d = tmp_path / "startup"
    monkeypatch.setenv("BLOGLAB_STARTUP_DIR", str(d))
    monkeypatch.delenv("BLOGLAB_DATA", raising=False)          # 운영 실행처럼(데이터 파일은 이미 열린 경로를 그대로 씀)
    assert not manager.shortcut_path().exists()
    r = manager.set_autostart(True)
    lnk = Path(r["path"])
    assert lnk.exists() and lnk.parent == d and lnk.name == manager.SHORTCUT_NAME
    assert manager.set_autostart(False)["autostart"] is False and not lnk.exists()                # 끄면 그 바로가기만 지움


def test_start_spawns_once_and_stop_uses_command_file(clean_dt, monkeypatch):
    spawned = []

    class P:
        pid = 4242

    monkeypatch.setattr(manager.sys, "platform", "win32")
    monkeypatch.setattr(manager.subprocess, "Popen", lambda argv, **kw: spawned.append((argv, kw)) or P())
    r = C.post("/api/desktop-character/start").json()
    assert r["ok"] and not r["already"] and len(spawned) == 1
    argv, kw = spawned[0]
    assert argv[1:] == ["-m", "app.desktop.character"] and argv[0].lower().endswith(("pythonw.exe", "python.exe"))
    assert kw["creationflags"] & 0x8 and r["settings"]["enabled"] is True                          # 앱 서버와 분리(DETACHED)
    # 실행 중(상태 파일 갱신 + 프로세스 살아 있음)이면 다시 띄우지 않음
    manager._atomic(manager.status_path(), {"pid": os.getpid(), "heartbeat": time.time(), "visible": True})
    r = C.post("/api/desktop-character/start").json()
    assert r["already"] and len(spawned) == 1 and r["status"]["state"] == "running"
    # 중지: 명령 파일을 쓰고 기다림(이 테스트 프로세스는 끝내지 않음 — 캐릭터 프로세스가 아니면 강제 종료하지 않음)
    monkeypatch.setattr(manager, "_is_character_process", lambda pid: False)
    r = manager.stop(wait=0.3)
    assert r["was"] == "running" and r["forced"] is False
    # 응답 없음: 프로세스는 있는데 상태 갱신이 끊김
    manager._atomic(manager.status_path(), {"pid": os.getpid(), "heartbeat": time.time() - 60})
    assert manager.status()["state"] == "unresponsive"


def test_disable_setting_stops_character(clean_dt, monkeypatch):
    called = []
    monkeypatch.setattr(manager, "stop", lambda wait=6.0: called.append(1) or {"ok": True})
    manager._atomic(manager.status_path(), {"pid": os.getpid(), "heartbeat": time.time()})
    C.put("/api/desktop-character/settings", json={"enabled": False})
    assert called


def test_opener_click_opens_or_starts_server_once():
    opened, launched = [], []
    state = {"v": "no"}
    o = character.Opener("127.0.0.1", 8765, launch=lambda: launched.append(1) or state.update(v="yes"),
                         open_url=opened.append, check=lambda: state["v"], wait_sec=3)
    assert o.click(sync=True) == "launched" and launched == [1]                                   # 꺼져 있으면 start.bat 한 번
    assert not o.starting and o.message == ""
    assert o.click() == "opened" and opened == ["http://127.0.0.1:8765/"]                          # 켜져 있으면 바로 열기
    # 시작 중에는 다시 눌러도 또 켜지 않음
    state["v"] = "no"
    slow = character.Opener("127.0.0.1", 8765, launch=lambda: launched.append(2), open_url=opened.append, check=lambda: "no", wait_sec=1.5)
    assert slow.click() == "launched"
    assert slow.click() == "starting" and slow.click() == "starting" and launched.count(2) == 1
    time.sleep(2.2)
    assert not slow.starting and "켜지지 않았습니다" in slow.message
    other = character.Opener("127.0.0.1", 8765, launch=lambda: launched.append(3), open_url=opened.append, check=lambda: "other")
    assert other.click() == "other" and 3 not in launched and "다른 프로그램" in other.message


def test_fullscreen_layout_and_place():
    mon = (0, 0, 1920, 1080)
    assert character.is_fullscreen((0, 0, 1920, 1080), mon, "UnityWndClass")
    assert not character.is_fullscreen((0, 0, 1920, 1040), mon, "Chrome_WidgetWin_1")                # 일반 최대화 창(작업 표시줄 보임)
    assert not character.is_fullscreen((0, 0, 1920, 1080), mon, "WorkerW")                           # 바탕화면 자체
    assert not character.is_fullscreen((0, 0, 1920, 1080), mon, "Chrome_WidgetWin_1", zoomed=True)    # 최대화 창이 모니터 크기를 보고해도 제외
    assert character.is_fullscreen((0, 0, 1280, 720), mon, "UnityWndClass", quns=3)                   # Windows가 전체 화면(D3D)이라고 알림
    assert not character.is_fullscreen((0, 0, 1280, 720), mon, "Notepad", quns=5)                     # 일반 상태
    assert not character.is_fullscreen((0, 0, 1920, 1080), mon, "Chrome_WidgetWin_1", zoomed=True, quns=2)  # 방해 금지·최대화 창(BUSY)은 제외
    assert character.is_fullscreen((0, 0, 1920, 1080), mon, "Chrome_WidgetWin_1", quns=2)  # BUSY + 실제로 모니터 전체
    W, H, slots = character.layout([(115, 140), (167, 100)], msg=False)
    assert (W, H) == (115 + 6 + 167, 140) and slots == [(0, 0), (121, 40)]                          # 아래쪽 맞춤
    assert character.layout([(10, 10)], msg=True)[1] == 10 + character.MSG_H
    assert character.place("bottom-right", 24, (300, 150), (0, 0, 1920, 1040)) == (1920 - 300 - 24, 1040 - 150 - 24)
    assert character.place("top-left", 10, (300, 150), (0, 0, 1920, 1040)) == (10, 10)


def test_premultiplied_bgra():
    from PIL import Image
    im = Image.new("RGBA", (1, 1), (200, 100, 50, 128))
    b, g, r, a = character.premul_bgra(im).getpixel((0, 0))
    assert a == 128 and abs(r - 100) <= 1 and abs(g - 50) <= 1 and abs(b - 25) <= 1


def test_assets_from_araetoon_index_read_only(sf):
    from app.shortform import assets
    picks = character.pick_assets(["아래", "요래", "그래", "몰래"])
    assert set(picks) == {"아래", "요래", "그래", "몰래"}
    for c, a in picks.items():
        assert a["exists"] and a["character"] == c and a["loopable"] and a["file"].endswith(".apng")
    assert picks["아래"]["action"] == "숨 고르기" and picks["그래"]["action"] == "부드러운 대기"
    before = {c: (Path(a["file"]).stat().st_mtime_ns, Path(a["file"]).stat().st_size) for c, a in picks.items()}
    sets = [character.load_frames(Path(a["file"]))[0] for a in picks.values()]
    scaled = character.scale_all(sets, 140)
    assert max(fs[0].size[1] for fs in scaled) == 140 and all(len(fs) == 24 for fs in scaled)
    assert scaled[3][0].size[1] < scaled[0][0].size[1]                                               # 몰래는 작게(비율 유지)
    assert before == {c: (Path(a["file"]).stat().st_mtime_ns, Path(a["file"]).stat().st_size) for c, a in picks.items()}
    d = C.get("/api/desktop-character/diagnostics").json()
    assert not d["problems"] and d["assets"]["몰래"]["exists"] and d["layered_window"] == (os.name == "nt")
