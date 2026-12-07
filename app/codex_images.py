"""v0.6.4 Codex가 만들었지만 회차 결과 폴더에 저장하지 않은 이미지 찾기(읽기 전용)·사용자 선택 반영.

근거(2026-11-29 확인):
- Codex 내장 `image_gen` 도구는 만든 이미지를 먼저 `$CODEX_HOME/generated_images/<thread_id>/` 에 저장하고,
  작업 폴더로 옮기거나 복사하는 것은 모델이 따로 해야 한다(설치된 시스템 imagegen 스킬 SKILL.md 34~41행,
  openai/codex `codex-rs/ext/image-generation/src/tool.rs`의 save_root·thread_id).
- `codex exec --json` 출력에는 이미지 생성 항목이 나오지 않는다(작업 #9 JSONL 확인). 그래서 이벤트가 아니라
  `thread.started`의 thread_id로 그 폴더를 찾는다.
- 작업 #9: Codex가 1254×1254 이미지를 3장 만들었지만 ‘원본 사진과 세부가 다르다’며 결과 폴더에 저장하지 않았다.

원칙: Codex 폴더의 파일은 읽기만 한다(옮기기·지우기·덮어쓰기 없음). 후보는 자동으로 썸네일이 되지 않고,
사용자가 화면에서 고른 것만 새 썸네일 기록(이전 기록 보존)으로 추가한다. AI를 호출하지 않는다.
이 위치는 Codex 내부 동작이라 버전에 따라 바뀔 수 있다 — 못 찾으면 ‘없음’으로만 표시한다(실패를 숨기지 않음).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from PIL import Image

from . import codex_runner, db, package

IMG_OK = {".png", ".jpg", ".jpeg", ".webp"}
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_NAME = re.compile(r"[\w\-.]+")
MAX_SCAN_LINES = 50


def generated_root() -> Path:
    return codex_runner._codex_home() / "generated_images"


def thread_id(run_dir: Path) -> str | None:
    """회차의 Codex 이벤트 기록에서 thread_id(첫 thread.started). 없거나 모양이 다르면 None."""
    p = run_dir / "_codex" / "events.jsonl"
    try:
        with open(p, encoding="utf-8", errors="replace") as fh:
            for n, line in enumerate(fh):
                if n >= MAX_SCAN_LINES:
                    break
                try:
                    ev = json.loads(line)
                except (json.JSONDecodeError, ValueError):
                    continue
                if isinstance(ev, dict) and ev.get("type") == "thread.started":
                    tid = ev.get("thread_id")
                    return tid if isinstance(tid, str) and _UUID.fullmatch(tid) else None
    except OSError:
        return None
    return None


def _image_info(p: Path) -> dict | None:
    try:
        if p.is_symlink() or not p.is_file() or p.suffix.lower() not in IMG_OK or p.stat().st_size == 0:
            return None
        with Image.open(p) as im:
            w, h = im.size
            im.verify()
        return {"w": w, "h": h, "size": p.stat().st_size, "mtime": p.stat().st_mtime}
    except Exception:  # noqa: BLE001 — 열 수 없는 파일은 후보가 아님
        return None


def _runs(job_id: int) -> list[str]:
    base = package.folder(job_id) / package.RUNS
    try:
        return sorted((d.name for d in base.iterdir() if d.is_dir() and re.fullmatch(r"[\w\-]+", d.name)), reverse=True)
    except OSError:
        return []


def _result_sigs(rd: Path) -> set[str]:
    """회차 결과 폴더(후보/ 포함)에 있는 이미지 해시 — 같은 이미지를 두 번 보여 주지 않기 위해"""
    res = rd / "결과"
    out = set()
    try:
        for x in res.rglob("*"):
            if x.is_file() and x.suffix.lower() in IMG_OK:
                out.add(package.file_sig(x))
    except OSError:
        pass
    return out


def _reason(img: Path) -> str:
    t = img.with_suffix(".txt")
    try:
        return t.read_text(encoding="utf-8-sig", errors="replace").strip()[:800] if t.is_file() else ""
    except OSError:
        return ""


def candidates(job_id: int, used_sigs: set[str] | None = None) -> dict:
    """이 작업의 회차마다 썸네일 후보(최신 회차 먼저).
    - source=results: Codex가 기준 미충족으로 결과/후보/에 저장한 후보(사유 .txt 함께)
    - source=generated: Codex가 만들었지만 결과 폴더에 저장하지 않은 이미지($CODEX_HOME/generated_images/<thread_id>)
    used_sigs: 이미 썸네일로 쓴 파일 해시."""
    root = generated_root()
    out, runs_checked = [], 0
    for run in _runs(job_id):
        rd = package.run_dir(job_id, run)
        cdir = rd / "결과" / package.CANDIDATE_DIR
        try:
            cfiles = sorted(cdir.iterdir(), key=lambda f: f.name) if cdir.is_dir() else []
        except OSError:
            cfiles = []
        for f in cfiles:
            info = _image_info(f) if _NAME.fullmatch(f.name) else None
            if not info:
                continue
            sig = package.file_sig(f)
            out.append({"id": f"{run}/{package.CANDIDATE_DIR}/{f.name}", "run": run, "name": f.name, "source": "results", **info,
                        "sig": sig, "reason": _reason(f), "saved_in_results": False, "used": bool(used_sigs and sig in used_sigs)})
        tid = thread_id(rd)
        if not tid:
            continue
        runs_checked += 1
        d = root / tid
        try:
            files = sorted((f for f in d.iterdir()), key=lambda f: f.stat().st_mtime) if d.is_dir() else []
        except OSError:
            files = []
        in_res = None
        for f in files:
            if not _NAME.fullmatch(f.name):
                continue
            info = _image_info(f)
            if not info:
                continue
            sig = package.file_sig(f)
            if in_res is None:
                in_res = _result_sigs(rd)
            out.append({"id": f"{run}/{f.name}", "run": run, "name": f.name, "source": "generated", **info, "sig": sig, "reason": "",
                        "saved_in_results": sig in in_res, "used": bool(used_sigs and sig in used_sigs)})
    return {"available": root.is_dir(), "root": str(root), "runs_checked": runs_checked, "items": out}


def resolve(job_id: int, cid: str) -> Path:
    """후보 id → 실제 파일. ‘회차/파일명’(Codex 기본 위치의 이 회차 thread 폴더) 또는 ‘회차/후보/파일명’(회차 결과/후보/)만 허용."""
    run, _, rest = (cid or "").partition("/")
    if not re.fullmatch(r"[\w\-]+", run):
        raise ValueError("잘못된 후보입니다.")
    sub, _, name = rest.partition("/")
    in_results = bool(name) and sub == package.CANDIDATE_DIR
    if not in_results:
        name = rest
    if not _NAME.fullmatch(name or "") or ".." in name or "/" in name:
        raise ValueError("잘못된 후보입니다.")
    rd = package.run_dir(job_id, run)
    if not rd.is_dir():
        raise ValueError("회차를 찾을 수 없습니다.")
    if in_results:
        d = (rd / "결과" / package.CANDIDATE_DIR).resolve()
    else:
        tid = thread_id(rd)
        if not tid:
            raise ValueError("이 회차에는 Codex 실행 기록(thread)이 없습니다.")
        d = (generated_root() / tid).resolve()
    p = (d / name).resolve()
    if p.parent != d or not _image_info(p):
        raise ValueError("후보 이미지를 찾을 수 없거나 열 수 없습니다(지워졌거나 위치가 바뀌었을 수 있음).")
    return p


def used_sigs(job_id: int, part: int | None = None) -> set[str]:
    """이미 썸네일 기록으로 쓴 파일 해시(편 지정 가능)"""
    rows = db.q("SELECT file FROM thumbnails WHERE job_id=?" + (" AND part=?" if part else ""), (job_id, part) if part else (job_id,))
    return {package.file_sig(Path(r["file"])) for r in rows if Path(r["file"]).is_file()}


def pending_count(job_id: int) -> int:
    """v0.6.5 사용자가 아직 고르지 않은 썸네일 후보 수(정리 전 경고용 — 회차 폴더를 정리하면 후보가 앱에서 사라진다)"""
    items = candidates(job_id, used_sigs(job_id))["items"]
    return sum(1 for x in items if not x["saved_in_results"] and not x["used"])


def count_for_run(job_id: int, run: str) -> int:
    """회차 하나의 썸네일 후보 수(결과/후보/ + 결과 폴더에 없는 생성 이미지). 확인 못 하면 0."""
    try:
        rd = package.run_dir(job_id, run)
        n = 0
        cdir = rd / "결과" / package.CANDIDATE_DIR
        if cdir.is_dir():
            n += sum(1 for f in cdir.iterdir() if _NAME.fullmatch(f.name) and _image_info(f))
        tid = thread_id(rd)
        d = generated_root() / tid if tid else None
        if d and d.is_dir():
            in_res = _result_sigs(rd)
            n += sum(1 for f in d.iterdir() if _NAME.fullmatch(f.name) and _image_info(f) and package.file_sig(f) not in in_res)
        return n
    except (OSError, ValueError):
        return 0
