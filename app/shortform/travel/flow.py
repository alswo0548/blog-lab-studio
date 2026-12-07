"""여행 쇼츠 작업 흐름 — 일차 단위(unit)마다 초안(plan) → 렌더 → 자동 검수 → 버전 등록.

- 단위: 하루 한 편이 기본(D01, D02 …). 자료가 적은 일차는 인접 일차와 합치기를 ‘제안’만 하고, 사용자가 확인해야 합친다(D01-02).
- 초안(travel_units.plan)은 직접 수정(AI 호출 0회)·AI 자연어 수정으로 바뀌고, 렌더해야 새 버전이 된다.
  결과: 결과/<작업>/숏폼/여행/<단위>/vNNN/(video.mp4·covers/·plan.json·manifest.json·verification.json) + current.json.
  이전 버전 폴더·다른 일차 파일은 건드리지 않는다(덮어쓰기·삭제 없음). 되돌리기 = 현재 버전 표시를 예전 버전으로(파일 그대로).
- 부분 렌더: 도입·장면·엔딩 조각 해시가 같으면 이전 조각(DATA/travel/pieces/<작업>/<단위>/)을 그대로 이어 붙인다.
- 숏폼 작업은 맛집·여행을 통틀어 한 번에 하나(shortform.flow._tasks 공유). Codex는 기존 단일 실행·보호 기록 그대로.
- 프로그램이 꺼지면 진행 중이던 단위는 ‘중단’으로 표시하고 미완성 결과는 등록하지 않는다(startup).
- AI(Codex)는 사용자가 ‘AI 자동 구성’·‘AI 수정 요청’을 누를 때만, 기존 구독 로그인으로 실행한다. 기본 자동 구성·직접 수정·렌더는 AI 0회.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

from fastapi import HTTPException

from ... import codex_runner, db, media_use, model_policy
from ...config import DATA, ffmpeg_path, load_settings
from .. import assets, collect
from .. import flow as sf
from ..render import Cancelled, NOWIN, RenderError
from . import STANDARD_ID, TRAVEL_CATS, people
from . import plan as P
from . import render as R

WORK = DATA / "travel_work"
PIECES = DATA / "travel" / "pieces"
PROMPT_FILE = assets.STANDARD_DIR / "prompt_travel_v1.txt"
REQ_FILE = "여행_기획요청.json"
OUT_FILE = "여행_기획.json"
REV_REQ_FILE = "여행_수정요청.json"
REV_OUT_FILE = "여행_수정.json"
_reg_lock = threading.Lock()
STATE_LABEL = {"draft": "초안", "running": "제작 중", "done": "제작 완료", "failed": "제작 실패"}
STAGE_LABEL = {"preparing": "자료 분석", "codex": "Codex 구성 중", "validating": "초안 검증", "people": "인물 노출 검사",
               "rendering": "영상 렌더링", "covers": "썸네일 만들기", "verifying": "자동 검수", "registering": "결과 등록",
               "done": "완료", "failed": "실패", "cancelled": "취소됨"}


class TravelError(RuntimeError):
    def __init__(self, msg: str, problems: list[str] | None = None):
        super().__init__(msg)
        self.problems = problems or []


# ───────────────────────── 기본 조회
def eligible(job: dict) -> None:
    if job["category_id"] not in TRAVEL_CATS:
        raise HTTPException(400, "여행 쇼츠는 국내여행·해외여행 카테고리에서 만들 수 있습니다.")


def root(job: dict) -> Path:
    return collect.shortform_root(job) / "여행"


def media_dir(job: dict) -> str:
    return sf.row(job["id"])["media_dir"] or ""


def _row(r: dict | None) -> dict | None:
    if not r:
        return None
    r = dict(r)
    for k in ("days", "plan", "last_task", "platforms"):
        r[k] = db.jload(r.get(k))
    return r


def unit(job_id: int, key: str) -> dict:
    r = _row(db.q1("SELECT * FROM travel_units WHERE job_id=? AND unit_key=?", (job_id, key)))
    if not r:
        raise HTTPException(404, f"일차 단위를 찾을 수 없습니다: {key}")
    return r


def units(job_id: int) -> list[dict]:
    return [_row(r) for r in db.q("SELECT * FROM travel_units WHERE job_id=? ORDER BY unit_key", (job_id,))]


def versions(unit_id: int) -> list[dict]:
    out = db.q("SELECT * FROM travel_versions WHERE unit_id=? ORDER BY version DESC", (unit_id,))
    for v in out:
        v["changes"] = db.jload(v["changes"])
        v["verification"] = db.jload(v["verification"])
    return out


def version_row(u: dict, n: int | None = None) -> dict | None:
    n = n or u.get("current_version")
    if not n:
        return None
    v = db.q1("SELECT * FROM travel_versions WHERE unit_id=? AND version=?", (u["id"], n))
    if v:
        v["changes"] = db.jload(v["changes"])
        v["verification"] = db.jload(v["verification"])
    return v


def _save_unit(uid: int, **kv) -> None:
    sets = ", ".join(f"{k}=?" for k in kv)
    vals = [db.jdump(v) if isinstance(v, (dict, list)) else v for v in kv.values()]
    with db.tx() as c:
        c.execute(f"UPDATE travel_units SET {sets}, updated_at=? WHERE id=?", (*vals, db.now(), uid))


def task_of(job_id: int) -> dict | None:
    t = sf._tasks.get(job_id)
    if not t or not t.get("travel"):
        return None
    out = {k: v for k, v in t.items() if not k.startswith("_")}
    out["stage_label"] = STAGE_LABEL.get(t["stage"], t["stage"])
    out["elapsed"] = int((t.get("ended") or time.time()) - t["started"])
    return out


def status(job: dict) -> dict:
    us = []
    for u in units(job["id"]):
        v = version_row(u)
        pr, wr = ([], [])
        if u["plan"]:
            try:
                pr, wr = P.validate(u["plan"], need_people=bool(u["plan"].get("people")))
            except Exception as e:  # noqa: BLE001 — 깨진 초안도 화면에는 보여 준다
                pr = [f"초안을 확인하지 못했습니다({e.__class__.__name__})"]
        us.append({"unit_key": u["unit_key"], "days": u["days"], "state": u["state"], "state_label": STATE_LABEL.get(u["state"], u["state"]),
                   "current_version": u["current_version"], "has_draft": bool(u["plan"]), "last_task": u["last_task"],
                   "draft_problems": pr, "draft_warnings": wr, "draft_summary": P.summary(u["plan"]) if u["plan"] else "",
                   "draft_seconds": round(R.total_frames(u["plan"]) / 30, 1) if u["plan"] and u["plan"].get("scenes") else None,
                   "version": _version_public(job, u, v) if v else None,
                   "versions": [{"version": x["version"], "kind": x["kind"], "created_at": x["created_at"], "parent": x["parent"]}
                                for x in versions(u["id"])]})
    return {"job_id": job["id"], "category": job["category_id"], "units": us, "task": task_of(job["id"]),
            "people_detector": people.version(), "standard_id": STANDARD_ID}


def _version_public(job: dict, u: dict, v: dict) -> dict:
    d = Path(v["dir"])
    covers = sorted(p.stem for p in (d / "covers").glob("*.jpg")) if (d / "covers").is_dir() else []
    return {"version": v["version"], "kind": v["kind"], "parent": v["parent"], "recommended": v["recommended"], "selected": v["selected"],
            "covers": covers, "verification": v["verification"], "changes": v["changes"], "created_at": v["created_at"],
            "exists": (d / "video.mp4").is_file()}


# ───────────────────────── 분석·단위 확정(AI 없음)
def analyze(job: dict) -> dict:
    eligible(job)
    an = P.analyze(job, media_dir(job))
    sug = P.suggest_units(an)
    media = []
    for m in an["media"].values():
        media.append({k: m.get(k) for k in ("id", "name", "kind", "duration", "width", "height", "day", "place", "found_by", "place_basis",
                                            "use_rule", "user_excluded")})
    return {"region": an["region"], "source": an["source"], "days": an["days"], "media": media, "missing": an["missing"],
            "has_manuscript": an["has_manuscript"], "units": sug["units"], "merge_suggestions": sug["merge_suggestions"],
            "existing": [{"unit_key": u["unit_key"], "days": u["days"], "current_version": u["current_version"]} for u in units(job["id"])]}


def media_places(job: dict) -> dict:
    """v1.0.1 미디어 장소 확인 목록(AI 없음·아무것도 바꾸지 않음): 장소가 확인되지 않은 영상(그리고 사진)과 사용자 확인 기록.
    후보(질의응답·원고 문장 근거)는 보여 주기만 하고 자동 배정하지 않는다."""
    eligible(job)
    an = P.analyze(job, media_dir(job))
    dec = media_use.load(job["id"])
    rows = []
    for m in an["media"].values():
        need = not m.get("place") and not m.get("user_excluded")
        if not (need or m.get("place_basis", "").startswith("user") or media_use.rule(m["name"])):
            continue
        dur = float(m.get("duration") or 0)
        rows.append({"id": m["id"], "name": m["name"], "kind": m["kind"], "duration": m.get("duration"), "day": m.get("day"),
                     "place": m.get("place"), "place_basis": m.get("place_basis") or "", "basis_label": P.PLACE_BASIS.get(m.get("place_basis") or "", ""),
                     "use_rule": m.get("use_rule") or "", "use_label": media_use.LABEL.get(m.get("use_rule") or "", ""),
                     "file_rule": media_use.rule(m["name"]), "size": m.get("use_size"),
                     "use_decided": (dec.get(media_use.key(m["name"], m.get("use_size"))) or {}).get("use", ""),
                     "proxy_note": m.get("proxy_note"),
                     "user_excluded": bool(m.get("user_excluded")), "needs_confirm": need,
                     "frames": [round(dur * f, 2) for f in (0.1, 0.35, 0.6, 0.85)] if m["kind"] == "video" and dur else [],
                     "hints": P.place_hints(job, an, m["id"]) if need else []})
    rows.sort(key=lambda r: (r["kind"] != "video", not r["needs_confirm"], r["day"] or 99, r["name"]))
    return {"days": [{"day": d["day"], "places": [{"id": p["id"], "name": p["name"]} for p in d["places"]]} for d in an["days"]],
            "items": rows, "videos_total": sum(1 for m in an["media"].values() if m["kind"] == "video"),
            "videos_linked": sum(1 for m in an["media"].values() if m["kind"] == "video" and m.get("place"))}


def confirm_media_place(job: dict, body: dict) -> dict:
    """사용자가 미디어의 일차·장소를 직접 확인(또는 ‘쓰지 않음’). 확인 기록 저장 + 기존 초안의 미디어 정보 갱신(결과 버전은 그대로)."""
    eligible(job)
    _busy_guard(job)
    an = P.analyze(job, media_dir(job))
    m = an["media"].get(str(body.get("media") or ""))
    if not m:
        raise HTTPException(404, "확인할 미디어를 찾을 수 없습니다(폴더를 다시 분석해 주세요).")
    exclude = bool(body.get("exclude"))
    day = body.get("day")
    place = str(body.get("place") or "").strip() or None
    if not exclude:
        try:
            day = int(day)
        except (TypeError, ValueError) as e:
            raise HTTPException(400, "일차를 골라 주세요.") from e
        d = next((x for x in an["days"] if x["day"] == day), None)
        if not d:
            raise HTTPException(400, f"{day}일차가 분석 결과에 없습니다.")
        if place and place not in [p["name"] for p in d["places"]]:
            raise HTTPException(400, f"{day}일차 장소 목록에 없는 장소입니다: {place}")
    rec = P.save_confirm(job, m, None if exclude else day, None if exclude else place, exclude)
    key = P.media_key(m)
    updated = []
    for u in units(job["id"]):
        pl = u["plan"] or {}
        if pl and P.apply_confirm_to_plan(pl, m["name"], key, rec["day"], rec["place"], exclude):
            P.check_people(pl)
            _save_unit(u["id"], plan=pl)
            updated.append(u["unit_key"])
    return {"ok": True, "record": rec, "drafts_updated": updated, **media_places(job)}


def decide_media_use(job: dict, body: dict) -> dict:
    """v1.0.1 보완: 파일 이름 용도 표시(사용금지·쇼츠·불명확)에 대한 사용자 결정 — 블로그와 같은 기록(`자료_사용확인.json`).
    결정은 용도만 정한다(쇼츠 전용·모두 사용이어도 장소 연결·인물 기준은 그대로). 기존 초안의 미디어 용도도 갱신(결과 버전은 그대로)."""
    eligible(job)
    _busy_guard(job)
    an = P.analyze(job, media_dir(job))
    m = an["media"].get(str(body.get("media") or ""))
    if not m:
        raise HTTPException(404, "미디어를 찾을 수 없습니다(폴더를 다시 분석해 주세요).")
    try:
        r = media_use.decide(job["id"], m["name"], m.get("use_size"), str(body.get("use") or ""))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    updated = []
    key = P.media_key(m)
    for u in units(job["id"]):
        pl = u["plan"] or {}
        hit = False
        for pm in (pl.get("media") or {}).values():
            if P.media_key(pm) == key and pm.get("use_rule") != r["effective"]:
                pm["use_rule"] = r["effective"]
                hit = True
        if hit:
            _save_unit(u["id"], plan=pl)
            updated.append(u["unit_key"])
    return {"ok": True, "record": r["record"], "effective": r["effective"], "drafts_updated": updated, **media_places(job)}


def media_frame(job: dict, mid: str, t: float = 0.0) -> bytes:
    """분석 미디어의 미리보기 JPG(영상은 t초 장면) — 원본은 읽기만, 파일로 저장하지 않는다."""
    import io
    from PIL import Image, ImageOps
    an = P.analyze(job, media_dir(job))
    m = an["media"].get(mid)
    if not m:
        raise HTTPException(404, "미디어를 찾을 수 없습니다.")
    try:
        if m["kind"] == "image":
            with Image.open(m["path"]) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
        else:
            im = R.media_frame(m, max(0.0, min(float(t), float(m.get("duration") or 1) - 0.1)), .5).convert("RGB")
        im.thumbnail((320, 400))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(404, f"미리보기를 만들지 못했습니다({e.__class__.__name__}).") from e
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=78)
    return buf.getvalue()


def save_units(job: dict, groups: list[list[int]]) -> dict:
    """사용자가 확인한 단위만 만든다. 이미 있는 단위는 그대로(결과·초안 보존). 날짜가 겹치는 새 단위는 거절."""
    eligible(job)
    if not groups or not all(isinstance(g, list) and g for g in groups):
        raise HTTPException(400, "만들 일차 단위를 하나 이상 고르세요.")
    have = units(job["id"])
    made = []
    for g in groups:
        try:
            key = P.unit_key(g)
        except P.PlanProblem as e:
            raise HTTPException(400, str(e)) from e
        days = sorted(set(int(x) for x in g))
        if any(u["unit_key"] == key for u in have):
            continue
        clash = [u["unit_key"] for u in have if set(u["days"]) & set(days)]
        if clash:
            raise HTTPException(409, f"{key}는 이미 있는 단위({', '.join(clash)})와 날짜가 겹칩니다. 기존 결과를 지우지 않습니다 — 다른 조합을 고르세요.")
        with db.tx() as c:
            c.execute("INSERT INTO travel_units(job_id, unit_key, days, state, plan, last_task, platforms, created_at, updated_at)"
                      " VALUES(?,?,?,?,?,?,?,?,?)", (job["id"], key, db.jdump(days), "draft", db.jdump({}), "{}", "{}", db.now(), db.now()))
        have.append({"unit_key": key, "days": days})
        made.append(key)
    return {"created": made, "units": [u["unit_key"] for u in units(job["id"])]}


def remove_unit(job: dict, key: str) -> dict:
    u = unit(job["id"], key)
    if versions(u["id"]):
        raise HTTPException(409, "결과 버전이 있는 단위는 지우지 않습니다(결과 보호).")
    _busy_guard(job)
    with db.tx() as c:
        c.execute("DELETE FROM travel_units WHERE id=?", (u["id"],))
    return {"ok": True}


def _next_days(job: dict, days: list[int]) -> list[int]:
    an_days = sorted({d["day"] for d in P.analyze(job, media_dir(job))["days"]})
    later = [d for d in an_days if d > max(days)]
    return later[:1]


def auto_draft(job: dict, key: str, target_sec: float = 22.0) -> dict:
    """기본 자동 구성(AI 없음) → 초안 저장. 이미 렌더한 버전이 있어도 초안만 바뀐다(결과 그대로)."""
    eligible(job)
    _busy_guard(job)
    u = unit(job["id"], key)
    an = P.analyze(job, media_dir(job))
    try:
        pl = P.auto_plan(an, u["days"], target_sec)
    except (P.PlanProblem, ValueError) as e:
        raise HTTPException(400, str(e)) from e
    P.check_people(pl)
    _save_unit(u["id"], plan=pl)
    return draft_view(job, key)


def refresh_use(job: dict, pl: dict) -> bool:
    """v1.0.2(FIX-03): 저장된 초안의 미디어 용도를 최신 사용자 확인 기록(`자료_사용확인.json`)으로 다시 맞춘다.
    블로그 사진 카드·여행 ‘미디어 장소 확인’ 어디에서 바꿔도 같은 기록이므로, 렌더 직전·초안 표시 때 이것만 다시 읽으면 된다."""
    before = {k: m.get("use_rule") for k, m in (pl.get("media") or {}).items()}
    P.apply_use(job, pl.get("media") or {})
    return any(before.get(k) != m.get("use_rule") for k, m in (pl.get("media") or {}).items())


def draft_view(job: dict, key: str) -> dict:
    u = unit(job["id"], key)
    pl = u["plan"] or {}
    if not pl:
        return {"unit_key": key, "plan": None}
    if refresh_use(job, pl):
        _save_unit(u["id"], plan=pl)
    probs, warns = P.validate(pl, need_people=bool(pl.get("people")))
    pv = {}
    for k, r in (pl.get("people") or {}).items():
        st = people.effective(r["status"], (pl.get("people_override") or {}).get(k) or (pl.get("people_override") or {}).get(r.get("media")))
        pv[k] = {"media": r.get("media"), "name": r.get("name"), "use": r.get("use"), "status": r["status"], "effective": st, "start": r.get("start"),
                 "kind": (pl.get("media", {}).get(r.get("media")) or {}).get("kind"),
                 "label": people.LABEL.get(st, st), "usable": people.usable(st), "face_times": r.get("face_times", [])[:10],
                 "samples": r.get("samples"), "note": (pl.get("people_note") or {}).get(r.get("media"), "")}
    media = [{k: m.get(k) for k in ("id", "name", "kind", "duration", "width", "height", "day", "place", "unassigned", "place_basis", "use_rule",
                                    "user_excluded")} for m in pl.get("media", {}).values()]
    return {"unit_key": key, "plan": {k: v for k, v in pl.items() if k != "media"}, "media": media, "problems": probs, "warnings": warns,
            "people": pv, "seconds": round(R.total_frames(pl) / 30, 2) if pl.get("scenes") else 0, "summary": P.summary(pl),
            "route_problems": _route_problems(pl)}


def _route_problems(pl: dict) -> list[str]:
    from .route import label_problems
    try:
        return label_problems(R.labels_of(pl)) if pl.get("scenes") else []
    except Exception as e:  # noqa: BLE001
        return [str(e)]


def edit_draft(job: dict, key: str, edits: list[dict], target_sec: float | None = None) -> dict:
    """직접 수정(AI 0회): 제목·장소·제외·순서·장면 대사·캐릭터·미디어 교체·하이라이트·썸네일·엔딩·인물 확인."""
    _busy_guard(job)
    u = unit(job["id"], key)
    if not u["plan"]:
        raise HTTPException(409, "아직 초안이 없습니다. ‘기본 구성’ 또는 ‘AI 자동 구성’을 먼저 하세요.")
    try:
        new, changes = P.apply_edits(u["plan"], edits, target_sec)
    except (P.PlanProblem, KeyError, ValueError) as e:
        raise HTTPException(400, str(e)) from e
    P.check_people(new)
    _save_unit(u["id"], plan=new)
    out = draft_view(job, key)
    out["changes"] = changes
    return out


def restore(job: dict, key: str, n: int) -> dict:
    """예전 버전으로 되돌리기: 현재 버전 표시와 초안만 바꾼다(어떤 파일도 지우거나 덮어쓰지 않음)."""
    _busy_guard(job)
    u = unit(job["id"], key)
    v = version_row(u, n)
    if not v:
        raise HTTPException(404, f"v{n:03d}이 없습니다.")
    pl = json.loads((Path(v["dir"]) / "plan.json").read_text(encoding="utf-8"))
    _save_unit(u["id"], current_version=n, plan=pl, state="done")
    write_current(job, unit(job["id"], key))
    return status(job)


def select_cover(job: dict, key: str, cover: str) -> dict:
    u = unit(job["id"], key)
    v = version_row(u)
    if not v:
        raise HTTPException(409, "아직 결과가 없습니다.")
    if not (Path(v["dir"]) / "covers" / f"{cover}.jpg").is_file():
        raise HTTPException(400, "그 썸네일 후보가 없습니다.")
    with db.tx() as c:
        c.execute("UPDATE travel_versions SET selected=? WHERE id=?", (cover, v["id"]))
    write_current(job, u)
    return status(job)


def write_current(job: dict, u: dict) -> None:
    v = version_row(u)
    if not v:
        return
    p = root(job) / u["unit_key"] / "current.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"job_id": job["id"], "unit": u["unit_key"], "version": v["version"], "dir": v["dir"],
                               "recommended": v["recommended"], "selected": v["selected"], "updated_at": db.now()},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


# ───────────────────────── 실행(숏폼 작업 공용 자리 하나)
def _busy_guard(job: dict) -> None:
    t = sf._tasks.get(job["id"])
    if t and t["state"] == "running":
        raise HTTPException(409, "이 작업의 숏폼 제작이 진행 중입니다. 끝나거나 취소한 뒤 다시 하세요.")


def _spawn(job: dict, key: str, kind: str, fn, request: dict, sources: list[str]) -> dict:
    from ...cleanup import CleanupError, exclusive
    jid = job["id"]
    with sf._lock:
        other = next((t for t in sf._tasks.values() if t["state"] == "running"), None)
        if other:
            raise HTTPException(409, f"숏폼 작업이 이미 진행 중입니다(작업 {other['job_id']}). 끝나거나 취소한 뒤 다시 시작하세요.")
        tid = datetime.now().strftime("tr%Y%m%d_%H%M%S")
        task = {"id": tid, "job_id": jid, "travel": True, "unit": key, "kind": kind, "state": "running", "stage": "preparing",
                "progress": 0, "message": "", "started": time.time(), "ended": None, "request": request, "problems": [],
                "_cancel": threading.Event(), "_sources": sources}
        sf._tasks[jid] = task
    u = unit(jid, key)
    try:
        with exclusive("여행 쇼츠 시작"):
            _save_unit(u["id"], state="running", last_task={"id": tid, "kind": kind, "state": "running", "started": db.now()})
    except CleanupError as e:
        with sf._lock:
            sf._tasks.pop(jid, None)
        raise HTTPException(409, str(e)) from e
    sf.log(jid, tid, f"travel_{kind}", "start", f"여행 {key} {kind} 시작", {"request": request})

    def worker():
        try:
            assets.set_active(STANDARD_ID)
            fn(task)
            task["state"], task["stage"] = "done", "done"
        except Cancelled:
            task.update(state="cancelled", stage="cancelled", message="사용자가 취소했습니다. 미완성 결과는 등록하지 않았습니다.")
        except (TravelError, sf.FlowError) as e:
            task.update(state="failed", stage="failed", message=str(e), problems=getattr(e, "problems", []))
        except (P.PlanProblem, assets.AssetError, RenderError) as e:
            task.update(state="failed", stage="failed", message=str(e), problems=getattr(e, "problems", []))
        except Exception as e:  # noqa: BLE001
            task.update(state="failed", stage="failed",
                        message=f"내부 오류로 중단했습니다({e.__class__.__name__}: {str(e)[:200]}). 미완성 결과는 등록하지 않았습니다.")
            sf.log(jid, tid, f"travel_{kind}", "error", task["message"], {"trace": traceback.format_exc()[-3000:]})
        finally:
            task["ended"] = time.time()
            cur = unit(jid, key)
            ok = task["state"] == "done"
            state = "done" if (ok and cur["current_version"]) else ("draft" if ok or task["state"] == "cancelled" else "failed")
            if not ok and cur["current_version"]:
                state = "done" if task["state"] == "cancelled" else "failed"
            lt = {"id": tid, "kind": kind, "state": task["state"], "message": task["message"] or ("완료" if ok else ""),
                  "problems": task["problems"][:30], "ended": db.now(), "version": task.get("version")}
            _save_unit(cur["id"], state=state, last_task=lt)
            sf.log(jid, tid, f"travel_{kind}", task["state"], lt["message"], {"problems": task["problems"][:30], "version": task.get("version"),
                                                                             "codex": task.get("codex")})

    threading.Thread(target=worker, daemon=True).start()
    return task_of(jid)


def startup() -> list[str]:
    """프로그램 시작: 지난 실행에서 끝나지 않은 단위를 ‘중단’으로(미완성 결과 미등록, 이전 버전·초안 그대로)."""
    out = []
    try:
        rows = db.q("SELECT * FROM travel_units WHERE state='running'")
    except Exception:  # noqa: BLE001
        return out
    for r in rows:
        lt = db.jload(r["last_task"])
        lt.update(state="failed", message="프로그램이 종료되어 작업이 중단되었습니다. 미완성 결과는 등록하지 않았습니다(초안·이전 버전은 그대로).",
                  ended=db.now())
        _save_unit(r["id"], state="failed" if not r["current_version"] else "done", last_task=lt)
        out.append(f"{r['job_id']}:{r['unit_key']}")
    return out


def cancel(job: dict) -> dict:
    t = sf._tasks.get(job["id"])
    if not t or t["state"] != "running" or not t.get("travel"):
        return {"ok": False, "message": "진행 중인 여행 쇼츠 작업이 없습니다."}
    t["_cancel"].set()
    if t["stage"] == "codex":
        codex_runner.cancel(sf.codex_key(job["id"]))
    t["message"] = "취소를 요청했습니다."
    return {"ok": True}


def _preflight(job: dict, need_codex: bool) -> dict | None:
    eligible(job)
    assets.set_active(STANDARD_ID)
    probs = assets.check_all()
    if probs:
        raise HTTPException(400, "아래툰 자산 문제: " + " / ".join(probs[:5]))
    if not ffmpeg_path():
        raise HTTPException(400, "ffmpeg를 찾을 수 없습니다.")
    sf._disk_ok()
    if not need_codex:
        return None
    st = codex_runner.status(refresh=True)
    if not st["installed"]:
        raise HTTPException(400, st["auth"]["detail"] or "Codex CLI가 설치되어 있지 않습니다.")
    if not st["auth"]["ok"]:
        raise HTTPException(400, st["auth"]["detail"])
    if not st["ready"]:
        raise HTTPException(400, "Codex 설정에 API 키 로그인 강제·다른 공급자 설정이 있어 시작하지 않습니다: " + ", ".join(st["config_risks"]))
    try:
        codex_runner.check_guard()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(409, str(e)) from e
    if codex_runner.is_running():
        raise HTTPException(409, "다른 Codex 작업이 실행 중입니다. 끝나거나 취소한 뒤 시작하세요.")
    return st


def _run_dir(job: dict, tid: str) -> Path:
    d = WORK / job["uid"] / tid
    d.mkdir(parents=True, exist_ok=False)
    (d / "자료").mkdir()
    (d / "결과").mkdir()
    return d


def _prompt() -> tuple[str, str]:
    txt = PROMPT_FILE.read_text(encoding="utf-8")
    first = txt.splitlines()[0]
    ver = first.split()[-1] if first.startswith("#PROMPT") else "v?"
    return txt, ver


def _ai_request(job: dict, pl: dict, kind: str, user_text: str = "") -> dict:
    """AI에게 줄 짧은 자료: 장소·사용 가능한 미디어 목록·장면·캐릭터 후보(검색 결과 몇 개만)·원고 요약 일부. 경로·개인 정보 없음."""
    from ... import araetoon
    refresh_use(job, pl)  # v1.0.2(FIX-03): 최신 용도 확인 기록으로 — 사용 금지·확인 전 자료는 AI에게도 보내지 않는다
    texts = collect.texts(job)
    cands = {}
    for k in ("food", "scenic", "fun", "info"):
        q = {"food": "먹다 맛있다 음식", "scenic": "감탄 풍경 걷기", "fun": "신남 놀이 체험", "info": "안내 설명 가리키기"}[k]
        try:
            cands[k] = [c["key"] for c in araetoon.search(q, limit=6)]
        except Exception:  # noqa: BLE001
            cands[k] = []
    usable = {}
    place_ids = {p["id"] for p in pl["places"]}
    links = pl.get("place_links") or {}
    for mid, m in pl["media"].items():
        # v1.0.1: 일차 미확인·사용 금지·사용자 제외 자료는 AI에게 보내지 않는다. 장면에는 장소가 확인된 자료만(place가 그 장소)
        if m.get("unassigned") or P.use_blocked(m):
            continue
        r = people.check_video(m["path"], 0, min(6.0, float(m.get("duration") or 3))) if m["kind"] == "video" else people.check_image(m["path"])
        st = people.effective(r["status"], (pl.get("people_override") or {}).get(mid))
        place = m.get("place") if m.get("place") in place_ids else links.get(mid)
        usable[mid] = {"name": m["name"], "kind": m["kind"], "duration": m.get("duration"), "place": place, "people": st}
    notes = place_notes(job, pl)
    return {"kind": kind, "title": pl["title"], "hook": pl.get("hook", ""), "day_label": pl.get("day_label"),
            "places": [{k: p.get(k) for k in ("id", "name", "short", "kind", "excluded")} for p in pl["places"]],
            "scenes": [{k: s.get(k) for k in ("id", "place", "media", "start", "frames", "actor", "lines", "side")} for s in pl["scenes"]],
            "ending": pl["ending"], "covers": pl["covers"], "media": usable, "actor_candidates": cands,
            "place_notes": notes["places"], "day_notes": notes["day"],
            "manuscript_excerpt": (texts.get("manuscript") or "")[:1500] if not notes["places"] else "", "qa_excerpt": (texts.get("qa") or "")[:600],
            "user_request": user_text[:600],
            "rules": {"lines_max": 2, "line_chars_max": 22, "tone": "해요체", "no_new_facts": True,
                      "scene_frames": [T()["frames"]["scene_min"], T()["frames"]["scene_max"]]}}


def place_notes(job: dict, pl: dict, per_place: int = 3, max_chars: int = 160) -> dict:
    """v1.0.1 AI에게 줄 ‘장소별 실제 경험’ 근거: 그날 질의응답(일차 시트)·원고 문장 중 그 장소 이름이 나오는 문장만 몇 개(장소당 3문장·160자 이내).
    원고·질의응답 전체를 보내지 않는다(필요한 부분만). 근거가 없는 장소는 빈 목록 — AI는 장소 이름 외 사실을 만들지 않는다."""
    import re as _re
    ans = db.jload(job.get("answers") or "{}")
    days = set(pl.get("days") or [])
    q_day, q_all = [], []
    for k, v in ans.items():
        m = _re.match(r"^(\d{1,2})일차!", str(k))
        snts = [x for x in P._sentences(v) if len(_re.findall(r"[>→]", x)) < 2]  # 동선 줄(A → B → C)은 경험 근거가 아님
        if m and int(m.group(1)) in days:
            q_day += snts
        elif not m:
            q_all += snts
    ms = P._sentences(collect.texts(job).get("manuscript") or "")
    out = {}
    for p in pl["places"]:
        if p.get("excluded"):
            continue
        keys = {P.norm(p["name"]), P.norm(p.get("short") or "")} - {""}
        got = []
        for src, pool in (("질의응답", q_day), ("원고", ms), ("질의응답", q_all)):
            for snt in pool:
                if len(got) >= per_place:
                    break
                if any(k in P.norm(snt) for k in keys) and snt[:max_chars] not in [g["text"] for g in got]:
                    got.append({"src": src, "text": snt[:max_chars]})
        out[p["id"]] = got
    day_txt = []
    for snt in q_day:
        if len(day_txt) >= 6:
            break
        if not any(any(k in P.norm(snt) for k in ({P.norm(p["name"]), P.norm(p.get("short") or "")} - {""})) for p in pl["places"]):
            day_txt.append(snt[:max_chars])
    return {"places": out, "day": day_txt}


def T():
    from .route import T as _T
    return _T()


def ai_to_edits(pl: dict, ai: dict) -> tuple[list[dict], list[str]]:
    """AI 결과(JSON) → 직접 수정과 같은 edits. 모르는 장면·미디어·캐릭터·사람이 보이는 자료는 버리고 이유를 남긴다."""
    from ... import araetoon
    edits, notes = [], []
    if isinstance(ai.get("title"), str) and ai["title"].strip():
        edits.append({"op": "title", "title": ai["title"].strip()[:24], "hook": str(ai.get("hook") or pl.get("hook") or "")[:24]})
    ids = {s["id"]: s for s in pl["scenes"]}
    for s in ai.get("scenes") or []:
        sid = s.get("id")
        if sid not in ids:
            notes.append(f"모르는 장면은 무시했습니다: {sid}")
            continue
        e = {"op": "scene", "id": sid}
        lines = [str(x).strip() for x in (s.get("lines") or []) if str(x).strip()][:2]
        if lines:
            e["lines"] = [x[:24] for x in lines]
        if s.get("actor"):
            if araetoon.exists(s["actor"]):
                e["actor"] = s["actor"]
            else:
                notes.append(f"{sid}: 인덱스에 없는 캐릭터({s['actor']})라 기존 캐릭터를 유지했습니다.")
        if s.get("side") in P.SIDES:
            e["side"] = s["side"]
        mid = s.get("media")
        if mid and mid != ids[sid]["media"]:
            m = pl["media"].get(mid)
            if not m:
                notes.append(f"{sid}: 없는 미디어({mid})는 쓰지 않았습니다.")
            elif not P.place_linked(pl, mid, ids[sid]["place"]):
                notes.append(f"{sid}: ‘{m['name']}’은 이 장소에서 찍은 자료로 확인되지 않아 쓰지 않았습니다(기존 미디어 유지).")
            elif pl["media"][ids[sid]["media"]]["kind"] == "video" and m["kind"] != "video":
                # 실제 영상 우선(BUG-03): 영상 장면을 사진으로 바꾸는 AI 제안은 받지 않는다(사용자가 직접 바꾸는 것은 그대로 가능).
                # 실제 Codex 확인(2026-12-06): 룸피니공원 도마뱀 영상 장면을 사진으로 바꿔 제안함.
                notes.append(f"{sid}: 실제 영상 장면을 사진(‘{m['name']}’)으로 바꾸자는 제안은 받지 않았습니다(실제 영상 우선 — 기존 영상 유지).")
                if s.get("start") is not None:
                    v = pl["media"][ids[sid]["media"]]
                    e["start"] = max(0.0, min(float(s["start"]), float(v.get("duration") or 0) - int(ids[sid]["frames"]) / 30))
            else:
                e["media"] = mid
                if m["kind"] == "video" and s.get("start") is not None:
                    e["start"] = max(0.0, min(float(s["start"]), float(m.get("duration") or 0) - int(ids[sid]["frames"]) / 30))
        elif s.get("start") is not None and pl["media"][ids[sid]["media"]]["kind"] == "video":
            m = pl["media"][ids[sid]["media"]]
            e["start"] = max(0.0, min(float(s["start"]), float(m.get("duration") or 0) - int(ids[sid]["frames"]) / 30))
        if len(e) > 2:
            edits.append(e)
    end = ai.get("ending") or {}
    if end.get("lines"):
        edits.append({"op": "ending", "lines": [str(x)[:24] for x in end["lines"][:2]]})
    for c in ai.get("covers") or []:
        if c.get("key") in ("recommended", "B", "C") and c.get("media") in pl["media"]:
            edits.append({"op": "cover", "key": c["key"], "media": c["media"]})
    for e in ai.get("edits") or []:  # 자연어 수정 요청 결과: 직접 수정과 같은 op만
        if isinstance(e, dict) and e.get("op") in ("title", "place", "exclude", "order", "scene", "highlight", "cover", "ending"):
            edits.append(e)
        else:
            notes.append(f"허용하지 않는 수정은 버렸습니다: {str(e)[:80]}")
    return edits, notes


def start_ai(job: dict, key: str, body: dict) -> dict:
    """AI 자동 구성(Codex 1회): 기본 구성을 바탕으로 대사·캐릭터·제목·엔딩·썸네일 고르기를 다듬어 ‘초안’에만 넣는다(렌더는 따로)."""
    st = _preflight(job, need_codex=True)
    u = unit(job["id"], key)
    try:
        ai = model_policy.resolve(job, "travel_plan" if not body.get("request") else "travel_revise", body)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    request = {"model": ai["model"], "effort": ai["effort"], "ai": ai, "request": str(body.get("request") or "")[:600]}

    def run(task):
        jb = db.q1("SELECT * FROM jobs WHERE id=?", (job["id"],))
        base = unit(jb["id"], key)["plan"]
        if not base or body.get("fresh"):
            an = P.analyze(jb, media_dir(jb))
            base = P.auto_plan(an, u["days"], float(body.get("target_sec") or 22))
        rd = _run_dir(jb, task["id"])
        kind = "revise" if request["request"] else "create"
        req = _ai_request(jb, base, kind, request["request"])
        (rd / "자료" / (REV_REQ_FILE if kind == "revise" else REQ_FILE)).write_text(json.dumps(req, ensure_ascii=False, indent=1), encoding="utf-8")
        tmpl, pver = _prompt()
        prompt = tmpl.replace("{{KIND}}", kind).replace("{{REQ}}", REV_REQ_FILE if kind == "revise" else REQ_FILE)\
            .replace("{{OUT}}", REV_OUT_FILE if kind == "revise" else OUT_FILE)
        res = sf._run_codex(task, jb, rd, prompt, [], ai["model"], ai["effort"], st, REV_OUT_FILE if kind == "revise" else OUT_FILE)
        task["stage"] = "validating"
        edits, notes = ai_to_edits(base, res)
        new, changes = P.apply_edits(base, edits)
        task["stage"] = "people"
        P.check_people(new)
        new["source"] = f"AI 자동 구성({pver})" if kind == "create" else f"AI 수정 요청({pver})"
        new.setdefault("ai_notes", []).extend(notes)
        _save_unit(unit(jb["id"], key)["id"], plan=new)
        probs, warns = P.validate(new)
        task["message"] = (f"AI 결과를 초안에 반영했습니다(변경 {len(changes)}곳). 확인 후 ‘렌더’를 누르면 새 버전이 됩니다."
                           + (f" 렌더 전에 고칠 곳 {len(probs)}개." if probs else ""))
        task["problems"] = probs + notes
        try:
            shutil.rmtree(rd)
        except OSError:
            pass

    out = _spawn(job, key, "ai", run, request, [m["path"] for m in (u["plan"] or {}).get("media", {}).values()])
    model_policy.remember(job["id"], ai)
    return out


# ───────────────────────── 렌더·검수·등록
def probe(path: Path) -> dict:
    exe = shutil.which("ffprobe") or (str(Path(ffmpeg_path()).with_name("ffprobe.exe")) if ffmpeg_path() else None)
    r = subprocess.run([exe, "-v", "error", "-count_frames", "-show_entries",
                        "stream=codec_type,codec_name,profile,width,height,r_frame_rate,nb_read_frames,pix_fmt,sample_rate:format=duration,size",
                        "-of", "json", str(path)], capture_output=True, creationflags=NOWIN)
    return json.loads(r.stdout.decode("utf-8", "replace") or "{}")


def verify(mp4: Path, pl: dict, covers: list[dict]) -> dict:
    """자동 검수: 1080×1920·30fps·H.264·yuv420p·프레임 수 = 계획·AAC 소리(효과음)·길이 범위·썸네일 3장."""
    d = probe(mp4)
    vs = [s for s in d.get("streams", []) if s.get("codec_type") == "video"]
    au = [s for s in d.get("streams", []) if s.get("codec_type") == "audio"]
    fails, warns = [], []
    v = vs[0] if vs else {}
    total = R.total_frames(pl)
    if (v.get("width"), v.get("height")) != (1080, 1920):
        fails.append(f"해상도가 1080×1920이 아닙니다({v.get('width')}×{v.get('height')}).")
    if v.get("r_frame_rate") != "30/1":
        fails.append(f"프레임 속도가 30fps가 아닙니다({v.get('r_frame_rate')}).")
    if v.get("codec_name") != "h264":
        fails.append("영상 코덱이 H.264가 아닙니다.")
    if v.get("pix_fmt") != "yuv420p":
        fails.append(f"픽셀 형식이 yuv420p가 아닙니다({v.get('pix_fmt')}).")
    if int(v.get("nb_read_frames") or 0) != total:
        fails.append(f"프레임 수가 계획과 다릅니다({v.get('nb_read_frames')} ≠ {total}).")
    if not au:
        fails.append("소리 트랙(효과음)이 없습니다.")
    sec = total / 30
    lo, hi = T()["length_sec"]["hard"]
    rlo, rhi = T()["length_sec"]["recommended"]
    if not lo <= sec <= hi:
        fails.append(f"길이 {sec:.1f}초 — 허용 범위 {lo}~{hi}초 밖입니다.")
    elif not rlo <= sec <= rhi:
        warns.append(f"길이 {sec:.1f}초 — 권장 {rlo}~{rhi}초 밖입니다(장면 길이를 조정해 보세요).")
    if len(covers) < T()["covers"]["count"]:
        fails.append(f"썸네일 후보가 {len(covers)}개입니다({T()['covers']['count']}개 필요).")
    h = hashlib.sha256()
    with open(mp4, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return {"pass": not fails, "fails": fails, "warnings": warns, "frames": int(v.get("nb_read_frames") or 0), "seconds": round(sec, 3),
            "width": v.get("width"), "height": v.get("height"), "fps": v.get("r_frame_rate"), "codec": v.get("codec_name"),
            "profile": v.get("profile"), "pix_fmt": v.get("pix_fmt"), "audio": bool(au), "size": int((d.get("format") or {}).get("size") or 0),
            "sha256": h.hexdigest()}


def start_render(job: dict, key: str, body: dict) -> dict:
    """초안 → 렌더 → 검수 → 새 버전(AI 0회). 인물 노출 확인이 끝나지 않은 자료가 있으면 시작하지 않는다."""
    _preflight(job, need_codex=False)
    u = unit(job["id"], key)
    pl = u["plan"]
    if not pl or not pl.get("scenes"):
        raise HTTPException(409, "렌더할 초안이 없습니다. ‘기본 구성’ 또는 ‘AI 자동 구성’을 먼저 하세요.")
    refresh_use(job, pl)  # v1.0.2(FIX-03): 다른 화면에서 바꾼 용도(사용 금지 등)를 렌더 직전에 다시 반영
    P.check_people(pl)
    probs, warns = P.validate(pl)
    if probs:
        _save_unit(u["id"], plan=pl)
        raise HTTPException(400, {"message": "초안에 고칠 곳이 있어 렌더하지 않았습니다.", "problems": probs})
    for m in pl["media"].values():
        if not collect.allowed_media_path(Path(m["path"]), job, media_dir(job)):
            raise HTTPException(400, f"허용 범위 밖의 원본 경로입니다({m['name']}).")
    parent = u["current_version"]
    request = {"parent": parent, "warnings": warns}

    def run(task):
        jb = db.q1("SELECT * FROM jobs WHERE id=?", (job["id"],))
        rd = _run_dir(jb, task["id"])
        out = rd / "out"
        out.mkdir()
        task["stage"] = "rendering"
        cache = PIECES / jb["uid"] / key

        def prog(x):
            task["progress"] = round(5 + 80 * x)
        usage = R.render_video(pl, out / "video.mp4", task["_cancel"], prog, cache_dir=cache)
        task["stage"] = "covers"
        covers = R.render_covers(pl, out / "covers")
        task["stage"] = "verifying"
        ver = verify(out / "video.mp4", pl, covers)
        if not ver["pass"]:
            raise TravelError("자동 검수를 통과하지 못해 결과로 등록하지 않았습니다(이전 버전 그대로).", ver["fails"])
        task["stage"] = "registering"
        n = register(jb, key, pl, out, parent, usage, ver, covers)
        task["version"] = n
        task["progress"] = 100
        reused = usage["segments"]["reused"]
        task["message"] = (f"{key} v{n:03d}을 만들었습니다({ver['seconds']:.1f}초)."
                           + (f" 바뀌지 않은 조각 {len(reused)}개는 다시 그리지 않았습니다." if reused else ""))
        try:
            shutil.rmtree(rd)
        except OSError:
            pass

    return _spawn(job, key, "render", run, request, [m["path"] for m in pl["media"].values()])


def _changes(prev: dict | None, pl: dict) -> list[dict]:
    if not prev:
        return [{"target": "all", "value": "새로 만들기"}]
    out = []
    for k in ("title", "hook"):
        if prev.get(k) != pl.get(k):
            out.append({"target": k, "value": pl.get(k)})
    ps = {s["id"]: s for s in prev.get("scenes", [])}
    for s in pl["scenes"]:
        if s["id"] not in ps:
            out.append({"target": f"scene:{s['id']}", "value": "추가"})
        elif {k: s.get(k) for k in P.SCENE_FIELDS} != {k: ps[s["id"]].get(k) for k in P.SCENE_FIELDS}:
            out.append({"target": f"scene:{s['id']}", "value": [k for k in P.SCENE_FIELDS if s.get(k) != ps[s['id']].get(k)]})
    for sid in set(ps) - {s["id"] for s in pl["scenes"]}:
        out.append({"target": f"scene:{sid}", "value": "삭제"})
    if [p["id"] for p in prev.get("places", []) if not p.get("excluded")] != [p["id"] for p in pl["places"] if not p.get("excluded")]:
        out.append({"target": "route", "value": [p["short"] for p in pl["places"] if not p.get("excluded")]})
    if prev.get("covers") != pl.get("covers"):
        out.append({"target": "covers", "value": [c["media"] for c in pl["covers"]]})
    if prev.get("ending") != pl.get("ending"):
        out.append({"target": "ending", "value": pl["ending"].get("lines")})
    if prev.get("highlight") != pl.get("highlight"):
        out.append({"target": "highlight", "value": pl["highlight"].get("media")})
    return out


def register(job: dict, key: str, pl: dict, out: Path, parent: int | None, usage: dict, ver: dict, covers: list[dict]) -> int:
    u = unit(job["id"], key)
    base = root(job) / key
    with _reg_lock:
        nums = [int(p.name[1:]) for p in base.glob("v[0-9][0-9][0-9]") if p.name[1:].isdigit()] if base.is_dir() else []
        r = db.q1("SELECT MAX(version) v FROM travel_versions WHERE unit_id=?", (u["id"],))
        n = max(nums + [(r or {}).get("v") or 0]) + 1
        prev = None
        pv = version_row(u, parent) if parent else None
        if pv and (Path(pv["dir"]) / "plan.json").is_file():
            prev = json.loads((Path(pv["dir"]) / "plan.json").read_text(encoding="utf-8"))
        changes = _changes(prev, pl)
        keep = pv["selected"] if pv and pv.get("selected") and not any(c["target"] == "covers" for c in changes) else ""
        (out / "plan.json").write_text(json.dumps(pl, ensure_ascii=False, indent=1), encoding="utf-8")
        (out / "verification.json").write_text(json.dumps(ver, ensure_ascii=False, indent=1), encoding="utf-8")
        man = {"schema": "bloglab-travel-version/1", "job_id": job["id"], "unit": key, "version": n, "parent": parent, "standard_id": STANDARD_ID,
               "renderer": R.RENDER_REV, "people_detector": people.version(), "created_at": db.now(), "usage": usage, "changes": changes,
               "covers": covers, "recommended": pl.get("cover_recommended", "recommended"), "selected": keep,
               "ai_used": str(pl.get("source", "")).startswith("AI"), "source": pl.get("source")}
        (out / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
        final = base / f"v{n:03d}"
        if final.exists():
            raise TravelError(f"새 버전 폴더가 이미 있습니다({final}) — 덮어쓰지 않습니다.")
        final.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(out, final)
        except OSError:
            tmp = final.with_name(final.name + ".partial")
            shutil.copytree(out, tmp)
            os.replace(tmp, final)
        with db.tx() as c:
            c.execute("INSERT INTO travel_versions(unit_id, version, parent, kind, dir, recommended, selected, standard_id, changes, verification, created_at)"
                      " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                      (u["id"], n, parent, "edit" if parent else "create", str(final), man["recommended"], keep, STANDARD_ID,
                       db.jdump(changes), db.jdump({k: ver[k] for k in ("pass", "fails", "warnings", "frames", "seconds", "sha256", "size")}
                                                   | {"segments": usage.get("segments")}), db.now()))
            c.execute("UPDATE travel_units SET current_version=?, updated_at=? WHERE id=?", (n, db.now(), u["id"]))
        write_current(job, unit(job["id"], key))
    return n


def version_dir(job: dict, key: str, n: int | None) -> Path:
    u = unit(job["id"], key)
    v = version_row(u, n)
    if not v:
        raise HTTPException(404, "결과 버전이 없습니다.")
    return Path(v["dir"])


def cache_size(job: dict) -> int:
    d = PIECES / job["uid"]
    return sum(p.stat().st_size for p in d.rglob("*.mp4")) if d.is_dir() else 0
