"""회차 자료 모으기(읽기 전용): 질의응답·방문 메모·최종 원고·가게 정보·실제 사진·영상 위치.

원본 사진·영상은 다음 순서로 찾는다(찾기만 하고 옮기거나 고치지 않는다).
 1) 앱이 기록한 위치(media.src_path 또는 data/work/<작업>/media) — 임시 사본은 정리 후 없을 수 있음
 2) 사용자가 이 회차 숏폼용으로 지정한 폴더(shortforms.media_dir)·숏폼 보충 자료 폴더(결과/<작업>/숏폼/보충자료)
 3) 블로그 폴더 연결(folder_links) 위치
 4) 블로그 관리 폴더의 게시 완료·업로드 예정 폴더 중 이 회차 파일(이름+크기)이 가장 많이 들어 있는 폴더
 찾지 못한 파일만 ‘부족한 자료’로 알린다.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from .. import db, media as media_mod
from ..config import WORK, ffmpeg_path, is_within, results_root

IMG = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".bmp"}
VID = {".mp4", ".mov", ".m4v"}
SUPPLEMENT = "보충자료"


def shortform_root(job: dict) -> Path:
    return results_root() / job["uid"] / "숏폼"


def supplement_dir(job: dict) -> Path:
    return shortform_root(job) / SUPPLEMENT


def _ffprobe() -> str | None:
    ff = ffmpeg_path()
    if not ff:
        return None
    p = Path(ff).with_name("ffprobe.exe" if ff.lower().endswith(".exe") else "ffprobe")
    return str(p) if p.exists() else None


def probe_video(path: Path) -> dict:
    fp = _ffprobe()
    if not fp:
        return {}
    try:
        r = subprocess.run([fp, "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height,bit_rate:stream_side_data=rotation:format=duration,bit_rate",
                            "-of", "json", str(path)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        d = json.loads(r.stdout or "{}")
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), {})
    a = any(s.get("codec_type") == "audio" for s in d.get("streams", []))
    try:
        dur = float((d.get("format") or {}).get("duration") or 0)
    except ValueError:
        dur = 0.0
    w, h = v.get("width"), v.get("height")
    rot = next((sd.get("rotation") for sd in v.get("side_data_list") or [] if "rotation" in sd), 0) or 0
    if int(rot) % 180:  # 세로로 찍은 휴대폰 영상: 표시 크기 기준
        w, h = h, w
    try:
        br = int(v.get("bit_rate") or (d.get("format") or {}).get("bit_rate") or 0)
    except ValueError:
        br = 0
    return {"duration": round(dur, 3), "width": w, "height": h, "has_audio": a, "codec": v.get("codec_name"), "bit_rate": br}


def _candidate_dirs(job: dict, extra_dir: str = "") -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    if extra_dir and Path(extra_dir).is_dir():
        out.append(("지정 폴더", Path(extra_dir)))
    try:
        sd = supplement_dir(job)
        if sd.is_dir():
            out.append(("보충 자료", sd))
    except ValueError:
        pass
    for r in db.q("SELECT path FROM folder_links WHERE job_id=?", (job["id"],)):
        if r["path"] and Path(r["path"]).is_dir():
            out.append(("블로그 폴더 연결", Path(r["path"])))
    return out


def _blog_dirs() -> list[Path]:
    """블로그 관리 폴더의 게시 완료/<분류>/<글> · 업로드 예정/<분류>/<글> 폴더(2단계까지만 — 내용을 열지 않음)"""
    try:
        from ..folders import FolderError, roots
        r = roots()
    except Exception:  # noqa: BLE001 — 블로그 폴더를 안 쓰면 이 단계는 건너뜀
        return []
    out = []
    for area in (r.get("uploaded"), r.get("pending")):
        if not area or not area.is_dir():
            continue
        try:
            for cat in area.iterdir():
                if cat.is_dir():
                    out += [d for d in cat.iterdir() if d.is_dir()]
        except OSError:
            continue
    return out


def _index(d: Path, depth: int = 2) -> dict[str, list[Path]]:
    out: dict[str, list[Path]] = {}
    base = len(d.parts)
    for dp, dns, fns in os.walk(d):
        if len(Path(dp).parts) - base >= depth:
            dns[:] = []
        for fn in fns:
            out.setdefault(fn.lower(), []).append(Path(dp) / fn)
    return out


def _pick(paths: list[Path], size: int | None) -> tuple[Path | None, str]:
    exact = [p for p in paths if size and _size(p) == size]
    if exact:
        return exact[0], "이름·크기 일치"
    if len(paths) == 1:
        return paths[0], "이름 일치(크기 다름)"
    return None, ""


def _size(p: Path) -> int:
    try:
        return p.stat().st_size
    except OSError:
        return -1


def inventory(job: dict, extra_dir: str = "", probe: bool = True, purpose: str = "") -> dict:
    """{"items": [{id, media_row, name, kind, path, found_by, size, use_rule, ...}], "missing": [...], "searched": [...], "use_skipped": [...]}
    v1.0.2(FIX-02): purpose를 주면 그 제작 경로에 쓰지 않는 자료(파일 이름 ‘사용금지’·용도 확인 전·사용자 결정)를 빼고 use_skipped에 이름만 남긴다.
    purpose='shorts'(맛집 쇼츠)는 쇼츠 전용을 쓰고, 'other'(인스타툰 등)는 블로그 기준. 빈 값은 빼지 않고 use_rule만 표시(여행 쇼츠 — 장소 확인 화면에서 용도를 정함)."""
    from .. import media_use
    rows = db.q("SELECT * FROM media WHERE job_id=? AND excluded=0 AND kind IN ('image','video') ORDER BY sort, id", (job["id"],))
    dec = media_use.load(job["id"])
    use_of = {m["id"]: media_use.effective(m["original_name"], m["size"], dec) for m in rows}
    use_skipped = []
    if purpose:
        use_skipped = [{"name": m["original_name"], "use_rule": use_of[m["id"]], "label": media_use.LABEL.get(use_of[m["id"]], "")}
                       for m in rows if media_use.blocked_for(use_of[m["id"]], purpose)]
        rows = [m for m in rows if not media_use.blocked_for(use_of[m["id"]], purpose)]
    items, missing, searched = [], [], []
    pending = []
    for m in rows:
        p = media_mod.media_path(m)
        if p.is_file():
            items.append((m, p, "앱 기록 위치"))
        else:
            pending.append(m)
    if pending:
        dirs = _candidate_dirs(job, extra_dir)
        idx_cache: dict[str, dict] = {}
        for label, d in dirs:
            searched.append(f"{label}: {d}")
            idx = idx_cache.setdefault(str(d), _index(d))
            still = []
            for m in pending:
                hit, how = _pick(idx.get(m["original_name"].lower(), []), m["size"])
                if hit:
                    items.append((m, hit, f"{label}({how})"))
                else:
                    still.append(m)
            pending = still
            if not pending:
                break
    if pending:
        best, best_n, best_idx = None, 0, None
        names = {m["original_name"].lower(): m["size"] for m in pending}
        for d in _blog_dirs():
            try:
                fns = {f.name.lower(): f for f in d.iterdir() if f.is_file()}
            except OSError:
                continue
            n = sum(1 for k, s in names.items() if k in fns and (not s or _size(fns[k]) == s))
            if n > best_n:
                best, best_n = d, n
        if best is not None:
            searched.append(f"블로그 관리 폴더(자동 찾기): {best}")
            best_idx = _index(best)
            still = []
            for m in pending:
                hit, how = _pick(best_idx.get(m["original_name"].lower(), []), m["size"])
                if hit:
                    items.append((m, hit, f"블로그 관리 폴더({how})"))
                else:
                    still.append(m)
            pending = still
        else:
            searched.append("블로그 관리 폴더: 이 회차 파일이 들어 있는 폴더를 찾지 못함")
    order = {m["id"]: i for i, m in enumerate(rows)}
    items.sort(key=lambda t: order[t[0]["id"]])
    out = []
    np_, nv = 0, 0
    for m, p, how in items:
        kind = "video" if m["kind"] == "video" else "image"
        if kind == "video":
            nv += 1
            mid = f"V{nv:02d}"
        else:
            np_ += 1
            mid = f"P{np_:02d}"
        it = {"id": mid, "media_row": m["id"], "name": m["original_name"], "kind": kind, "path": str(p), "found_by": how,
              "size": _size(p), "note": m.get("note") or "", "group": m.get("group_name") or "", "part": m.get("part"),
              "thumb_candidate": bool(m.get("thumb_candidate")), "use_rule": use_of.get(m["id"], "")}
        if kind == "video" and probe:
            it.update(probe_video(p))
        out.append(it)
    for m in pending:
        missing.append({"media_row": m["id"], "name": m["original_name"], "kind": m["kind"], "size": m["size"]})
    return {"items": out, "missing": missing, "searched": searched, "use_skipped": use_skipped}


def allowed_media_path(p: Path, job: dict, extra_dir: str = "") -> bool:
    """렌더러가 여는 원본 경로가 허용 범위(앱 데이터·결과·지정 폴더·블로그 관리 폴더·회차가 기록한 원래 위치) 안인지"""
    roots = [WORK, results_root()]
    if extra_dir:
        roots.append(Path(extra_dir))
    try:
        from ..folders import roots as froots
        roots.append(froots()["root"])
    except Exception:  # noqa: BLE001
        pass
    for r in db.q("SELECT src_path FROM media WHERE job_id=? AND src_path!=''", (job["id"],)):
        roots.append(Path(r["src_path"]).parent)
    for r in db.q("SELECT path FROM folder_links WHERE job_id=?", (job["id"],)):
        roots.append(Path(r["path"]))
    return any(is_within(p, r) for r in roots if r)


def texts(job: dict) -> dict:
    """질의응답 마크다운·원고·메모·가게 정보 후보(가공 없이 전달 — 사실 판단은 근거와 함께 AI가 하고 앱이 검증)"""
    from .. import categories as cats
    from ..package import _answers_md
    cat = cats.for_job(job)  # v0.9.0: 스펙 작업은 그 버전 질문지
    qa, blanks = _answers_md(cat, job)
    drafts = db.q("SELECT d.* FROM drafts d JOIN (SELECT part, MAX(version) v FROM drafts WHERE job_id=? GROUP BY part) x"
                  " ON d.part=x.part AND d.version=x.v WHERE d.job_id=? ORDER BY d.part", (job["id"], job["id"]))
    ms = []
    for d in drafts:
        body = (d["manuscript"] or "").strip()
        memo = (d["memo"] or "").strip()
        ms.append(f"#### {d['part']}편 원고(버전 {d['version']})\n{body[:12000]}" + (f"\n\n#### {d['part']}편 메모\n{memo[:3000]}" if memo else ""))
    extra = db.jload(job["extra"])
    return {"qa": qa, "blanks": blanks, "manuscript": "\n\n".join(ms) or "(원고 없음 — 질의응답과 사진만으로 기획)",
            "title": job["title"], "post_url": extra.get("post_url", ""), "published_at": job.get("published_at") or "",
            "has_manuscript": bool(drafts)}
