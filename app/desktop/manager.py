"""v0.8.1 DT-01 — 바탕화면 캐릭터 관리(설정·시작·중지·상태·Windows 자동 시작·진단).

- 캐릭터 창은 별도 프로세스(pythonw -m app.desktop.character)로 돈다. 앱 서버가 꺼져도 캐릭터는 남고, 누르면 정상 실행 경로
  (start.bat)로 서버를 켠다. 중복 실행은 캐릭터 프로세스의 이름 있는 뮤텍스와 상태 파일로 막는다.
- 기본값은 모두 꺼짐. Windows 로그인 시 자동 시작은 사용자가 화면에서 직접 켤 때만 ‘시작프로그램’ 폴더에 바로가기를 만들고,
  끄면 그 바로가기만 지운다(앱이 만든 이름의 바로가기만). 레지스트리·작업 스케줄러는 쓰지 않는다.
- 설정은 data/desktop_character.json, 상태는 캐릭터가 쓰는 data/desktop_character_status.json(5초마다 갱신).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from fastapi import HTTPException

from ..config import DATA, HOST, PORT, ROOT

CHARACTERS = ["아래", "요래", "그래", "몰래"]
POSITIONS = {"bottom-right": "오른쪽 아래", "bottom-left": "왼쪽 아래", "top-right": "오른쪽 위", "top-left": "왼쪽 위"}
DEFAULTS = {"enabled": False, "characters": list(CHARACTERS), "count": 4, "position": "bottom-right", "margin": 24, "size": 140,
            "hidden": False, "topmost": True, "start_with_app": False, "autostart": False, "low_cpu": True, "pause_fullscreen": True}
SHORTCUT_NAME = "BLOG LAB 바탕화면 캐릭터.lnk"
HEARTBEAT_SEC = 15
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def settings_path() -> Path:
    return DATA / "desktop_character.json"


def status_path() -> Path:
    return DATA / "desktop_character_status.json"


def command_path() -> Path:
    return DATA / "desktop_character_cmd.json"


def _atomic(p: Path, d: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def load_settings() -> dict:
    try:
        d = json.loads(settings_path().read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            d = {}
    except (OSError, ValueError):
        d = {}
    return clean({**DEFAULTS, **d})


def clean(d: dict) -> dict:
    out = dict(DEFAULTS)
    for k in ("enabled", "hidden", "topmost", "start_with_app", "autostart", "low_cpu", "pause_fullscreen"):
        out[k] = bool(d.get(k, DEFAULTS[k]))
    chars = [c for c in (d.get("characters") or []) if c in CHARACTERS]
    out["characters"] = list(dict.fromkeys(chars)) or list(CHARACTERS)
    try:
        out["count"] = max(1, min(len(out["characters"]), int(d.get("count", DEFAULTS["count"]))))
    except (TypeError, ValueError):
        out["count"] = len(out["characters"])
    out["position"] = d.get("position") if d.get("position") in POSITIONS else DEFAULTS["position"]
    try:
        out["size"] = max(80, min(320, int(d.get("size", DEFAULTS["size"]))))
        out["margin"] = max(0, min(400, int(d.get("margin", DEFAULTS["margin"]))))
    except (TypeError, ValueError):
        raise HTTPException(400, "크기·여백은 숫자로 입력하세요.") from None
    return out


# ───────────────────────── 상태
def _pid_alive(pid: int) -> bool:
    if not pid:
        return False
    if sys.platform == "win32":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def status() -> dict:
    try:
        s = json.loads(status_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        s = {}
    pid = int(s.get("pid") or 0)
    age = time.time() - float(s.get("heartbeat") or 0)
    alive = _pid_alive(pid)
    running = alive and age < HEARTBEAT_SEC
    state = "running" if running else ("unresponsive" if alive else "stopped")
    label = {"running": "실행 중", "unresponsive": "응답 없음(프로세스는 있음)", "stopped": "꺼짐"}[state]
    return {"state": state, "label": label, "pid": pid if alive else None, "heartbeat_age": round(age, 1) if s else None,
            "visible": s.get("visible"), "paused": s.get("paused"), "paused_reason": s.get("paused_reason"),
            "characters": s.get("characters") or [], "method": s.get("method"), "error": s.get("error"),
            "server": s.get("server"), "started": s.get("started")}


# ───────────────────────── 시작·중지
def _pythonw() -> str:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


def launch_argv() -> list[str]:
    return [_pythonw(), "-m", "app.desktop.character"]


def start() -> dict:
    st = status()
    if st["state"] in ("running", "unresponsive"):
        return {"ok": True, "already": True, "status": st}
    if sys.platform != "win32":
        raise HTTPException(400, "바탕화면 캐릭터는 Windows에서만 쓸 수 있습니다.")
    try:
        command_path().unlink(missing_ok=True)
    except OSError:
        pass
    flags = 0x00000008 | 0x00000200 | NOWIN  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP — 앱 서버가 꺼져도 남는다
    p = subprocess.Popen(launch_argv(), cwd=str(ROOT), env=dict(os.environ), creationflags=flags, close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"ok": True, "already": False, "pid": p.pid}


def stop(wait: float = 6.0) -> dict:
    st = status()
    if st["state"] == "stopped":
        return {"ok": True, "was": "stopped"}
    _atomic(command_path(), {"cmd": "stop", "at": time.time()})
    end = time.time() + wait
    while time.time() < end:
        if not _pid_alive(st["pid"] or 0):
            break
        time.sleep(0.2)
    forced = False
    if st["pid"] and _pid_alive(st["pid"]):  # 응답이 없으면 그 프로세스만 끝낸다(이름 확인)
        if _is_character_process(st["pid"]):
            subprocess.run(["taskkill", "/PID", str(st["pid"]), "/T", "/F"], capture_output=True, creationflags=NOWIN)
            forced = True
    try:
        command_path().unlink(missing_ok=True)
    except OSError:
        pass
    return {"ok": not _pid_alive(st["pid"] or 0), "was": st["state"], "forced": forced}


def _is_character_process(pid: int) -> bool:
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"],
                           capture_output=True, text=True, timeout=20, creationflags=NOWIN)
        return "app.desktop.character" in (r.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return False


def restart() -> dict:
    stop()
    return start()


# ───────────────────────── Windows 로그인 시 자동 시작(사용자가 직접 켤 때만)
def startup_dir() -> Path:
    o = os.environ.get("BLOGLAB_STARTUP_DIR")  # 테스트용
    if o:
        return Path(o)
    return Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def shortcut_path() -> Path:
    return startup_dir() / SHORTCUT_NAME


def set_autostart(on: bool) -> dict:
    p = shortcut_path()
    env_data = os.environ.get("BLOGLAB_DATA")
    from .. import trial as _trial  # v0.9.3: 실사용 테스트 모드(복사본)도 같은 취급
    trial = _trial.active() or (bool(env_data) and Path(env_data).resolve() != (ROOT / "data").resolve())
    if not on:
        # v0.9.2: 실사용 테스트(별도 데이터 폴더)에서는 운영이 만든 실제 시작프로그램 바로가기를 지우지 않는다
        if trial and not os.environ.get("BLOGLAB_STARTUP_DIR"):
            return {"autostart": p.exists(), "path": str(p), "skipped": "테스트용 데이터 폴더로 실행 중 — 운영 자동 시작 설정은 건드리지 않음"}
        if p.exists():
            p.unlink()
        return {"autostart": False, "path": str(p)}
    if trial and not os.environ.get("BLOGLAB_STARTUP_DIR") or env_data and Path(env_data).resolve() != (ROOT / "data").resolve():
        raise HTTPException(400, "테스트용 데이터 폴더로 실행 중이라 Windows 자동 시작을 만들지 않습니다(운영 실행에서만 가능).")
    p.parent.mkdir(parents=True, exist_ok=True)
    argv = launch_argv()
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:BL_LNK);$s.TargetPath=$env:BL_EXE;$s.Arguments=$env:BL_ARGS;"
          "$s.WorkingDirectory=$env:BL_CWD;$s.Description='BLOG LAB 바탕화면 캐릭터';$s.Save()")
    env = dict(os.environ, BL_LNK=str(p), BL_EXE=argv[0], BL_ARGS=" ".join(argv[1:]), BL_CWD=str(ROOT))
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True, env=env,
                       timeout=30, creationflags=NOWIN)
    if r.returncode != 0 or not p.exists():
        raise HTTPException(500, f"자동 시작 바로가기를 만들지 못했습니다: {(r.stderr or r.stdout or '').strip()[:300]}")
    return {"autostart": True, "path": str(p)}


# ───────────────────────── 설정 저장
def save_settings(b: dict) -> dict:
    cur = load_settings()
    new = clean({**cur, **{k: v for k, v in b.items() if k in DEFAULTS}})
    if new["autostart"] != (shortcut_path().exists()):
        set_autostart(new["autostart"])
    _atomic(settings_path(), new)
    if not new["enabled"] and status()["state"] != "stopped":
        stop()
    return overview()


def overview() -> dict:
    s = load_settings()
    s["autostart"] = shortcut_path().exists()  # 실제 바로가기 기준
    return {"settings": s, "status": status(), "characters": CHARACTERS, "positions": POSITIONS,
            "shortcut": str(shortcut_path()), "url": f"http://{HOST}:{PORT}/", "platform": sys.platform}


def diagnostics() -> dict:
    """창을 띄우지 않고 확인할 수 있는 것만(캐릭터 자산·투명 창 방식·자동 시작·서버 주소)."""
    from . import character
    out = {"platform": sys.platform, "python": sys.executable, "pythonw": _pythonw(), "argv": launch_argv(),
           "url": f"http://{HOST}:{PORT}/", "shortcut": {"path": str(shortcut_path()), "exists": shortcut_path().exists()},
           "status": status(), "settings": load_settings(), "assets": {}, "problems": []}
    try:
        import tkinter  # noqa: F401
        out["tk"] = True
    except Exception as e:  # noqa: BLE001
        out["tk"] = False
        out["problems"].append(f"tkinter를 쓸 수 없습니다({e.__class__.__name__}).")
    out["layered_window"] = sys.platform == "win32"
    try:
        picks = character.pick_assets(load_settings()["characters"])
        for c, a in picks.items():
            out["assets"][c] = {k: a.get(k) for k in ("asset_key", "action", "frames", "duration_ms", "path", "exists")}
            if not a.get("exists"):
                out["problems"].append(f"{c}: 애니메이션 파일을 찾을 수 없습니다({a.get('path')}).")
    except Exception as e:  # noqa: BLE001
        out["problems"].append(f"캐릭터 자산을 읽지 못했습니다: {e}")
    return out
