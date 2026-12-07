"""BLOG LAB STUDIO 로컬 서버 (127.0.0.1 전용)."""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from . import trial as _trial
_trial.boot()  # v0.9.3 TRIAL-01: 실사용 테스트 복사본이면 검사(실패 시 시작 안 함) 후 복사본 밖 쓰기 차단 — 다른 모듈보다 먼저

from . import categories as cats
from . import __version__, blog, claude_cli, cleanup, codex_flow, codex_images, codex_runner, db, excel_io, folders, gif, hero, media, media_use, music, package, publish, review, revise, storage
from .production import topics as _topics
from .production import reuse_candidates as _rc
from .config import PORT, WORK, WEB, apply_v4_defaults, ensure_dirs, ffmpeg_path, is_within, load_settings, results_root, save_settings

ensure_dirs()


@asynccontextmanager
async def lifespan(_app):
    apply_v4_defaults()  # v0.4.0: 새 콘텐츠 기본 제작 방식을 Codex로 1회 전환(이후 사용자가 바꾼 값 유지)
    cleanup.startup()
    codex_runner.restore_guards()  # 지난 실행에서 종료를 확인하지 못한 Codex 프로세스가 남아 있으면 보호 상태 유지
    try:  # v0.9.1 FIX-04: 지난 실행에서 끝나지 않은 주간 뉴스 ‘제작 중’은 자동 재개하지 않고 ‘복구 필요’로
        from .production import weekly as _wk
        _wk.reconcile_startup(codex_runner.is_running)
    except Exception:  # noqa: BLE001 — DB 8 이전(표 없음) 등은 시작을 막지 않는다
        pass
    try:
        folders.recover_pending()  # v0.6.1: 지난 실행에서 끝나지 않은 폴더 옮기기 기록 확인
    except Exception:  # noqa: BLE001 — 블로그 폴더 미설정 등은 시작을 막지 않는다
        pass
    try:
        from .shortform import flow as sf_flow
        sf_flow.startup()  # v0.8.0: 지난 실행에서 끝나지 않은 숏폼 작업은 ‘중단’ 표시(미완성 결과 등록 안 함)
    except Exception:  # noqa: BLE001
        pass
    try:
        from .shortform.travel import flow as tr_flow
        tr_flow.startup()  # v1.0.0: 끝나지 않은 여행 쇼츠 단위도 ‘중단’ 표시(초안·이전 버전 그대로)
        from . import derive as _derive
        _derive.startup()  # v1.0.0: 진행 중이던 소재 추천은 ‘중단’, 대기 중인 자동 추천은 다시 대기열에
    except Exception:  # noqa: BLE001
        pass
    try:
        from .toon import flow as _toon_flow
        _toon_flow.startup()  # v1.0.0: 진행 중이던 인스타툰·스레드 작업은 ‘중단’, 임시 판본 폴더 정리(기록된 판본은 그대로)
    except Exception:  # noqa: BLE001
        pass
    try:  # v0.8.1 DT-01: 사용자가 ‘프로그램과 함께 시작’을 켠 경우에만(기본 꺼짐) 바탕화면 캐릭터를 띄운다 — 이미 떠 있으면 그대로
        from .desktop import manager as dt_manager
        dc = dt_manager.load_settings()
        if dc["enabled"] and dc["start_with_app"]:
            dt_manager.start()
    except Exception:  # noqa: BLE001 — 캐릭터 문제는 앱 시작을 막지 않는다
        pass
    yield
    try:
        from .shortform import flow as sf_flow
        sf_flow.shutdown()
    except Exception:  # noqa: BLE001
        pass
    codex_runner.shutdown_all()  # 프로그램 종료 시 실행 중인 AI 프로세스 종료
    cleanup.shutdown()


app = FastAPI(title="BLOG LAB STUDIO", docs_url=None, redoc_url=None, lifespan=lifespan)

STATUS_LABEL = {"draft": "작성 중", "packaged": "제작 대기", "generated": "결과 있음", "done": "완료"}
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
ALLOWED_ORIGINS = {f"http://{h}" for h in ALLOWED_HOSTS}


@app.middleware("http")
async def local_only(request: Request, call_next):
    # 127.0.0.1 바인딩에 더해, 다른 사이트가 브라우저를 통해 로컬 API를 호출하지 못하도록 Host·Origin을 정확히 비교
    host = (request.headers.get("host") or "").lower()
    if host not in ALLOWED_HOSTS:
        return JSONResponse({"detail": "허용되지 않은 호스트"}, status_code=403)
    origin = request.headers.get("origin")
    site = request.headers.get("sec-fetch-site", "")
    if request.url.path.startswith("/api/"):
        if site == "cross-site":
            return JSONResponse({"detail": "허용되지 않은 출처"}, status_code=403)
        if request.method not in ("GET", "HEAD") and origin is not None and origin not in ALLOWED_ORIGINS:
            return JSONResponse({"detail": "허용되지 않은 출처"}, status_code=403)
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"  # 업데이트한 화면 코드가 바로 반영되도록 매번 재검증
    return response


@app.exception_handler(music.MusicShort)
async def music_short(_req, exc):
    """미사용 곡 부족: 화면이 ‘직접 지정 / 음악 추가 / 기존 추천 방식’ 선택 창을 띄운다."""
    return JSONResponse({"detail": str(exc), "code": "music_short", "parts": exc.parts, "available": exc.available,
                         "questionnaire": getattr(exc, "questionnaire", [])}, status_code=409)


@app.exception_handler(hero.HeroMissing)
async def hero_missing(_req, exc):
    """v0.9.1 FIX-02: 본문 대표사진 미선택 — 화면이 대표사진 선택 창을 띄운다."""
    return JSONResponse({"detail": str(exc), "code": "hero_missing", "parts": exc.parts,
                         "reasons": {str(k): v for k, v in exc.reasons.items()}}, status_code=409)


@app.exception_handler(_topics.TopicMissing)
async def topic_missing(_req, exc):
    """v0.9.1 FIX-01: 공부일지 주제 미확정 — 화면이 주제 고르기를 연다."""
    return JSONResponse({"detail": str(exc), "code": "topic_missing"}, status_code=409)


@app.exception_handler(_rc.SelectionMissing)
async def reuse_selection_missing(_req, exc):
    """v0.9.1 FIX-03: 재사용 후보 미확정·필수 답변 부족 — 화면이 후보 고르기를 연다."""
    return JSONResponse({"detail": exc.message, "code": "reuse_selection_missing", "pending": exc.pending}, status_code=409)


@app.exception_handler(codex_runner.GuardProblem)
async def guard_problem(_req, exc):
    """v0.4.2: 보호 기록 손상·읽기 실패 — 원인과 복구 방법을 그대로 보여 준다"""
    return JSONResponse({"detail": str(exc), "code": "guard_problem"}, status_code=409)


@app.exception_handler(folders.FolderLinkedOther)
async def folder_linked_other(_req, exc):
    """v0.7.1(BUG-10): 다른 작업에 연결된 폴더 — 화면이 확인 창을 띄우고, 사용자가 승인하면 relink=true로 다시 요청"""
    return JSONResponse({"detail": str(exc), "code": "folder_linked_other", "job_id": exc.other_job, "job_title": exc.other_title}, status_code=409)


@app.exception_handler(_trial.TrialBlocked)
async def trial_blocked(_req, exc):
    """v0.9.3 TRIAL-01: 실사용 테스트 환경에서 복사본 밖(운영·블로그 연결 폴더 등)에 쓰려 함 — 실행하지 않음"""
    return JSONResponse({"detail": str(exc), "code": "trial_blocked", "path": exc.path}, status_code=403)


@app.exception_handler(cats.CategoryError)
@app.exception_handler(music.MusicError)
@app.exception_handler(media.MediaError)
@app.exception_handler(gif.GifError)
@app.exception_handler(ValueError)
async def known_error(_req, exc):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(cleanup.CleanupBusy)
async def cleanup_busy(_req, exc):
    return JSONResponse({"detail": str(exc)}, status_code=409)


@app.exception_handler(cleanup.CleanupError)
async def cleanup_error(_req, exc):
    # 삭제 실패는 성공으로 표시하지 않는다
    return JSONResponse({"detail": str(exc)}, status_code=500)


# ───────────────────────── helpers
def _job(job_id: int) -> dict:
    j = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not j:
        raise HTTPException(404, "작업을 찾을 수 없습니다.")
    return j


def _media(mid: int) -> dict:
    m = db.q1("SELECT * FROM media WHERE id=?", (mid,))
    if not m:
        raise HTTPException(404, "파일을 찾을 수 없습니다.")
    return m


def _touch(job_id: int, **fields):
    sets = ", ".join(f"{k}=?" for k in fields) + (", " if fields else "") + "updated_at=?"
    with db.tx() as c:
        c.execute(f"UPDATE jobs SET {sets} WHERE id=?", (*fields.values(), db.now(), job_id))


def _extra_update(job_id: int, **kv):
    j = _job(job_id)
    extra = db.jload(j["extra"])
    extra.update(kv)
    _touch(job_id, extra=db.jdump(extra))


def _latest_drafts(job_id: int) -> list[dict]:
    rows = db.q("SELECT d.* FROM drafts d JOIN (SELECT part, MAX(version) v FROM drafts WHERE job_id=? GROUP BY part) x"
                " ON d.part=x.part AND d.version=x.v WHERE d.job_id=? ORDER BY d.part", (job_id, job_id))
    for r in rows:
        r["thumb_text"] = db.jload(r["thumb_text"])
    return rows


def _latest_thumbs(job_id: int) -> dict:
    out = {}
    for t in db.q("SELECT * FROM thumbnails WHERE job_id=? ORDER BY id", (job_id,)):
        t["params"] = db.jload(t["params"])
        t["exists"] = Path(t["file"]).is_file()
        out[t["part"]] = t
    return out


def _result_files(job_id: int) -> list[dict]:
    rows = db.q("SELECT * FROM result_files WHERE job_id=? ORDER BY part, id", (job_id,))
    for r in rows:
        r["exists"] = Path(r["path"]).is_file()
    return rows


def _media_names(job_id: int):
    ms = db.q("SELECT original_name, excluded, size FROM media WHERE job_id=?", (job_id,))
    names = {m["original_name"] for m in ms} | {r["name"] for r in _result_files(job_id)}
    use_dec = media_use.load(job_id)  # v1.0.1 보완: 쇼츠 전용·사용금지·용도 확인 전 파일은 블로그 원고에서도 ‘제외 파일’로 검수
    return names, {m["original_name"] for m in ms if m["excluded"] or media_use.blog_blocked(media_use.effective(m["original_name"], m["size"], use_dec))}


def _review(job: dict, manuscript: str, part: int | None = None) -> dict:
    _job_spec(job)  # 고정 스펙을 읽지 못하면 409
    cat = cats.for_job(job, with_questions=False)  # v0.9.0 제작 기준 작업은 승인 레이아웃 규칙(인사 문단·한줄평→PICK 등)
    names, excl = _media_names(job["id"])
    r = review.review(manuscript, cat.get("review", {}), names, excl)
    if part is not None:  # v0.9.1 FIX-02: 직접 고른 대표사진 = 원고 첫 사진(승인 불가 항목)
        extra_items = hero.review_items(_job(job["id"]), int(part), manuscript)
        if extra_items:
            r["items"] = extra_items + r["items"]
            r["errors"] = r.get("errors", 0) + len(extra_items)
            r["blocking"] = r.get("blocking", 0) + len(extra_items)
    return r


def _job_spec(job: dict):
    """v0.9.0: 작업에 고정된 제작 기준(없으면 None — 기존 방식 작업). 고정값을 읽지 못하면 조용히 넘기지 않고 오류."""
    from .production import flow as _pflow
    from .production.kit import SpecError
    try:
        return _pflow.job_spec(job)
    except SpecError as e:
        raise HTTPException(409, str(e)) from e


def _job_summary(j: dict) -> dict:
    cat = next((c for c in cats.list_categories() if c["id"] == j["category_id"]), {})
    nmedia = db.q1("SELECT COUNT(*) n FROM media WHERE job_id=?", (j["id"],))["n"]
    parts = db.q1("SELECT COUNT(DISTINCT part) n FROM drafts WHERE job_id=?", (j["id"],))["n"]
    extra = db.jload(j["extra"])
    return {**{k: j[k] for k in ("id", "uid", "category_id", "title", "status", "publish_status", "is_test", "created_at", "updated_at")},
            "mode": j.get("mode") or load_settings().get("production_mode", "work"),
            "status_label": STATUS_LABEL.get(j["status"], j["status"]), "category_name": cat.get("name", j["category_id"]),
            "category_icon": cat.get("icon", ""), "media_count": nmedia, "parts": parts,
            "cleaned_at": extra.get("cleaned_at"), "exported_at": extra.get("exported_at"),
            **_publish_fields(j), "post_url": extra.get("post_url", "")}


def _publish_fields(j: dict, posts: list[dict] | None = None) -> dict:
    """v0.7.1(BUG-01) 목록·상세·날짜 필터가 같은 게시일을 쓰게(blog.publish_info의 우선순위)"""
    pi = blog.publish_info(j, posts)
    return {"published_at": pi["date"], "publish_date_source": pi["source"], "published_at_user": pi["user_date"],
            "post_published_at": pi["post_date"], "publish_date_conflict": pi["conflict"]}


def _unique_file(d: Path, name: str) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    return media.unique_path(d, media.safe_name(name))


# ───────────────────────── app
@app.get("/api/health")
def api_health():
    return {"app": "bloglab", "pid": os.getpid(), "version": __version__, "trial": _trial.active()}


def _shortform_busy(job_id: int) -> bool:
    from .shortform import flow as sf_flow
    return sf_flow.job_busy(job_id)


@app.post("/api/shutdown")
def api_shutdown():
    """프로그램 종료 버튼: 실행 중인 Codex를 끝내고(종료 확인) 정상 종료 표시 후 서버를 끈다."""
    from .shortform import flow as sf_flow
    sf_flow.shutdown()  # v0.8.0: 진행 중인 숏폼 렌더도 멈춤(미완성 결과는 등록하지 않음)
    stop = codex_runner.shutdown_all()
    if stop["unconfirmed"]:
        return JSONResponse({"bye": False, "detail": "Codex 프로세스 종료를 확인하지 못해 프로그램을 끄지 않았습니다. 작업 관리자에서 codex를 확인한 뒤 다시 시도하세요.",
                             "codex": stop}, status_code=409)
    cleanup.shutdown()
    threading.Timer(0.6, lambda: os._exit(0)).start()
    return {"bye": True, "codex": stop}


@app.get("/api/setup-check")
def api_setup_check():
    return cats.setup_check()


# ───────────────────────── categories
@app.get("/api/categories")
def api_categories():
    return cats.list_categories()


PLANNED_CATEGORIES = [  # 준비 중 — 선택·작업 생성·AI 호출 불가, 질문지 없음
    # v0.9.0: 숙소 리뷰·제품 리뷰·일상(Phase 3), AI·개발 공부일지·AI 관련정보(주간 뉴스)·프로젝트 개발기록(Phase 4)은
    # 제작 기준 스펙 전용 카테고리로 활성화(categories/<id>/, engine: spec_only) — 지금은 준비 중인 카테고리가 없다
]


@app.get("/api/ui/category-art")
def api_category_art():
    """사용자가 직접 넣은 카테고리 그림(web/assets/categories/<id>.png)이 있는 카테고리 id 목록. 없으면 앱 내장 그림 사용."""
    d = WEB / "assets" / "categories"
    return sorted(p.stem for p in d.glob("*.png")) if d.exists() else []


@app.get("/api/categories-planned")
def api_categories_planned():
    return PLANNED_CATEGORIES


# ───────────────────────── v0.9.0 재사용 콘텐츠 5종(작업보관함 전용 — 원본은 읽기만)
@app.get("/api/reuse/types")
def api_reuse_types():
    from .production import reuse_flow
    from .production.renderers.reuse import TYPES
    return [{"id": k, "name": v, "default_count": reuse_flow.DEFAULT_COUNT[k], "period": k == "02_time",
             "suggest": list(reuse_flow.SUGGEST[k])} for k, v in TYPES.items()]


@app.get("/api/reuse/sources")
def api_reuse_sources(type: str = "", include_test: bool = False):
    from .production import reuse_flow
    return reuse_flow.sources(type or None, include_test)


@app.post("/api/reuse/start")
async def api_reuse_start(request: Request):
    from .production import reuse_flow
    b = await request.json()
    try:
        return reuse_flow.start(str(b.get("type") or ""), b.get("source_ids") or [], b.get("period"), b.get("target_count"),
                                bool(b.get("count_change_approved")), bool(b.get("confirm_duplicate")))
    except reuse_flow.ReuseDuplicate as e:
        raise HTTPException(409, {"message": str(e), "duplicates": e.jobs}) from e
    except (reuse_flow.ReuseError, ValueError, TypeError) as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/jobs/{job_id}/lettering")
def api_lettering_status(job_id: int):
    """v0.9.0 TH-01 여행 썸네일 레터링 상태(확인 항목·현재 썸네일·결과/레터링 PNG·다시 쓸 승인 레터링)"""
    from .production import lettering
    return lettering.status(_job(job_id))


@app.post("/api/jobs/{job_id}/thumbnails/{tid}/lettering")
async def api_lettering_confirm(job_id: int, tid: int, request: Request):
    """레터링 확인 — 모든 항목 체크 시에만 ‘확인됨’, 고른 결과/레터링 PNG는 보관함에 복사(결과 파일은 그대로)"""
    from .production import lettering
    b = await request.json()
    try:
        return lettering.confirm(_job(job_id), tid, b.get("checks") or {}, b.get("save") or [])
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except FileNotFoundError as e:
        raise HTTPException(404, f"결과 파일이 없습니다: {e}") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/jobs/{job_id}/compose")
def api_compose_options(job_id: int):
    """v0.9.0 앱 합성 썸네일 — 이 작업에서 쓸 수 있는 방식·입력 칸·사진·레터링 후보·글꼴 상태"""
    from .production import compose
    return compose.options(_job(job_id))


@app.post("/api/jobs/{job_id}/compose")
async def api_compose(job_id: int, request: Request):
    """미리보기(preview=true → PNG만 돌려줌) 또는 새 썸네일 버전으로 저장(기존 썸네일·원본 사진 불변)"""
    from .production import compose
    from .production.kit import SpecError
    b = await request.json()
    j = _job(job_id)
    try:
        part = int(b.get("part") or 1)
    except (TypeError, ValueError):
        raise HTTPException(400, "편 번호가 올바르지 않습니다.")
    if part < 1:
        raise HTTPException(400, "편 번호가 올바르지 않습니다.")
    try:
        data, params = compose.render(j, b)
    except SpecError as e:
        raise HTTPException(400, str(e)) from e
    except (OSError, ValueError) as e:
        raise HTTPException(400, f"합성하지 못했습니다: {e}") from e
    if b.get("preview"):
        return Response(data, media_type="image/png")
    return {"thumbnail": _save_thumbnail(job_id, part, data, ".png", "app_compose", params=db.jdump(params), name="앱 합성 썸네일")}


@app.get("/api/jobs/{job_id}/reuse")
def api_job_reuse(job_id: int):
    from .production import reuse_flow
    job = _job(job_id)
    r = db.jload(job["extra"]).get("reuse")
    if not r:
        raise HTTPException(404, "재사용 작업이 아닙니다.")
    try:
        snap = reuse_flow.load_snapshot(job)
        posts = [{"id": p["id"], "title": p["title"], "url": p["url"], "media": len(p["files"]),
                  "available": sum(1 for f in p["files"] if f["available"])} for p in snap["posts"]]
        err = ""
    except Exception as e:  # noqa: BLE001
        posts, err = [], str(e)
    return {"reuse": r, "sources": reuse_flow.link_status(job), "snapshot": posts, "snapshot_error": err}


# ───────────────────────── v0.9.0 주간 AI 뉴스(09) — 토요일 09:00 KST 주차 게이트
def _weekly_err(e: Exception):
    from .production.weekly import WeeklyBusy
    if isinstance(e, WeeklyBusy):
        return HTTPException(409, str(e))
    return HTTPException(400, str(e))


@app.get("/api/weekly/ai_info")
def api_weekly_status():
    from .production import weekly
    return weekly.status()


@app.post("/api/weekly/ai_info/start")
def api_weekly_start():
    """이번 주차를 차지하고(같은 주차 중복 생성 금지 — DB UNIQUE·트랜잭션) 주간 뉴스 작업을 만든다(‘만들어 둠’ 상태).
    실제 제작은 사용자가 Codex 실행을 누를 때 — 그 직전에 주차·실행 ID 를 다시 확인한다(codex_flow → weekly.begin)."""
    from .production import flow as _pflow, weekly
    from .production.history import week_label
    from datetime import datetime as _dt
    st = weekly.status()
    if not st["available"]:
        raise HTTPException(409, f"{st['week_id']} 주차는 {st['state_label']} 상태라 새로 만들 수 없습니다.")
    cat = cats.get_category(weekly.CATEGORY, with_questions=False)
    pin = _pflow.pin(weekly.CATEGORY, "spec", spec_only=True)
    now = _dt.now(weekly.KST)
    with db.tx() as c:
        cur = c.execute("INSERT INTO jobs(category_id, title, is_test, extra, uid, mode, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
                        (weekly.CATEGORY, "주간 AI 뉴스", 0, db.jdump({"active_days": 1, "production": pin}),
                         db.new_uid(), "codex", db.now(), db.now()))
        jid = cur.lastrowid
        try:
            w = weekly.claim(jid, now, c=c)
        except Exception as e:  # noqa: BLE001 — 차지 실패면 작업도 만들지 않음(같은 트랜잭션)
            raise _weekly_err(e) from e
        _wid, p_start, p_end, _nxt = weekly.slot(now)  # 차지한 시각 기준(경계 시각에 status 와 주차가 달라지지 않게)
        ex = {"active_days": 1, "production": pin, "weekly": {"week_id": w["week_id"], "run_id": w["run_id"], "label": week_label(w["week_id"]),
                                                               "period_start": weekly._iso(p_start), "period_end": weekly._iso(p_end)}}
        c.execute("UPDATE jobs SET title=?, extra=? WHERE id=?",
                  (f"주간 AI 뉴스 · {week_label(w['week_id'])} · {w['week_id']}", db.jdump(ex), jid))
    return {"job_id": jid, "week_id": w["week_id"], "category": cat["id"]}


@app.post("/api/weekly/ai_info/recover")
async def api_weekly_recover(request: Request):
    from .production import weekly
    b = await request.json()
    try:
        return weekly.recover(str(b.get("week_id") or ""), str(b.get("note") or ""))
    except Exception as e:  # noqa: BLE001
        raise _weekly_err(e) from e


@app.post("/api/weekly/ai_info/confirm")
async def api_weekly_confirm(request: Request):
    from .production import weekly
    b = await request.json()
    try:
        return weekly.confirm(str(b.get("week_id") or ""))
    except Exception as e:  # noqa: BLE001
        raise _weekly_err(e) from e


@app.get("/api/categories/{cid}")
def api_category(cid: str):
    return cats.get_category(cid)


@app.get("/api/jobs/{job_id}/category")
def api_job_category(job_id: int):
    """v0.9.0: 이 작업이 쓰는 카테고리 정보(제작 기준에 고정된 작업은 그 버전의 질문지·검수 규칙)"""
    j = _job(job_id)
    _job_spec(j)
    return cats.for_job(j)


@app.get("/api/categories/{cid}/files/{name}")
def api_cat_file(cid: str, name: str):
    return {"name": name, "content": cats.read_file(cid, name)}


@app.put("/api/categories/{cid}/files/{name}")
async def api_cat_file_put(cid: str, name: str, request: Request):
    body = await request.json()
    return cats.write_file(cid, name, body.get("content", ""), body.get("note", ""))


@app.get("/api/categories/{cid}/files/{name}/versions")
def api_cat_versions(cid: str, name: str):
    return cats.list_versions(cid, name)


@app.get("/api/categories/{cid}/files/{name}/versions/{stamp}")
def api_cat_version_get(cid: str, name: str, stamp: str):
    p = cats.CATEGORIES / cid / "_versions" / f"{name}.{stamp}"
    if name not in cats.EDITABLE or not p.exists() or p.parent.parent.name != cid:
        raise HTTPException(404)
    return {"content": p.read_text(encoding="utf-8")}


@app.post("/api/categories/{cid}/files/{name}/restore")
async def api_cat_restore(cid: str, name: str, request: Request):
    body = await request.json()
    return cats.restore_version(cid, name, body.get("stamp", ""))


@app.get("/api/categories/{cid}/references")
def api_cat_refs(cid: str):
    return cats.reference_files(cid)


@app.get("/api/categories/{cid}/references/{name}")
def api_cat_ref(cid: str, name: str):
    return FileResponse(cats.reference_path(cid, name))


@app.post("/api/categories")
async def api_cat_create(cid: str = Form(...), name: str = Form(...), xlsx: UploadFile = File(...),
                         prompt: UploadFile = File(...), example: UploadFile | None = File(None)):
    with tempfile.TemporaryDirectory() as td:
        xp = Path(td) / "q.xlsx"
        xp.write_bytes(await xlsx.read())
        ptxt = (await prompt.read()).decode("utf-8-sig", errors="replace")
        etxt = (await example.read()).decode("utf-8-sig", errors="replace") if example else ""
        return cats.create_category(cid, name, xp, ptxt, etxt)


# ───────────────────────── jobs
@app.get("/api/jobs")
def api_jobs(category: str = "", status: str = ""):
    sql, args = "SELECT * FROM jobs WHERE 1=1", []
    if category:
        sql += " AND category_id=?"
        args.append(category)
    if status:
        sql += " AND status=?"
        args.append(status)
    return [_job_summary(j) for j in db.q(sql + " ORDER BY updated_at DESC", args)]


@app.post("/api/jobs")
async def api_job_create(request: Request):
    body = await request.json()
    cid = body.get("category_id", "")
    cat = cats.get_category(cid, with_questions=False)
    title = (body.get("title") or "").strip() or f"새 {cat['name']} 글"
    if cat.get("planned"):
        raise HTTPException(400, f"{cat['name']}는 준비 중인 카테고리입니다.")
    if cat.get("hidden"):  # v0.9.0 재사용 콘텐츠는 작업보관함 전용 버튼(/api/reuse/start)으로만
        raise HTTPException(400, f"{cat['name']}는 작업보관함의 ‘재사용 콘텐츠 만들기’로만 만듭니다.")
    if cat.get("weekly") or cid == "ai_info":  # v0.9.1 FIX-04: 주간 AI 뉴스는 주차 게이트(/api/weekly/ai_info/start)로만 — 우회 생성 금지
        raise HTTPException(409, f"{cat['name']}(주간 AI 뉴스)는 홈의 ‘{cat['name']}’ 카드에서 이번 주차로만 만듭니다(같은 주차 중복 제작 방지).")
    mode = body.get("mode") if body.get("mode") in package.MODES else load_settings().get("production_mode", "codex")
    with db.tx() as c:
        extra = {"active_days": 1}
        from .production import flow as _pflow
        try:  # v0.9.0: 새 작업은 만들 때의 제작 기준 버전에 고정(이후 버전이 바뀌어도 이 작업은 그대로)
            pin = _pflow.pin(cid, body.get("engine"), spec_only=cat.get("engine") == "spec_only")
        except ValueError as e:  # SpecError
            raise HTTPException(400, str(e)) from e
        if pin:
            extra["production"] = pin
        cur = c.execute("INSERT INTO jobs(category_id, title, is_test, extra, uid, mode, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
                        (cid, title, 1 if body.get("is_test") else 0, db.jdump(extra), db.new_uid(), mode,
                         db.now(), db.now()))
        jid = cur.lastrowid
    return api_job(jid)


@app.get("/api/jobs/{job_id}")
def api_job(job_id: int):
    j = _job(job_id)
    out = _job_summary(j)
    out["answers"] = db.jload(j["answers"])
    out["extra"] = db.jload(j["extra"])
    out["gen_state"] = db.jload(j["gen_state"])
    ms = db.q("SELECT * FROM media WHERE job_id=? ORDER BY sort, id", (job_id,))
    use_dec = media_use.load(job_id)
    for m in ms:
        m["available"] = media.available(m)
        m["fingerprint"] = ""
        m["use"] = media_use.describe(m["original_name"], m["size"], use_dec)  # v1.0.1 보완: 파일 이름 용도 표시
    out["media"] = ms
    out["drafts"] = _latest_drafts(job_id)
    out["thumbnails"] = _latest_thumbs(job_id)
    out["result_files"] = _result_files(job_id)
    out["job_dir"] = str(media.job_dir(job_id))
    out["work_dir"] = str(package.folder(job_id))
    try:
        out["results_dir"] = str(results_root() / j["uid"])
    except ValueError as e:
        out["results_dir"], out["results_error"] = None, str(e)
    out["saved_state"] = cleanup.saved_state(j)
    return out


@app.patch("/api/jobs/{job_id}")
async def api_job_patch(job_id: int, request: Request):
    _job(job_id)
    body = await request.json()
    fields = {}
    if "title" in body:
        fields["title"] = str(body["title"]).strip()[:120] or "제목 없음"
    if body.get("publish_status") in ("미게시", "게시완료"):
        fields["publish_status"] = body["publish_status"]
    if body.get("status") in ("draft", "generated", "done"):  # v0.7.0 작업 상태도 사용자가 직접 바꿀 수 있다
        fields["status"] = body["status"]
    if body.get("mode") in package.MODES:
        fields["mode"] = body["mode"]
    post_url = str(body.get("post_url") or "").strip()
    if post_url and not re.match(r"^https?://", post_url):
        raise HTTPException(400, "게시물 주소는 http:// 또는 https:// 로 시작해야 합니다.")
    body["post_url"] = post_url
    pub_date = _publish_date(body.get("published_at"))
    jb = _job(job_id)
    before = jb["publish_status"]
    old_date = str(jb.get("published_at") or "")[:10] or None
    old_url = db.jload(jb["extra"]).get("post_url", "")
    publishing = fields.get("publish_status") == "게시완료" and before != "게시완료"
    unpublishing = fields.get("publish_status") == "미게시" and before == "게시완료"
    # v0.7.1(BUG-02) 편별 게시 확인(폴더 옮기기 전용 — 게시 상태와 독립).
    # v0.7.2(BUG-02A) 미게시로 되돌리는 요청에 함께 온 편 확인은 쓰지 않는다(오래된 확인이 다시 저장되지 않게).
    parts_posted = None if unpublishing else _parts_posted_arg(job_id, body)
    if publishing:
        # v0.7.0(BL-01): 자동 검수 문제·추천곡 불일치·원고 없음은 막지 않고 경고로 보여 준다 — 사용자가 확인(confirm)하면 완료.
        # 확인 없이 바로 요청하면(이전 화면·다른 호출) 경고 목록과 함께 409로 알린다(아무것도 바꾸지 않음).
        chk = publish_check(job_id)
        warns = [w for w in chk["warnings"] if w["level"] == "warn"]
        if warns and not body.get("confirm"):
            return JSONResponse({"detail": "게시 완료 전 확인할 내용이 있습니다 — " + "; ".join(w["text"] for w in warns[:5])
                                 + ". 확인 창에서 내용을 보고 ‘그래도 게시 완료’를 누르면 완료됩니다.",
                                 "code": "publish_warnings", "warnings": chk["warnings"]}, status_code=409)
        if chk["mismatches"] and body.get("music_resolve", "manuscript") == "manuscript":
            for m in chk["mismatches"]:  # 실제 게시한 원고의 곡으로 기록(원고는 그대로)
                try:
                    music.accept_found(job_id, m["part"])
                except music.MusicError:
                    pass
        fields["published_at"] = pub_date or datetime.now().strftime("%Y-%m-%d")
    elif fields.get("publish_status") == "미게시" and before == "게시완료":
        fields["published_at"] = None
    elif before == "게시완료" and fields.get("publish_status", "게시완료") == "게시완료" and pub_date:
        fields["published_at"] = pub_date  # 게시 완료 뒤에도 게시일을 고칠 수 있다
    _touch(job_id, **fields)
    if "publish_status" in fields and fields["publish_status"] != before:
        # 게시 완료는 사용자가 확정할 때만 — 그 게시물에 쓴 추천곡을 ‘게시 완료’로(게시일·URL 기록)
        music.mark_published(job_id, fields["publish_status"] == "게시완료", str(body.get("post_url") or "")[:500],
                             fields.get("published_at") or "")
        prev_parts = (db.jload(_job(job_id)["extra"]).get("parts_posted") or {}).get("parts") if unpublishing else None
        _publish_log(job_id, "publish" if publishing else "unpublish", body, fields.get("published_at"),
                     [w["text"] for w in chk["warnings"] if w["level"] == "warn"] if publishing else [],
                     prev={"parts_posted": prev_parts} if prev_parts else None)
        if unpublishing:
            # v0.7.2(BUG-02A) 미게시로 되돌리면 사용자가 직접 확인한 편별 게시 정보를 지운다 — 다시 게시 완료할 때 다시 확인받는다.
            # 실제 게시물 연결(blog_posts)로 확인된 편은 그대로 근거로 남고, 이미 옮긴 폴더·추천곡 기록 정책은 바꾸지 않는다.
            ex = db.jload(_job(job_id)["extra"])
            if ex.pop("parts_posted", None) is not None:
                _touch(job_id, extra=db.jdump(ex))
    new_url = post_url[:500] if post_url else ("" if ("post_url" in body and body.get("clear_post_url")) else None)
    if new_url is not None:
        _extra_update(job_id, post_url=new_url)
    if parts_posted is not None:
        _extra_update(job_id, parts_posted={"parts": parts_posted, "at": db.now()})
    if not publishing and before == "게시완료" and _job(job_id)["publish_status"] == "게시완료":
        # v0.7.1(BUG-03) 게시 완료 뒤 고친 게시일·주소(지우기 포함)를 이 작업이 ‘게시 완료’로 표시하며 남긴 추천곡 기록에도 맞춘다.
        # 실제 게시물에서 확인한 기록(post)·사용자가 확인한 기록(user)·다른 게시물 기록·곡의 수동 상태는 바꾸지 않는다.
        date_changed = "published_at" in fields and fields["published_at"] != old_date
        url_changed = new_url is not None and new_url != old_url
        if date_changed or url_changed:
            sets, args = [], []
            if date_changed:
                sets.append("published_at=?")
                args.append(fields["published_at"])
            if url_changed:
                sets.append("post_url=?")
                args.append(new_url)
            with db.tx() as c:
                c.execute(f"UPDATE music_uses SET {', '.join(sets)}, updated_at=? WHERE job_id=? AND state='published' AND verify IN ('status','')",
                          (*args, db.now(), job_id))
            _publish_log(job_id, "edit", {"post_url": new_url if url_changed else old_url}, fields.get("published_at") or old_date, [],
                         prev={"date": old_date, "url": old_url})
    if _job(job_id)["publish_status"] == "게시완료" and post_url:
        _link_post_url(job_id, post_url)
    return _job_summary(_job(job_id))


def _publish_date(v) -> str:
    """게시일(YYYY-MM-DD). 비었거나 형식이 틀리면 ''(틀린 값은 400)"""
    s = str(v or "").strip()
    if not s:
        return ""
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise HTTPException(400, "게시일은 YYYY-MM-DD 형식으로 입력하세요.")


def _parts_posted_arg(job_id: int, body: dict) -> list[int] | None:
    """v0.7.1(BUG-02) 사용자가 ‘게시했다’고 직접 확인한 편 번호(여러 편 글의 폴더 옮기기 조건). 없는 편 번호는 거부."""
    if "parts_posted" not in body:
        return None
    raw = body.get("parts_posted") or []
    try:
        got = sorted({int(x) for x in raw})
    except (TypeError, ValueError):
        raise HTTPException(400, "편 번호가 올바르지 않습니다.")
    need = blog.required_parts(job_id)["parts"]
    bad = [x for x in got if x not in need]
    if bad:
        raise HTTPException(400, f"이 작업에는 {', '.join(f'{x}편' for x in bad)}이(가) 없습니다(있는 편: {', '.join(f'{x}편' for x in need)}).")
    return got


def _publish_log(job_id: int, action: str, body: dict, date, warnings: list[str], prev: dict | None = None) -> None:
    j = _job(job_id)
    extra = db.jload(j["extra"])
    log = extra.setdefault("publish_log", [])
    log.append({"at": db.now(), "action": action, "date": date, "url": str(body.get("post_url") or "")[:500],
                "warnings": warnings[:10], "music_resolve": body.get("music_resolve", "manuscript") if action == "publish" else "",
                **({"before": prev} if prev else {})})
    extra["publish_log"] = log[-50:]
    _touch(job_id, extra=db.jdump(extra))


def publish_check(job_id: int) -> dict:
    """v0.7.0(BL-01) 게시 완료 전 확인: 막지 않고 경고(warn)·안내(info)만 모은다. 사용자가 보고 결정한다.
    링크가 필요했던 이유(게시물 연결·추천곡 기록의 게시물 주소)는 작업 번호·게시일로 대신 기록하므로 링크는 선택."""
    j = _job(job_id)
    extra = db.jload(j["extra"])
    drafts = _latest_drafts(job_id)
    warns: list[dict] = []
    if not drafts:
        warns.append({"code": "no_drafts", "level": "warn",
                      "text": "원고가 없습니다(게시 완료로 표시해도 추천곡 기록은 바뀌지 않습니다)"})
    try:
        st = review_status(job_id)
    except Exception:  # noqa: BLE001 — 검수 계산 문제로 게시 완료가 막히지 않게
        st = {"parts": [], "global_blocks": []}
    if drafts:
        for g in st["global_blocks"]:
            warns.append({"code": "review", "level": "warn", "text": g.rstrip(".")})
    for p in st["parts"]:
        if p["state"] == "blocked":
            warns.append({"code": "review", "level": "warn", "part": p["part"],
                          "text": f"{p['part']}편 자동 검수: " + "; ".join(b.rstrip('.') for b in p["blocks"][:3])})
        elif p["state"] == "needs_review":
            warns.append({"code": "review", "level": "warn", "part": p["part"],
                          "text": f"{p['part']}편 자동 검수에서 확인하지 않은 형식 오류 {p['pending']}건"})
    try:
        music.mark_produced(job_id)
        mm = music.mismatches(job_id)
    except Exception:  # noqa: BLE001
        mm = []
    for m in mm:
        warns.append({"code": "music_mismatch", "level": "warn", "part": m["part"],
                      "text": f"{m['part']}편 추천곡이 지정 곡({m['assigned']})과 원고({m['found']})에서 다릅니다"})
    try:  # v0.9.0 TH-01: 레터링을 확인하지 않은 여행 썸네일 — 완료로 보지 않음(경고)
        from .production import lettering
        for t in lettering.pending(j):
            warns.append({"code": "lettering", "level": "warn", "part": t["part"],
                          "text": f"{t['part']}편 여행 썸네일 레터링(지역명·부제 손글씨)을 아직 확인하지 않았습니다 — 결과·검수의 썸네일에서 ‘레터링 확인’"})
    except Exception:  # noqa: BLE001
        pass
    if not extra.get("post_url"):
        warns.append({"code": "no_link", "level": "info",
                      "text": f"게시물 주소는 없어도 됩니다 — 작업 #{job_id}과 게시일로 기록하고, 주소는 나중에 넣을 수 있습니다"})
    pf = _publish_fields(j)
    if pf["publish_date_conflict"]:
        warns.append({"code": "date_conflict", "level": "info",
                      "text": f"직접 정한 게시일({pf['published_at_user']})이 연결된 게시물 게시일({str(pf['post_published_at'])[:10]})과 다릅니다 — 직접 정한 날짜를 씁니다"})
    try:
        need = blog.required_parts(job_id)["parts"]
    except ValueError:
        need = [1]
    cov = blog.publish_coverage(job_id)
    return {"job_id": job_id, "title": j["title"], "publish_status": j["publish_status"], "published_at": pf["published_at"],
            "post_published_at": pf["post_published_at"], "publish_date_source": pf["publish_date_source"],
            "post_url": extra.get("post_url", ""), "parts": [d["part"] for d in drafts], "warnings": warns, "mismatches": mm,
            "parts_need": need, "parts_linked": cov["linked"], "parts_posted": (extra.get("parts_posted") or {}).get("parts", []),
            "log": extra.get("publish_log", [])[-10:][::-1]}


@app.get("/api/jobs/{job_id}/publish-check")
def api_publish_check(job_id: int):
    return publish_check(job_id)


def _link_post_url(job_id: int, url: str) -> None:
    """게시물 주소를 게시 이력에 등록(접속하지 않음 — 제목·게시일은 다음 동기화 때 채워짐)하고 1편에 연결"""
    pk = blog.parse_post_url(url)
    if not pk or len({d["part"] for d in _latest_drafts(job_id)}) > 1:
        return
    try:
        row, _ = blog.upsert_post(pk[0], pk[1], title=_job(job_id)["title"], source="manual")
        if not row["job_id"] and not db.q1("SELECT id FROM blog_posts WHERE job_id=? AND part=1", (job_id,)):
            blog.link(row["id"], job_id, 1)
    except ValueError:
        pass


@app.delete("/api/jobs/{job_id}")
def api_job_delete(job_id: int, confirm: bool = False, work_done: bool = False):
    """작업 취소·삭제: 임시 자료와 작업 기록을 지운다. 최종 결과 폴더와 PC 원본 사진은 남긴다."""
    j = _job(job_id)
    if not confirm:
        raise HTTPException(400, "삭제 확인이 필요합니다.")
    codex_runner.check_guard()
    if claude_cli.run_status(job_id).get("state") == "running" or codex_runner.is_running(job_id):
        raise HTTPException(409, "AI 작업 실행 중에는 삭제할 수 없습니다. 먼저 작업을 취소하고 종료를 확인하세요.")
    if _shortform_busy(job_id):
        raise HTTPException(409, "숏폼 제작·수정이 진행 중이거나 숏폼 Codex 종료를 확인하지 못했습니다. 끝나거나 취소한 뒤 삭제하세요.")
    if package.all_runs(job_id) and not work_done:
        raise HTTPException(409, "앱은 ChatGPT Work의 실행 상태를 알 수 없습니다. 외부 작업이 모두 끝났는지 확인한 뒤 삭제하세요.")
    with cleanup.exclusive("작업 삭제"):  # 검사와 삭제 사이에 Codex가 시작되지 않게
        if claude_cli.run_status(job_id).get("state") == "running" or codex_runner.is_running(job_id):
            raise HTTPException(409, "AI 작업 실행 중에는 삭제할 수 없습니다. 먼저 작업을 취소하고 종료를 확인하세요.")
        cleanup.safe_delete(media.job_dir(job_id), cleanup.protected_paths(job_id))  # 실패하면 기록도 지우지 않음
        music.release_job(job_id)  # 게시되지 않은 예약·제작 곡은 미사용으로, 게시 이력은 남김
        with db.tx() as c:
            # v0.6.0: 실제 게시물·로컬 폴더 기록은 남기고 작업 연결만 푼다(게시물은 ‘기존 게시물’로 표시됨)
            c.execute("UPDATE blog_posts SET job_id=NULL, part=NULL, link_state='', updated_at=? WHERE job_id=?", (db.now(), job_id))
            c.execute("UPDATE folder_links SET job_id=NULL, updated_at=? WHERE job_id=?", (db.now(), job_id))
            c.execute("DELETE FROM jobs WHERE id=?", (job_id,))
        try:  # v0.9.1 FIX-04: 이 작업이 ‘만들어 둠’으로 차지한 주간 뉴스 주차는 ‘취소’로(같은 주차 다시 만들 수 있게)
            from .production import weekly as _wk
            _wk.release_job(job_id)
        except Exception:  # noqa: BLE001
            pass
    try:
        rd = results_root() / j["uid"]
        kept = str(rd) if rd.exists() and any(rd.iterdir()) else None
    except ValueError:
        kept = None
    return {"deleted": True, "results_kept": kept}


@app.put("/api/jobs/{job_id}/answers")
async def api_answers(job_id: int, request: Request):
    j = _job(job_id)
    body = await request.json()
    answers = {k: str(v) for k, v in (body.get("answers") or {}).items() if isinstance(k, str) and "!" in k and str(v).strip()}
    extra = {**db.jload(j["extra"]), **(body.get("extra") or {})}
    _touch(job_id, answers=db.jdump(answers), extra=db.jdump(extra))
    return {"saved": True, "count": len(answers), "updated_at": db.now()}


@app.put("/api/jobs/{job_id}/autosave")
async def api_autosave(job_id: int, request: Request):
    """편집 중인 원고 자동 저장(비정상 종료 복구용). 새 버전 저장 시 지운다."""
    j = _job(job_id)
    b = await request.json()
    extra = db.jload(j["extra"])
    auto = extra.get("autosave", {})
    part = str(int(b.get("part", 1)))
    if b.get("clear"):
        auto.pop(part, None)
    else:
        auto[part] = {"manuscript": str(b.get("manuscript", ""))[:200000], "memo": str(b.get("memo", ""))[:20000],
                      "base_version": int(b.get("base_version") or 0), "at": db.now()}
    extra["autosave"] = auto
    with db.tx() as c:  # updated_at은 바꾸지 않음(목록 정렬 유지)
        c.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(extra), job_id))
    return {"saved": True}


@app.post("/api/jobs/{job_id}/excel/import")
async def api_excel_import(job_id: int, file: UploadFile = File(...)):
    j = _job(job_id)
    cat = cats.for_job(j)  # v0.9.0: 스펙 작업은 그 버전 질문지
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "in.xlsx"
        p.write_bytes(await file.read())
        try:
            answers, extra_rows, warnings = excel_io.import_answers(cat["questions"], p)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"Excel을 읽을 수 없습니다: {e.__class__.__name__}") from e
    extra = db.jload(j["extra"])
    if extra_rows:
        extra["extra_rows"] = extra_rows
    days = sorted({int(k.split("일차")[0]) for k in answers if k.split("!")[0].endswith("일차") and k.split("일차")[0].isdigit()})
    if days:
        extra["active_days"] = max(days)
    _touch(job_id, answers=db.jdump(answers), extra=db.jdump(extra))
    return {"imported": len(answers), "warnings": warnings}


@app.get("/api/jobs/{job_id}/excel/export")
def api_excel_export(job_id: int):
    j = _job(job_id)
    cat = cats.for_job(j)
    extra = db.jload(j["extra"])
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / f"{cat['name']}_질문지_답변_{job_id}.xlsx"
        excel_io.export_answers(cat["questions"], db.jload(j["answers"]), extra.get("extra_rows", {}), out)
        data = out.read_bytes()
    from urllib.parse import quote
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(out.name)}"})


# ───────────────────────── media
def _media_report(added: list, skipped: list) -> dict:
    renamed = [{"from": a["renamed_from"], "to": a["original_name"]} for a in added if a.get("renamed_from")]
    return {"added": len(added), "skipped": skipped, "renamed": renamed}


@app.post("/api/jobs/{job_id}/media")
async def api_media_upload(job_id: int, files: list[UploadFile] = File(...)):
    """끌어다 놓기·파일 선택 업로드: 작업별 임시 폴더에 사본으로 둔다."""
    _job(job_id)
    added, skipped = [], []
    tmp_dir = media.job_dir(job_id) / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    for f in files:
        name = media.fix_mojibake(Path(f.filename or "file").name)
        tmp = tmp_dir / "upload.bin"
        with open(tmp, "wb") as out:
            while chunk := await f.read(1024 * 1024):
                out.write(chunk)
        try:
            if name.lower().endswith(".zip"):
                r = media.extract_zip(job_id, tmp, Path(name).stem)
                added += r["added"]
                skipped += r["skipped"]
            else:
                added.append(media.register_file(job_id, tmp, name))
        except media.MediaError as e:
            skipped.append({"name": name, "reason": str(e)})
        finally:
            tmp.unlink(missing_ok=True)
    _touch(job_id)
    return _media_report(added, skipped)


def _register_paths(job_id: int, paths: list[str]) -> dict:
    added, skipped = [], []
    for raw in paths:
        p = Path(raw)
        try:
            if p.is_dir():
                for f, rel in media.scan_folder(p):
                    try:
                        added.append(media.register_path(job_id, f, rel))
                    except media.MediaError as e:
                        skipped.append({"name": f.name, "reason": str(e)})
            elif p.suffix.lower() == ".zip":
                r = media.extract_zip(job_id, p, p.stem)  # ZIP 안의 파일은 임시 사본으로
                added += r["added"]
                skipped += r["skipped"]
            else:
                added.append(media.register_path(job_id, p, p.parent.name))
        except media.MediaError as e:
            skipped.append({"name": p.name, "reason": str(e)})
    _touch(job_id)
    return _media_report(added, skipped)


_PICK_LOCK = threading.Lock()
PICK_SCRIPT = r"""
import json, sys, tkinter as tk
from tkinter import filedialog
r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); r.update()
if sys.argv[1] == 'folder':
    p = filedialog.askdirectory(parent=r, title='사진·영상이 있는 폴더 선택 (원본은 복사하지 않습니다)', mustexist=True)
    out = [p] if p else []
else:
    out = list(filedialog.askopenfilenames(parent=r, title='사진·영상 선택 (원본은 복사하지 않습니다)',
        filetypes=[('사진·영상·ZIP', '*.jpg *.jpeg *.png *.webp *.gif *.mp4 *.mov *.m4v *.zip'), ('모든 파일', '*.*')]))
r.destroy()
sys.stdout.write(json.dumps(out, ensure_ascii=False))
"""


@app.post("/api/jobs/{job_id}/media/pick")
async def api_media_pick(job_id: int, request: Request):
    """PC에서 선택: Windows 파일 선택 창을 띄워 원본 경로만 등록한다(복사하지 않음)."""
    _job(job_id)
    mode = (await request.json()).get("mode", "files")
    if not _PICK_LOCK.acquire(blocking=False):
        raise HTTPException(409, "이미 파일 선택 창이 열려 있습니다. 작업 표시줄에서 확인하세요.")
    try:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        import anyio
        r = await anyio.to_thread.run_sync(lambda: subprocess.run(
            [sys.executable, "-c", PICK_SCRIPT, "folder" if mode == "folder" else "files"],
            capture_output=True, text=True, encoding="utf-8", timeout=900, env=env))
        paths = json.loads(r.stdout or "[]")
    except subprocess.TimeoutExpired as e:
        raise HTTPException(408, "파일 선택 시간이 초과되었습니다.") from e
    except json.JSONDecodeError as e:
        raise HTTPException(500, "파일 선택 창을 열 수 없습니다. 끌어다 놓기를 사용하세요.") from e
    finally:
        _PICK_LOCK.release()
    if not paths:
        return {"added": 0, "skipped": [], "renamed": [], "cancelled": True}
    return _register_paths(job_id, paths)


@app.post("/api/jobs/{job_id}/media/paths")
async def api_media_paths(job_id: int, request: Request):
    """경로 직접 등록(파일 선택 창을 쓸 수 없을 때·테스트용). 원본은 복사하지 않는다."""
    _job(job_id)
    paths = [str(p) for p in (await request.json()).get("paths", []) if str(p).strip()]
    return _register_paths(job_id, paths)


@app.patch("/api/media/{mid}")
async def api_media_patch(mid: int, request: Request):
    m = _media(mid)
    body = await request.json()
    fields = {}
    for k in ("thumb_candidate", "excluded", "full_quality"):
        if k in body:
            fields[k] = 1 if body[k] else 0
    if "part" in body:
        fields["part"] = int(body["part"]) if str(body["part"] or "").isdigit() else None
    for k in ("group_name", "note"):
        if k in body:
            fields[k] = str(body[k])[:500]
    clear_same = None
    if "thumb_slot" in body:  # v0.6.0 여러 장 썸네일: 칸 지정(카테고리 썸네일 기준의 칸 이름만 허용)
        slot = str(body.get("thumb_slot") or "").strip()
        if slot:
            j = _job(m["job_id"])
            keys = [x["key"] for x in (cats.get_category(j["category_id"], with_questions=False).get("thumbnail") or {}).get("slots", [])]
            if slot not in keys:
                raise HTTPException(400, "이 카테고리 썸네일에 없는 칸입니다.")
            if m["kind"] != "image":
                raise HTTPException(400, "썸네일 칸에는 사진만 지정할 수 있습니다.")
            tp = body.get("thumb_part", m.get("thumb_part") or m.get("part") or 1)
            tp = int(tp) if str(tp or "").isdigit() and int(tp) >= 1 else 1
            fields.update(thumb_slot=slot, thumb_part=tp, thumb_candidate=1)  # 칸에 넣은 사진은 후보로 표시
            clear_same = (tp, slot)
        else:
            fields.update(thumb_slot="", thumb_part=None)
    if fields.get("thumb_candidate") == 0 and "thumb_slot" not in fields:
        fields.update(thumb_slot="", thumb_part=None)  # 후보에서 빼면 칸 지정도 해제
    if fields:
        with db.tx() as c:
            if clear_same:  # 같은 편·같은 칸에는 사진 한 장만
                c.execute("UPDATE media SET thumb_slot='', thumb_part=NULL WHERE job_id=? AND id!=? AND thumb_part=? AND thumb_slot=?",
                          (m["job_id"], mid, *clear_same))
            c.execute(f"UPDATE media SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?", (*fields.values(), mid))
    _touch(m["job_id"])
    return _media(mid)


@app.post("/api/media/{mid}/use")
async def api_media_use(mid: int, request: Request):
    """v1.0.1 보완 — 파일 이름 용도 결정 {use: all|shorts_only|banned|''(파일 이름 기준으로 되돌림)}. 원본 파일·이름은 바꾸지 않는다."""
    m = _media(mid)
    body = await request.json()
    try:
        r = media_use.decide(m["job_id"], m["original_name"], m["size"], str(body.get("use") or ""))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    _touch(m["job_id"])
    return {"ok": True, **r, "use": media_use.describe(m["original_name"], m["size"], media_use.load(m["job_id"]))}


@app.post("/api/jobs/{job_id}/media/order")
async def api_media_order(job_id: int, request: Request):
    _job(job_id)
    ids = (await request.json()).get("ids", [])
    with db.tx() as c:
        for i, mid in enumerate(ids):
            c.execute("UPDATE media SET sort=? WHERE id=? AND job_id=?", (i + 1, int(mid), job_id))
    return {"ok": True}


@app.delete("/api/media/{mid}")
def api_media_delete(mid: int):
    m = _media(mid)
    media.delete_media(m)
    return {"deleted": True}


@app.get("/api/media/{mid}/file")
def api_media_file(mid: int):
    m = _media(mid)
    p = media.media_path(m)
    if not p.is_file():
        raise HTTPException(404, "원본 파일을 찾을 수 없습니다(이동·삭제되었거나 임시 자료가 정리됨).")
    return FileResponse(p)


@app.get("/api/media/{mid}/preview")
def api_media_preview(mid: int):
    m = _media(mid)
    p = media.previews_dir(m["job_id"]) / f"{mid}.jpg"
    if not p.exists():
        media.make_preview(m["job_id"], mid)
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p)


@app.get("/api/media/{mid}/info")
def api_media_info(mid: int):
    m = _media(mid)
    return {**m, **(media.video_info(media.media_path(m)) if m["kind"] == "video" else {})}


def _gif_note(m: dict, b: dict) -> str:
    return (f"GIF · 원본 영상 {m['original_name']} · {float(b.get('start', 0)):.1f}–{float(b.get('end', 3)):.1f}초 · "
            f"{int(b.get('width', 480))}px · {int(b.get('fps', 12))}fps")


def _link_into(src: Path, d: Path, name: str) -> Path:
    """결과 폴더로 GIF 넣기: 같은 디스크면 하드 링크(추가 용량 없음), 아니면 복사. 원본·다른 작업의 GIF는 그대로."""
    out = _unique_file(d, name)
    try:
        os.link(src, out)
    except OSError:
        shutil.copyfile(src, out)
    return out


def _attach_gif(job_id: int, gif_path: Path, note: str) -> dict:
    """GIF를 작업 자료로 등록(결과 폴더 GIF/ — 임시 정리 대상 아님). 같은 GIF(이름·내용)가 이미 있으면 중복 등록하지 않는다."""
    fp = media.fingerprint(gif_path)
    same = db.q1("SELECT original_name FROM media WHERE job_id=? AND kind='gif' AND fingerprint=?", (job_id, fp))
    if same:  # 이름이 달라도 내용이 같으면 같은 GIF(같은 GIF를 두 번 넣지 않음)
        raise HTTPException(409, f"이 작업에 이미 같은 GIF가 있습니다: {same['original_name']}")
    final = _link_into(gif_path, media.results_dir(job_id) / "GIF", gif_path.name)
    try:
        rec = media.register_path(job_id, final, rel_path="GIF")
    except media.DuplicateMedia as e:
        final.unlink(missing_ok=True)  # 방금 만든 링크만 지운다(먼저 등록된 GIF는 그대로)
        raise HTTPException(409, f"이 작업에 이미 같은 GIF가 있습니다: {gif_path.name}") from e
    with db.tx() as c:
        c.execute("UPDATE media SET source='gif', note=? WHERE id=?", (note[:500], rec["id"]))
    return _media(rec["id"])


@app.post("/api/media/{mid}/gif")
async def api_media_gif(mid: int, request: Request):
    """영상 → GIF. 원본 영상은 그대로 둔다.
    target: job(현재 작업에 추가, 기본) / other(다른 작업 target_job에 추가) / file(작업 자료로 넣지 않고 별도 파일로만 저장)"""
    m = _media(mid)
    if m["kind"] != "video":
        raise HTTPException(400, "영상 파일만 GIF로 만들 수 있습니다.")
    b = await request.json()
    target = b.get("target") or "job"
    if target not in ("job", "other", "file"):
        raise HTTPException(400, "저장 위치가 올바르지 않습니다.")
    tjob = int(b.get("target_job") or 0) if target == "other" else m["job_id"]
    if target == "other":
        _job(tjob)
    tmp_out = media.job_dir(m["job_id"]) / "tmp" / "gif"
    base = media.safe_name(str(b.get("name") or "").strip()) or m["original_name"]
    out = gif.make_gif(media.media_path(m), tmp_out, base, float(b.get("start", 0)), float(b.get("end", 3)),
                       int(b.get("width", 480)), int(b.get("fps", 12)), int(b.get("colors", 128)))
    note = _gif_note(m, b)
    try:
        if target == "file":
            final = _unique_file(media.results_dir(m["job_id"]) / "GIF" / "별도저장", out.name)
            shutil.copyfile(out, final)
            return {"target": "file", "path": str(final), "name": final.name, "size": final.stat().st_size, "note": note}
        rec = _attach_gif(tjob, out, note)
        return {**rec, "target": target, "job_id": tjob}
    finally:
        out.unlink(missing_ok=True)  # 임시 변환 파일(결과 폴더의 GIF는 링크·복사본이라 그대로)


@app.post("/api/media/{mid}/copy-to")
async def api_media_copy_to(mid: int, request: Request):
    """만든 GIF를 다른 작업에도 넣기(하드 링크·복사). 원래 작업의 GIF는 그대로."""
    m = _media(mid)
    if m["kind"] != "gif":
        raise HTTPException(400, "GIF만 다른 작업으로 넣을 수 있습니다.")
    tjob = int((await request.json()).get("job_id") or 0)
    _job(tjob)
    if tjob == m["job_id"]:
        raise HTTPException(400, "같은 작업입니다.")
    p = media.media_path(m)
    if not p.is_file():
        raise HTTPException(404, "GIF 파일을 찾을 수 없습니다.")
    return _attach_gif(tjob, p, m["note"] or "GIF")


@app.post("/api/media/{mid}/rename")
async def api_media_rename(mid: int, request: Request):
    """GIF 이름 바꾸기(이 작업 결과 폴더의 파일만). 원고가 이미 이 이름을 쓰고 있으면 깨지지 않도록 막는다."""
    m = _media(mid)
    if m["kind"] != "gif" or m["source"] != "gif":
        raise HTTPException(400, "앱에서 만든 GIF만 이름을 바꿀 수 있습니다(원본 사진·영상 이름은 바꾸지 않음).")
    new = media.safe_name(str((await request.json()).get("name") or "").strip())
    if not new or new.lower() == ".gif":
        raise HTTPException(400, "새 이름을 입력하세요.")
    if not new.lower().endswith(".gif"):
        new += ".gif"
    if any(new.lower() == x["original_name"].lower()
           for x in db.q("SELECT original_name FROM media WHERE job_id=? AND id!=?", (m["job_id"], mid))):
        raise HTTPException(409, "이 작업에 같은 이름의 파일이 있습니다.")
    used = [d["part"] for d in _latest_drafts(m["job_id"]) if m["original_name"] in package.referenced_media(d["manuscript"])]
    if used:
        raise HTTPException(409, f"{', '.join(str(x) + '편' for x in used)} 원고가 이 GIF 이름을 쓰고 있습니다. 원고의 [사진: …] 표시를 먼저 고치세요.")
    p = media.media_path(m)
    gd = media.results_dir(m["job_id"]) / "GIF"
    if not p.is_file() or not is_within(p, gd):
        raise HTTPException(400, "이 작업 결과 폴더의 GIF만 이름을 바꿀 수 있습니다.")
    dest = _unique_file(p.parent, new)
    os.replace(p, dest)  # 다른 작업에 넣은 GIF(하드 링크)는 각자 이름 그대로
    with db.tx() as c:
        c.execute("UPDATE media SET original_name=?, src_path=? WHERE id=?", (dest.name, str(dest), mid))
    _touch(m["job_id"])
    return _media(mid)


@app.get("/api/gifs")
def api_gifs():
    """GIF 목록(모든 작업): 이름·크기·작업·원본 영상 정보"""
    rows = db.q("SELECT m.*, j.title AS job_title FROM media m JOIN jobs j ON j.id=m.job_id WHERE m.kind='gif' ORDER BY m.id DESC")
    for r in rows:
        r["available"] = media.available(r)
        r["fingerprint"] = ""
    return rows


# ───────────────────────── production (제작 자료 폴더)
@app.post("/api/jobs/{job_id}/package")
async def api_package(job_id: int, request: Request):
    j = _job(job_id)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    codex_runner.check_guard()
    if claude_cli.run_status(job_id).get("state") == "running" or codex_runner.is_running(job_id):
        raise HTTPException(409, "AI 작업 실행 중에는 새 회차를 만들 수 없습니다.")
    with cleanup.exclusive("제작 자료 만들기"):  # 정리·삭제와 겹치지 않게
        info = package.build_package(j, body.get("mode"))
    if j["status"] == "draft":
        _touch(job_id, status="packaged")
    return info


@app.get("/api/jobs/{job_id}/package")
def api_package_state(job_id: int):
    """현재 회차 상태(새 회차를 만들지 않음)"""
    j = _job(job_id)
    st = db.jload(j["gen_state"])
    d = package.folder(job_id)
    if not st.get("run") or not (package.run_dir(job_id, st["run"]) / package.START_FILE).exists():
        return {"exists": False}
    return {"exists": True, "dir": str(d), "run_dir": str(package.run_dir(job_id, st["run"])), "run": st["run"], "kind": st.get("kind"), "mode": st.get("mode"),
            "part": st.get("part"), "scope": st.get("scope"),
            "instruction": package.instruction(st.get("mode", "work"), st["run"], st.get("kind", "initial")),
            "built_at": st.get("built_at")}


@app.get("/api/jobs/{job_id}/package/combined", response_class=PlainTextResponse)
def api_package_combined(job_id: int):
    st = db.jload(_job(job_id)["gen_state"])
    p = package.run_dir(job_id, st.get("run") or "_none") / "자료" / "외부AI_전체프롬프트.txt"
    if not p.exists():
        raise HTTPException(404, "먼저 제작 자료를 준비해주세요.")
    return p.read_text(encoding="utf-8")


@app.post("/api/jobs/{job_id}/open-folder")
async def api_open_folder(job_id: int, request: Request):
    j = _job(job_id)
    which = (await request.json()).get("which", "work")
    st = db.jload(j["gen_state"])
    rd = package.run_dir(job_id, st["run"]) if st.get("run") else package.folder(job_id) / "_none"
    targets = {
        "work": package.folder(job_id),
        "run": rd / "결과",
        "photos": rd / "사진",
        "results": media.results_dir(job_id),
    }
    d = targets.get(which, targets["work"])
    if which in ("work", "run", "photos") and not d.exists():
        raise HTTPException(404, "아직 제작 자료가 없습니다. 먼저 제작 자료를 준비하세요.")
    d.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(d))  # noqa: S606 — 로컬 탐색기 열기
    return {"dir": str(d)}


@app.get("/api/jobs/{job_id}/results/scan")
def api_results_scan(job_id: int):
    return package.scan_results(_job(job_id))


@app.get("/api/jobs/{job_id}/production")
def api_production_info(job_id: int):
    """v0.9.0: 작업의 제작 기준(고정 버전)과 편별 승인 디자인 HTML 상태"""
    from .production import flow as _pflow
    j = _job(job_id)
    spec = _job_spec(j)
    if not spec:
        return {"spec": None, "parts": []}
    parts = []
    for d in _latest_drafts(job_id):
        r = _pflow.approved_html(j, d["part"], d["manuscript"])
        parts.append({"part": d["part"], "state": r["state"], "message": r.get("message"), "text": bool(r.get("text"))})
    return {"spec": {"id": spec.spec_id, "label": spec.label, "category": spec.category, "version": spec.version}, "parts": parts}


@app.get("/api/jobs/{job_id}/production/html")
def api_production_html(job_id: int, part: int = 1, format: str = "html"):
    """v0.9.0: 승인 디자인 HTML(A 방식 복사 화면) — 최신 원고가 구조화 원고에서 만든 그대로일 때만. format=txt 는 TXT 백업"""
    from .production import flow as _pflow
    j = _job(job_id)
    d = next((x for x in _latest_drafts(job_id) if x["part"] == part), None)
    if not d:
        raise HTTPException(404, f"{part}편 원고가 없습니다.")
    r = _pflow.approved_html(j, part, d["manuscript"])
    if r["state"] != "ok":
        raise HTTPException(409, r.get("message") or "승인 디자인 HTML 을 만들 수 없습니다.")
    if format == "txt":
        if not r.get("text"):
            raise HTTPException(404, "이 카테고리의 승인 디자인은 TXT 백업을 따로 만들지 않습니다(게시용 원고의 TXT 저장을 쓰세요).")
        from urllib.parse import quote
        fn = quote(f"본문_{part}편.txt")
        return Response(r["text"] or "", media_type="text/plain; charset=utf-8",
                        headers={"Cache-Control": "no-store", "Content-Disposition": f"attachment; filename*=UTF-8''{fn}"})
    return Response(r["html"], media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})


@app.get("/api/jobs/{job_id}/results/file")
def api_results_file(job_id: int, name: str):
    try:
        return FileResponse(package.result_file_path(_job(job_id), name))
    except FileNotFoundError as e:
        raise HTTPException(404, "파일이 없습니다.") from e


def _import_posts(j: dict, text: str, source: str, posts: list[dict] | None = None) -> dict:
    """posts 를 주면(v0.9.4 편별 가져오기) 그 편만 새 버전으로 저장한다."""
    posts = package.parse_result(text) if posts is None else posts
    if not posts:
        raise HTTPException(400, "가져올 원고가 없습니다.")
    bad = [p.get("bad_marker") or f"<<<POST {p['part']}>>>" for p in posts if p.get("part") is None or p["part"] < 1]
    if bad:  # 잘못된 편 표식·번호(0·음수·숫자 아님)는 조용히 넘기지 않고 아무것도 저장하지 않는다
        raise HTTPException(400, "잘못된 편 표식·번호가 있어 원고를 가져오지 않았습니다: " + ", ".join(bad[:5])
                            + ". 결과 파일에서 <<<POST 1>>>처럼 1 이상의 번호로 고친 뒤 다시 가져오세요.")
    created = []
    with db.tx() as c:
        for p in posts:
            v = c.execute("SELECT COALESCE(MAX(version),0)+1 FROM drafts WHERE job_id=? AND part=?", (j["id"], p["part"])).fetchone()[0]
            c.execute("INSERT INTO drafts(job_id, part, version, source, manuscript, memo, thumb_text, created_at) VALUES(?,?,?,?,?,?,?,?)",
                      (j["id"], p["part"], v, source, p["manuscript"], p["memo"], db.jdump(p["thumb"]), db.now()))
            created.append({"part": p["part"], "version": v, "unstructured": p.get("unstructured", False)})
    _touch(j["id"], status="generated" if j["status"] != "done" else "done")
    try:
        music.mark_produced(j["id"])  # 예약 곡 → 원고 제작 완료, 원고의 추천곡을 사용 이력에 연결
    except Exception:  # noqa: BLE001
        pass
    return {"created": created, "reviews": {p["part"]: _review(j, p["manuscript"], p["part"]) for p in posts}}


def _save_thumbnail(job_id: int, part: int, data: bytes, ext: str, source: str, params: str = "{}", name: str = "") -> dict:
    d = media.results_dir(job_id) / f"{part}편" / "썸네일"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = _unique_file(d, f"썸네일_{part}편_{source}_{stamp}{ext}")
    out.write_bytes(data)
    from .production import lettering  # v0.9.0 TH-01: 여행 썸네일은 ‘레터링 확인 필요’로 저장
    params = lettering.initial_params(_job(job_id), params)
    with db.tx() as c:
        cur = c.execute("INSERT INTO thumbnails(job_id, part, params, file, source, name, created_at) VALUES(?,?,?,?,?,?,?)",
                        (job_id, part, params, str(out), source, name, db.now()))
    _touch(job_id)
    return {"id": cur.lastrowid, "part": part, "size": len(data), "file": str(out), "source": source}


def _save_result_image(job_id: int, part: int, data: bytes, name: str, source: str) -> dict:
    out = _unique_file(media.results_dir(job_id) / f"{part}편" / "이미지", name)
    out.write_bytes(data)
    with db.tx() as c:
        cur = c.execute("INSERT INTO result_files(job_id, part, kind, name, path, source, created_at) VALUES(?,?,?,?,?,?,?)",
                        (job_id, part, "image", name, str(out), source, db.now()))
    return {"id": cur.lastrowid, "name": name, "path": str(out)}


IMG_SIG = {b"\x89PNG": ".png", b"\xff\xd8\xff": ".jpg", b"RIFF": ".webp"}


def _image_ext(data: bytes) -> str:
    for sig, ext in IMG_SIG.items():
        if data.startswith(sig):
            if ext == ".webp" and data[8:12] != b"WEBP":
                continue
            return ext
    raise HTTPException(400, "PNG·JPG·WEBP 이미지만 가져올 수 있습니다.")


def _revision_check(st: dict, kind: str, parts: list[int]) -> str | None:
    """수정 요청 회차에서 요청하지 않은 편·범위의 결과인지"""
    if st.get("kind") != "revision":
        return None
    rp, scope = st.get("part"), st.get("scope")
    if kind == "manuscript":
        if scope == "thumbnail":
            return f"이번 회차는 {rp}편 썸네일만 수정 요청했는데 원고가 들어 있습니다."
        other = [p for p in parts if p != rp]
        if other:
            return f"이번 회차는 {rp}편만 수정 요청했는데 {', '.join(f'{p}편' for p in other)} 원고가 들어 있습니다."
    if kind == "thumbnail":
        if scope == "manuscript":
            return f"이번 회차는 {rp}편 원고만 수정 요청했는데 썸네일이 들어 있습니다."
        if parts and parts[0] != rp:
            return f"이번 회차는 {rp}편 썸네일 수정 요청인데 {parts[0]}편으로 가져오려고 합니다."
    if kind == "image":  # 본문 이미지: 썸네일·원고 수정 회차에서는 요청 범위 밖, 다른 편 이미지도 범위 밖
        if scope in ("thumbnail", "manuscript"):
            return f"이번 회차는 {rp}편 {'썸네일' if scope == 'thumbnail' else '원고'}만 수정 요청했는데 본문 이미지가 들어 있습니다."
        if parts and parts[0] != rp:
            return f"이번 회차는 {rp}편 수정 요청인데 {parts[0]}편 이미지가 들어 있습니다."
    return None


@app.post("/api/jobs/{job_id}/results/import")
async def api_results_import(job_id: int, request: Request):
    """현재 회차 결과 폴더의 파일을 가져온다. items=[{name, action: manuscript|thumbnail|image|skip, part}]
    force=true 는 사용자가 경고(회차 표식·편 번호·이미 가져옴)를 확인한 경우에만 보낸다."""
    b = await request.json()
    _block_if_unconfirmed(job_id)
    return import_items(_job(job_id), b.get("items", []), bool(b.get("force")))


def _block_if_unconfirmed(job_id: int) -> None:
    """Codex 프로세스 종료를 확인하지 못한 동안에는 결과 폴더 파일을 가져오지 않는다(아직 바뀌는 중일 수 있음)."""
    if codex_runner.run_status(job_id).get("blocked"):
        raise HTTPException(409, "Codex 프로세스 종료를 확인하지 못해 결과 폴더의 파일을 가져올 수 없습니다. ‘종료 다시 확인’으로 종료를 확인한 뒤 가져오세요.")


def _post_plan(j: dict, run: str, posts: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    """v0.9.4 편별 가져오기 판단(사용자가 고친 원고 보호). 반환: (가져올 편, 같은 원고라 건너뛸 편, 이 회차에서 이미 가져온 편).
    - 같은 원고(해시 같음)가 그 편의 원고 버전 중에 이미 있으면 새 버전을 만들지 않는다.
    - 같은 회차에서 이미 가져온 편은(이후 사용자가 직접 고쳤을 수 있으므로) 다시 가져오지 않는다 — 결과 파일이 다시 만들어져
      (예: 실패했던 다른 편이 복구됨) 파일 해시가 바뀌어도 그 편은 그대로. 편별 기록이 없던 이전 가져오기는 그 회차에 원고 파일을
      가져온 적이 있고 그 편 원고가 있으면 이미 가져온 것으로 본다(덮어쓰지 않는 쪽)."""
    extra = db.jload(j.get("extra") or "{}")
    rec = ((extra.get("imported_posts") or {}).get(run) or {})
    legacy = not rec and any(n == package.RESULT_FILE or n.endswith(".md") for n in ((extra.get("imported") or {}).get(run) or {}))
    todo, same, already = [], [], []
    for p in posts:
        part = p.get("part")
        if part is None or part < 1:
            todo.append(p)  # 잘못된 편 번호는 _import_posts 가 거부
            continue
        h = review.manuscript_hash(p["manuscript"])
        rows = db.q("SELECT version, manuscript FROM drafts WHERE job_id=? AND part=? ORDER BY version", (j["id"], part))
        latest = rows[-1]["version"] if rows else None
        hit = next((r["version"] for r in rows if review.manuscript_hash(r["manuscript"]) == h), None)
        prev = rec.get(str(part))
        info = {"part": part, "hash": h, "latest_version": latest, "post": p}  # post: 수동 ‘그래도 가져오기’ 때만 사용
        if hit is not None:
            same.append(info | {"same_version": hit, "reason": f"{part}편: 같은 원고가 이미 있습니다(v{hit}) — 새 버전을 만들지 않음"})
        elif prev or (legacy and rows):
            edited = bool(prev) and latest is not None and latest != prev.get("version")
            already.append(info | {"imported_version": (prev or {}).get("version"),
                                   "reason": f"{part}편: 이 회차에서 이미 가져온 편입니다" + (f"(이후 직접 고친 v{latest} 보존)" if edited else "")
                                   + " — 다시 가져오지 않음"})
        else:
            todo.append(p)
    return todo, same, already


def _record_posts(job_id: int, run: str, created: list[dict], posts: list[dict]) -> None:
    """이 회차에서 가져온 편·원고 해시·버전 기록(편별 가져오기 판단용)."""
    by = {p["part"]: p for p in posts}
    j = db.q1("SELECT extra FROM jobs WHERE id=?", (job_id,))
    extra = db.jload(j["extra"])
    rec = extra.setdefault("imported_posts", {}).setdefault(run, {})
    for c in created:
        p = by.get(c["part"])
        if p:
            rec[str(c["part"])] = {"hash": review.manuscript_hash(p["manuscript"]), "version": c["version"], "at": db.now()}
    with db.tx() as cx:
        cx.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(extra), job_id))


def import_items(j: dict, req_items: list, force: bool = False, auto: bool = False) -> dict:
    """auto=True(Codex 자동 가져오기·결과 다시 검수): 이 회차에서 이미 가져온 편은 확인 없이 건너뛰고 나머지 편만 가져온다.
    수동 가져오기에서 이미 가져온 편과 내용이 다른 편이 있으면 409(‘그래도 가져오기’ = force 일 때만 새 버전)."""
    job_id = j["id"]
    if db.jload(j["gen_state"]).get("kind") == "revise":
        raise HTTPException(400, "이 회차는 프로그램 내부 수정 요청입니다. 결과 화면의 ‘수정 요청’에서 결과를 확인하고 승인한 항목만 반영하세요.")
    b = {"items": req_items, "force": force}
    st = db.jload(j["gen_state"])
    run = st.get("run")
    scan = {f["name"]: f for f in package.scan_results(j)["files"]}
    items = [it for it in b.get("items", []) if it.get("action", "skip") != "skip" and it.get("name") in scan]
    items.sort(key=lambda x: x.get("action") == "manuscript")  # 이미지 먼저 등록 → 원고 검수에 반영
    if not items:
        raise HTTPException(400, "가져올 파일을 선택하세요.")
    cand = [it["name"] for it in items if scan[it["name"]].get("candidate")]
    if cand:  # v0.6.5: 기준 미충족 후보는 일반 가져오기로 넣지 않는다(‘그래도 가져오기’로도 불가) — 썸네일 탭에서 사유를 보고 확인 후 고름
        raise HTTPException(400, "썸네일 후보(결과/후보/)는 여기서 가져올 수 없습니다: " + ", ".join(cand)
                            + " — ‘결과·검수 → 썸네일’에서 기준 미충족 사유를 확인하고 직접 고르세요.")
    # 저장하기 전에 모두 확인(일부만 가져와지는 일 방지)
    problems = []
    plans = {}  # v0.9.4 원고 파일별 편 판단(이미 가져온 편·같은 원고는 다시 가져오지 않음)
    for it in items:
        f = scan[it["name"]]
        if f["imported"]:
            problems.append(f"{f['name']}은(는) 이미 가져온 결과와 같습니다.")
        if it["action"] == "manuscript":
            text = package.result_file_path(j, it["name"]).read_text(encoding="utf-8", errors="replace")
            posts = package.parse_result(text)
            todo, same, already = _post_plan(j, run, posts)
            plans[it["name"]] = (text, posts, todo, same, already)
            if already and not auto:
                problems.append(" / ".join(a["reason"].replace(" — 다시 가져오지 않음", "") for a in already)
                                + ". 다시 가져오면 그 편은 결과 파일 원고가 새 최신 버전이 됩니다(이전 버전은 보존)")
        if it["action"] == "manuscript" and not f.get("run_ok"):
            problems.append(f"{f['name']}의 회차 표식({f.get('run_found') or '없음'})이 현재 회차({run})와 다릅니다. 이전 결과일 수 있습니다.")
        kind = "manuscript" if it["action"] == "manuscript" else it["action"]
        parts = f.get("posts", []) if kind == "manuscript" else [int(it.get("part") or f.get("part") or 1)]
        msg = _revision_check(st, kind, parts) if kind in ("manuscript", "thumbnail", "image") else None
        if msg:
            problems.append(msg)
    if problems and not b.get("force"):
        raise HTTPException(409, " / ".join(problems) + " 내용을 확인한 뒤 ‘그래도 가져오기’를 누르세요.")
    out = {"manuscripts": None, "thumbnails": [], "images": []}
    sigs = {}
    source = st.get("mode") or "work"
    for it in items:
        name, action = it["name"], it["action"]
        f = scan[name]
        path = package.result_file_path(j, name)
        part = int(it.get("part") or f.get("part") or 1)
        if action == "manuscript":
            text, posts, todo, same, already = plans[name]
            # 같은 원고·이미 가져온 편은 사용자가 수동으로 ‘그래도 가져오기’(force)를 눌렀을 때만 새 버전으로(이전 버전 보존).
            # 자동 가져오기·결과 다시 검수(auto)는 force 여부와 관계없이 그 편을 건드리지 않는다.
            explicit = force and not auto
            use = sorted(todo + ([x["post"] for x in same + already] if explicit else []), key=lambda x: x.get("part") or 0)
            out["skipped_posts"] = [] if explicit else [x["reason"] for x in same + already]
            if use or not posts:
                out["manuscripts"] = _import_posts(j, text, source, posts=use if posts else None)
                _record_posts(job_id, run, out["manuscripts"]["created"], use)
            else:
                out["manuscripts"] = {"created": [], "reviews": {}}
            try:  # v0.9.0 제작 기준 작업: 가져온 편의 구조화 원고를 최종 결과 폴더에 보관(승인 디자인 HTML 용) — 이번에 가져온 편만
                from .production import flow as _pflow
                _pflow.remember(j, run, use)
            except Exception:  # noqa: BLE001 — 보관 실패는 원고 가져오기를 막지 않음(승인 HTML 화면에 ‘없음’으로 표시)
                pass
            if st.get("kind") == "revision" and st.get("scope") in ("manuscript", "both"):
                # 원고 부분 수정: 수정 전과 비교해 요청 범위 밖 변경을 검수할 수 있게 한다(새 버전으로 저장, 이전 버전 보존)
                post = next((x for x in package.parse_result(text) if x["part"] == st.get("part")), None)
                if post:
                    out["scope_review"] = package.revision_diff(job_id, run, st["part"], post["manuscript"], st.get("selection", ""))
        elif action in ("thumbnail", "image"):
            data = path.read_bytes()
            ext = _image_ext(data)
            if action == "thumbnail":
                out["thumbnails"].append(_save_thumbnail(job_id, part, data, ext, source, name=name))
            else:
                out["images"].append(_save_result_image(job_id, part, data, Path(name).name, source))
        sigs[name] = package.file_sig(path)
    package.mark_imported(job_id, run, sigs)
    return out | {"imported": list(sigs)}


@app.post("/api/jobs/{job_id}/results/upload")
async def api_results_upload(job_id: int, action: str = Form(...), part: int = Form(1), file: UploadFile = File(...)):
    """다른 위치에 저장된 결과(대화창에서 내려받은 썸네일·이미지·원고 파일) 가져오기"""
    j = _job(job_id)
    data = await file.read()
    name = media.safe_name(media.fix_mojibake(Path(file.filename or "result").name))
    source = (j.get("mode") or "work") + "_upload"
    if action == "manuscript":
        return {"manuscripts": _import_posts(j, data.decode("utf-8-sig", errors="replace"), source)}
    import hashlib
    h = hashlib.sha1(data).hexdigest()
    if action == "thumbnail":
        ext = _image_ext(data)
        for t in db.q("SELECT file FROM thumbnails WHERE job_id=? AND part=?", (job_id, part)):
            if Path(t["file"]).is_file() and package.file_sig(Path(t["file"])) == h:
                raise HTTPException(409, f"{part}편에 같은 썸네일이 이미 있습니다. 이전 썸네일 목록에서 ‘이걸로 사용’을 누르세요.")
        return {"thumbnails": [_save_thumbnail(job_id, part, data, ext, source, name=name)]}
    if action == "image":
        _image_ext(data)
        for r in _result_files(job_id):
            if r["part"] == part and r["exists"] and package.file_sig(Path(r["path"])) == h:
                raise HTTPException(409, f"같은 이미지가 이미 있습니다: {r['name']}")
        return {"images": [_save_result_image(job_id, part, data, name, source)]}
    raise HTTPException(400, "알 수 없는 가져오기 종류입니다.")


@app.post("/api/jobs/{job_id}/import-result")
async def api_import_result(job_id: int, request: Request):
    """붙여 넣은 결과 가져오기(외부 AI 수동 방식). 비어 있으면 현재 회차 result.md."""
    j = _job(job_id)
    body = await request.json()
    text = body.get("text") or ""
    source = body.get("source") or "manual"
    st = db.jload(j["gen_state"])
    sig = None
    if not text.strip():
        _block_if_unconfirmed(job_id)
        scan = package.scan_results(j)
        f = next((x for x in scan["files"] if x["kind"] == "manuscript"), None)
        if not f:
            raise HTTPException(404, "현재 회차 결과 폴더에 result.md가 아직 없습니다.")
        if f["imported"] and not body.get("force"):
            raise HTTPException(409, "이미 가져온 result.md와 같습니다.")
        if not f["run_ok"] and not body.get("force"):
            raise HTTPException(409, "result.md의 회차 표식이 현재 회차와 다릅니다. 이전 결과일 수 있습니다.")
        path = package.result_file_path(j, f["name"])
        text = path.read_text(encoding="utf-8")
        source = body.get("source") or (j.get("mode") or "package")
        sig = (f["name"], package.file_sig(path))
    posts = package.parse_result(text)
    msg = _revision_check(st, "manuscript", [p["part"] for p in posts]) if posts else None
    if msg and not body.get("force"):
        raise HTTPException(409, msg + " 내용을 확인한 뒤 ‘그래도 가져오기’를 누르세요.")
    # 같은 원고를 다시 붙여 넣으면 새 버전을 만들지 않는다
    latest = {d["part"]: d for d in _latest_drafts(job_id)}
    if posts and all(p["part"] in latest and latest[p["part"]]["manuscript"] == p["manuscript"]
                     and latest[p["part"]]["memo"] == p["memo"] for p in posts):
        raise HTTPException(409, "가져오려는 원고가 현재 최신 버전과 같습니다(새 버전을 만들지 않았습니다).")
    out = _import_posts(j, text, source)
    if sig:
        package.mark_imported(job_id, st["run"], {sig[0]: sig[1]})
    return out


@app.post("/api/jobs/{job_id}/revision")
async def api_revision(job_id: int, request: Request):
    j = _job(job_id)
    b = await request.json()
    req_text = (b.get("request") or "").strip()
    if not req_text:
        raise HTTPException(400, "수정 요청 내용을 적어주세요.")
    part = int(b.get("part", 1))
    scope = b.get("scope", "manuscript")
    thumb = _latest_thumbs(job_id).get(part)
    codex_runner.check_guard()
    if claude_cli.run_status(job_id).get("state") == "running" or codex_runner.is_running(job_id):
        raise HTTPException(409, "AI 작업 실행 중에는 새 회차를 만들 수 없습니다.")
    return package.build_revision(j, part, b.get("manuscript", ""), b.get("memo", ""), req_text, scope,
                                  b.get("selection", ""), thumb["file"] if thumb else None, b.get("mode"))


@app.get("/api/ai/status")
def api_ai_status():
    return claude_cli.status()


@app.post("/api/jobs/{job_id}/generate-cli")
def api_generate_cli(job_id: int):
    j = _job(job_id)
    if not claude_cli.status()["ready"]:
        raise HTTPException(400, "CLI 자동 실행이 꺼져 있거나 조건이 충족되지 않았습니다.")
    st = db.jload(j["gen_state"])
    if st.get("mode") != "claude" or not st.get("run") or st.get("state") == "imported":
        info = package.build_package(j, "claude")
        run, instr = info["run"], info["instruction"]
    else:
        run, instr = st["run"], package.instruction("claude", st["run"], st.get("kind", "initial"))
    try:
        return claude_cli.start(job_id, package.folder(job_id), package.run_dir(job_id, run) / "결과" / package.RESULT_FILE,
                                instr + ". 다른 파일은 수정하지 마.")
    except RuntimeError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/jobs/{job_id}/generate-cli")
def api_generate_cli_status(job_id: int):
    return claude_cli.run_status(job_id)


@app.post("/api/jobs/{job_id}/generate-cli/cancel")
def api_generate_cli_cancel(job_id: int):
    return claude_cli.cancel(job_id)


# ───────────────────────── drafts & review
@app.get("/api/jobs/{job_id}/drafts")
def api_drafts(job_id: int, part: int = 1):
    _job(job_id)
    return db.q("SELECT id, part, version, source, created_at, length(manuscript) chars FROM drafts WHERE job_id=? AND part=? ORDER BY version DESC",
                (job_id, part))


@app.get("/api/drafts/{did}")
def api_draft(did: int):
    d = db.q1("SELECT * FROM drafts WHERE id=?", (did,))
    if not d:
        raise HTTPException(404)
    d["thumb_text"] = db.jload(d["thumb_text"])
    return d


@app.post("/api/jobs/{job_id}/drafts")
async def api_draft_save(job_id: int, request: Request):
    """원고는 덮어쓰지 않고 항상 새 버전으로 저장한다."""
    j = _job(job_id)
    b = await request.json()
    part = int(b.get("part", 1))
    with db.tx() as c:
        v = c.execute("SELECT COALESCE(MAX(version),0)+1 FROM drafts WHERE job_id=? AND part=?", (job_id, part)).fetchone()[0]
        c.execute("INSERT INTO drafts(job_id, part, version, source, manuscript, memo, thumb_text, created_at) VALUES(?,?,?,?,?,?,?,?)",
                  (job_id, part, v, b.get("source") or "edit", b.get("manuscript", ""), b.get("memo", ""),
                   db.jdump(b.get("thumb_text") or {}), db.now()))
    extra = db.jload(_job(job_id)["extra"])
    if str(part) in extra.get("autosave", {}):
        extra["autosave"].pop(str(part))
    fields = {"extra": db.jdump(extra)}
    if j["status"] in ("draft", "packaged"):
        fields["status"] = "generated"
    _touch(job_id, **fields)
    try:
        music.mark_produced(job_id)  # v0.4.1: 원고를 고칠 때마다 추천곡 사용 이력을 실제 원고 곡에 맞춘다
    except Exception:  # noqa: BLE001 — 음악 기록 문제로 원고 저장이 막히지 않게
        pass
    return {"part": part, "version": v, "review": _review(j, b.get("manuscript", ""), part)}


@app.post("/api/jobs/{job_id}/review")
async def api_review(job_id: int, request: Request):
    j = _job(job_id)
    b = await request.json()
    text = b.get("manuscript")
    if text is None:
        d = next((d for d in _latest_drafts(job_id) if d["part"] == int(b.get("part", 1))), None)
        text = d["manuscript"] if d else ""
    return _review(j, text, int(b.get("part", 1)))


# ───────────────────────── v0.9.1 FIX-02 본문 대표사진·대표 GIF 선택(썸네일 선택과 별개)
@app.get("/api/jobs/{job_id}/hero")
def api_hero_status(job_id: int):
    _job(job_id)
    try:
        return hero.status(job_id)
    except hero.HeroError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/jobs/{job_id}/hero/preview")
def api_hero_preview(job_id: int, media_id: int, ratio: str = "original", cx: float = 0.5, cy: float = 0.5):
    """자르기 미리보기(저장하지 않음 · 원본 불변)"""
    _job(job_id)
    try:
        return Response(hero.preview(job_id, media_id, ratio, cx, cy), media_type="image/jpeg",
                        headers={"Cache-Control": "no-store"})
    except hero.HeroError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/jobs/{job_id}/hero")
async def api_hero_choose(job_id: int, request: Request):
    _job(job_id)
    b = await request.json()
    try:
        rec = hero.choose(job_id, int(b.get("part", 1)), int(b["media_id"]), b.get("ratio") or "original",
                          b.get("cx", 0.5), b.get("cy", 0.5))
    except (KeyError, TypeError, ValueError) as e:
        if isinstance(e, hero.HeroError):
            raise HTTPException(409 if "제작 중" in str(e) else 400, str(e)) from e
        raise HTTPException(400, "대표사진 선택 값이 올바르지 않습니다.") from e
    return {"pick": rec, "status": hero.status(job_id)}


@app.post("/api/jobs/{job_id}/hero/apply")
async def api_hero_apply(job_id: int, request: Request):
    """고른 대표사진을 최신 원고 첫 사진에 반영한 새 버전(이전 버전은 그대로)"""
    j = _job(job_id)
    b = await request.json()
    part = int(b.get("part", 1))
    with cleanup.exclusive():
        try:
            out = hero.apply(job_id, part)
        except hero.HeroError as e:
            raise HTTPException(409, str(e)) from e
    if out.get("mode") != "same":
        _touch(job_id, status="generated" if j["status"] in ("draft", "packaged") else j["status"])
    d = next((d for d in _latest_drafts(job_id) if d["part"] == part), None)
    return out | {"review": _review(_job(job_id), d["manuscript"], part) if d else None}


# ───────────────────────── v0.9.1 FIX-01 공부일지 주제 추천·선택(제작과 분리된 단계)
def _topic_call(fn, *a):
    try:
        return fn(*a)
    except _topics.TopicError as e:
        raise HTTPException(e.status, str(e)) from e


@app.get("/api/jobs/{job_id}/topic")
def api_topic_status(job_id: int):
    _job(job_id)
    return _topic_call(_topics.status, job_id)


@app.post("/api/jobs/{job_id}/topic/sources")
async def api_topic_sources(job_id: int, request: Request):
    """학습 자료 경로 등록(읽기 전용 — 복사하지 않음)"""
    _job(job_id)
    paths = [str(p) for p in (await request.json()).get("paths", []) if str(p).strip()]
    return _topic_call(_topics.add_sources, job_id, paths)


@app.post("/api/jobs/{job_id}/topic/sources/pick")
async def api_topic_sources_pick(job_id: int, request: Request):
    """PC에서 폴더·파일 고르기(경로만 등록)"""
    _job(job_id)
    mode = (await request.json()).get("mode", "folder")
    if not _PICK_LOCK.acquire(blocking=False):
        raise HTTPException(409, "이미 파일 선택 창이 열려 있습니다. 작업 표시줄에서 확인하세요.")
    try:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        import anyio
        r = await anyio.to_thread.run_sync(lambda: subprocess.run(
            [sys.executable, "-c", TOPIC_PICK_SCRIPT, "folder" if mode == "folder" else "files"],
            capture_output=True, text=True, encoding="utf-8", timeout=900, env=env))
        paths = json.loads(r.stdout or "[]")
    except subprocess.TimeoutExpired as e:
        raise HTTPException(408, "파일 선택 시간이 초과되었습니다.") from e
    except json.JSONDecodeError as e:
        raise HTTPException(500, "파일 선택 창을 열 수 없습니다. 경로를 직접 입력하세요.") from e
    finally:
        _PICK_LOCK.release()
    if not paths:
        return {"added": 0, "skipped": [], "cancelled": True}
    return _topic_call(_topics.add_sources, job_id, paths)


TOPIC_PICK_SCRIPT = r"""
import json, sys, tkinter as tk
from tkinter import filedialog
r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); r.update()
if sys.argv[1] == 'folder':
    p = filedialog.askdirectory(parent=r, title='학습 자료·프로젝트 폴더 선택 (읽기만 합니다)', mustexist=True)
    out = [p] if p else []
else:
    out = list(filedialog.askopenfilenames(parent=r, title='학습 자료·코드 파일 선택 (읽기만 합니다)'))
r.destroy()
sys.stdout.write(json.dumps(out, ensure_ascii=False))
"""


@app.delete("/api/jobs/{job_id}/topic/sources")
async def api_topic_source_remove(job_id: int, request: Request):
    _job(job_id)
    return _topic_call(_topics.remove_source, job_id, str((await request.json()).get("path") or ""))


@app.post("/api/jobs/{job_id}/topic/analyze")
async def api_topic_analyze(job_id: int, request: Request):
    _job(job_id)
    force = bool((await request.json()).get("force"))
    import anyio
    return await anyio.to_thread.run_sync(lambda: _topic_call(_topics.analyze, job_id, force))


@app.post("/api/jobs/{job_id}/topic/select")
async def api_topic_select(job_id: int, request: Request):
    _job(job_id)
    rec = _topic_call(_topics.select, job_id, await request.json())
    return {"selected": rec, "status": _topics.status(job_id)}


# ───────────────────────── v0.9.1 FIX-03 재사용 후보 고르기
def _rc_call(fn, *a):
    from .production.kit import SpecError
    try:
        return fn(*a)
    except _rc.CandidateError as e:
        raise HTTPException(e.status, str(e)) from e
    except SpecError as e:  # 스냅샷 손상·변경
        raise HTTPException(409, str(e)) from e


@app.get("/api/jobs/{job_id}/reuse/candidates")
def api_reuse_candidates(job_id: int):
    _job(job_id)
    return _rc_call(_rc.status, job_id)


@app.post("/api/jobs/{job_id}/reuse/candidates/analyze")
async def api_reuse_analyze(job_id: int, request: Request):
    _job(job_id)
    import anyio
    b = await request.json() if (await request.body()) else {}
    a = await anyio.to_thread.run_sync(lambda: _rc_call(_rc.analyze, job_id, bool(b.get("force"))))
    return {"reused_analysis": a.get("reused_analysis", False), "status": _rc_call(_rc.status, job_id)}


@app.post("/api/jobs/{job_id}/reuse/candidates/select")
async def api_reuse_select(job_id: int, request: Request):
    _job(job_id)
    return _rc_call(_rc.select, job_id, await request.json())


@app.post("/api/jobs/{job_id}/reuse/candidates/answers")
async def api_reuse_answers(job_id: int, request: Request):
    _job(job_id)
    return _rc_call(_rc.answer, job_id, await request.json())


@app.post("/api/jobs/{job_id}/reuse/candidates/photos")
async def api_reuse_photos(job_id: int, request: Request):
    """v0.9.2 REUSE-02: 후보 사진을 그 후보 원본 게시물 사진 중에서 직접 고름(원본은 그대로, 이름만 기록)."""
    _job(job_id)
    return _rc_call(_rc.set_photos, job_id, await request.json())


# ───────────────────────── thumbnails
@app.get("/api/jobs/{job_id}/thumbnails")
def api_thumb_list(job_id: int, part: int = 1):
    _job(job_id)
    rows = db.q("SELECT id, part, source, name, file, created_at FROM thumbnails WHERE job_id=? AND part=? ORDER BY id DESC", (job_id, part))
    for r in rows:
        r["exists"] = Path(r["file"]).is_file()
    return rows


def _thumb_sigs(job_id: int, part: int | None = None) -> set[str]:
    return codex_images.used_sigs(job_id, part)


@app.get("/api/jobs/{job_id}/codex/generated")
def api_codex_generated(job_id: int):
    """v0.6.4 Codex가 만들었지만 결과 폴더에 저장하지 않은 이미지(읽기 전용 목록 — AI 호출 없음)"""
    _job(job_id)
    return codex_images.candidates(job_id, _thumb_sigs(job_id))


@app.get("/api/jobs/{job_id}/codex/generated/file")
def api_codex_generated_file(job_id: int, id: str):
    _job(job_id)
    try:
        p = codex_images.resolve(job_id, id)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e
    return FileResponse(p, headers={"Cache-Control": "no-store"})


@app.post("/api/jobs/{job_id}/codex/generated/adopt")
async def api_codex_generated_adopt(job_id: int, request: Request):
    """사용자가 고른 Codex 생성 이미지를 그 편의 새 썸네일 기록으로 추가(이전 썸네일·Codex 원본 파일은 그대로)."""
    j = _job(job_id)
    b = await request.json()
    if b.get("confirm") is not True:
        raise HTTPException(400, "사용자 확인이 필요합니다.")
    _block_if_unconfirmed(job_id)
    if codex_runner.is_running(job_id):
        raise HTTPException(409, "Codex 작업 실행 중에는 썸네일을 바꿀 수 없습니다. 끝난 뒤 다시 시도하세요.")
    part = int(b.get("part") or 1)
    parts = {d["part"] for d in db.q("SELECT DISTINCT part FROM drafts WHERE job_id=?", (job_id,))} or {1}
    if part not in parts:
        raise HTTPException(400, f"{part}편 원고가 없습니다.")
    try:
        p = codex_images.resolve(job_id, str(b.get("id") or ""))
    except ValueError as e:
        raise HTTPException(404, str(e)) from e
    data = p.read_bytes()
    ext = _image_ext(data)
    if package.file_sig(p) in _thumb_sigs(job_id, part):
        raise HTTPException(409, f"{part}편에 같은 썸네일이 이미 있습니다. 이전 썸네일 목록에서 ‘이걸로 사용’을 누르세요.")
    run = str(b["id"]).partition("/")[0]
    return {"thumbnail": _save_thumbnail(j["id"], part, data, ext, "codex_generated", name=f"Codex 생성 이미지(회차 {run}) {p.name}")}


@app.post("/api/thumbnails/{tid}/select")
def api_thumb_select(tid: int):
    """예전 썸네일을 다시 사용(같은 파일을 가리키는 새 기록 — 파일을 덮어쓰지 않음)"""
    t = db.q1("SELECT * FROM thumbnails WHERE id=?", (tid,))
    if not t or not Path(t["file"]).is_file():
        raise HTTPException(404, "썸네일 파일이 없습니다.")
    with db.tx() as c:
        cur = c.execute("INSERT INTO thumbnails(job_id, part, params, file, source, name, created_at) VALUES(?,?,?,?,?,?,?)",
                        (t["job_id"], t["part"], t["params"], t["file"], t["source"], t["name"], db.now()))
    _touch(t["job_id"])
    return {"id": cur.lastrowid}


@app.get("/api/thumbnails/{tid}/file")
def api_thumb_file(tid: int, download: int = 0):
    """썸네일 보기 / 개별 저장(download=1: 내려받기)"""
    t = db.q1("SELECT * FROM thumbnails WHERE id=?", (tid,))
    if not t or not Path(t["file"]).exists():
        raise HTTPException(404)
    if download:
        j = _job(t["job_id"])
        name = f"썸네일_{j['id']}_{t['part']}편{Path(t['file']).suffix.lower()}"
        return FileResponse(t["file"], filename=name)
    return FileResponse(t["file"])


@app.get("/api/result-files/{rid}/file")
def api_result_file_get(rid: int):
    r = db.q1("SELECT * FROM result_files WHERE id=?", (rid,))
    if not r or not Path(r["path"]).is_file():
        raise HTTPException(404)
    return FileResponse(r["path"])


@app.delete("/api/result-files/{rid}")
def api_result_file_delete(rid: int):
    """가져온 이미지를 작업 목록에서 뺀다(결과 폴더의 파일은 그대로 둔다)."""
    with db.tx() as c:
        c.execute("DELETE FROM result_files WHERE id=?", (rid,))
    return {"removed": True}


# ───────────────────────── 검수 상태 · 사용자 직접 승인 · 완료 (v0.4.0)
def _image_ok(p: Path) -> bool:
    try:
        if not p.is_file() or p.stat().st_size == 0:
            return False
        from PIL import Image
        with Image.open(p) as im:
            im.verify()
        return True
    except Exception:  # noqa: BLE001
        return False


def _ref_blocks(job_id: int, used: list[str], cleaned: bool = False) -> list[str]:
    """본문이 참조한 파일이 실제로 있고 열리는지(필수 파일 — 사용자 승인으로 넘길 수 없음).
    cleaned: 결과 저장 뒤 임시 사진 사본을 정리한 작업 — 정리로 없어진 임시 사본은 차단하지 않는다(PC 원본·결과 파일은 계속 확인)."""
    ms = {m["original_name"]: m for m in db.q("SELECT * FROM media WHERE job_id=?", (job_id,))}
    rfs = {r["name"]: r for r in _result_files(job_id)}
    dec = media_use.load(job_id)
    out = []
    for n in dict.fromkeys(used):
        m = ms.get(n)
        if m:
            u = media_use.effective(m["original_name"], m["size"], dec)
            if media_use.blog_blocked(u):  # v1.0.2(FIX-02): 블로그 금지 자료를 원고가 참조 — 사용자 승인으로 넘길 수 없음(용도를 바꾸면 풀림)
                out.append(f"원고가 블로그에 쓰지 않는 자료를 참조했습니다({media_use.LABEL.get(u, u)}): {n}")
            elif not media.available(m):
                if cleaned and m["stored_name"] and not m["src_path"]:
                    continue
                out.append(f"원고가 참조한 파일이 없습니다(이동·삭제·정리됨): {n}")
            elif m["kind"] in ("image", "gif") and not _image_ok(media.media_path(m)):
                out.append(f"원고가 참조한 이미지가 손상되었습니다: {n}")
        elif n in rfs:
            if not _image_ok(Path(rfs[n]["path"])):
                out.append(f"원고가 참조한 가져온 이미지가 없거나 손상되었습니다: {n}")
    return out


def review_status(job_id: int) -> dict:
    """편별 자동 검수 + 사용자 승인 상태 + 완료 차단 항목.
    state: auto_pass(자동 검수 통과) / user_approved(남은 형식 오류를 사용자가 직접 승인) / needs_review / blocked"""
    j = _job(job_id)
    drafts = [d for d in _latest_drafts(job_id) if d.get("version")]
    thumbs = _latest_thumbs(job_id)
    extra = db.jload(j["extra"])
    appr = extra.get("approvals", {})
    # 임시 사진 사본을 정리한 작업(전체 정리 또는 ‘사진·영상 임시 사본’ 선택 정리 — 둘 다 결과 저장 확인 뒤에만 가능)
    cleaned = bool(extra.get("cleaned_at")) or any("media" in (x.get("keys") or []) for x in extra.get("cleanup_log", []))
    global_blocks: list[str] = []
    if not drafts:
        global_blocks.append("원고가 없습니다.")
    try:
        exp = package.expected_posts(j)
    except Exception:  # noqa: BLE001
        exp = None
    have = sorted({d["part"] for d in drafts})
    if exp and drafts:
        if "exact" in exp:
            miss = [n for n in range(1, exp["exact"] + 1) if n not in have]
            if miss:
                global_blocks.append(f"요청한 {exp['exact']}편 중 원고가 없는 편: " + ", ".join(f"{x}편" for x in miss))
        elif "min" in exp and len(have) < exp["min"]:
            global_blocks.append(f"요청한 최소 {exp['min']}편보다 원고가 적습니다(현재 {len(have)}편).")
    if codex_runner.run_status(job_id).get("blocked"):
        global_blocks.append("Codex 프로세스 종료를 확인하지 못했습니다(‘종료 다시 확인’ 필요).")
    parts = []
    mm_by: dict[int, list] = {}
    try:
        for mm in music.mismatches(job_id):
            mm_by.setdefault(mm["part"], []).append(mm)
    except Exception:  # noqa: BLE001 — 음악 기록 문제로 검수 화면이 막히지 않게
        pass
    for d in drafts:
        r = _review(j, d["manuscript"], d["part"])
        for mm in mm_by.get(d["part"], []):  # 지정한 추천곡과 원고 곡이 다름 → 사용자 확인(승인 가능)
            msg = f"지정한 추천곡({mm['assigned']})과 원고의 곡({mm['found']})이 다릅니다. ‘곡만 바꾸기’로 맞추거나 확인 후 승인하세요."
            r["items"].append({"level": "error", "code": "music_mismatch", "message": msg, "line": None, "approvable": True,
                               "group": "추천곡", "key": "music_mismatch:0:" + review.manuscript_hash(msg)[:8]})
            r["errors"] += 1
        hsh = review.manuscript_hash(d["manuscript"])
        a = appr.get(str(d["part"]), {})
        valid = a.get("hash") == hsh
        ok_keys = a.get("keys", {}) if valid else {}
        for it in r["items"]:
            it["approved"] = it["key"] in ok_keys
            it["approved_at"] = (ok_keys.get(it["key"]) or {}).get("at")
        blocks = [i["message"] for i in r["items"] if not i["approvable"]]
        blocks += _ref_blocks(job_id, r.get("used_media", []), cleaned)
        t = thumbs.get(d["part"])
        if not t or not t["exists"]:
            blocks.append(f"{d['part']}편 썸네일이 없습니다(Work·Codex 결과 가져오기).")
        elif not _image_ok(Path(t["file"])):
            blocks.append(f"{d['part']}편 썸네일 파일이 손상되었습니다.")
        pending = [i for i in r["items"] if i["level"] == "error" and i["approvable"] and not i["approved"]]
        if blocks:
            state = "blocked"
        elif not r["errors"]:
            state = "auto_pass"
        elif not pending:
            state = "user_approved"
        else:
            state = "needs_review"
        parts.append({"part": d["part"], "version": d["version"], "hash": hsh, "review": r, "blocks": list(dict.fromkeys(blocks)),
                      "pending": len(pending), "state": state,
                      "stale_approvals": bool(a.get("keys")) and not valid})
    states = {p["state"] for p in parts}
    overall = ("blocked" if global_blocks or "blocked" in states else "needs_review" if "needs_review" in states
               else "user_approved" if "user_approved" in states else "auto_pass" if parts else "blocked")
    comp = extra.get("completion")
    if comp and comp.get("hashes") and comp["hashes"] != {str(p["part"]): p["hash"] for p in parts}:
        comp = comp | {"changed_after": True}
    return {"parts": parts, "global_blocks": global_blocks, "state": overall, "expected": exp, "completion": comp,
            "approval_log": extra.get("approval_log", [])[-30:][::-1]}


@app.get("/api/jobs/{job_id}/review-status")
def api_review_status(job_id: int):
    return review_status(job_id)


@app.post("/api/jobs/{job_id}/approvals")
async def api_approve(job_id: int, request: Request):
    """사용자 직접 검수 승인: 승인 가능한 형식 오류·경고만. 원고 내용(해시)과 묶어 기록 — 원고가 바뀌면 다시 확인해야 한다."""
    b = await request.json()
    part = int(b.get("part", 1))
    keys = [str(k) for k in (b.get("keys") or [])]
    st = review_status(job_id)
    p = next((x for x in st["parts"] if x["part"] == part), None)
    if not p:
        raise HTTPException(404, f"{part}편 원고가 없습니다.")
    items = {i["key"]: i for i in p["review"]["items"]}
    bad = [k for k in keys if k not in items or not items[k]["approvable"]]
    if bad or not keys:
        raise HTTPException(400, "승인할 수 없는 항목입니다(필수 파일 누락·빈 원고 등은 직접 승인으로 완료할 수 없습니다).")
    if any(items[k].get("code") == "music_mismatch" for k in keys):
        # 추천곡 불일치 승인 = ‘원고에 쓰인 곡이 맞다’ → 사용 이력을 실제 원고 곡으로 바꾼다(원고는 그대로)
        music.accept_found(job_id, part)
    j = _job(job_id)
    extra = db.jload(j["extra"])
    a = extra.setdefault("approvals", {}).get(str(part), {})
    if a.get("hash") != p["hash"]:
        a = {"hash": p["hash"], "version": p["version"], "keys": {}}
    now = db.now()
    for k in keys:
        a["keys"][k] = {"message": items[k]["message"], "at": now}
    extra["approvals"][str(part)] = a
    log = extra.setdefault("approval_log", [])
    log += [{"at": now, "part": part, "version": p["version"], "action": "approve", "message": items[k]["message"],
             "note": str(b.get("note") or "")[:200]} for k in keys]
    extra["approval_log"] = log[-200:]
    _touch(job_id, extra=db.jdump(extra))
    return review_status(job_id)


@app.post("/api/jobs/{job_id}/approvals/revoke")
async def api_approve_revoke(job_id: int, request: Request):
    b = await request.json()
    part = str(int(b.get("part", 1)))
    j = _job(job_id)
    extra = db.jload(j["extra"])
    a = extra.get("approvals", {}).get(part)
    if a:
        gone = [a["keys"].pop(k) for k in ([b["key"]] if b.get("key") else list(a["keys"])) if k in a["keys"]]
        extra.setdefault("approval_log", []).extend({"at": db.now(), "part": int(part), "action": "revoke", "message": g["message"]} for g in gone)
        _touch(job_id, extra=db.jdump(extra))
    return review_status(job_id)


def _completion_issues(job_id: int) -> list[str]:
    st = review_status(job_id)
    issues = list(st["global_blocks"])
    for p in st["parts"]:
        issues += [f"{p['part']}편: {m}" for m in p["blocks"]]
        if p["state"] == "needs_review":
            issues.append(f"{p['part']}편 원고 검수 오류 {p['pending']}건(직접 확인 후 승인 필요)")
    return issues


@app.post("/api/jobs/{job_id}/complete")
async def api_complete(job_id: int, request: Request):
    try:
        b = await request.json()
    except Exception:  # noqa: BLE001
        b = {}
    st = review_status(job_id)
    issues = _completion_issues(job_id)
    if issues:
        raise HTTPException(400, "완료 처리할 수 없습니다: " + " / ".join(issues))
    by = "user" if st["state"] == "user_approved" else "auto"
    if by == "user" and not b.get("user_review"):
        raise HTTPException(409, "자동 검수 오류를 직접 승인한 원고가 있습니다. 원고와 썸네일을 직접 확인했다는 최종 확인이 필요합니다.")
    j = _job(job_id)
    extra = db.jload(j["extra"])
    extra["completion"] = {"at": db.now(), "by": by, "hashes": {str(p["part"]): p["hash"] for p in st["parts"]},
                           "approved": [{"part": p["part"], "message": i["message"]} for p in st["parts"]
                                        for i in p["review"]["items"] if i.get("approved")]}
    _touch(job_id, status="done", extra=db.jdump(extra))
    try:
        from . import music
        music.mark_produced(job_id)
    except Exception:  # noqa: BLE001 — 음악 기록 실패가 완료를 막지 않게
        pass
    return {"status": "done", "by": by}


def _part_files(j: dict, d: dict, thumbs: dict, ms: dict, rfs: list, photos: bool) -> list[tuple[str, bytes | Path]]:
    """한 편의 결과 파일 목록 [(이름, 내용 또는 경로)]"""
    files: list[tuple[str, bytes | Path]] = [("원고.txt", d["manuscript"].encode("utf-8")),
                                             # 네이버 붙여넣기용(## · ** · [글](주소) 같은 Markdown 기호 제거)
                                             ("게시용원고.txt", publish.to_plain(d["manuscript"]).encode("utf-8")),
                                             # v0.6.0: 사진 자리 표시 줄까지 뺀 붙여넣기 전용
                                             ("게시용원고_사진표시없음.txt", publish.to_plain(d["manuscript"], False).encode("utf-8"))]
    if d["memo"]:
        files.append(("편집메모.txt", d["memo"].encode("utf-8")))
    t = thumbs.get(d["part"])
    if t and Path(t["file"]).is_file():
        files.append((f"썸네일{Path(t['file']).suffix.lower()}", Path(t["file"])))
    r = _review(j, d["manuscript"], d["part"])
    used = r.get("used_media", [])
    rf_names = {x["name"]: x for x in rfs}
    lines = [f"{i + 1}. {n}" + ("" if n in ms or n in rf_names else "  ← 등록되지 않은 파일명") for i, n in enumerate(used)]
    files.append(("사진_삽입순서.txt", ("\n".join(lines) or "(사진 표시 없음)").encode("utf-8")))
    files.append(("검수결과.txt", ("\n".join(f"[{i['level']}] {i['message']}" + (f" ({i['line']}행)" if i["line"] else "")
                                              for i in r["items"]) or "자동 검수 항목 통과 (사실·문체·사진 선택은 직접 확인)").encode("utf-8")))
    for n in dict.fromkeys(used):
        m = ms.get(n)
        if m and media.available(m) and (photos or m["kind"] == "gif"):
            files.append((("사진/" if m["kind"] != "gif" else "GIF/") + media.safe_name(m["original_name"]), media.media_path(m)))
        elif n in rf_names and rf_names[n]["exists"]:
            sub = "대표사진/" if rf_names[n]["kind"] == "hero" else "이미지/"  # v0.9.1: 가로 비율로 자른 대표사진 사본
            files.append((sub + media.safe_name(n), Path(rf_names[n]["path"])))
    return files


@app.get("/api/jobs/{job_id}/export")
def api_export(job_id: int, part: str = "all", photos: int = 0):
    j = _job(job_id)
    drafts = [d for d in _latest_drafts(job_id) if part == "all" or str(d["part"]) == part]
    if not drafts:
        raise HTTPException(400, "내보낼 원고가 없습니다.")
    thumbs = _latest_thumbs(job_id)
    ms = {m["original_name"]: m for m in db.q("SELECT * FROM media WHERE job_id=?", (job_id,))}
    rfs = _result_files(job_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for d in drafts:
            pre = f"{d['part']}편/" if len(drafts) > 1 or part == "all" else ""
            for name, content in _part_files(j, d, thumbs, ms, [x for x in rfs if x["part"] == d["part"]] or rfs, bool(photos)):
                if isinstance(content, Path):
                    z.write(content, pre + name)
                else:
                    z.writestr(pre + name, content)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    name = f"BLOGLAB_{j['id']}_{'전체' if part == 'all' else part + '편'}_{stamp}.zip"
    from urllib.parse import quote
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@app.post("/api/jobs/{job_id}/save-files")
async def api_save_files(job_id: int, request: Request):
    """결과 폴더에 편별 개별 파일로 저장(덮어쓰지 않음: 같은 이름이 있으면 새 이름)."""
    j = _job(job_id)
    b = await request.json()
    drafts = _latest_drafts(job_id)
    if not drafts:
        raise HTTPException(400, "저장할 원고가 없습니다.")
    thumbs = _latest_thumbs(job_id)
    ms = {m["original_name"]: m for m in db.q("SELECT * FROM media WHERE job_id=?", (job_id,))}
    rfs = _result_files(job_id)
    base = media.results_dir(job_id)
    sig = cleanup.save_signature(job_id)
    extra = db.jload(j["extra"])
    # 같은 상태로 이미 저장했으면 다시 만들지 않는다. 이전 버전 기록(이미지 요약 없음)은 같다고 보지 않고 새로 저장(실제 최신본 확인).
    if extra.get("saved_sig") == sig \
            and extra.get("saved_photos") == bool(b.get("photos")) and extra.get("saved_dir") and Path(extra["saved_dir"]).exists():
        return {"dir": str(base), "files": [], "unchanged": True, "saved_dir": extra["saved_dir"]}
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    written = []
    for d in drafts:
        pd = base / f"{d['part']}편" / f"저장_{stamp}"
        for name, content in _part_files(j, d, thumbs, ms, [x for x in rfs if x["part"] == d["part"]] or rfs, bool(b.get("photos"))):
            out = _unique_file(pd / Path(name).parent, Path(name).name)
            if isinstance(content, Path):
                try:
                    os.link(content, out)  # 같은 디스크면 추가 용량 없음(썸네일·이미지·사진은 원래 파일 그대로)
                except OSError:
                    shutil.copyfile(content, out)
            else:
                out.write_bytes(content)
            written.append(str(out.relative_to(base)))
    _extra_update(job_id, exported_at=db.now(), saved_sig=sig, saved_photos=bool(b.get("photos")),
                  saved_dir=str(base / f"{drafts[0]['part']}편" / f"저장_{stamp}"))
    return {"dir": str(base), "files": written}


@app.post("/api/jobs/{job_id}/mark-saved")
def api_mark_saved(job_id: int, confirm: bool = False):
    """ZIP 내려받기를 마쳤다고 사용자가 확인했을 때만 저장 완료로 기록"""
    _job(job_id)
    if not confirm:
        raise HTTPException(400, "저장 확인이 필요합니다.")
    _extra_update(job_id, exported_at=db.now(), saved_sig=cleanup.save_signature(job_id), saved_dir=None)
    return {"saved": True}


# ───────────────────────── Codex 자동 제작(BETA)
@app.get("/api/codex/status")
def api_codex_status(refresh: int = 0):
    st = dict(codex_runner.status(refresh=bool(refresh)))  # 캐시된 상태를 직접 바꾸지 않게
    s = load_settings()
    try:
        st["model_status"] = _model_status(st)
    except Exception:  # noqa: BLE001
        st["model_status"] = {}
    st["guard_problem"] = codex_runner.guard_problem()  # 캐시와 무관하게 매번
    return st | {"settings": {k: s.get(k) for k in ("codex_model", "codex_effort", "codex_revision_effort", "codex_search",
                                                    "codex_attach_images", "codex_timeout_min")}}


@app.post("/api/codex/guard/recover")
async def api_codex_guard_recover(request: Request):
    """v0.4.2: 보호 기록 복구(사용자 확인 필수). 다시 읽기 → 안 되면 codex 프로세스가 없음을 확인한 뒤에만 손상 파일 보관·새 기록."""
    b = await request.json()
    if not b.get("confirm"):
        raise HTTPException(400, "작업 관리자에서 codex가 모두 끝났는지 확인했다는 확인이 필요합니다.")
    with cleanup.exclusive("보호 기록 복구"):
        return codex_runner.recover_guard()


@app.post("/api/jobs/{job_id}/codex/start")
async def api_codex_start(job_id: int, request: Request):
    j = _job(job_id)
    b = await request.json()
    try:
        return codex_flow.start(j, b)
    except HTTPException as e:
        if e.status_code == 409:
            _log_start_409(job_id, e.detail)
        raise


START_409_LOG_MAX = 2_000_000
_START_409_LOCK = threading.Lock()  # v0.7.2: 동시에 거부된 요청의 기록이 Windows에서 서로 덮여 사라지지 않게(append가 원자적이지 않음)


def _log_start_409(job_id: int, detail) -> None:
    """v0.6.5 진단 전용: Codex 시작이 409로 거부되면 그때의 실행·보호 상태를 data/logs/codex_start_409.jsonl에 남긴다.
    간헐적 409(원인 미확정, HANDOFF §0-P) 재발 시 추적용. 동작·정책은 바꾸지 않고, 기록 실패는 무시한다. 원고·사진 내용은 쓰지 않는다."""
    try:
        from .config import DATA
        p = DATA / "logs" / "codex_start_409.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and p.stat().st_size > START_409_LOG_MAX:
            return
        keys = ("run", "state", "kill_confirmed", "proc_exited", "kill_detail", "alive_pids", "unknown_pids", "pid", "started", "ended")
        runs = {str(jid): {k: v.get(k) for k in keys} for jid, v in list(codex_runner._runs.items())
                if v.get("state") in codex_runner.ACTIVE or v.get("kill_confirmed") is not True}
        rec = {"at": datetime.now().isoformat(timespec="seconds"), "version": __version__, "job_id": job_id, "detail": str(detail)[:500],
               "guard_problem": codex_runner._guard_problem, "busy_runs": runs,
               "op_lock_held": bool(getattr(cleanup, "_op_lock", None) and cleanup._op_lock.locked())}
        with _START_409_LOCK, open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    except Exception:  # noqa: BLE001 — 진단 기록 실패가 응답을 바꾸지 않음
        pass


@app.get("/api/jobs/{job_id}/codex")
def api_codex_run(job_id: int):
    j = _job(job_id)
    return {"run": codex_runner.run_status(job_id), "history": db.jload(j["extra"]).get("codex_runs", [])[-20:][::-1]}


@app.post("/api/jobs/{job_id}/codex/cancel")
def api_codex_cancel(job_id: int):
    _job(job_id)
    return codex_runner.cancel(job_id)


@app.post("/api/jobs/{job_id}/codex/recheck")
def api_codex_recheck(job_id: int):
    """v0.9.4 실패 결과 복구: 끝난 Codex 회차의 결과 폴더를 지금 규칙으로 다시 검수해 아직 가져오지 않은 결과만 가져온다(Codex 재실행 없음)."""
    return codex_flow.recheck(_job(job_id))


def _model_status(st: dict) -> dict:
    """모델별 확인 상태. 계정별 사용 가능 여부를 공식적으로 확인하는 방법은 없으므로 ‘사용 가능 확인됨’이라고 표시하지 않는다.
    recent_ok: 이 PC에서 최근 실제 실행 성공 / failed: 최근 실행 실패 / unsupported: 모델 사용 불가 응답 /
    cached: CLI 캐시 목록에만 있음(미확인). retiring(지원 종료 예정)은 따로 붙인다."""
    hist = []
    for j in db.q("SELECT id, extra FROM jobs"):
        hist += [dict(h, job_id=j["id"]) for h in db.jload(j["extra"]).get("codex_runs", []) if h.get("model")]
    hist.sort(key=lambda h: h.get("ended") or h.get("started") or 0)
    mods = st.get("models") or {}
    out = {}
    for mm in (mods.get("models") or []) if isinstance(mods, dict) else []:
        slug = mm.get("slug")
        if not slug:
            continue
        hs = [h for h in hist if h.get("model") == slug]
        ok = [h for h in hs if h.get("state") in ("done", "partial", "review")]
        bad = [h for h in hs if h.get("state") == "failed" and h.get("reason") in ("model", "auth", "limit")]
        last = hs[-1] if hs else None
        if last is not None and last.get("state") == "failed" and last.get("reason") == "model":
            s, label = "unsupported", "실패 · 사용 불가 응답"
        elif ok and (not bad or (ok[-1].get("ended") or 0) >= (bad[-1].get("ended") or 0)):
            s, label = "recent_ok", "최근 실행 성공"
        elif bad:
            s, label = "failed", "최근 실행 실패"
        else:
            s, label = "cached", "캐시 목록에만 있음(미확인)"
        out[slug] = {"status": s, "label": label, "last_ok": (ok[-1].get("ended") or ok[-1].get("started")) if ok else None,
                     "last_fail_reason": bad[-1].get("reason") if bad else None, "retiring": mm.get("retiring")}
    return out


@app.get("/api/codex/runs")
def api_codex_runs():
    """이번 프로그램 실행 중 모든 Codex 작업 요약(화면 전체 완료 알림용) + 작업 제목"""
    out = []
    for r in codex_runner.summary_all():
        j = db.q1("SELECT id, title, extra FROM jobs WHERE id=?", (r["job_id"],))
        if not j:
            continue
        hist = db.jload(j["extra"]).get("codex_runs", [])
        h = next((x for x in reversed(hist) if x.get("run") == r.get("run")), {})
        out.append(dict(r, title=j["title"], reason=h.get("reason"), history=h))
    return out


# ───────────────────────── 게시용 원고(네이버 붙여넣기)
@app.get("/api/jobs/{job_id}/publish")
def api_publish(job_id: int, part: int = 1, media: int = 1):
    _job(job_id)
    d = next((x for x in _latest_drafts(job_id) if x["part"] == part), None)
    if not d:
        raise HTTPException(404, f"{part}편 원고가 없습니다.")
    parts = [x["part"] for x in _latest_drafts(job_id)]
    return publish.convert(d["manuscript"], bool(media)) | {"part": part, "version": d["version"], "parts": parts}


@app.get("/api/jobs/{job_id}/publish.txt")
def api_publish_txt(job_id: int, part: str = "all", media: int = 1):
    """게시용 원고 TXT 내려받기(v0.6.0). part=all이면 모든 편을 한 파일에(편 구분 줄 포함)."""
    j = _job(job_id)
    drafts = [d for d in _latest_drafts(job_id) if part == "all" or str(d["part"]) == part]
    if not drafts:
        raise HTTPException(404, "게시용 원고로 만들 원고가 없습니다.")
    if len(drafts) == 1:
        text = publish.to_plain(drafts[0]["manuscript"], bool(media))
    else:
        text = "\n\n\n".join(f"===== {d['part']}편 =====\n\n" + publish.to_plain(d["manuscript"], bool(media)) for d in drafts)
    from urllib.parse import quote
    name = f"게시용원고_{j['id']}_{'전체' if part == 'all' else part + '편'}{'' if media else '_사진표시없음'}.txt"
    return Response(text.encode("utf-8-sig"), media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


# ───────────────────────── 저장공간
@app.get("/api/storage")
def api_storage():
    return storage.overview()


# ───────────────────────── 음악 관리
@app.get("/api/music")
def api_music(q: str = "", state: str = "", scope: str = ""):
    return music.list_music(q, state, scope)


@app.post("/api/music")
async def api_music_add(request: Request):
    b = await request.json()
    return music.add(b.get("title", ""), b.get("artist", ""), b.get("url", ""), b.get("note", ""), b.get("variant", ""),
                     allow_similar=bool(b.get("allow_similar", True)), scope=str(b.get("scope") or "blog"),
                     extra=b.get("extra") if isinstance(b.get("extra"), dict) else None, state=str(b.get("state") or ""))


@app.post("/api/music/check")
async def api_music_check(request: Request):
    b = await request.json()
    ex = b.get("exclude")
    return music.find_dup(b.get("title", ""), b.get("artist", ""), b.get("variant", ""), exclude=int(ex) if ex else None,
                          scope=str(b.get("scope") or "blog"))


@app.patch("/api/music/{mid}")
async def api_music_update(mid: int, request: Request):
    b = await request.json()
    return music.update(mid, **{k: b[k] for k in ("title", "artist", "url", "variant", "note", "swap", "scope", "extra", "state") if k in b})


@app.delete("/api/music/{mid}")
def api_music_delete(mid: int, confirm: bool = False):
    if not confirm:
        raise HTTPException(400, "삭제 확인이 필요합니다.")
    return music.delete(mid)


@app.post("/api/music/bulk")
async def api_music_bulk(request: Request):
    b = await request.json()
    return music.bulk_add(str(b.get("text") or "")[:200000], published=bool(b.get("published")))


@app.post("/api/music/{mid}/published")
async def api_music_mark_old(mid: int, request: Request):
    """앱 밖에서 이미 게시한 곡으로 기록 — 무작위 선택에서 빠진다."""
    b = await request.json()
    return music.mark_external(mid, str(b.get("post_title") or ""), str(b.get("post_url") or ""), str(b.get("published_at") or ""))


@app.patch("/api/music/uses/{use_id}")
async def api_music_use_edit(use_id: int, request: Request):
    """v0.7.1(BUG-03) 앱 밖 게시물로 직접 등록한 관련 게시물 기록 고치기·기록에서 빼기(작업·블로그 게시물 기록은 각 화면에서)"""
    b = await request.json()
    return music.edit_use(use_id, b.get("post_title"), b.get("post_url"), b.get("published_at"), release=bool(b.get("release")))


@app.post("/api/music/uses/{use_id}/confirm")
def api_music_confirm_use(use_id: int):
    """v0.6.1: 게시물은 연결됐지만 곡을 확인하지 못한 기록을, 사용자가 실제 게시물에서 확인했을 때만 게시 완료로"""
    return music.confirm_use(use_id)


@app.post("/api/music/scan-jobs")
def api_music_scan():
    """기존 작업 원고의 추천곡 코너를 읽어 목록에 등록·연결(게시 완료 작업은 게시 완료로)"""
    n = 0
    for j in db.q("SELECT id FROM jobs"):
        n += len(music.mark_produced(j["id"]).get("detected", []))
    return {"linked": n}


@app.get("/api/jobs/{job_id}/music")
def api_job_music(job_id: int):
    _job(job_id)
    return music.job_status(job_id) | {"mismatches": music.mismatches(job_id), "auto": load_settings().get("music_auto", True),
                                        "shortage": music.shortage(job_id)}


@app.post("/api/jobs/{job_id}/music/auto")
def api_job_music_auto(job_id: int):
    _job(job_id)
    r = music.auto_assign(job_id)
    return music.job_status(job_id) | {"result": r}


@app.post("/api/jobs/{job_id}/music/assign")
async def api_job_music_assign(job_id: int, request: Request):
    _job(job_id)
    b = await request.json()
    mid = b.get("music_id")
    return music.assign(job_id, int(b.get("part", 1)), music_id=int(mid) if mid else None, new=b.get("new"),
                        allow_reuse=bool(b.get("allow_reuse")))


@app.post("/api/jobs/{job_id}/music/release")
async def api_job_music_release(job_id: int, request: Request):
    _job(job_id)
    b = await request.json()
    music.release(job_id, int(b["part"]) if b.get("part") else None)
    return music.job_status(job_id)


@app.post("/api/jobs/{job_id}/music/swap")
async def api_job_music_swap(job_id: int, request: Request):
    """곡만 바꾸기: AI 전체 재생성 없이 추천곡 코너의 ‘가수 – 곡명’ 줄·링크만 새 곡으로 바꾼 새 원고 버전을 만든다."""
    j = _job(job_id)
    if codex_runner.is_running(job_id):
        raise HTTPException(409, "Codex 실행 중에는 원고를 바꿀 수 없습니다.")
    b = await request.json()
    part = int(b.get("part", 1))
    d = next((x for x in _latest_drafts(job_id) if x["part"] == part), None)
    if not d:
        raise HTTPException(404, f"{part}편 원고가 없습니다.")
    cat = cats.for_job(j, with_questions=False)
    ph = (cat.get("review") or {}).get("pick_heading") or "🎧 오늘의 아래 PICK"
    if not music.pick_section(d["manuscript"], ph):
        raise HTTPException(400, "원고에서 추천곡 코너의 ‘가수 – 곡명’ 줄을 찾지 못했습니다. 원고를 직접 고쳐 저장하세요.")
    mid = b.get("music_id")
    st = music.assign(job_id, part, music_id=int(mid) if mid else None, new=b.get("new"), allow_reuse=bool(b.get("allow_reuse")))
    row = next(r for r in st["parts"] if r["part"] == part)
    text, notes = music.swap_in_manuscript(d["manuscript"], row["music"], ph)
    v = (db.q1("SELECT MAX(version) v FROM drafts WHERE job_id=? AND part=?", (job_id, part)) or {}).get("v") or 0
    with db.tx() as c:
        c.execute("INSERT INTO drafts(job_id, part, version, manuscript, thumb_text, memo, source, created_at) VALUES(?,?,?,?,?,?,?,?)",
                  (job_id, part, v + 1, text, db.jdump(d["thumb_text"]), d["memo"], "music_swap", db.now()))
    music.mark_produced(job_id)
    _touch(job_id)
    return {"version": v + 1, "music": music.job_status(job_id), "notes": notes,
            "note": "곡 이름·링크 줄만 바꿨습니다. 곡을 고른 이유 문구는 그대로이니 새 곡과 맞지 않으면 직접 고치거나 부분 수정을 요청하세요."}


@app.post("/api/jobs/{job_id}/music/accept")
async def api_job_music_accept(job_id: int, request: Request):
    """원고의 곡이 맞다고 확인: 예약·지정 곡을 되돌리고 실제 원고의 곡으로 사용 이력을 바꾼다(원고는 그대로)."""
    _job(job_id)
    b = await request.json()
    r = music.accept_found(job_id, int(b.get("part", 1)))
    return music.job_status(job_id) | {"mismatches": music.mismatches(job_id), "result": r}


@app.post("/api/jobs/{job_id}/music/fallback")
async def api_job_music_fallback(job_id: int, request: Request):
    """미사용 곡이 모자란 편을 기존 추천 방식(제작 기준대로 AI가 고름)으로 — 사용자가 직접 고를 때만"""
    _job(job_id)
    b = await request.json()
    parts = [int(x) for x in (b.get("parts") or [])]
    if not parts:
        raise HTTPException(400, "편을 고르세요.")
    st = music.set_fallback(job_id, parts, on=b.get("on", True) is not False)
    return st | {"mismatches": music.mismatches(job_id), "shortage": music.shortage(job_id)}


# ───────────────────────── 임시 자료 정리
@app.get("/api/jobs/{job_id}/cleanup")
def api_cleanup_plan(job_id: int):
    _job(job_id)
    return cleanup.plan(job_id)


@app.post("/api/jobs/{job_id}/cleanup")
def api_cleanup_run(job_id: int, confirm: bool = False, ack_unsaved: bool = False, work_done: bool = False, keys: str = ""):
    _job(job_id)
    if not confirm:
        raise HTTPException(400, "정리 확인이 필요합니다.")
    p = cleanup.plan(job_id)
    if p["blockers"]:
        raise HTTPException(409, " / ".join(p["blockers"]))
    if p["has_runs"] and not work_done:
        raise HTTPException(409, "앱은 ChatGPT Work·Claude Code의 실행 상태를 확인할 수 없습니다. 외부 작업이 모두 끝났는지 확인해 주세요.")
    if (not p["results_saved"] or p["pending_results"]) and not ack_unsaved:
        raise HTTPException(409, "저장하지 않은 결과가 있습니다: " + " / ".join(p["warnings"]))
    codex_runner.check_guard()
    if claude_cli.run_status(job_id).get("state") == "running" or codex_runner.is_running(job_id):
        raise HTTPException(409, "AI 작업 실행 중에는 정리할 수 없습니다. 먼저 작업을 취소하고 종료를 확인하세요.")
    if _shortform_busy(job_id):
        raise HTTPException(409, "숏폼 제작·수정이 진행 중입니다. 끝나거나 취소한 뒤 정리하세요.")
    sel = [k for k in keys.split(",") if k] or None
    if sel is not None and set(sel) - {"media", "cache", "runs"}:
        raise HTTPException(400, "선택 정리는 사진·영상 임시 사본, 캐시, 제작 자료 회차만 고를 수 있습니다.")
    locked = [i for i in p["items"] if i.get("protected") and (sel is None or i["key"] in sel)]
    if locked:
        raise HTTPException(409, locked[0]["protected"])
    with cleanup.exclusive("임시 자료 정리"):  # 검사와 삭제 사이에 Codex가 시작되지 않게 — 잠금 안에서 다시 확인
        if claude_cli.run_status(job_id).get("state") == "running" or codex_runner.is_running(job_id):
            raise HTTPException(409, "AI 작업 실행 중에는 정리할 수 없습니다. 먼저 작업을 취소하고 종료를 확인하세요.")
        return cleanup.run(job_id, sel)


@app.get("/api/temp/summary")
def api_temp_summary():
    return cleanup.summary()


@app.post("/api/temp/orphans/{name}/remove")
def api_temp_orphan(name: str, confirm: bool = False):
    if not confirm:
        raise HTTPException(400, "삭제 확인이 필요합니다.")
    return cleanup.remove_orphan(name)


# ───────────────────────── v0.6.0 프로그램 내부 수정 요청(대상 선택 → 실행 → 비교 → 승인한 항목만 반영)
@app.get("/api/jobs/{job_id}/revise/catalog")
def api_revise_catalog(job_id: int):
    _job(job_id)
    return revise.catalog(job_id)


@app.get("/api/jobs/{job_id}/revisions")
def api_revisions(job_id: int):
    _job(job_id)
    return revise.list_for(job_id)


@app.post("/api/jobs/{job_id}/revisions")
async def api_revision_create(job_id: int, payload: str = Form(...), files: list[UploadFile] | None = File(None)):
    """payload = {"targets": [...], "request": "...", "mode": "codex"|"work"} · files = 참고 파일(선택)"""
    j = _job(job_id)
    try:
        b = json.loads(payload)
    except json.JSONDecodeError as e:
        raise HTTPException(400, "요청 형식이 올바르지 않습니다.") from e
    codex_runner.check_guard()
    if claude_cli.run_status(job_id).get("state") == "running" or codex_runner.is_running(job_id):
        raise HTTPException(409, "AI 작업 실행 중에는 새 수정 요청을 만들 수 없습니다.")
    refs = []
    for f in files or []:
        data = await f.read(revise.REF_MAX + 1)
        refs.append((f.filename or "참고파일", data))
    with cleanup.exclusive("수정 요청 준비"):
        return revise.create(j, b.get("targets") or [], str(b.get("request") or "")[:4000], refs, str(b.get("mode") or "codex"))


@app.post("/api/jobs/{job_id}/revisions/{rid}/collect")
def api_revision_collect(job_id: int, rid: int):
    """ChatGPT Work 등으로 결과를 넣은 뒤 ‘결과 확인’ — 수정 후보만 만들고 반영하지 않음"""
    _job(job_id)
    _block_if_unconfirmed(job_id)
    if codex_runner.is_running(job_id):
        raise HTTPException(409, "Codex 실행이 끝난 뒤 확인하세요.")
    return revise.collect(job_id, rid)


@app.post("/api/jobs/{job_id}/revisions/{rid}/approve")
async def api_revision_approve(job_id: int, rid: int, request: Request):
    b = await request.json()
    _job(job_id)
    if codex_runner.is_running(job_id):
        raise HTTPException(409, "Codex 실행 중에는 반영하지 않습니다.")
    return revise.approve(job_id, rid, [str(x) for x in b.get("approve") or []], [str(x) for x in b.get("reject") or []])


@app.post("/api/jobs/{job_id}/revisions/{rid}/cancel")
def api_revision_cancel(job_id: int, rid: int):
    _job(job_id)
    return revise.cancel(job_id, rid)


@app.post("/api/jobs/{job_id}/revisions/{rid}/restore")
async def api_revision_restore(job_id: int, rid: int, request: Request):
    b = await request.json()
    _job(job_id)
    return revise.restore(job_id, rid, str(b.get("item") or ""))


@app.get("/api/jobs/{job_id}/revisions/{rid}/file")
def api_revision_file(job_id: int, rid: int, item: str, which: str = "after"):
    _job(job_id)
    p = revise.file_for(job_id, rid, item, which)
    return FileResponse(p, headers={"Cache-Control": "no-store"})


# ───────────────────────── v0.6.0 실제 블로그 게시 이력(공개 글 읽기 전용)
@app.get("/api/blog/status")
def api_blog_status():
    s = load_settings()
    n = db.q1("SELECT COUNT(*) n, SUM(job_id IS NOT NULL) linked, SUM(music_state='found') music, SUM(music_state='unclear') unclear,"
              " SUM(music_state='none') nomusic, SUM(music_checked_at IS NULL) unchecked FROM blog_posts WHERE link_state!='merged'")
    return {"sync": blog.sync_status(), "last": blog.last_report(), "blog_url": s.get("blog_url") or "",
            "counts": {k: (n[k] or 0) for k in ("n", "linked", "music", "unclear", "nomusic", "unchecked")}}


@app.post("/api/blog/sync")
async def api_blog_sync(request: Request):
    b = await request.json() if (await request.body()) else {}
    return blog.start_sync(full=bool(b.get("full")))


@app.get("/api/blog/posts")
def api_blog_posts(music_state: str = ""):
    rows = blog.list_posts()
    return [r for r in rows if not music_state or r["music_state"] == music_state]


@app.post("/api/blog/posts")
async def api_blog_add(request: Request):
    """게시물 주소 직접 등록(동기화가 막혔을 때 대안). fetch=false면 접속하지 않고 입력값만 기록."""
    b = await request.json()
    return blog.add_by_url(str(b.get("url") or ""), fetch=b.get("fetch", True) is not False, title=str(b.get("title") or "")[:200],
                           date=str(b.get("date") or ""), category=str(b.get("category") or "")[:60],
                           artist=str(b.get("artist") or ""), song=str(b.get("song") or ""), song_url=str(b.get("song_url") or ""))


@app.post("/api/blog/missing")
async def api_blog_missing(request: Request):
    """v0.7.0(BL-06) 누락건 등록 — 주소는 선택(없으면 제목·게시일로), 작업 연결·추천곡 함께. 같은 제목이 있으면 확인(409)."""
    b = await request.json()
    jid = b.get("job_id")
    try:
        return blog.add_missing(str(b.get("url") or ""), str(b.get("title") or ""), str(b.get("date") or ""), str(b.get("category") or "")[:60],
                                int(jid) if jid else None, b.get("part"), str(b.get("artist") or ""), str(b.get("song") or ""),
                                str(b.get("song_url") or ""), fetch=bool(b.get("fetch")), force=bool(b.get("force")))
    except blog.BlogDuplicate as e:
        return JSONResponse({"detail": str(e), "code": "duplicate",
                             "rows": [{k: r[k] for k in ("id", "title", "published_at", "url")} for r in e.rows[:5]]}, status_code=409)


@app.post("/api/blog/posts/{post_id}/link")
async def api_blog_link(post_id: int, request: Request):
    """게시물 ↔ 작업 편 연결(job_id 없음 = 연결 해제, 자동 연결도 다시 하지 않음)"""
    b = await request.json()
    jid = b.get("job_id")
    return blog.link(post_id, int(jid) if jid else None, b.get("part"))  # 편 번호 확인은 blog.link(0·98 등 거부)


@app.post("/api/blog/posts/{post_id}/music")
async def api_blog_music(post_id: int, request: Request):
    """‘확인 필요’ 게시물의 추천곡을 사용자가 게시물을 보고 직접 입력"""
    b = await request.json()
    return blog.set_post_music(post_id, str(b.get("artist") or ""), str(b.get("title") or ""), str(b.get("url") or ""))


@app.patch("/api/blog/posts/{post_id}")
async def api_blog_patch(post_id: int, request: Request):
    """게시일·제목·블로그 카테고리 직접 고치기(직접 입력한 게시일은 동기화가 덮어쓰지 않음)"""
    b = await request.json()
    p = db.q1("SELECT * FROM blog_posts WHERE id=?", (post_id,))
    if not p:
        raise HTTPException(404, "게시물을 찾을 수 없습니다.")
    f = {}
    if "title" in b:
        f["title"] = str(b["title"] or "").strip()[:200] or p["title"]
    if "category_name" in b:
        f["category_name"] = str(b["category_name"] or "").strip()[:60]
    if "note" in b:
        f["note"] = str(b["note"] or "").strip()[:500]
    if "published_at" in b:
        d, src = blog._manual_date(str(b["published_at"] or ""))
        f["published_at"], f["date_source"] = d, src
    if f:
        with db.tx() as c:
            c.execute(f"UPDATE blog_posts SET {', '.join(k + '=?' for k in f)}, updated_at=? WHERE id=?", (*f.values(), db.now(), post_id))
            if "published_at" in f and f["published_at"]:  # v0.7.1(BUG-03): 이 게시물에 붙은 추천곡 게시 기록도 같은 날짜로
                c.execute("UPDATE music_uses SET published_at=?, updated_at=? WHERE post_id=? AND state='published'",
                          (f["published_at"], db.now(), post_id))
    return db.q1("SELECT * FROM blog_posts WHERE id=?", (post_id,))


@app.get("/api/blog/merge-candidates")
def api_blog_merge_candidates():
    """v0.7.1(BUG-09) 주소 없이 직접 등록한 게시물과 같은 글일 수 있는 실제 게시물 후보(자동으로 합치지 않음)"""
    return {"items": blog.merge_candidates()}


@app.post("/api/blog/merge")
async def api_blog_merge(request: Request):
    """v0.7.1(BUG-09) 사용자가 확인한 같은 게시물 합치기 — 작업 연결·추천곡 이력 보존, 동기화 쪽 줄은 지우지 않고 ‘합쳐짐’으로"""
    b = await request.json()
    if b.get("confirm") is not True:
        raise HTTPException(400, "같은 게시물인지 확인한 뒤 합칠 수 있습니다.")
    try:
        return blog.merge_manual(int(b.get("manual_id") or 0), int(b.get("post_id") or 0))
    except (TypeError, ValueError) as e:
        if isinstance(e, blog.BlogError):
            raise
        raise HTTPException(400, "게시물 번호가 올바르지 않습니다.") from e


@app.delete("/api/blog/posts/{post_id}")
def api_blog_delete(post_id: int, confirm: bool = False):
    """직접 등록·CSV로 넣은 게시물 기록만 지울 수 있다(동기화로 확인한 게시물은 보존). 네이버의 글은 건드리지 않는다."""
    p = db.q1("SELECT * FROM blog_posts WHERE id=?", (post_id,))
    if not p:
        raise HTTPException(404, "게시물을 찾을 수 없습니다.")
    if not confirm:
        raise HTTPException(400, "삭제 확인이 필요합니다.")
    if p["source"] == "sync":
        raise HTTPException(400, "블로그에서 확인한 게시물 기록은 지울 수 없습니다. 작업 연결만 풀 수 있습니다.")
    with db.tx() as c:
        c.execute("UPDATE music_uses SET state='released', updated_at=? WHERE post_id=? AND pick='blog'", (db.now(), post_id))
        c.execute("UPDATE music_uses SET post_id=NULL, updated_at=? WHERE post_id=?", (db.now(), post_id))
        c.execute("UPDATE folder_links SET post_id=NULL, updated_at=? WHERE post_id=?", (db.now(), post_id))
        c.execute("DELETE FROM blog_posts WHERE id=?", (post_id,))
    return {"deleted": True}


@app.get("/api/blog/suggest/{job_id}")
def api_blog_suggest(job_id: int):
    _job(job_id)
    return {"linked": db.q("SELECT * FROM blog_posts WHERE job_id=? ORDER BY part", (job_id,)), "suggestions": blog.suggestions(job_id)}


@app.post("/api/blog/import")
async def api_blog_import(file: UploadFile = File(...)):
    data = await file.read(10 * 1024**2 + 1)
    if len(data) > 10 * 1024**2:
        raise HTTPException(400, "파일이 너무 큽니다(10MB 이하).")
    if not (file.filename or "").lower().endswith((".csv", ".xlsx", ".xlsm")):
        raise HTTPException(400, "CSV 또는 Excel(xlsx) 파일만 가져올 수 있습니다.")
    return blog.import_file(file.filename or "", data)


@app.get("/api/blog/template.csv")
def api_blog_template():
    from urllib.parse import quote
    return Response(blog.template_csv(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote('게시이력_가져오기_양식.csv')}"})


# ───────────────────────── v0.6.0 로컬 블로그 폴더(OneDrive) — 확인은 읽기 전용, 옮기기는 승인한 항목만
@app.get("/api/folders/scan")
def api_folders_scan():
    return folders.scan() | {"links": folders.links()}


@app.post("/api/folders/link")
async def api_folders_link(request: Request):
    b = await request.json()
    return folders.link(str(b.get("path") or ""), int(b["job_id"]) if b.get("job_id") else None,
                        int(b["post_id"]) if b.get("post_id") else None, str(b.get("note") or "")[:200], relink=bool(b.get("relink")))


@app.delete("/api/folders/links/{link_id}")
def api_folders_unlink(link_id: int):
    return folders.unlink(link_id)


@app.post("/api/folders/links/{link_id}/export")
def api_folders_export(link_id: int, history: int = 0):
    """최신 결과만 연결된 폴더의 ‘BLOG LAB 결과’로 복사(원본 결과 유지, 덮어쓰지 않음). history=1이면 이전 저장본을 검토용으로 따로."""
    return folders.export_results(link_id, history=bool(history))


@app.post("/api/folders/plan")
async def api_folders_plan(request: Request):
    b = await request.json()
    return folders.plan_item(str(b.get("path") or ""), [int(x) for x in b.get("post_ids") or []] or None)


@app.get("/api/folders/bulk-plan")
def api_folders_bulk_plan():
    """최초 일괄 정리 변경 예정 목록(아무것도 옮기지 않음)"""
    return folders.bulk_plan()


@app.post("/api/folders/move")
async def api_folders_move(request: Request):
    b = await request.json()
    if b.get("confirm") is not True:
        raise HTTPException(400, "변경 예정 목록을 확인한 뒤 승인해야 옮깁니다.")
    items = [{"src": str(i.get("src") or ""), "dst": str(i.get("dst") or ""), "post_ids": [int(x) for x in i.get("post_ids") or []] or None,
              "sig": str(i.get("sig") or ""),  # v0.6.1: 승인한 계획의 확인값(그 뒤 바뀌었으면 건너뜀)
              "files_sig": str(i.get("files_sig") or "")}  # v0.7.1(BUG-10): 사용자가 승인한 폴더 안 파일 확인값
             for i in (b.get("items") or [])][:200]
    if not items:
        raise HTTPException(400, "옮길 항목이 없습니다.")
    return folders.move(items)


@app.post("/api/folders/undo/{log_id}")
def api_folders_undo(log_id: int):
    return folders.undo(log_id)


@app.get("/api/folders/log")
def api_folders_log():
    return folders.history()


@app.post("/api/folders/open")
async def api_folders_open(request: Request):
    b = await request.json()
    return folders.open_folder(int(b["link_id"]) if b.get("link_id") else None, str(b.get("path") or ""))


# ───────────────────────── v0.7.0(BL-07) 사진 단계 ↔ 업로드 예정 폴더, 게시 완료 → 게시 완료 폴더
@app.get("/api/folders/pending-list")
def api_folders_pending_list():
    """사진 단계에서 고를 업로드 예정 폴더 목록(읽기 전용)"""
    return folders.pending_list()


def _pending_folder(path: str) -> Path:
    r = folders.roots()
    p = Path(path)
    if not r["pending"] or not p.is_dir() or not is_within(p, r["pending"]):
        raise HTTPException(400, "업로드 예정 폴더 안의 폴더만 고를 수 있습니다.")
    return p


@app.get("/api/folders/files")
def api_folders_files(path: str):
    """업로드 예정 폴더 안의 사진·영상 목록(가져오기 전에 뺄 파일을 고르기 위한 것 — 파일은 열지 않음)"""
    p = _pending_folder(path)
    out = []
    for f, rel in media.scan_folder(p):
        try:
            size = f.stat().st_size
        except OSError:
            size = None
        out.append({"rel": f.relative_to(p).as_posix(), "name": f.name, "folder": rel, "kind": media.kind_of(f.name), "size": size})
    return {"path": str(p), "items": out}


@app.post("/api/jobs/{job_id}/media/from-folder")
async def api_media_from_folder(job_id: int, request: Request):
    """업로드 예정 폴더에서 사진 가져오기: 원본 경로만 등록(복사·이동 없음), 뺄 파일은 제외, 폴더를 이 작업과 연결."""
    _job(job_id)
    b = await request.json()
    p = _pending_folder(str(b.get("path") or ""))
    if b.get("link", True):  # v0.7.1(BUG-10): 사진을 등록하기 전에 확인(다른 작업 폴더면 승인 전까지 아무것도 바꾸지 않음)
        folders.check_relink(str(p), job_id, bool(b.get("relink")))
    exclude = {str(x) for x in b.get("exclude") or []}
    files = [str(f) for f, _rel in media.scan_folder(p) if f.relative_to(p).as_posix() not in exclude]
    if not files:
        raise HTTPException(400, "가져올 사진·영상이 없습니다(모두 뺐거나 지원 형식 파일이 없음).")
    added, skipped = [], []
    for f, rel in media.scan_folder(p):
        if str(f) not in files:
            continue
        try:
            added.append(media.register_path(job_id, f, rel))
        except media.MediaError as e:
            skipped.append({"name": f.name, "reason": str(e)})
    _touch(job_id)
    linked = None
    if b.get("link", True):
        linked = folders.link(str(p), job_id, relink=bool(b.get("relink")))
    return _media_report(added, skipped) | {"excluded": len(exclude), "linked": bool(linked), "path": str(p)}


@app.get("/api/jobs/{job_id}/folder-plan")
def api_job_folder_plan(job_id: int, date: str = "", parts: str | None = None):
    """게시 완료 확인 창: 이 작업의 업로드 예정 폴더를 게시 완료 폴더로 옮길 계획(아무것도 옮기지 않음).
    v0.7.1(BUG-02): parts=확인 창에서 ‘게시함’으로 체크한 편(저장 전 미리 보기, 예: 1,2)."""
    _job(job_id)
    assume = None
    if parts is not None:
        try:
            assume = sorted({int(x) for x in parts.split(",") if x.strip()})
        except ValueError:
            raise HTTPException(400, "편 번호가 올바르지 않습니다.")
    return folders.job_plan(job_id, date or None, assume)


# ───────────────────────── v0.6.0 보관함(작업 + 실제 게시물)
def _folder_for(job_id=None, post_id=None) -> dict | None:
    if job_id:
        r = db.q1("SELECT * FROM folder_links WHERE job_id=? ORDER BY id DESC LIMIT 1", (job_id,))
        if r:
            return r
    if post_id:
        return db.q1("SELECT * FROM folder_links WHERE post_id=? ORDER BY id DESC LIMIT 1", (post_id,))
    return None


@app.get("/api/archive")
def api_archive(kind: str = "", category: str = "", blog_category: str = "", state: str = "", status: str = "",
                date_from: str = "", date_to: str = "", sort: str = "published", q: str = ""):
    """작업(앱에서 만든 글)과 실제 게시물(앱 밖에서 쓴 기존 글 포함)을 한 목록으로.
    게시일은 사용자가 확정한 날짜 또는 실제 게시물에서 확인한 값만 쓴다(모르면 비움 — 만들지 않음). 생성일·수정일·게시일은 따로.
    v0.7.1(BUG-01): 작업 게시일 = blog.publish_info(사용자 확정 게시일 > 연결 게시물 중 가장 이른 날 > 동기화 자동 기록)."""
    posts = db.q("SELECT * FROM blog_posts WHERE link_state!='merged' ORDER BY COALESCE(published_at,'') , part")
    by_job: dict[int, list] = {}
    for p in posts:
        if p["job_id"]:
            by_job.setdefault(p["job_id"], []).append(p)
    items = []
    for j in db.q("SELECT * FROM jobs"):
        ps = sorted(by_job.get(j["id"], []), key=lambda x: x["part"] or 1)
        s = _job_summary(j) | _publish_fields(j, ps)  # v0.7.1(BUG-01): 링크 없이 게시 완료한 작업도 사용자가 정한 게시일로
        f = _folder_for(j["id"], ps[0]["id"] if ps else None)
        items.append(s | {"kind": "app", "posts": ps,
                          "published": j["publish_status"] == "게시완료" or bool(ps),
                          "blog_category": (ps[0]["category_name"] if ps else ""), "folder": f})
    for p in posts:
        if p["job_id"]:
            continue
        items.append({"kind": "external", "id": None, "post_id": p["id"], "title": p["title"] or "(제목 확인 전)",
                      "category_id": "", "category_name": "", "blog_category": p["category_name"], "status": "", "status_label": "",
                      "publish_status": "게시완료", "published": True, "posts": [p], "published_at": p["published_at"],
                      "created_at": None, "updated_at": p["updated_at"], "folder": _folder_for(None, p["id"]), "source": p["source"]})
    total = len(items)
    if kind in ("app", "external"):
        items = [i for i in items if i["kind"] == kind]
    if category:
        items = [i for i in items if i["category_id"] == category]
    if blog_category:
        items = [i for i in items if i["blog_category"] == blog_category]
    if state == "published":
        items = [i for i in items if i["published"]]
    elif state == "unpublished":
        items = [i for i in items if not i["published"]]
    if status:
        items = [i for i in items if i["status"] == status]
    key = {"created": "created_at", "updated": "updated_at"}.get(sort, "published_at")
    if date_from or date_to:
        items = [i for i in items if i.get(key) and (not date_from or i[key][:10] >= date_from) and (not date_to or i[key][:10] <= date_to)]
    if q.strip():
        qn = q.strip().lower()
        items = [i for i in items if qn in (i["title"] or "").lower() or any(qn in (p["title"] or "").lower() for p in i["posts"])]
    if key == "published_at":  # 아직 게시 전인 작업(작성 중)이 맨 위, 그다음 게시일 최신순, 게시일 모르는 게시물은 맨 아래
        rank = lambda i: 2 if not i["published"] else (1 if i["published_at"] else 0)  # noqa: E731
    else:
        rank = lambda i: 1 if i.get(key) else 0  # noqa: E731
    items.sort(key=lambda i: (rank(i), i.get(key) or "", i.get("updated_at") or ""), reverse=True)
    cats_blog = sorted({p["category_name"] for p in posts if p["category_name"]})
    return {"items": items, "total": total, "blog_categories": cats_blog}


# ───────────────────────── settings
@app.get("/api/settings")
def api_settings():
    return {"settings": load_settings(), "ai": claude_cli.status(), "ffmpeg": ffmpeg_path(),
            "data_dir": str(WORK.parent), "work_dir": str(WORK), "results_dir": str(results_root()),
            "python": sys.version.split()[0], "version": __version__}


@app.put("/api/settings")
async def api_settings_put(request: Request):
    body = await request.json()
    return save_settings(body)


# ───────────────────────── static web
@app.get("/", include_in_schema=False)
def index():
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)


# v0.7.0 새 기능 묶음(별도 모듈 — 이 파일이 더 길어지지 않게)
from . import gif_tool, studio  # noqa: E402
from .shortform import api as shortform_api  # noqa: E402  v0.8.0 아래툰 맛집 숏폼
from .desktop import api as desktop_api  # noqa: E402  v0.8.1 바탕화면 캐릭터
from .shortform.travel import api as travel_api  # noqa: E402  v1.0.0 여행 쇼츠
app.include_router(gif_tool.router)
app.include_router(studio.router)
app.include_router(shortform_api.router)
app.include_router(desktop_api.router)
app.include_router(travel_api.router)
from . import derive as derive_api  # noqa: E402
app.include_router(derive_api.router)
from .toon import api as toon_api  # noqa: E402
app.include_router(toon_api.router)
from . import threads as threads_api  # noqa: E402
app.include_router(threads_api.router)

app.mount("/", StaticFiles(directory=WEB), name="web")
