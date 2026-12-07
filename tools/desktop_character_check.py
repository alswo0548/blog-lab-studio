"""v0.7.0 바탕화면 캐릭터 — 기술 확인용 최소 모듈(직접 실행할 때만 동작).

- Windows 자동 시작 등록·시스템 설정 변경·상시 실행 설치를 하지 않는다. 창을 닫으면 끝난다.
- 캐릭터 이미지를 새로 만들거나 그리지 않는다. 설정의 캐릭터 에셋 폴더(character_dir)에 있는
  PNG 하나를 ‘읽어서’ 보여 줄 수 있는지만 확인한다(파일을 고치지 않음). 없으면 글자 자리표시만.
- 바로가기 주소는 설정(desktop_links)에서 읽는다: 블로그 https://blog.naver.com/imin_96, 인스타툰·유튜브는 미정(빈 값 → 버튼 비활성).

사용:
  .venv\\Scripts\\python.exe tools\\desktop_character_check.py --check   # 창 없이 가능 여부만 출력(JSON)
  .venv\\Scripts\\python.exe tools\\desktop_character_check.py           # 작은 확인 창(닫으면 종료)
"""
from __future__ import annotations

import json
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import load_settings  # noqa: E402

LABELS = {"blog": "블로그", "instatoon": "인스타툰", "youtube": "유튜브"}


def find_character_png(d: str) -> Path | None:
    """에셋 폴더에서 PNG 하나(이름순 첫 번째)를 찾기만 한다 — 고르거나 고치지 않음."""
    if not d:
        return None
    p = Path(d)
    if not p.is_dir():
        return None
    for f in sorted(p.rglob("*.png")):
        if f.is_file():
            return f
    return None


def check() -> dict:
    s = load_settings()
    links = s.get("desktop_links") or {}
    out = {"platform": sys.platform, "tk": False, "transparent_color": False, "topmost": False,
           "links": {k: (links.get(k) or "") for k in LABELS}, "character_png": None,
           "autostart": "없음(직접 실행할 때만 동작)", "notes": []}
    png = find_character_png(s.get("character_dir") or "")
    out["character_png"] = str(png) if png else None
    if not png:
        out["notes"].append("캐릭터 에셋 폴더가 없거나 PNG가 없어 글자 자리표시로 확인합니다(이미지를 새로 만들지 않음).")
    try:
        import tkinter as tk
        r = tk.Tk()
        r.withdraw()
        out["tk"] = True
        try:
            r.attributes("-topmost", True)
            out["topmost"] = True
        except tk.TclError:
            out["notes"].append("항상 위 창을 지원하지 않습니다.")
        if sys.platform == "win32":
            try:
                r.attributes("-transparentcolor", "#00ff01")
                out["transparent_color"] = True
            except tk.TclError:
                out["notes"].append("투명 배경 색 지정을 지원하지 않습니다.")
        r.destroy()
    except Exception as e:  # noqa: BLE001 — 확인 결과로만 보고
        out["notes"].append(f"tkinter를 쓸 수 없습니다: {type(e).__name__}")
    return out


def show() -> None:
    import tkinter as tk
    info = check()
    root = tk.Tk()
    root.title("BLOG LAB 바탕화면 캐릭터 · 기술 확인")
    root.attributes("-topmost", True)
    root.resizable(False, False)
    frame = tk.Frame(root, padx=14, pady=12)
    frame.pack()
    img = None
    if info["character_png"]:
        try:
            img = tk.PhotoImage(file=info["character_png"])  # 읽기만(크기가 크면 잘려 보일 수 있음 — 확인용)
            if img.width() > 240:
                f = max(1, img.width() // 240)
                img = img.subsample(f, f)
            tk.Label(frame, image=img).pack()
        except tk.TclError:
            img = None
    if img is None:
        tk.Label(frame, text="(캐릭터 자리)", width=24, height=6, relief="groove").pack()
    row = tk.Frame(frame, pady=8)
    row.pack()
    for k, label in LABELS.items():
        url = info["links"].get(k) or ""
        tk.Button(row, text=label if url else f"{label}(미정)", state="normal" if url else "disabled",
                  command=(lambda u=url: webbrowser.open(u))).pack(side="left", padx=3)
    msg = "투명 배경 " + ("가능" if info["transparent_color"] else "불가") + " · 항상 위 " + ("가능" if info["topmost"] else "불가")
    tk.Label(frame, text=msg + "\n자동 시작 등록 없음 — 이 창을 닫으면 끝납니다.", fg="#555").pack()
    root.mainloop()


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.stdout.buffer.write(json.dumps(check(), ensure_ascii=False, indent=2).encode("utf-8"))
    else:
        show()
