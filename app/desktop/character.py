"""v0.8.1 DT-01 — Windows 바탕화면 캐릭터 창(별도 프로세스: pythonw -m app.desktop.character).

- 아래·요래·그래·몰래를 ARAETOON 캐릭터 인덱스(asset_catalog.json)의 승인 APNG에서 읽어 ‘가만히 있는 동작’만 반복한다.
  파일은 읽기만 하고 복사·수정하지 않는다(이미지를 새로 그리지 않음).
- 창: 테두리 없는 Windows 계층 창(per-pixel alpha, UpdateLayeredWindow) — 투명한 곳은 클릭이 바탕화면으로 통과한다.
  작업 표시줄에 나타나지 않는다(WS_EX_TOOLWINDOW).
- 누르면 http://127.0.0.1:8765 를 연다. 서버가 꺼져 있으면 정상 실행 경로(start.bat)로 켜고 상태 확인(/api/health)이 될 때까지
  기다린다(그동안 다시 눌러도 또 켜지 않음 — 서버 자체도 run.py가 중복 실행을 막는다).
- 다른 창이 전체 화면이면(게임·동영상) 숨기고 애니메이션을 멈춘다. 숨김 상태에서는 그리지 않는다(CPU 거의 0).
- 같은 PC에서 하나만 실행(이름 있는 뮤텍스). 설정 파일이 바뀌면 1초 안에 다시 읽고, ‘중지’ 명령 파일을 보면 끝난다.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 캐릭터별 ‘가만히 있는 동작’ 우선순위(인덱스의 action 이름 — 앞에서부터 있는 것을 쓴다)
IDLE_ACTIONS = {"아래": ["숨 고르기", "눈 깜빡임", "손 흔들기"], "요래": ["눈 깜빡임", "통통 뛰기", "손 흔들기"],
                "그래": ["부드러운 대기", "포근하게 웃기", "고개 끄덕이기"], "몰래": ["쪼물쪼물 몸 움직이기", "양 볼로 오물거리기", "눈치 보기"]}
GAP = 6
MSG_H = 30
MUTEX = "Local\\BlogLabStudioDesktopCharacter"


# ───────────────────────── 자산(창 없이 시험 가능)
def pick_assets(chars: list[str]) -> dict:
    from app.shortform import assets
    acts = assets.character_index()["actors"]
    out = {}
    for c in chars:
        cand = [a for a in acts.values() if a["character"] == c and a["loopable"]]
        pick = None
        for want in IDLE_ACTIONS.get(c, []):
            pick = next((a for a in cand if a["action"] == want), None)
            if pick:
                break
        pick = pick or (cand[0] if cand else None)
        if not pick:
            out[c] = {"asset_key": None, "exists": False, "path": None, "action": None}
            continue
        p = assets.resolve(pick["path"])
        out[c] = dict(pick, file=str(p), exists=p.is_file())
    return out


def load_frames(path: Path) -> tuple[list[Image.Image], list[int]]:
    """APNG → 같은 크기로 자른(모든 프레임의 보이는 영역 합) RGBA 프레임과 프레임 시간(ms). 크기는 그대로."""
    frames, durs = [], []
    with Image.open(path) as im:
        n = getattr(im, "n_frames", 1)
        for i in range(n):
            im.seek(i)
            frames.append(im.convert("RGBA"))
            durs.append(int(im.info.get("duration") or 80))
    box = None
    for f in frames:
        b = f.getchannel("A").getbbox()
        if b:
            box = b if box is None else (min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]), max(box[3], b[3]))
    if box:
        frames = [f.crop(box) for f in frames]
    return frames, durs


def scale_all(sets: list[list[Image.Image]], size: int) -> list[list[Image.Image]]:
    """모든 캐릭터에 같은 배율 — 가장 큰 캐릭터의 높이를 size로(서로의 크기 비율 유지, 몰래는 작게)."""
    hmax = max((fs[0].size[1] for fs in sets), default=1)
    k = size / hmax
    return [[f.resize((max(1, round(f.size[0] * k)), max(1, round(f.size[1] * k))), Image.LANCZOS) for f in fs] for fs in sets]


def premul_bgra(im: Image.Image) -> Image.Image:
    """RGBA → 미리 곱한 알파의 BGRA(바이트 순서 B,G,R,A) — UpdateLayeredWindow용."""
    r, g, b, a = im.split()
    return Image.merge("RGBA", (ImageChops.multiply(b, a), ImageChops.multiply(g, a), ImageChops.multiply(r, a), a))


def layout(sizes: list[tuple[int, int]], msg: bool) -> tuple[int, int, list[tuple[int, int]]]:
    W = sum(w for w, _ in sizes) + GAP * max(0, len(sizes) - 1)
    H = max((h for _, h in sizes), default=1) + (MSG_H if msg else 0)
    xs, x = [], 0
    hmax = max((h for _, h in sizes), default=1)
    for w, h in sizes:
        xs.append((x, hmax - h))  # 아래쪽 맞춤
        x += w + GAP
    return max(W, 1), max(H, 1), xs


def place(pos: str, margin: int, size: tuple[int, int], work: tuple[int, int, int, int]) -> tuple[int, int]:
    l, t, r, b = work
    w, h = size
    x = l + margin if pos.endswith("left") else r - w - margin
    y = t + margin if pos.startswith("top") else b - h - margin
    return x, y


def is_fullscreen(win: tuple[int, int, int, int] | None, mon: tuple[int, int, int, int] | None, cls: str,
                  zoomed: bool = False, quns: int | None = None) -> bool:
    """전체 화면 앱(게임·동영상·발표) 판단.
    1) D3D 전체 화면(QUNS 3)·발표 모드(QUNS 4)면 전체 화면.
    2) 그 밖에는 창이 모니터 전체를 덮고 ‘최대화’가 아닐 때만. QUNS_BUSY(2)는 방해 금지·최대화 창에서도 나와서
       단독 근거로 쓰지 않는다(실제 PC에서 최대화된 일반 창을 전체 화면으로 오판한 것을 확인)."""
    if quns in (3, 4):  # QUNS_RUNNING_D3D_FULL_SCREEN · QUNS_PRESENTATION_MODE
        return True
    if not win or not mon or zoomed or cls in ("Progman", "WorkerW", "Shell_TrayWnd"):
        return False
    return win[0] <= mon[0] and win[1] <= mon[1] and win[2] >= mon[2] and win[3] >= mon[3]


# ───────────────────────── 서버 확인·시작(정상 실행 경로)
def health(host: str, port: int) -> str:
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        if s.connect_ex((host, port)) != 0:
            return "no"
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/api/health", timeout=2) as r:
            return "yes" if json.loads(r.read()).get("app") == "bloglab" else "other"
    except Exception:  # noqa: BLE001
        return "other"


class Opener:
    """누르면 앱 열기. 서버가 꺼져 있으면 start.bat로 켜고 기다림(시작 중에는 다시 켜지 않음)."""

    def __init__(self, host: str, port: int, launch=None, open_url=None, check=None, wait_sec: float = 90):
        self.host, self.port = host, port
        self.url = f"http://{host}:{port}/"
        self.launch = launch or self._launch
        self.open_url = open_url or webbrowser.open
        self.check = check or (lambda: health(host, port))
        self.wait_sec = wait_sec
        self.starting = False
        self.message = ""
        self.lock = threading.Lock()
        self.launches = 0

    def _launch(self) -> None:
        import subprocess
        bat = ROOT / "start.bat"
        subprocess.Popen(["cmd", "/c", "start", "BLOG LAB STUDIO", str(bat)], cwd=str(ROOT), env=dict(os.environ),
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def click(self, sync: bool = False) -> str:
        with self.lock:
            if self.starting:
                self.message = "BLOG LAB을 켜는 중입니다…"
                return "starting"
            st = self.check()
            if st == "yes":
                self.open_url(self.url)
                return "opened"
            if st == "other":
                self.message = f"포트 {self.port}을(를) 다른 프로그램이 쓰고 있습니다."
                return "other"
            self.starting = True
            self.message = "BLOG LAB을 켜는 중입니다…"
            self.launches += 1
            self.launch()  # start.bat → run.py가 준비되면 브라우저를 직접 연다
        t = threading.Thread(target=self._wait, daemon=True)
        t.start()
        if sync:
            t.join()
        return "launched"

    def _wait(self) -> None:
        end = time.time() + self.wait_sec
        ok = False
        while time.time() < end:
            if self.check() == "yes":
                ok = True
                break
            time.sleep(1.0)
        with self.lock:
            self.starting = False
            self.message = "" if ok else "BLOG LAB이 켜지지 않았습니다. start.bat 창의 안내를 확인하세요."
        if not ok:
            threading.Timer(8.0, self._clear).start()

    def _clear(self) -> None:
        with self.lock:
            if not self.starting:
                self.message = ""


# ───────────────────────── 창(Windows 전용)
def main() -> int:  # pragma: no cover — 실제 PC에서 직접 확인(스크린샷)
    if sys.platform != "win32":
        print("Windows에서만 실행합니다.")
        return 2
    import ctypes
    from ctypes import wintypes as wt
    k32, u32, g32 = ctypes.windll.kernel32, ctypes.windll.user32, ctypes.windll.gdi32
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:  # noqa: BLE001
        pass
    k32.CreateMutexW.restype = wt.HANDLE
    mtx = k32.CreateMutexW(None, False, MUTEX)
    if k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS — 이미 실행 중
        return 0

    from app.config import HOST, PORT
    from app.desktop import manager

    status: dict = {"pid": os.getpid(), "started": time.time(), "heartbeat": 0, "visible": False, "paused": False,
                    "paused_reason": "", "characters": [], "method": "layered", "error": None, "server": None}

    def write_status():
        status["heartbeat"] = time.time()
        try:
            manager._atomic(manager.status_path(), status)
        except OSError:
            pass

    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
    root.overrideredirect(True)
    root.title("BLOG LAB 캐릭터")

    class BLEND(ctypes.Structure):
        _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte), ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]

    class BIH(ctypes.Structure):
        _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD), ("biBitCount", wt.WORD),
                    ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                    ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]

    # 64비트 핸들을 int로 넘기면 넘침 오류가 나므로 인수·반환 형식을 모두 지정한다
    u32.GetParent.argtypes, u32.GetParent.restype = [wt.HWND], wt.HWND
    u32.GetForegroundWindow.restype = wt.HWND
    u32.MonitorFromWindow.argtypes, u32.MonitorFromWindow.restype = [wt.HWND, wt.DWORD], wt.HANDLE
    u32.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.c_void_p]
    u32.GetWindowRect.argtypes = [wt.HWND, ctypes.c_void_p]
    u32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    u32.IsZoomed.argtypes = [wt.HWND]
    u32.GetDC.argtypes, u32.GetDC.restype = [wt.HWND], wt.HDC
    u32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
    u32.GetWindowLongW.argtypes, u32.GetWindowLongW.restype = [wt.HWND, ctypes.c_int], ctypes.c_long
    u32.SetWindowLongW.argtypes, u32.SetWindowLongW.restype = [wt.HWND, ctypes.c_int, ctypes.c_long], ctypes.c_long
    u32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
    u32.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, ctypes.c_void_p, ctypes.c_void_p, wt.HDC, ctypes.c_void_p, wt.DWORD,
                                        ctypes.c_void_p, wt.DWORD]
    g32.CreateCompatibleDC.argtypes, g32.CreateCompatibleDC.restype = [wt.HDC], wt.HDC
    g32.CreateDIBSection.argtypes = [wt.HDC, ctypes.c_void_p, wt.UINT, ctypes.c_void_p, wt.HANDLE, wt.DWORD]
    g32.CreateDIBSection.restype = wt.HBITMAP
    g32.SelectObject.argtypes, g32.SelectObject.restype = [wt.HDC, wt.HGDIOBJ], wt.HGDIOBJ
    g32.DeleteObject.argtypes = [wt.HGDIOBJ]
    g32.DeleteDC.argtypes = [wt.HDC]

    st_ = {"cfg": None, "cfg_mtime": None, "frames": [], "durs": [], "idx": [], "next": [], "size": (1, 1), "slots": [],
           "hwnd": None, "dib": None, "bits": None, "mem": None, "old": None, "W": 0, "H": 0, "shown": False, "msg": ""}
    opener = Opener(HOST, PORT)
    font = None
    for f in ("C:/Windows/Fonts/malgunbd.ttf", "C:/Windows/Fonts/malgun.ttf"):
        if os.path.isfile(f):
            font = ImageFont.truetype(f, 15)
            break

    def hwnd():
        if not st_["hwnd"]:
            root.update_idletasks()
            h = u32.GetParent(root.winfo_id()) or root.winfo_id()
            ex = u32.GetWindowLongW(h, -20)
            u32.SetWindowLongW(h, -20, ex | 0x80000 | 0x80)  # WS_EX_LAYERED | WS_EX_TOOLWINDOW
            st_["hwnd"] = h
        return st_["hwnd"]

    def work_area():
        r = wt.RECT()
        u32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)  # SPI_GETWORKAREA
        return r.left, r.top, r.right, r.bottom

    def load(cfg):
        chars = cfg["characters"][: cfg["count"]]
        picks = pick_assets(chars)
        raw, durs, names = [], [], []
        for c in chars:
            a = picks.get(c) or {}
            if not a.get("exists"):
                continue
            fr, du = load_frames(Path(a["file"]))
            raw.append(fr)
            durs.append(du)
            names.append({"character": c, "asset_key": a["asset_key"], "action": a["action"]})
        frames = [[premul_bgra(f) for f in fs] for fs in scale_all(raw, cfg["size"])]
        if not frames:
            raise RuntimeError("보여 줄 캐릭터 애니메이션을 찾지 못했습니다(ARAETOON 폴더 연결을 확인하세요).")
        st_.update(frames=frames, durs=durs, idx=[0] * len(frames), next=[0.0] * len(frames), cfg=cfg)
        status["characters"] = names
        resize(bool(st_["msg"]))

    def resize(msg: bool):
        sizes = [f[0].size for f in st_["frames"]]
        W, H, slots = layout(sizes, msg)
        st_["slots"] = slots
        if (W, H) != (st_["W"], st_["H"]):
            if st_["mem"]:
                g32.SelectObject(st_["mem"], st_["old"])
                g32.DeleteObject(st_["dib"])
                g32.DeleteDC(st_["mem"])
            sdc = u32.GetDC(None)
            mem = g32.CreateCompatibleDC(sdc)
            bih = BIH(ctypes.sizeof(BIH), W, -H, 1, 32, 0, 0, 0, 0, 0, 0)
            bits = ctypes.c_void_p()
            dib = g32.CreateDIBSection(sdc, ctypes.byref(bih), 0, ctypes.byref(bits), None, 0)
            old = g32.SelectObject(mem, dib)
            u32.ReleaseDC(None, sdc)
            st_.update(W=W, H=H, mem=mem, dib=dib, bits=bits, old=old)
        cfg = st_["cfg"]
        x, y = place(cfg["position"], cfg["margin"], (W, H), work_area())
        root.geometry(f"{W}x{H}+{x}+{y}")
        st_["pos"] = (x, y)
        status["rect"] = [x, y, W, H]

    def draw():
        W, H = st_["W"], st_["H"]
        canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        for k, fr in enumerate(st_["frames"]):
            x, y = st_["slots"][k]
            canvas.paste(fr[st_["idx"][k]], (x, y))
        if st_["msg"] and font:
            lay = Image.new("RGBA", (W, MSG_H), (0, 0, 0, 0))
            d = ImageDraw.Draw(lay)
            tw = min(W - 4, int(d.textlength(st_["msg"], font=font)) + 20)
            d.rounded_rectangle(((W - tw) // 2, 3, (W + tw) // 2, MSG_H - 3), radius=10, fill=(255, 248, 237, 235), outline=(89, 67, 51, 255))
            d.text((W // 2, MSG_H // 2), st_["msg"], font=font, fill=(89, 67, 51, 255), anchor="mm")
            canvas.paste(premul_bgra(lay), (0, H - MSG_H))
        buf = canvas.tobytes()
        ctypes.memmove(st_["bits"], buf, len(buf))
        h = hwnd()
        pt = wt.POINT(*st_["pos"])
        sz = wt.SIZE(W, H)
        src = wt.POINT(0, 0)
        bl = BLEND(0, 0, 255, 1)  # AC_SRC_OVER, AC_SRC_ALPHA
        sdc = u32.GetDC(None)
        u32.UpdateLayeredWindow(h, sdc, ctypes.byref(pt), ctypes.byref(sz), st_["mem"], ctypes.byref(src), 0, ctypes.byref(bl), 2)
        u32.ReleaseDC(None, sdc)

    def show(on: bool):
        if on == st_["shown"]:
            return
        st_["shown"] = on
        if on:
            root.deiconify()
            hwnd()
            draw()
            u32.SetWindowPos(hwnd(), wt.HWND(-1 if st_["cfg"]["topmost"] else -2), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
        else:
            root.withdraw()
        status["visible"] = on

    def tick():
        if st_["shown"]:
            now = time.time() * 1000
            step = 2 if st_["cfg"]["low_cpu"] else 1
            changed = False
            for k in range(len(st_["frames"])):
                if now >= st_["next"][k]:
                    i = (st_["idx"][k] + step) % len(st_["frames"][k])
                    st_["idx"][k] = i
                    st_["next"][k] = now + sum(st_["durs"][k][i: i + step]) if step > 1 else now + st_["durs"][k][i]
                    changed = True
            if changed:
                draw()
        root.after(80 if not st_["cfg"]["low_cpu"] else 120, tick)

    def fullscreen_now() -> bool:
        fg = u32.GetForegroundWindow()
        if not fg or fg == st_["hwnd"]:
            return False
        r = wt.RECT()
        u32.GetWindowRect(fg, ctypes.byref(r))
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        u32.GetMonitorInfoW(u32.MonitorFromWindow(fg, 2), ctypes.byref(mi))
        cls = ctypes.create_unicode_buffer(64)
        u32.GetClassNameW(fg, cls, 64)
        m = mi.rcMonitor
        q = ctypes.c_int(0)
        try:
            ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(q))
        except Exception:  # noqa: BLE001
            q.value = 0
        return is_fullscreen((r.left, r.top, r.right, r.bottom), (m.left, m.top, m.right, m.bottom), cls.value,
                             bool(u32.IsZoomed(fg)), q.value)

    last_hb = [0.0]

    def control():
        try:
            if manager.command_path().exists():
                c = json.loads(manager.command_path().read_text(encoding="utf-8"))
                if c.get("cmd") == "stop":
                    manager.command_path().unlink(missing_ok=True)
                    quit_()
                    return
            p = manager.settings_path()
            mt = p.stat().st_mtime if p.exists() else None
            if mt != st_["cfg_mtime"]:
                st_["cfg_mtime"] = mt
                cfg = manager.load_settings()
                if not cfg["enabled"]:
                    quit_()
                    return
                old = st_["cfg"]
                if not old or any(old[k] != cfg[k] for k in ("characters", "count", "size")):
                    load(cfg)
                else:
                    st_["cfg"] = cfg
                    resize(bool(st_["msg"]))
                if st_["shown"]:
                    draw()
                    u32.SetWindowPos(hwnd(), wt.HWND(-1 if cfg["topmost"] else -2), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
            msg = opener.message
            if msg != st_["msg"]:
                had = bool(st_["msg"])
                st_["msg"] = msg
                if had != bool(msg):
                    resize(bool(msg))
                if st_["shown"]:
                    draw()
            cfg = st_["cfg"]
            fs = cfg["pause_fullscreen"] and fullscreen_now()
            want = not cfg["hidden"] and not fs
            status["paused"] = not want
            status["paused_reason"] = "숨김 설정" if cfg["hidden"] else ("다른 창이 전체 화면" if fs else "")
            show(want)
            status["server"] = "시작 중" if opener.starting else None
            status["error"] = None
        except Exception as e:  # noqa: BLE001
            status["error"] = f"{e.__class__.__name__}: {e}"[:300]
        if time.time() - last_hb[0] >= 5:
            last_hb[0] = time.time()
            write_status()
        root.after(1000, control)

    def quit_():
        status["visible"] = False
        status["heartbeat"] = 0
        try:
            manager._atomic(manager.status_path(), status)
        except OSError:
            pass
        root.destroy()

    menu = tk.Menu(root, tearoff=0)
    menu.add_command(label="BLOG LAB 열기", command=lambda: opener.click())
    menu.add_command(label="숨기기", command=lambda: manager._atomic(manager.settings_path(), {**manager.load_settings(), "hidden": True}))
    menu.add_separator()
    menu.add_command(label="캐릭터 끝내기", command=quit_)
    root.bind("<Button-1>", lambda e: threading.Thread(target=opener.click, daemon=True).start())
    root.bind("<Button-3>", lambda e: menu.tk_popup(e.x_root, e.y_root))

    try:
        cfg = manager.load_settings()
        st_["cfg_mtime"] = manager.settings_path().stat().st_mtime if manager.settings_path().exists() else None
        load(cfg)
    except Exception as e:  # noqa: BLE001
        status["error"] = f"{e}"[:300]
        write_status()
        root.destroy()
        return 1
    write_status()
    root.after(50, control)
    root.after(100, tick)
    root.mainloop()
    k32.CloseHandle(mtx)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
