"""숏폼 작업 흐름: 자료 수집 → 프롬프트 조합 → Codex 기획 → 타임라인 검증 → 렌더 → 자동 검수 → 결과 등록.

원칙
- 블로그 상태(jobs.status·publish_status·원고·썸네일·결과 파일)는 읽기만 한다. 숏폼 상태는 shortforms 표에서 따로 관리.
- 제작 중 파일은 DATA/shortform_work/<작업>/<회차>/ 임시 영역에만 쓰고, 검수를 모두 통과한 뒤에만
  결과/<작업>/숏폼/vNNN/ 으로 옮겨 ‘현재 버전’으로 바꾼다. 이전 버전 폴더는 건드리지 않는다(덮어쓰기·삭제 없음).
- 같은 회차·전체에서 숏폼 작업은 한 번에 하나(중복 클릭 거절). Codex 실행은 기존 codex_runner의 단일 실행·보호 기록을 그대로 쓴다.
- 프로그램이 꺼지면 미완성 결과는 등록하지 않는다(다음 실행 때 ‘제작 실패 — 중단’으로 표시).
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

from fastapi import HTTPException

from .. import __version__, codex_runner, db, model_policy
from ..config import DATA, ffmpeg_path, is_within, load_settings, results_root
from . import assets, captions, collect, prompts, render, timeline, verify

WORK_SF = DATA / "shortform_work"
STATE_LABEL = {"none": "미제작", "running": "제작 중", "done": "제작 완료", "revising": "수정 중", "failed": "제작 실패"}
STAGE_LABEL = {"preparing": "자료 준비", "codex": "Codex 기획 중", "validating": "기획안 검증", "rendering": "영상 렌더링",
               "thumbs": "썸네일 만들기", "verifying": "자동 검수", "registering": "결과 등록", "done": "완료",
               "failed": "실패", "cancelled": "취소됨"}
RENDERER_VERSION = "bloglab-shortform-render/1 (ARAETOON_001_TEMPO render_v2 + REMASTER 공용 함수 이식, numpy 미사용)"
MIN_FREE = 1_500_000_000
RESTAURANT = "restaurant"

_lock = threading.Lock()
_tasks: dict[int, dict] = {}


class FlowError(RuntimeError):
    def __init__(self, msg: str, problems: list[str] | None = None, reason: str = ""):
        super().__init__(msg)
        self.problems = problems or []
        self.reason = reason


# ───────────────────────── 상태·기록
def row(job_id: int) -> dict:
    r = db.q1("SELECT * FROM shortforms WHERE job_id=?", (job_id,))
    if r:
        return r
    return {"job_id": job_id, "state": "none", "current_version": None, "last_task": "{}", "platforms": "{}", "media_dir": "",
            "created_at": None, "updated_at": None}


def _save_row(job_id: int, **kv) -> None:
    now = db.now()
    with db.tx() as c:
        if not c.execute("SELECT 1 FROM shortforms WHERE job_id=?", (job_id,)).fetchone():
            c.execute("INSERT INTO shortforms(job_id, created_at, updated_at) VALUES(?,?,?)", (job_id, now, now))
        if kv:
            sets = ", ".join(f"{k}=?" for k in kv)
            c.execute(f"UPDATE shortforms SET {sets}, updated_at=? WHERE job_id=?", (*kv.values(), now, job_id))


def log(job_id: int, task: str, kind: str, state: str, message: str, detail: dict | None = None) -> None:
    """작업 기록(비밀 값 없음 — Codex 출력은 codex_runner가 이미 가림)."""
    try:
        with db.tx() as c:
            c.execute("INSERT INTO shortform_log(job_id, task, kind, state, message, detail, created_at) VALUES(?,?,?,?,?,?,?)",
                      (job_id, task, kind, state, message[:2000], db.jdump(detail or {}), db.now()))
    except Exception:  # noqa: BLE001 — 기록 실패가 작업을 막지 않음
        pass


def versions(job_id: int) -> list[dict]:
    out = db.q("SELECT * FROM shortform_versions WHERE job_id=? ORDER BY version DESC", (job_id,))
    for v in out:
        for k in ("request", "changes", "verification"):
            v[k] = db.jload(v[k])
    return out


def version_row(job_id: int, version: int | None = None) -> dict | None:
    if version is None:
        version = row(job_id)["current_version"]
    if not version:
        return None
    v = db.q1("SELECT * FROM shortform_versions WHERE job_id=? AND version=?", (job_id, version))
    if v:
        for k in ("request", "changes", "verification"):
            v[k] = db.jload(v[k])
    return v


def load_timeline(v: dict) -> dict:
    return json.loads((Path(v["dir"]) / "timeline.json").read_text(encoding="utf-8"))


def _job(job_id: int) -> dict:
    j = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not j:
        raise HTTPException(404, "작업을 찾을 수 없습니다.")
    return j


def codex_key(job_id: int) -> int:
    """숏폼 Codex 실행 기록 키: 블로그 실행 기록(_runs[job_id])과 섞이지 않게 음수 작업 번호를 쓴다.
    보호 기록(data/codex_guard.json)·단일 실행·종료 확인 규칙은 블로그와 똑같이 적용된다."""
    return -int(job_id)


def job_busy(job_id: int) -> bool:
    """이 작업의 숏폼 제작·수정이 진행 중이거나, 숏폼 Codex 종료를 확인하지 못했으면 True(삭제·정리 차단용)"""
    t = _tasks.get(job_id)
    return bool(t and t["state"] == "running") or codex_runner.is_running(codex_key(job_id))


def busy_task() -> dict | None:
    with _lock:
        return next((t for t in _tasks.values() if t["state"] == "running"), None)


def task_public(job_id: int) -> dict | None:
    t = _tasks.get(job_id)
    if not t:
        return None
    out = {k: v for k, v in t.items() if not k.startswith("_")}
    out["stage_label"] = STAGE_LABEL.get(t["stage"], t["stage"])
    out["elapsed"] = int((t.get("ended") or time.time()) - t["started"])
    return out


def busy_reason(p: Path) -> str | None:
    """블로그 폴더 옮기기 전 확인: 진행 중인 숏폼 작업이 이 폴더의 원본을 쓰면 이유"""
    hits = []
    for jid, t in list(_tasks.items()):
        if t["state"] != "running":
            continue
        if any(is_within(Path(x), p) for x in t.get("_sources", [])):
            hits.append(jid)
    return ("숏폼 제작(" + ", ".join(f"작업 {x}" for x in hits) + ")이 이 폴더의 사진·영상을 쓰는 중입니다 — 끝난 뒤 옮기세요.") if hits else None


def startup() -> list[int]:
    """프로그램 시작: 지난 실행에서 끝나지 않은 숏폼 작업을 ‘중단’으로 표시(미완성 결과는 등록하지 않음)."""
    out = []
    try:
        rows = db.q("SELECT * FROM shortforms WHERE state IN ('running','revising')")
    except Exception:  # noqa: BLE001
        return out
    for r in rows:
        lt = db.jload(r["last_task"])
        lt.update(state="failed", message="프로그램이 종료되어 작업이 중단되었습니다. 미완성 결과는 등록하지 않았습니다(이전 완성본은 그대로).",
                  ended=db.now())
        _save_row(r["job_id"], state="failed", last_task=db.jdump(lt))
        log(r["job_id"], lt.get("id", ""), lt.get("kind", ""), "failed", lt["message"])
        out.append(r["job_id"])
    try:  # v0.8.1(SF-05): 이어 시작을 기다리던 중 꺼졌으면 다시 자동 시작하지 않고 ‘중단’으로만 남긴다
        for j in db.q("SELECT id, extra FROM jobs WHERE category_id=?", (RESTAURANT,)):
            ex = db.jload(j["extra"])
            ch = ex.get("shortform_chain") or {}
            if ch.get("pending"):
                ch.update(pending=False, started=False, code="interrupted", at=db.now(),
                          message="블로그와 함께 제작을 기다리는 중 프로그램이 종료되어 숏폼을 자동으로 시작하지 않았습니다. 숏폼 탭에서 직접 시작하세요.")
                ex["shortform_chain"] = ch
                with db.tx() as c:
                    c.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(ex), j["id"]))
                log(j["id"], "", "chain", "skip", ch["message"], {"code": "interrupted", "run": ch.get("run")})
    except Exception:  # noqa: BLE001
        pass
    return out


def status(job_id: int) -> dict:
    j = _job(job_id)
    r = row(job_id)
    cur = version_row(job_id)
    lt = db.jload(r["last_task"])
    extra = db.jload(j["extra"])
    out = {"job_id": job_id, "category_id": j["category_id"], "eligible": j["category_id"] == RESTAURANT,
           "state": r["state"], "state_label": STATE_LABEL.get(r["state"], r["state"]),
           "has_current": bool(cur), "current_version": cur["version"] if cur else None, "last_task": lt,
           "task": task_public(job_id), "platforms": db.jload(r["platforms"]), "media_dir": r["media_dir"],
           "codex": codex_runner.run_status(codex_key(job_id)),
           "with_blog": bool(extra.get("shortform_with")), "chain": extra.get("shortform_chain"),
           "versions": [{k: v[k] for k in ("version", "parent", "kind", "created_at", "recommended", "selected", "prompt_version", "standard_id")}
                        | {"changes": v["changes"][:30], "request": v["request"], "pass": (v["verification"] or {}).get("pass")}
                        for v in versions(job_id)]}
    if cur:
        out["current"] = current_detail(j, cur)
    return out


def current_detail(job: dict, v: dict) -> dict:
    d = Path(v["dir"])
    tl = load_timeline(v)
    assets.set_active(assets.standard_for(tl))  # 이 결과를 만든 기준으로 보여 줌(위치 목록·길이 범위)
    cap_path = d / "captions" / "captions.json"
    cap = json.loads(cap_path.read_text(encoding="utf-8")) if cap_path.is_file() else {}
    assembled = cap.get("assembled") or {}
    link_now = captions.effective_link(tl.get("captions") or {}, job)
    vids = sorted((d / "video").glob("*.mp4"))
    return {"version": v["version"], "dir": str(d), "video": vids[0].name if vids else None, "seconds": tl["seconds"],
            "total_frames": tl["total_frames"], "hook": tl["hook"],
            "scenes": [{k: s[k] for k in ("id", "type", "role", "start_frame", "end_frame", "frames", "media_id", "seek", "lines", "ambient")}
                       | {"actor": (s["actor"] or {}).get("asset_key"), "position": (s["actor"] or {}).get("position"),
                          "sfx": (s["sfx"] or {}).get("id"), "media_name": (tl["media"].get(s["media_id"]) or {}).get("name"),
                          "length_range": timeline.length_range(tl, s["id"])} for s in tl["scenes"]],
            "thumbnails": [{k: t[k] for k in ("key", "media_id", "mode", "line1", "line2", "concept")} | {"actor": (t["actor"] or {}).get("asset_key")}
                           for t in tl["thumbnails"]],
            "recommended": v["recommended"], "selected": v["selected"], "captions": assembled,
            "cover": timeline.cover_key(tl) or None,
            "blog_link_now": link_now, "blog_link_changed": (assembled.get("blog") or {}).get("url", "") != link_now["url"],
            "verification": {k: (v["verification"] or {}).get(k) for k in ("pass", "video", "thumbs", "captions")},
            "quality": _quality_view(d),
            "media": {k: {"name": m["name"], "kind": m["kind"], "duration": m.get("duration")} for k, m in tl["media"].items()},
            "positions": list(assets.standard()["positions"]), "sfx": [s["id"] for s in assets.sfx_list()],
            "warnings": tl.get("warnings", []), "tempo_changes": tl.get("tempo_changes", []),
            "standard": {"id": assets.standard()["id"], "version": assets.standard()["standard_version"],
                         "is_current": assets.standard()["id"] == assets.STANDARD_ID}}


def _quality_view(d: Path) -> dict:
    """화면용 화질 요약(해상도·fps·코덱·프로파일·비트레이트·용량·장면별 PSNR/SSIM·경고)"""
    try:
        v = json.loads((d / "verification.json").read_text(encoding="utf-8"))["video"]
    except (OSError, ValueError, KeyError):
        return {}
    q = v.get("quality") or {}
    spec = (v.get("checks") or {}).get("영상 규격(h264·1080×1920·yuv420p·30fps·프레임 수)", {})
    return {"spec_pass": spec.get("pass"), "spec": spec.get("detail"), "profile": q.get("profile"), "avg_video_mbps": q.get("avg_video_mbps"),
            "file_mb": q.get("file_mb"), "faststart": q.get("faststart"), "color": q.get("color"), "encoder": q.get("encoder"),
            "scene_metrics": q.get("scene_metrics"), "sources": q.get("sources"), "warnings": q.get("warnings") or [], "fails": q.get("fails") or [],
            "reused_from": v.get("reused_from")}


# ───────────────────────── 작업 실행 틀
def _new_tid(job: dict) -> str:
    """작업 번호(기존 형식 sf날짜_시각 그대로). v1.0.2(FIX-04): 같은 초에 다음 작업을 시작하면 작업 폴더가 겹쳐
    FileExistsError가 나던 간헐 결함 — 그 작업 폴더가 이미 있으면 뒤에 _2, _3…을 붙인다(기존 번호·결과는 그대로 읽힘)."""
    base = datetime.now().strftime("sf%Y%m%d_%H%M%S")
    tid, n = base, 2
    while (WORK_SF / job["uid"] / tid).exists() or any(x.get("id") == tid for x in _tasks.values()):
        tid, n = f"{base}_{n}", n + 1
    return tid


def _spawn(job: dict, kind: str, fn, request: dict, sources: list[str] | None = None) -> dict:
    """중복 실행 거절 → 작업 기록 → 별도 스레드 실행. 실패해도 이전 완성본·블로그는 그대로."""
    from ..cleanup import CleanupError, exclusive
    jid = job["id"]
    with _lock:
        if any(t["state"] == "running" for t in _tasks.values()):
            other = next(t for t in _tasks.values() if t["state"] == "running")
            raise HTTPException(409, f"숏폼 작업이 이미 진행 중입니다(작업 {other['job_id']} · {STAGE_LABEL.get(other['stage'])}). 끝나거나 취소한 뒤 다시 시작하세요.")
        tid = _new_tid(job)
        task = {"id": tid, "job_id": jid, "kind": kind, "state": "running", "stage": "preparing", "progress": 0, "message": "",
                "started": time.time(), "ended": None, "request": request, "problems": [], "_cancel": threading.Event(),
                "_sources": sources or []}
        _tasks[jid] = task
    prev = row(jid)
    try:
        with exclusive("숏폼 시작"):  # 정리·폴더 옮기기와 겹치지 않게(시작 순간)
            _save_row(jid, state="revising" if (prev["current_version"] and kind != "create") else "running",
                      last_task=db.jdump({"id": tid, "kind": kind, "state": "running", "message": "", "started": db.now()}))
    except CleanupError as e:
        with _lock:
            _tasks.pop(jid, None)
        raise HTTPException(409, str(e)) from e
    sid = assets.active_id()
    task["standard_id"] = sid
    log(jid, tid, kind, "start", f"{kind} 시작", {"request": request, "standard_id": sid})

    def worker():
        try:
            assets.set_active(sid)  # 요청에서 정한 기준을 작업 스레드에서도 그대로
            fn(task)
            task["state"], task["stage"] = "done", "done"
        except render.Cancelled:
            task["state"], task["stage"], task["message"] = "cancelled", "cancelled", "사용자가 취소했습니다. 미완성 결과는 등록하지 않았습니다."
        except FlowError as e:
            task["state"], task["stage"], task["message"], task["problems"] = "failed", "failed", str(e), e.problems
            task["reason"] = e.reason
        except (timeline.PlanError, captions.CaptionError) as e:
            task["state"], task["stage"] = "failed", "failed"
            task["message"], task["problems"] = "AI 결과가 제작 기준 검증을 통과하지 못했습니다.", e.problems
        except (assets.AssetError, render.RenderError) as e:
            task["state"], task["stage"], task["message"] = "failed", "failed", str(e)
        except Exception as e:  # noqa: BLE001
            task["state"], task["stage"] = "failed", "failed"
            task["message"] = f"내부 오류로 중단했습니다({e.__class__.__name__}: {str(e)[:200]}). 미완성 결과는 등록하지 않았습니다."
            log(jid, tid, kind, "error", task["message"], {"trace": traceback.format_exc()[-3000:]})
        finally:
            task["ended"] = time.time()
            cur = row(jid)
            ok = task["state"] == "done"
            lt = {"id": tid, "kind": kind, "state": task["state"], "message": task["message"] or ("완료" if ok else ""),
                  "problems": task["problems"][:30], "reason": task.get("reason", ""), "started": db.now(), "ended": db.now(),
                  "version": task.get("version")}
            state = "done" if ok else ("done" if cur["current_version"] and task["state"] == "cancelled" else "failed")
            if not cur["current_version"] and task["state"] == "cancelled":
                state = "none" if not versions(jid) else "failed"
            _save_row(jid, state=state, last_task=db.jdump(lt))
            log(jid, tid, kind, task["state"], lt["message"], {"problems": task["problems"][:30], "version": task.get("version"),
                                                                 "codex": task.get("codex")})

    threading.Thread(target=worker, daemon=True).start()
    return task_public(jid)


def shutdown() -> None:
    """프로그램 종료: 진행 중인 숏폼 작업에 취소 신호(렌더 중인 ffmpeg도 멈춤). 미완성 결과는 등록하지 않는다."""
    for t in list(_tasks.values()):
        if t["state"] == "running":
            t["_cancel"].set()


def cancel(job_id: int) -> dict:
    t = _tasks.get(job_id)
    if not t or t["state"] != "running":
        return {"ok": False, "message": "진행 중인 숏폼 작업이 없습니다."}
    t["_cancel"].set()
    if t["stage"] == "codex":
        codex_runner.cancel(codex_key(job_id))
    t["message"] = "취소를 요청했습니다."
    return {"ok": True, "task": task_public(job_id)}


# ───────────────────────── 사전 점검
def _eligible(job: dict) -> None:
    if job["category_id"] != RESTAURANT:
        raise HTTPException(400, "아래툰 숏폼은 지금 맛집 카테고리에서만 만들 수 있습니다.")


def _disk_ok() -> None:
    for p in (results_root(), DATA):
        if shutil.disk_usage(p).free < MIN_FREE:
            raise HTTPException(400, f"저장 공간이 부족합니다({p} 남은 공간 1.5GB 미만). 공간을 확보한 뒤 다시 시작하세요.")


def preflight(job: dict, need_codex: bool) -> dict:
    """제작 전 점검(아무것도 바꾸지 않음): 자산·ffmpeg·저장 공간·자료·Codex 상태"""
    _eligible(job)
    probs = assets.check_all()
    if probs:
        raise HTTPException(400, "아래툰 자산 문제: " + " / ".join(probs[:5]))
    if not ffmpeg_path():
        raise HTTPException(400, "ffmpeg를 찾을 수 없습니다.")
    _disk_ok()
    inv = collect.inventory(job, row(job["id"])["media_dir"], purpose="shorts")  # v1.0.2(FIX-02): 사용 금지·확인 전 자료 제외
    if len(inv["items"]) < 3:
        raise HTTPException(400, f"쓸 수 있는 사진·영상이 {len(inv['items'])}개뿐입니다(3개 이상 필요). "
                                 + (f"찾지 못한 자료 {len(inv['missing'])}개는 ‘원본 폴더 지정’ 또는 ‘보충 자료 올리기’로 연결하세요." if inv["missing"] else ""))
    st_all = None
    if need_codex:
        st_all = codex_runner.status(refresh=True)
        if not st_all["installed"]:
            raise HTTPException(400, st_all["auth"]["detail"] or "Codex CLI가 설치되어 있지 않습니다.")
        if not st_all["auth"]["ok"]:
            raise HTTPException(400, st_all["auth"]["detail"])
        if not st_all["ready"]:
            raise HTTPException(400, "Codex 설정에 API 키 로그인 강제·다른 공급자 설정이 있어 시작하지 않습니다: " + ", ".join(st_all["config_risks"]))
        try:
            codex_runner.check_guard()
        except Exception as e:  # noqa: BLE001
            raise HTTPException(409, str(e)) from e
        if codex_runner.is_running():
            raise HTTPException(409, "다른 Codex 작업이 실행 중입니다. 끝나거나 취소한 뒤 시작하세요.")
    return {"inventory": inv, "codex": st_all}


# ───────────────────────── Codex 실행(동기 대기)
def _run_codex(task: dict, job: dict, run_dir: Path, prompt: str, images: list[str], model, effort, st_all, out_name: str) -> dict:
    (run_dir / prompts.START_FILE).write_text(prompt, encoding="utf-8")
    done = threading.Event()
    box: dict = {}
    s = load_settings()

    def finish(rec: dict) -> None:
        if rec["state"] == "validating":
            if (run_dir / "결과" / out_name).is_file():
                rec["state"], rec["message"] = "done", f"숏폼 기획 결과({out_name})를 받았습니다. 검증·렌더링은 숏폼 탭에서 진행합니다."
            else:
                rec.update(state="failed", reason="no_output", message=f"Codex가 결과/{out_name}을 만들지 않았습니다.")
        box["rec"] = {k: rec.get(k) for k in ("state", "reason", "message", "usage", "model", "effort", "returncode")}
        done.set()

    opts = {"model": model, "effort": effort, "search": bool(s.get("codex_search", True)), "images": images,
            "windows_sandbox": (st_all or {}).get("windows_sandbox"), "kind": "shortform"}
    task["stage"] = "codex"
    try:
        codex_runner.start(codex_key(job["id"]), task["id"], run_dir, prompt, opts, finish)
    except RuntimeError as e:
        raise FlowError(str(e), reason="busy") from e
    while not done.wait(1.0):
        pass
    rec = box["rec"]
    task["codex"] = rec
    if task["_cancel"].is_set() or rec["state"] == "cancelled":
        raise render.Cancelled()
    if rec["state"] != "done":
        raise FlowError("Codex 실행이 끝나지 않았습니다: " + (rec.get("message") or rec.get("reason") or "원인 미상")
                        + " (자동으로 다시 시도하지 않습니다 — 원인을 확인한 뒤 다시 시작하세요.)", reason=rec.get("reason") or "")
    try:
        return json.loads((run_dir / "결과" / out_name).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise FlowError(f"Codex 결과({out_name})가 올바른 JSON이 아닙니다({e.__class__.__name__}).", reason="format") from e


def _task_dir(job: dict, tid: str) -> Path:
    d = WORK_SF / job["uid"] / tid
    d.mkdir(parents=True, exist_ok=False)
    return d


def _check_sources(job: dict, tl: dict, media_dir: str) -> list[str]:
    srcs = []
    for k, m in tl["media"].items():
        p = Path(m["path"])
        if not collect.allowed_media_path(p, job, media_dir):
            raise FlowError(f"허용 범위 밖의 원본 경로입니다({m['name']}): {p}")
        srcs.append(str(p))
    return srcs


def refresh_media(job: dict, tl: dict, media_dir: str) -> dict:
    """수정 렌더 전: 원본 위치를 다시 찾는다(게시 후 폴더 이동 대응). ID·파일 이름은 그대로, 경로만 갱신."""
    inv = collect.inventory(job, media_dir, probe=False)
    by_row = {m["media_row"]: m for m in inv["items"]}
    used = {s["media_id"] for s in tl["scenes"]} | {t["media_id"] for t in tl["thumbnails"]} | {t["second_media_id"] for t in tl["thumbnails"] if t["second_media_id"]}
    missing = []
    for k, m in tl["media"].items():
        if Path(m["path"]).is_file():
            continue
        hit = by_row.get(m.get("media_row"))
        if hit:
            m["path"], m["found_by"] = hit["path"], hit["found_by"]
        elif k in used:
            missing.append(m["name"])
    if missing:
        raise FlowError("원본 자료를 찾을 수 없습니다: " + ", ".join(missing[:8]) + " — ‘원본 폴더 지정’ 또는 ‘보충 자료 올리기’로 연결하세요.")
    # v1.0.2(FIX-02·03): 처음 만든 뒤 어느 화면에서든 ‘사용하지 않음’·용도 확인 전으로 바뀐 자료는 수정 렌더에도 쓰지 않는다(기존 결과는 그대로)
    from .. import media_use
    use_of = {i["media_row"]: i.get("use_rule", "") for i in inv["items"]}
    blocked = [m["name"] for k, m in tl["media"].items() if k in used and media_use.shorts_blocked(use_of.get(m.get("media_row"), ""))]
    if blocked:
        raise FlowError("쇼츠에 쓰지 않는 자료로 표시된 사진·영상이 들어 있습니다: " + ", ".join(blocked[:8])
                        + " — 다른 자료로 바꾸거나 사진 카드에서 용도를 다시 정하세요.")
    return tl


# ───────────────────────── v0.9.0(SHORT-01) 캐릭터·동작 사용 이력
RECENT_N = 3


def actor_usage(tl: dict) -> dict:
    """타임라인에 쓴 캐릭터(asset_key·asset_id)와 동작군 — 장면·썸네일 위치까지(같은 숏폼은 플랫폼이 몇 개든 한 편)."""
    used: dict[str, dict] = {}
    for where, a in [(s["id"], s.get("actor")) for s in tl.get("scenes", [])] + [(f"thumb:{t['key']}", t.get("actor")) for t in tl.get("thumbnails", [])]:
        if not a or not a.get("asset_key"):
            continue
        k = a["asset_key"]
        if k not in used:
            try:
                m = assets.actor_meta(k)
            except assets.AssetError:
                m = {"asset_key": k, "path": a.get("path") or "", "character": a.get("character") or "", "action": "", "emotion": ""}
            used[k] = {"asset_key": k, "asset_id": a.get("asset_id"), "character": m.get("character") or "", "action": m.get("action") or "",
                       "emotion": m.get("emotion") or "", "action_group": m.get("action_group") or assets.action_group(m), "used_in": []}
        used[k]["used_in"].append(where)
    return {"schema": "araetoon-actor-usage/1", "actors": list(used.values()),
            "characters": sorted({u["character"] for u in used.values() if u["character"]}),
            "action_groups": sorted({u["action_group"] for u in used.values()})}


def recent_usage(exclude_job: int | None = None, n: int = RECENT_N) -> list[dict]:
    """최근 제작 완료한 숏폼 n편(작업 하나 = 한 편, 현재 버전 기준 — 네이버 클립·인스타·유튜브로 내보내도 한 편)의 캐릭터·동작.
    ‘최근’ = 영상 내용이 마지막으로 바뀐(처음 제작·부분 수정) 시각. 결과 폴더의 timeline.json만 읽는다(이미지 열지 않음)."""
    rows = db.q("SELECT s.job_id, s.current_version AS version, v.dir, j.title,"
                " (SELECT MAX(x.created_at) FROM shortform_versions x WHERE x.job_id=s.job_id AND x.kind IN ('create','revise')) AS made_at"
                " FROM shortforms s JOIN shortform_versions v ON v.job_id=s.job_id AND v.version=s.current_version"
                " JOIN jobs j ON j.id=s.job_id WHERE s.current_version IS NOT NULL AND s.job_id<>?"
                " ORDER BY made_at DESC, s.job_id DESC", (exclude_job or -1,))
    out = []
    for r in rows:
        if len(out) >= n:
            break
        try:
            tl = json.loads((Path(r["dir"]) / "timeline.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        u = actor_usage(tl)
        out.append({"job_id": r["job_id"], "version": r["version"], "title": r["title"] or "",
                    "actors": [{"asset_key": a["asset_key"], "character": a["character"], "action": a["action"],
                                "action_group": a["action_group"], "count": len(a["used_in"])} for a in u["actors"]]})
    return out


def recent_groups(recent: list[dict]) -> dict:
    """{동작군: 최근 n편에서 쓴 편 수}"""
    cnt: dict[str, int] = {}
    for r in recent:
        for g in {a["action_group"] for a in r["actors"]}:
            cnt[g] = cnt.get(g, 0) + 1
    return cnt


# ───────────────────────── 렌더·검수·등록
def _video_name(tl: dict, n: int) -> str:
    from ..media import safe_name
    return safe_name(f"아래툰숏폼_{tl['hook']['store']}_v{n:03d}.mp4")


def _write_captions(job: dict, tl: dict, out: Path) -> dict:
    a = captions.assemble(tl["captions"], job, load_settings())
    cd = out / "captions"
    cd.mkdir(parents=True, exist_ok=True)
    for p, r in a["platforms"].items():
        (cd / r["file"]).write_text(r["file_text"], encoding="utf-8")
    (cd / "captions.json").write_text(json.dumps({"material": tl["captions"], "assembled": a}, ensure_ascii=False, indent=1), encoding="utf-8")
    return a


def _manifest(job: dict, tl: dict, n: int, parent: int | None, kind: str, request: dict, changes: list, extra: dict) -> dict:
    st = assets.standard()
    base = assets.root()
    actors = {}
    for s in tl["scenes"]:
        if s["actor"]:
            actors[s["actor"]["asset_key"]] = {"asset_id": s["actor"]["asset_id"], "path": s["actor"]["path"]}
    for t in tl["thumbnails"]:
        if t["actor"]:
            actors[t["actor"]["asset_key"]] = {"asset_id": t["actor"]["asset_id"], "path": t["actor"]["path"]}
    for k, a in actors.items():
        try:
            a["size"] = assets.resolve(a["path"], base).stat().st_size
        except (OSError, assets.AssetError):
            a["size"] = None
    usage = actor_usage(tl)  # v0.9.0(SHORT-01): 이 결과에 쓴 캐릭터 ID·동작 ID(동작군) — 다음 제작의 다양성 판단에 씀
    sfx = sorted({s["sfx"]["id"] for s in tl["scenes"] if s["sfx"]})
    return {"schema": "araetoon-shortform-manifest/1", "app_version": __version__, "job_id": job["id"], "job_uid": job["uid"],
            "job_title": job["title"], "version": n, "parent": parent, "kind": kind, "created_at": db.now(),
            "standard": {"id": st["id"], "version": st["standard_version"], "approval": st["approval"]},
            "prompt_version": tl["prompt_version"], "platforms_version": captions.config()["version"], "renderer": RENDERER_VERSION,
            "araetoon_root": str(base), "character_index": {"path": st["assets"]["character_index"], "sha256": assets.character_index()["catalog_sha256"]},
            "fonts": {r: {"path": st["fonts"][r]["path"], "sha256": st["fonts"][r]["sha256"]} for r in st["fonts"]},
            "sfx": {i: {"path": f"{st['assets']['sfx_dir']}/{i}.wav", "sha256": st["sfx"]["files"][i]["sha256"]} for i in sfx},
            "actors": actors, "actor_usage": usage,
            "media": {k: {x: m.get(x) for x in ("name", "path", "found_by", "size", "media_row")} for k, m in tl["media"].items()},
            "request": request, "changes": changes, "bgm": False, "tts": False, **extra}


def _render_all(task: dict, job: dict, tl: dict, out: Path, scope: str, parent_dir: Path | None, changed_thumbs: set | None) -> dict:
    """scope: video(영상+썸네일+문구) | thumbnails(영상 재사용) | captions(영상·썸네일 재사용)"""
    cancel = task["_cancel"]
    ver: dict = {}
    (out / "video").mkdir(parents=True, exist_ok=True)
    name = tl["_video_name"]
    if scope == "video":
        task["stage"] = "rendering"

        def prog(d, t):
            task["progress"] = round(d / max(1, t) * 80)
        full = out.parent / "_fullref"  # 화질 측정용 무손실 기준 프레임(결과 폴더 밖, 검수 뒤 삭제)
        r = render.render_video(tl, out / "video" / name, out / "layout", cancel, prog, full_refs=full)
        task["stage"] = "verifying"
        try:
            ver["video"] = verify.verify_video(tl, out / "video" / name, out / "layout", r["mix_peaks"], out, full, r["quality"])
        finally:
            shutil.rmtree(full, ignore_errors=True)
    else:
        src = next((parent_dir / "video").glob("*.mp4"))
        _link_or_copy(src, out / "video" / name)
        for sub in ("layout",):
            if (parent_dir / sub).is_dir():
                shutil.copytree(parent_dir / sub, out / sub)
        if (parent_dir / "layouts.jpg").is_file():
            shutil.copyfile(parent_dir / "layouts.jpg", out / "layouts.jpg")
        pv = json.loads((parent_dir / "verification.json").read_text(encoding="utf-8"))["video"]
        h = verify.sha256(out / "video" / name)
        same = h == pv.get("sha256")
        ver["video"] = dict(pv, reused_from=str(parent_dir.name), reused_sha_equal=same)
        if not same:
            ver["video"]["pass"] = False
            ver["video"]["fails"] = (pv.get("fails") or []) + ["재사용한 영상 해시가 이전 버전과 다름"]
    if cancel.is_set():
        raise render.Cancelled()
    task["stage"] = "thumbs"
    td = out / "thumbnails"
    td.mkdir(parents=True, exist_ok=True)
    for t in tl["thumbnails"]:
        if scope == "captions" or (scope == "thumbnails" and changed_thumbs is not None and t["key"] not in changed_thumbs):
            _link_or_copy(parent_dir / "thumbnails" / f"{t['key']}.jpg", td / f"{t['key']}.jpg")
        else:
            render.render_thumb(t, tl, td / f"{t['key']}.jpg")
        if cancel.is_set():
            raise render.Cancelled()
    keys = [t["key"] for t in tl["thumbnails"]]
    render.sheet([td / f"{k}.jpg" for k in keys], [f"{k}{' (추천)' if k == tl['recommended_thumbnail'] else ''}" for k in keys], td / "썸네일후보.jpg")
    task["progress"] = 92
    ver["thumbs"] = verify.verify_thumbs(tl, td)
    a = _write_captions(job, tl, out)
    ver["captions"] = verify.verify_captions(a, out / "captions")
    ver["pass"] = bool(ver["video"].get("pass") and ver["thumbs"]["pass"] and ver["captions"]["pass"])
    return ver


def _link_or_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _next_version(job: dict) -> int:
    root = collect.shortform_root(job)
    nums = [int(p.name[1:]) for p in root.glob("v[0-9][0-9][0-9]") if p.name[1:].isdigit()] if root.is_dir() else []
    r = db.q1("SELECT MAX(version) v FROM shortform_versions WHERE job_id=?", (job["id"],))
    return max(nums + [(r or {}).get("v") or 0]) + 1


def _register(task: dict, job: dict, tl: dict, out: Path, ver: dict, kind: str, parent: int | None, request: dict, changes: list,
              extra_files: dict) -> int:
    if not ver.get("pass"):
        fails = (ver.get("video") or {}).get("fails", []) + ver["thumbs"]["fails"] + ver["captions"]["fails"]
        (out / "verification.json").write_text(json.dumps(ver, ensure_ascii=False, indent=1), encoding="utf-8")
        raise FlowError("자동 검수를 통과하지 못해 결과로 등록하지 않았습니다(이전 완성본은 그대로).", problems=fails)
    task["stage"] = "registering"
    # 부분수정·업로드 정보 수정이면 사용자가 고른 썸네일을 이어받는다(그 썸네일 자체를 고친 경우·새로 다시 제작은 제외)
    keep = ""
    if parent and kind != "create":
        pv = version_row(job["id"], parent)
        k = (pv or {}).get("selected") or ""
        same_key = any(t.get("key") == k for t in tl.get("thumbnails", []))
        edited = any(str(c.get("target")) == f"thumb:{k}" for c in changes)
        if k and same_key and not edited:
            keep = k
    with _lock:
        n = _next_version(job)
        tl["version"] = n
        tl.pop("_video_name", None)
        final = collect.shortform_root(job) / f"v{n:03d}"
        (out / "timeline.json").write_text(json.dumps(tl, ensure_ascii=False, indent=1), encoding="utf-8")
        for name, data in extra_files.items():
            (out / name).write_text(json.dumps(data, ensure_ascii=False, indent=1) if not isinstance(data, str) else data, encoding="utf-8")
        (out / "manifest.json").write_text(json.dumps(_manifest(job, tl, n, parent, kind, request, changes,
                                                                  {"encoding": (ver["video"].get("quality") or {}).get("encoder"),
                                                                   "video_quality": {k: (ver["video"].get("quality") or {}).get(k)
                                                                                     for k in ("avg_video_mbps", "file_mb", "profile", "warnings")}}), ensure_ascii=False, indent=1), encoding="utf-8")
        (out / "verification.json").write_text(json.dumps(ver, ensure_ascii=False, indent=1), encoding="utf-8")
        (out / "selection.json").write_text(json.dumps({"recommended": tl["recommended_thumbnail"], "selected": keep} | ({"selected_from": f"v{parent:03d}"} if keep else {}), ensure_ascii=False), encoding="utf-8")
        final.parent.mkdir(parents=True, exist_ok=True)
        if final.exists():
            raise FlowError(f"새 버전 폴더가 이미 있습니다({final}) — 덮어쓰지 않습니다.")
        tmp = final.with_name(final.name + ".partial")
        try:
            os.replace(out, final)
        except OSError:
            shutil.copytree(out, tmp)
            os.replace(tmp, final)
        with db.tx() as c:
            c.execute("INSERT INTO shortform_versions(job_id, version, parent, kind, dir, recommended, selected, standard_id, prompt_version, request, changes, verification, created_at)"
                      " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (job["id"], n, parent, kind, str(final), tl["recommended_thumbnail"], keep, tl["standard_id"], tl["prompt_version"],
                       db.jdump(request), db.jdump(changes), db.jdump({k: ver[k] for k in ("pass",)} | {
                           "video": {k: ver["video"].get(k) for k in ("pass", "fails", "seconds", "frames", "sha256", "reused_from", "reused_sha_equal")}
                           | {"quality": {k: (ver["video"].get("quality") or {}).get(k) for k in ("avg_video_mbps", "file_mb", "profile", "warnings", "encoder")}},
                           "thumbs": {k: ver["thumbs"].get(k) for k in ("pass", "fails")},
                           "captions": {k: ver["captions"].get(k) for k in ("pass", "fails", "check_needed")}}), db.now()))
            c.execute("INSERT OR IGNORE INTO shortforms(job_id, created_at, updated_at) VALUES(?,?,?)", (job["id"], db.now(), db.now()))
            c.execute("UPDATE shortforms SET current_version=?, updated_at=? WHERE job_id=?", (n, db.now(), job["id"]))
        write_current(job)
    task["version"] = n
    task["progress"] = 100
    return n


def write_current(job: dict) -> None:
    v = version_row(job["id"])
    if not v:
        return
    p = collect.shortform_root(job) / "current.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"job_id": job["id"], "version": v["version"], "dir": v["dir"], "recommended": v["recommended"],
                               "selected": v["selected"], "updated_at": db.now()}, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


# ───────────────────────── 새로 만들기
def _prompt_ok(name: str) -> str:
    """Codex를 부르기 전에 쓸 프롬프트를 확인(SF-07 — 사용자 프롬프트 파일 손상·채움 자리 불일치면 시작하지 않음)."""
    from . import prompt_store
    try:
        return assets.prompt_text(name)[1]
    except prompt_store.PromptStoreError as e:
        raise HTTPException(409, str(e)) from e


def start_create(job: dict, body: dict) -> dict:
    assets.set_active(assets.STANDARD_ID)  # 새 제작은 언제나 현재 기준(v0.8.1: food-tempo-20s-cta-v2)
    cur = row(job["id"])
    if cur["current_version"] and not body.get("new_version"):
        raise HTTPException(409, f"이미 숏폼 v{cur['current_version']:03d}이 있습니다. 덮어쓰지 않습니다 — 현재 결과 확인·부분수정 또는 ‘새 버전으로 다시 제작’을 고르세요.")
    pf = preflight(job, need_codex=True)
    _prompt_ok("auto")
    # v0.8.1 AI-01/02: 작업 종류별 추천(새 기획 High · 같은 회차 새 버전 Medium) — 고른 값·저장값·추천 순, 목록 밖 모델은 거부
    ai_task = "sf_create_repeat" if cur["current_version"] and body.get("new_version") else "sf_create_new"
    try:
        ai = model_policy.resolve(job, ai_task, body)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    model, effort = ai["model"], ai["effort"]
    inv = pf["inventory"]
    request = {"model": model, "effort": effort, "new_version": bool(body.get("new_version")), "trigger": body.get("trigger", "user"), "ai": ai}

    def run(task):
        jb = db.q1("SELECT * FROM jobs WHERE id=?", (job["id"],))
        rd = _task_dir(jb, task["id"])
        texts = collect.texts(jb)
        recent = recent_usage(jb["id"])
        cands = assets.candidates([texts["qa"], texts["manuscript"], jb["title"]], recent=recent_groups(recent))
        blog = captions.blog_link(jb)
        images = prompts.prepare(rd, inv, cands)
        prompt, pver = prompts.auto_prompt(jb, texts, inv, cands, blog, recent)
        if task["_cancel"].is_set():
            raise render.Cancelled()
        plan = _run_codex(task, jb, rd, prompt, images if load_settings().get("codex_attach_images", True) else [], model, effort, pf["codex"], "plan.json")
        task["stage"] = "validating"
        tl = timeline.from_plan(plan, inv["items"], jb, pver)
        task["_sources"] = _check_sources(jb, tl, row(jb["id"])["media_dir"])
        n_guess = _next_version(jb)
        tl["_video_name"] = _video_name(tl, n_guess)
        out = rd / "out"
        ver = _render_all(task, jb, tl, out, "video", None, None)
        n = _register(task, jb, tl, out, ver, "create", cur["current_version"], request, [], {"plan.json": plan})
        if n != n_guess:
            vd = collect.shortform_root(jb) / f"v{n:03d}" / "video"
            for f in vd.glob("*.mp4"):
                os.replace(f, vd / _video_name(tl, n))
        task["message"] = f"숏폼 v{n:03d}을 만들었습니다({tl['seconds']:.1f}초)."
        _cleanup_task_dir(rd)

    out = _spawn(job, "create", run, request, [m["path"] for m in inv["items"]])
    model_policy.remember(job["id"], ai)
    return out


def _cleanup_task_dir(rd: Path) -> None:
    """성공한 작업의 임시 폴더만 지운다(실패한 것은 원인 확인용으로 남김). Codex 보호 중이면 지우지 않음."""
    try:
        if is_within(rd, WORK_SF) and not any(is_within(rd, Path(d)) or is_within(Path(d), rd) for d in codex_runner.running_dirs()):
            shutil.rmtree(rd, ignore_errors=True)
    except Exception:  # noqa: BLE001
        pass


# ───────────────────────── 부분수정(직접·AI)·업로드 정보
def _current_or_409(job: dict) -> tuple[dict, dict]:
    v = version_row(job["id"])
    if not v:
        raise HTTPException(409, "아직 완성된 숏폼이 없습니다. 먼저 숏폼을 제작하세요.")
    tl = load_timeline(v)
    # v0.8.1: 부분수정·업로드 정보는 그 결과를 만든 기준(타임라인의 standard_id)으로 — 자동 제작과 같은 standard()로 읽는다
    assets.set_active(assets.standard_for(tl))
    return v, tl


def _apply_and_render(task: dict, job: dict, v: dict, tl: dict, patch: dict | None, allowed: set, kind: str, request: dict, extra_files: dict,
                      prepared: tuple[dict, list] | None = None) -> int:
    task["stage"] = "validating"
    new, diff = prepared if prepared else timeline.apply_patch(tl, patch, allowed)
    scope = timeline.render_scope(diff)
    if scope != "video" and timeline.video_part(new) != timeline.video_part(tl):
        scope = "video"
    media_dir = row(job["id"])["media_dir"]
    if scope != "captions":
        refresh_media(job, new, media_dir)
        task["_sources"] = _check_sources(job, new, media_dir)
    shifted = timeline.timing_shift(tl, new)
    changes = diff + ([{"target": "timing", "field": "start_end_frames", "old": None, "new": shifted}] if shifted else [])
    changed_thumbs = {d["target"].split(":", 1)[1] for d in diff if d["target"].startswith("thumb:")}
    rd = _task_dir(job, task["id"]) if not task.get("_rd") else task["_rd"]
    new["_video_name"] = _video_name(new, _next_version(job))
    out = rd / "out"
    ver = _render_all(task, job, new, out, scope, Path(v["dir"]), changed_thumbs)
    ver["scope"] = scope
    ver["diff_outside_allowed"] = []
    n = _register(task, job, new, out, ver, kind, v["version"], request | {"render_scope": scope}, changes,
                  {"previous_timeline_v%03d.json" % v["version"]: tl, **extra_files})
    task["message"] = f"수정 버전 v{n:03d}을 만들었습니다(" + {"video": "영상 다시 렌더", "thumbnails": "썸네일만 — 영상 그대로", "captions": "업로드 정보만 — 영상·썸네일 그대로"}[scope] + ")."
    _cleanup_task_dir(rd)
    return n


def start_direct(job: dict, body: dict) -> dict:
    """버튼형 직접 수정(Codex 없이): {"kinds": [...], "targets": [...], "changes": [{target, field, new}]}"""
    _eligible(job)
    v, tl = _current_or_409(job)
    kinds = [str(k) for k in (body.get("kinds") or [])]
    targets = [str(t) for t in (body.get("targets") or [])]
    try:
        allowed = timeline.allowed_set(tl, kinds, targets)
        patch = {"schema": timeline.PATCH_SCHEMA, "status": "ok", "changes": body.get("changes") or []}
        timeline.apply_patch(tl, patch, allowed)  # 시작 전에 미리 검증(문제면 바로 400 — 작업을 만들지 않음)
    except timeline.PlanError as e:
        raise HTTPException(400, {"message": "수정 내용이 제작 기준 검증을 통과하지 못했습니다.", "problems": e.problems}) from e
    scope = timeline.render_scope(timeline.compare(tl, timeline.apply_patch(tl, patch, allowed)[0]))
    if scope == "video":
        if not ffmpeg_path():
            raise HTTPException(400, "ffmpeg를 찾을 수 없습니다.")
    probs = assets.check_all()
    if probs:
        raise HTTPException(400, "아래툰 자산 문제: " + " / ".join(probs[:5]))
    _disk_ok()
    request = {"mode": "direct", "kinds": kinds, "targets": targets, "changes": patch["changes"], "note": str(body.get("note") or "")[:300]}

    def run(task):
        jb = db.q1("SELECT * FROM jobs WHERE id=?", (job["id"],))
        _apply_and_render(task, jb, v, tl, patch, allowed, "revise", request, {"patch.json": patch})

    return _spawn(job, "revise", run, request, [m["path"] for m in tl["media"].values()])


def start_ai_revise(job: dict, body: dict) -> dict:
    """버튼형 유형 + 자연어 요청 → Codex(부분수정 프롬프트) → patch.json → 검증 → 렌더"""
    _eligible(job)
    v, tl = _current_or_409(job)
    kinds = [str(k) for k in (body.get("kinds") or [])]
    if not kinds:
        raise HTTPException(400, "수정 유형을 하나 이상 고르세요.")
    if set(kinds) & timeline.AI_KINDS_EXCLUDED:  # 첫 프레임 표지는 사용자가 직접 고를 때만(AI가 정하지 않음)
        raise HTTPException(400, "첫 프레임 표지는 썸네일 탭에서 직접 고르세요(AI 수정 유형이 아닙니다).")
    targets = [str(t) for t in (body.get("targets") or [])]
    if body.get("time_sec") not in (None, ""):
        sid = timeline.target_scene_at(tl, float(body["time_sec"]))
        if sid and sid not in targets:
            targets.append(sid)
    req_text = str(body.get("request") or "")[:2000]
    try:
        allowed = timeline.allowed_set(tl, kinds, targets)
    except timeline.PlanError as e:
        raise HTTPException(400, {"message": "수정 유형이 잘못되었습니다.", "problems": e.problems}) from e
    pf = preflight(job, need_codex=True)
    _prompt_ok("revise")
    ai_task = model_policy.revise_task(kinds, targets)  # 한 곳 간단 수정 Low · 여러 부분·도입·자료 High
    try:
        ai = model_policy.resolve(job, ai_task, body)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    model, effort = ai["model"], ai["effort"]
    request = {"mode": "ai", "kinds": kinds, "targets": targets, "time_sec": body.get("time_sec"), "request": req_text, "model": model, "effort": effort,
               "ai": ai}

    def run(task):
        jb = db.q1("SELECT * FROM jobs WHERE id=?", (job["id"],))
        rd = _task_dir(jb, task["id"])
        task["_rd"] = rd
        texts = collect.texts(jb)
        recent = recent_usage(jb["id"])
        cands = assets.candidates([texts["qa"], texts["manuscript"], jb["title"]], recent=recent_groups(recent))
        from .. import media_use
        dec = media_use.load(jb["id"])  # v1.0.2(FIX-02·03): 처음 만든 뒤 ‘사용하지 않음’으로 바뀐 자료는 수정 요청 자료에서도 뺀다
        inv = {"items": [m for m in tl["media"].values() if not media_use.shorts_blocked(media_use.effective(m["name"], m.get("size"), dec))],
               "missing": []}
        images = prompts.prepare(rd, inv, cands, with_media=any(k in ("media", "scene", "intro", "ending", "thumbnail") for k in kinds))
        (rd / "자료" / prompts.REVISE_FILE).write_text(json.dumps({"kinds": kinds, "targets": targets, "request": req_text,
                                                                   "allowed": sorted(f"{a}.{b}" for a, b in allowed)}, ensure_ascii=False, indent=1), encoding="utf-8")
        prompt, pver = prompts.revise_prompt(tl, kinds, targets, req_text, allowed, cands, recent)
        patch = _run_codex(task, jb, rd, prompt, images if load_settings().get("codex_attach_images", True) else [], model, effort, pf["codex"], "patch.json")
        _apply_and_render(task, jb, v, tl, patch, allowed, "revise", request | {"prompt_version": pver}, {"patch.json": patch})

    out = _spawn(job, "revise", run, request, [m["path"] for m in tl["media"].values()])
    model_policy.remember(job["id"], ai)
    return out


def start_captions_ai(job: dict, body: dict) -> dict:
    """업로드 정보만 다시 만들기(Codex) — 영상·썸네일은 그대로(해시 확인)"""
    _eligible(job)
    v, tl = _current_or_409(job)
    pf = {"codex": None}
    st_all = codex_runner.status(refresh=True)
    if not st_all["installed"] or not st_all["auth"]["ok"] or not st_all["ready"]:
        raise HTTPException(400, st_all["auth"].get("detail") or "Codex를 쓸 수 없습니다.")
    if codex_runner.is_running():
        raise HTTPException(409, "다른 Codex 작업이 실행 중입니다.")
    pf["codex"] = st_all
    _prompt_ok("captions")
    try:
        ai = model_policy.resolve(job, "sf_captions", body)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    model, effort = ai["model"], ai["effort"]
    req_text = str(body.get("request") or "")[:2000]
    # v0.8.1(SF-06): 직접 고친 글은 사용자가 ‘바꾸기’를 고른 경우에만 AI 새 글로 바꾼다(기본: 그대로 둠)
    replace_edited = bool(body.get("replace_edited"))
    request = {"mode": "captions_ai", "request": req_text, "model": model, "effort": effort, "ai": ai, "replace_edited": replace_edited,
               "kept_edits": [] if replace_edited else sorted((tl["captions"].get("overrides") or {}).keys())}
    allowed = timeline.allowed_set(tl, ["captions"], [])

    def run(task):
        jb = db.q1("SELECT * FROM jobs WHERE id=?", (job["id"],))
        rd = _task_dir(jb, task["id"])
        task["_rd"] = rd
        (rd / "결과").mkdir(parents=True, exist_ok=True)
        (rd / "자료").mkdir(parents=True, exist_ok=True)
        (rd / "자료" / prompts.CAPTION_FILE).write_text(json.dumps({"request": req_text}, ensure_ascii=False), encoding="utf-8")
        texts = collect.texts(jb)
        prompt, pver = prompts.captions_prompt(jb, texts, tl, captions.blog_link(jb), req_text)
        raw = _run_codex(task, jb, rd, prompt, [], model, effort, pf["codex"], "captions.json")
        mat = captions.validate(raw)
        patch = {"schema": timeline.PATCH_SCHEMA, "status": "ok",
                 "changes": [{"target": "captions", "field": f, "new": mat[f]} for f in ("category", "place", "naver_clip", "youtube", "instagram")]
                 + ([{"target": "captions", "field": "overrides", "new": {}}] if replace_edited and tl["captions"].get("overrides") else [])}
        _apply_and_render(task, jb, v, tl, patch, allowed, "captions", request | {"prompt_version": pver}, {"captions_ai.json": raw})

    out = _spawn(job, "captions", run, request, [])
    model_policy.remember(job["id"], ai)
    return out


def start_captions_edit(job: dict, body: dict) -> dict:
    """소개글 직접 수정·저장 또는 블로그 링크 반영 → 업로드 정보만 새 버전(영상·썸네일 그대로)"""
    _eligible(job)
    v, tl = _current_or_409(job)
    ov = dict(tl["captions"].get("overrides") or {})
    edits = body.get("overrides") or {}
    for p, o in edits.items():
        if p not in captions.PLATFORMS or not isinstance(o, dict):
            raise HTTPException(400, "알 수 없는 플랫폼입니다.")
        o = {k: str(x)[:6000] for k, x in o.items() if k in ("body", "title", "studio_tags")}
        if o:
            ov[p] = o
    for p in body.get("reset") or []:
        ov.pop(p, None)
    # v0.9.0(SHORT-04): 인스타·유튜브 ‘상세 후기’ 줄 아래 블로그 게시물 주소 — 사용자가 넣거나 고치거나 비움(작업 게시 정보는 바꾸지 않음)
    link_edit = "blog_url" in body
    if link_edit:
        try:
            new_link = captions.clean_link(body.get("blog_url"))
        except captions.CaptionError as e:
            raise HTTPException(400, str(e)) from e
        if (new_link.get("url") or "") == ((tl["captions"].get("link") or {}).get("url") or ""):
            raise HTTPException(400, "블로그 게시물 주소가 지금과 같습니다.")
    if edits:  # v0.8.1(SF-06): 직접 고친 글도 같은 규칙으로 검사 — 다르면 확인을 받은 뒤에만 저장(글은 고치지 않음)
        trial = json.loads(json.dumps(tl["captions"]))
        trial["overrides"] = ov
        if link_edit:
            trial.pop("link", None)
            if new_link:
                trial["link"] = new_link
        a = captions.assemble(trial, job, load_settings())
        viol = {p: a["platforms"][p]["rule_violations"] for p in edits if a["platforms"].get(p, {}).get("rule_violations")}
        if viol and not body.get("confirm_rules"):
            raise HTTPException(409, {"code": "caption_rules", "message": "직접 고친 글이 업로드 정보 기본 규칙과 다릅니다. 확인하면 고친 글 그대로 저장합니다.",
                                      "violations": viol})
        for p in edits:
            if p in viol:
                ov[p]["confirmed"] = {"hash": captions.edit_hash(a["platforms"][p]), "at": db.now(), "violations": viol[p]}
    link_only = bool(body.get("refresh_link"))
    if not edits and not body.get("reset") and not link_only and not link_edit:
        raise HTTPException(400, "바꿀 내용이 없습니다.")
    allowed = timeline.allowed_set(tl, ["captions"], [])
    prepared = None
    patch = None
    if link_edit:
        # 주소만 바꿈(재료·직접 고친 글 그대로 + link) — 새 버전, 영상·썸네일 그대로
        ntl = json.loads(json.dumps(tl))
        if edits or body.get("reset"):
            ntl["captions"]["overrides"] = ov
        ntl["captions"].pop("link", None)
        if new_link:
            ntl["captions"]["link"] = new_link | {"at": db.now()}
        prepared = (ntl, [{"target": "captions", "field": "link", "old": (tl["captions"].get("link") or {}).get("url", ""),
                           "new": new_link.get("url", "")}])
    elif link_only and not edits and not body.get("reset"):
        cur_url = (json.loads((Path(v["dir"]) / "captions" / "captions.json").read_text(encoding="utf-8")).get("assembled") or {}).get("blog", {}).get("url", "")
        now_url = captions.effective_link(tl["captions"], job)["url"]
        if cur_url == now_url:
            raise HTTPException(400, "현재 버전의 블로그 링크가 이미 최신입니다(블로그 게시·주소 등록 뒤 다시 누르세요)." if now_url
                                else "이 회차의 블로그 게시글 주소가 아직 없습니다. 블로그 게시 후 게시 정보에 주소를 등록한 뒤 누르세요(주소를 만들지 않음).")
        # 재료는 그대로, 조립 때 쓰는 블로그 주소만 최신으로(새 버전 — 영상·썸네일 그대로)
        prepared = (json.loads(json.dumps(tl)), [{"target": "captions", "field": "blog_url", "old": cur_url, "new": now_url}])
    else:
        patch = {"status": "ok", "changes": [{"target": "captions", "field": "overrides", "new": ov}]}
        try:
            timeline.apply_patch(tl, patch, allowed)
        except timeline.PlanError as e:
            raise HTTPException(400, {"message": "바뀐 내용이 없거나 저장할 수 없습니다.", "problems": e.problems}) from e
    request = {"mode": "captions_edit", "platforms": sorted(edits), "reset": body.get("reset") or [], "refresh_link": link_only,
               "blog_url_edit": link_edit,
               "rules_confirmed": sorted(p for p in edits if (ov.get(p) or {}).get("confirmed"))}

    def run(task):
        jb = db.q1("SELECT * FROM jobs WHERE id=?", (job["id"],))
        _apply_and_render(task, jb, v, tl, patch, allowed, "captions", request, {}, prepared=prepared)

    return _spawn(job, "captions", run, request, [])


# ───────────────────────── 썸네일 선택·플랫폼 게시 체크
def select_thumbnail(job: dict, key: str) -> dict:
    v = version_row(job["id"])
    if not v:
        raise HTTPException(409, "완성된 숏폼이 없습니다.")
    if key not in assets.standard()["thumbnails"]["keys"] and key != "":
        raise HTTPException(400, "썸네일은 A~F 중에서 고르세요.")
    sel = Path(v["dir"]) / "selection.json"
    from .. import trial  # v0.9.3 TRIAL-01: 쓸 수 없는 위치면 DB도 바꾸지 않는다
    trial.check_write(sel, "숏폼 썸네일 선택 저장")
    with db.tx() as c:
        c.execute("UPDATE shortform_versions SET selected=? WHERE job_id=? AND version=?", (key, job["id"], v["version"]))
    tmp = sel.with_suffix(".tmp")
    tmp.write_text(json.dumps({"recommended": v["recommended"], "selected": key, "selected_at": db.now()}, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, sel)
    write_current(job)
    log(job["id"], "", "select", "done", f"v{v['version']:03d} 썸네일 {key or '선택 해제'}")
    return {"ok": True, "selected": key, "recommended": v["recommended"]}


_COVER_CACHE: dict = {}
_COVER_LOCK = threading.Lock()


def cover_info(job_id: int, v: int | None = None) -> dict:
    """SF-03: 플랫폼별 썸네일·커버 안내 + 썸네일 후보·첫 프레임의 미리보기 잘림 검사(읽기만, 결과 폴더 변경 없음)."""
    r = version_row(job_id, v)
    if not r:
        raise HTTPException(404, "완성된 숏폼이 없습니다.")
    p = Path(r["dir"]) / "timeline.json"
    if not p.is_file():
        raise HTTPException(404, f"결과 폴더를 찾을 수 없습니다: {p.parent}")
    tl = json.loads(p.read_text(encoding="utf-8"))
    assets.set_active(assets.standard_for(tl))
    key = (str(p), p.stat().st_mtime_ns, assets.active_id())
    with _COVER_LOCK:
        chk = _COVER_CACHE.get(key)
    if chk is None:
        chk = verify.cover_safe_check(tl)
        with _COVER_LOCK:
            if len(_COVER_CACHE) > 32:
                _COVER_CACHE.clear()
            _COVER_CACHE[key] = chk
    return {"version": r["version"], "guide": assets.cover_guide(), "check": chk, "selected": r["selected"] or "",
            "recommended": r["recommended"] or "", "cover": timeline.cover_key(tl) or None}


def set_platform(job: dict, platform: str, posted: bool, url: str = "") -> dict:
    if platform not in captions.PLATFORMS:
        raise HTTPException(400, "알 수 없는 플랫폼입니다.")
    url = (url or "").strip()
    if url and not url.startswith("https://"):
        raise HTTPException(400, "게시 주소는 https:// 로 시작해야 합니다.")
    r = row(job["id"])
    pl = db.jload(r["platforms"])
    before = pl.get(platform)
    pl[platform] = {"posted": bool(posted), "at": db.now() if posted else None, "url": url[:300],
                    "version": r["current_version"]}
    _save_row(job["id"], platforms=db.jdump(pl))
    log(job["id"], "", "platform", "done", f"{platform} {'게시함' if posted else '게시 안 함'}", {"before": before, "after": pl[platform]})
    return {"ok": True, "platforms": pl}


def set_media_dir(job: dict, path: str) -> dict:
    p = (path or "").strip().strip('"')
    if p and (not Path(p).is_absolute() or not Path(p).is_dir()):
        raise HTTPException(400, "이 PC에 있는 폴더의 전체 경로를 적어주세요.")
    _save_row(job["id"], media_dir=p)
    return media_check(job)


def media_check(job: dict) -> dict:
    inv = collect.inventory(job, row(job["id"])["media_dir"], purpose="shorts")
    return {"items": [{k: m.get(k) for k in ("id", "name", "kind", "found_by", "duration", "use_rule")} for m in inv["items"]],
            "missing": inv["missing"], "use_skipped": inv["use_skipped"], "searched": inv["searched"], "media_dir": row(job["id"])["media_dir"],
            "supplement_dir": str(collect.supplement_dir(job))}


def set_with_blog(job: dict, on: bool) -> dict:
    _eligible(job)
    extra = db.jload(job["extra"])
    extra["shortform_with"] = bool(on)
    with db.tx() as c:
        c.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(extra), job["id"]))
    return {"ok": True, "with_blog": bool(on)}


_CHAIN_LOCK = threading.Lock()
CHAIN_REASON = {  # v0.8.1(SF-05): 블로그와 함께 제작을 건너뛴 이유(기록·화면 안내용)
    "blog_cancelled": "블로그 제작이 취소됨",
    "blog_failed": "블로그 제작이 실패함",
    "blog_partial": "블로그 결과가 일부만 완성됨 — 사용자 확인 전 자동 시작 안 함",
    "blog_review": "블로그 결과에 검수가 필요함 — 사용자 확인 전 자동 시작 안 함",
    "blog_state_unknown": "블로그 제작 결과 상태를 확인할 수 없음",
    "no_manuscript": "이번 블로그 제작에서 원고를 가져오지 못함(이전 원고는 근거로 쓰지 않음)",
    "no_media": "숏폼에 쓸 방문 사진·영상이 없음",
    "stale_run": "끝난 제작이 이 작업의 현재 제작이 아님",
}


def chain_decision(job: dict, rec: dict) -> tuple[bool, str, str]:
    """블로그 Codex 결과(rec)로 숏폼을 자동으로 이어서 시작해도 되는지. (시작 여부, 이유 코드, 안내 문구)
    정상 완료(done) + 이번 제작에서 원고를 실제로 가져옴 + 방문 자료가 있을 때만 True.
    실패·취소(이유 no_output 포함)는 막고, 일부 완성·검수 필요는 사용자 확인 전이므로 자동 시작하지 않는다."""
    state, reason = rec.get("state"), str(rec.get("reason") or "")
    tail = " 숏폼 탭에서 직접 시작할 수 있습니다."
    if state == "cancelled":
        return False, "blog_cancelled", CHAIN_REASON["blog_cancelled"] + "되어 숏폼은 시작하지 않았습니다." + tail
    if state == "failed":
        return False, "blog_failed", f"블로그 제작이 실패({reason or '원인 미상'})하여 숏폼은 시작하지 않았습니다." + tail
    if state in ("partial", "review"):
        code = "blog_" + state
        return False, code, CHAIN_REASON[code] + ". 블로그 결과를 확인한 뒤" + tail
    if state != "done":
        return False, "blog_state_unknown", f"{CHAIN_REASON['blog_state_unknown']}({state}).{tail}"
    run = rec.get("run")
    gs = db.jload(job.get("gen_state"))
    if not run or gs.get("run") != run:
        return False, "stale_run", CHAIN_REASON["stale_run"] + "." + tail
    if not (rec.get("import") or {}).get("manuscript_imported"):
        return False, "no_manuscript", CHAIN_REASON["no_manuscript"] + "." + tail
    n = db.q1("SELECT COUNT(*) AS n FROM media WHERE job_id=? AND excluded=0 AND kind IN ('image','video')", (job["id"],))
    if not n or not n["n"]:
        return False, "no_media", CHAIN_REASON["no_media"] + "." + tail
    return True, "ok", ""


def after_blog(job_id: int, kind: str, rec: dict) -> None:
    """블로그 Codex 제작이 끝난 뒤(‘아래툰 숏폼 함께 제작’을 고른 경우) 숏폼을 이어서 시작.
    블로그 결과에는 손대지 않는다. v0.8.1(SF-05): 정상 완료·이번 원고·방문 자료가 모두 있을 때만 시작하고,
    그 밖에는 이유 코드와 안내를 남긴다. 같은 제작(run)에 대한 중복 호출·재시작은 한 번만 처리한다(잠금 안에서 먼저 표시)."""
    if kind != "initial":
        return
    run = rec.get("run")
    state = rec.get("state")
    with _CHAIN_LOCK:
        j = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
        if not j or j["category_id"] != RESTAURANT:
            return
        extra = db.jload(j["extra"])
        prev = extra.get("shortform_chain") or {}
        if run and prev.get("run") == run:
            return  # 같은 제작 완료 알림이 다시 옴 — 이미 처리함
        if not extra.get("shortform_with"):
            return
        ok, code, msg = chain_decision(j, rec)
        extra["shortform_with"] = False  # 한 번만 이어서 실행(시작 여부와 관계없이 먼저 내림)
        extra["shortform_chain"] = {"at": db.now(), "run": run, "blog_state": state, "blog_reason": rec.get("reason"),
                                    "code": code, "started": False, "pending": ok, "message": msg or "블로그 제작이 끝나 숏폼 시작을 준비합니다."}
        with db.tx() as c:
            c.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(extra), job_id))
    if not ok:
        log(job_id, "", "chain", "skip", msg, {"code": code, "run": run, "blog_state": state, "blog_reason": rec.get("reason")})
        return

    def note(msg: str, started: bool) -> None:
        jj = db.q1("SELECT extra FROM jobs WHERE id=?", (job_id,))
        ex = db.jload(jj["extra"])
        ch = ex.get("shortform_chain") or {}
        ch.update({"at": db.now(), "started": started, "pending": False, "message": msg, "code": "started" if started else "start_failed"})
        ex["shortform_chain"] = ch
        with db.tx() as c:
            c.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(ex), job_id))
        log(job_id, "", "chain", "start" if started else "skip", msg, {"code": ch["code"], "run": run})

    # v0.8.1 AI-02: 숏폼은 블로그 실행 모델을 물려받지 않고 숏폼 정책(작업별 저장값 → ‘새 숏폼 기획’ 추천)을 따로 적용

    def later():
        deadline = time.time() + 600
        while time.time() < deadline and codex_runner.is_running():
            time.sleep(1.0)
        jb = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
        try:
            start_create(jb, {"trigger": "with_blog"})
            note("블로그 제작이 끝나 숏폼 제작을 이어서 시작했습니다.", True)
        except HTTPException as e:
            msg = e.detail if isinstance(e.detail, str) else json.dumps(e.detail, ensure_ascii=False)
            note(f"숏폼을 이어서 시작하지 못했습니다: {msg}", False)
            r = row(job_id)
            _save_row(job_id, state="failed" if not r["current_version"] else r["state"],
                      last_task=db.jdump({"kind": "create", "state": "failed", "message": f"이어서 시작하지 못함: {msg}", "ended": db.now()}))
        except Exception as e:  # noqa: BLE001
            note(f"숏폼을 이어서 시작하지 못했습니다({e.__class__.__name__}).", False)

    threading.Thread(target=later, daemon=True).start()
