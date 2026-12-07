"""저장공간 계산(v0.4.0) — 실제 파일 크기만 보여준다(가짜 최대 용량·추정 그래프 없음).

- 하드 링크: 같은 파일(장치·inode)은 한 번만 센다. 또 그 파일의 링크가 정리 대상 폴더 밖에도 있으면
  (예: 제작 자료 폴더의 사진 = PC 원본·결과 파일의 하드 링크) 지워도 디스크 공간이 늘지 않으므로
  ‘정리하면 확보되는 공간’에서 뺀다.
- 디스크 전체·남은 공간은 운영체제가 알려주는 값(shutil.disk_usage) 그대로.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from . import db
from .config import DATA, WORK, results_root


def usage(p: Path) -> dict:
    """{bytes: 고유 파일 합계, files, freeable: 지우면 실제로 비는 크기, linked: 밖에도 링크가 있어 지워도 안 비는 크기}"""
    found: dict[tuple, list] = {}  # (dev, ino) -> [size, nlink, 이 폴더 안에서 찾은 링크 수]
    n = 0
    if p.exists():
        for root, dirs, files in os.walk(p, followlinks=False):
            # 링크·정션 폴더는 따라 들어가지 않는다
            dirs[:] = [d for d in dirs if not (os.path.islink(os.path.join(root, d))
                                               or (hasattr(os.path, "isjunction") and os.path.isjunction(os.path.join(root, d))))]
            for f in files:
                fp = os.path.join(root, f)
                try:
                    if os.path.islink(fp):
                        continue
                    st = os.stat(fp)
                except OSError:
                    continue
                key = (st.st_dev, st.st_ino) if st.st_ino else ("path", fp)
                if key in found:
                    found[key][2] += 1
                    continue
                found[key] = [st.st_size, max(1, getattr(st, "st_nlink", 1) or 1), 1]
                n += 1
    total = sum(v[0] for v in found.values())
    free = sum(v[0] for v in found.values() if v[2] >= v[1])
    return {"bytes": total, "files": n, "freeable": free, "linked": total - free}


def disk(p: Path) -> dict:
    try:
        d = shutil.disk_usage(p if p.exists() else p.parent)
        return {"total": d.total, "used": d.used, "free": d.free}
    except OSError:
        return {}


def free_bytes(p: Path) -> int | None:
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return None


def overview() -> dict:
    """저장공간 관리 화면: 데이터 폴더 실제 사용량과 작업별 사용량·정리 가능 크기·보호 사유"""
    from . import cleanup, codex_runner, package

    jobs = db.q("SELECT * FROM jobs ORDER BY updated_at DESC")
    try:
        rr = results_root()
        rr_err = None
    except ValueError as e:
        rr, rr_err = None, str(e)
    rows = []
    for j in jobs:
        w = usage(WORK / j["uid"])
        r = usage(rr / j["uid"]) if rr else {"bytes": 0, "files": 0}
        extra = db.jload(j["extra"])
        ss = cleanup.saved_state(j)
        protect, notes = [], []
        if codex_runner.is_running(j["id"]):
            protect.append("Codex 실행 중이거나 종료를 확인하지 못함")
        try:
            pend = cleanup.pending_results(j)
        except Exception:  # noqa: BLE001
            pend = []
        if pend:
            notes.append(f"가져오지 않은 AI 결과 {len(pend)}개")
        if not ss["saved"]:
            notes.append("최신 결과 저장 전" if ss["changed"] else "결과 저장 기록 없음")
        if package.all_runs(j["id"]) and (j.get("mode") or "") in ("work", "claude", "manual"):
            notes.append("외부 AI(Work 등) 실행 여부는 앱이 알 수 없음 — 끝났는지 확인 필요")
        rows.append({
            "id": j["id"], "title": j["title"], "status": j["status"], "publish_status": j["publish_status"],
            "category_id": j["category_id"], "mode": j.get("mode"), "updated_at": j["updated_at"],
            "work": w, "results": {"bytes": r["bytes"], "files": r["files"]},
            "saved": ss["saved"], "cleaned_at": extra.get("cleaned_at"),
            "protect": protect, "notes": notes,
            "recommend": bool(w["freeable"]) and not protect and ss["saved"] and j["publish_status"] == "게시완료" and not pend,
        })
    uids = {j["uid"] for j in jobs}
    orphans = []
    if WORK.exists():
        for d in WORK.iterdir():
            if d.is_dir() and d.name not in uids:
                orphans.append({"name": d.name, **usage(d)})
    work_all = usage(WORK)
    res_all = usage(rr) if rr else {"bytes": 0, "files": 0, "freeable": 0, "linked": 0}
    dbf = DATA / "blog_lab.db"
    backups = usage(DATA / "backups")
    return {
        "disk": disk(DATA),
        "data_dir": str(DATA), "work_dir": str(WORK), "results_dir": str(rr) if rr else None, "results_error": rr_err,
        "work": work_all, "results": res_all,
        "db_bytes": dbf.stat().st_size if dbf.exists() else 0, "backups": backups,
        "jobs": rows, "orphans": orphans,
        "freeable_total": sum(x["work"]["freeable"] for x in rows if not x["protect"]) + sum(o["freeable"] for o in orphans),
        "note": "결과 폴더(results)·PC 원본 사진·Codex 실행 중 폴더는 정리 대상이 아닙니다. ChatGPT 라이브러리·서버의 파일은 이 앱이 확인하거나 지울 수 없습니다.",
    }
