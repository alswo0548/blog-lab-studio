"""숏폼 API(/api/jobs/{id}/shortform/…, /api/shortform/…). 블로그 API·상태는 바꾸지 않는다."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response

from .. import codex_runner, db
from ..config import is_within
from . import assets, captions, collect, flow, timeline

router = APIRouter()
SUPPLEMENT_MAX = 600 * 1024 * 1024
SUPPLEMENT_EXT = collect.IMG | collect.VID


def _job(job_id: int) -> dict:
    j = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not j:
        raise HTTPException(404, "작업을 찾을 수 없습니다.")
    return j


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except Exception:  # noqa: BLE001
        b = {}
    if not isinstance(b, dict):
        raise HTTPException(400, "요청 형식이 올바르지 않습니다.")
    return b


# ───────────────────────── 공통
@router.get("/api/shortform/assets")
def api_assets():
    """아래툰 자산 연결 상태(경로·글꼴·효과음·캐릭터 인덱스) — 읽기만"""
    return assets.status()


@router.get("/api/shortform/meta")
def api_meta():
    st = assets.standard()
    return {"kinds": {k: v[0] for k, v in timeline.KINDS.items()}, "positions": {k: {"approved": p.get("approved", True), "label": p.get("label", k)}
                                                                              for k, p in st["positions"].items()},
            "sfx": [s["id"] for s in assets.sfx_list()] if assets.root(required=False) else [],
            "standard": {"id": st["id"], "version": st["standard_version"], "approval": st["approval"],
                         # v0.8.1: 화면 문구는 기준 값으로(‘18초 안팎’ 같은 고정 문구 대신)
                         "seconds": [round(f / st["video"]["fps"]) for f in st["tempo"]["allowed_frames"]],
                         "canvas": st["video"]["canvas"], "fps": st["video"]["fps"],
                         "ending_lines": (st.get("ending") or {}).get("lines") or []},
            "platforms": {p: {"label": c["label"], "brand": c["brand"], "file": c["file"]} for p, c in captions.config()["platforms"].items()},
            "busy": flow.task_public(flow.busy_task()["job_id"]) if flow.busy_task() else None}


# ───────────────────────── v0.8.1 AI-01/02 작업별 모델·추론 강도 추천(이 PC Codex CLI 모델 캐시 기준)
@router.get("/api/ai/policy")
def api_ai_policy():
    from .. import model_policy
    return model_policy.table()


@router.get("/api/jobs/{job_id}/ai-choice")
def api_ai_choice(job_id: int, task: str, kinds: str = "", targets: str = ""):
    """확인 창용: 이 작업 종류의 추천과 이 작업에서 지난번에 고른 값. task=sf_revise면 유형·대상으로 간단/복합을 정한다."""
    from .. import model_policy
    j = _job(job_id)
    if task == "sf_revise":
        task = model_policy.revise_task([k for k in kinds.split(",") if k], [t for t in targets.split(",") if t])
    return {"task": task, "recommend": model_policy.recommend(task), "saved": model_policy.saved(j, task)}


# ───────────────────────── v0.8.1 SF-07 숏폼 프롬프트 관리(내장 프롬프트는 그대로, 사용자 글은 버전별)
@router.get("/api/shortform/prompts")
def api_prompts():
    from . import prompt_store
    return prompt_store.overview()


@router.put("/api/shortform/prompts/{name}")
async def api_prompt_save(name: str, request: Request):
    from . import prompt_store
    b = await _body(request)
    return prompt_store.save(name, str(b.get("text") or ""), str(b.get("note") or ""))


@router.post("/api/shortform/prompts/{name}/default")
def api_prompt_default(name: str):
    from . import prompt_store
    return prompt_store.restore_default(name)


@router.post("/api/shortform/prompts/{name}/use")
async def api_prompt_use(name: str, request: Request):
    from . import prompt_store
    b = await _body(request)
    try:
        v = int(b.get("v"))
    except (TypeError, ValueError) as e:
        raise HTTPException(400, "버전 번호가 필요합니다.") from e
    return prompt_store.use_version(name, v)


@router.get("/api/shortform/jobs")
def api_list():
    """숏폼 상태 목록(작업 목록 표시용)"""
    rows = db.q("SELECT job_id, state, current_version, updated_at, platforms FROM shortforms")
    return {str(r["job_id"]): {"state": r["state"], "label": flow.STATE_LABEL.get(r["state"]), "has_current": bool(r["current_version"]),
                               "version": r["current_version"], "updated_at": r["updated_at"],
                               "posted": [p for p, v in db.jload(r["platforms"]).items() if v.get("posted")]} for r in rows}


# ───────────────────────── 작업별
@router.get("/api/jobs/{job_id}/shortform")
def api_status(job_id: int):
    return flow.status(job_id)


@router.get("/api/jobs/{job_id}/shortform/media")
def api_media(job_id: int):
    j = _job(job_id)
    flow._eligible(j)
    return flow.media_check(j)


@router.post("/api/jobs/{job_id}/shortform/media-dir")
async def api_media_dir(job_id: int, request: Request):
    j = _job(job_id)
    flow._eligible(j)
    b = await _body(request)
    return flow.set_media_dir(j, str(b.get("path") or ""))


@router.post("/api/jobs/{job_id}/shortform/supplement")
async def api_supplement(job_id: int, files: list[UploadFile] = File(...)):
    """찾지 못한 원본만 보충(결과/<작업>/숏폼/보충자료/ — 같은 이름은 덮어쓰지 않고 건너뜀)"""
    from ..media import safe_name
    j = _job(job_id)
    flow._eligible(j)
    d = collect.supplement_dir(j)
    d.mkdir(parents=True, exist_ok=True)
    saved, skipped = [], []
    for f in files:
        name = safe_name(Path(f.filename or "file").name)
        if Path(name).suffix.lower() not in SUPPLEMENT_EXT:
            skipped.append(f"{name}(사진·영상 아님)")
            continue
        dst = d / name
        if dst.exists():
            skipped.append(f"{name}(이미 있음 — 덮어쓰지 않음)")
            continue
        tmp = dst.with_name(dst.name + ".part")
        size = 0
        try:
            with open(tmp, "wb") as out:
                while chunk := await f.read(1 << 20):
                    size += len(chunk)
                    if size > SUPPLEMENT_MAX:
                        raise HTTPException(400, f"{name}: 파일이 너무 큽니다(600MB 초과).")
                    out.write(chunk)
            tmp.replace(dst)
            saved.append(name)
        finally:
            tmp.unlink(missing_ok=True)
    return {"saved": saved, "skipped": skipped, **flow.media_check(j)}


@router.post("/api/jobs/{job_id}/shortform/with-blog")
async def api_with_blog(job_id: int, request: Request):
    j = _job(job_id)
    b = await _body(request)
    return flow.set_with_blog(j, bool(b.get("on")))


@router.post("/api/jobs/{job_id}/shortform/create")
async def api_create(job_id: int, request: Request):
    j = _job(job_id)
    b = await _body(request)
    return flow.start_create(j, b)


@router.post("/api/jobs/{job_id}/shortform/revise")
async def api_revise(job_id: int, request: Request):
    j = _job(job_id)
    b = await _body(request)
    if b.get("mode") == "direct":
        return flow.start_direct(j, b)
    return flow.start_ai_revise(j, b)


@router.post("/api/jobs/{job_id}/shortform/captions")
async def api_captions(job_id: int, request: Request):
    """업로드 정보: mode=ai(Codex로 다시 만들기) | edit(직접 수정·저장·되돌리기) | link(블로그 링크 반영) — 영상은 그대로"""
    j = _job(job_id)
    b = await _body(request)
    mode = b.get("mode")
    if mode == "ai":
        return flow.start_captions_ai(j, b)
    if mode == "link":
        return flow.start_captions_edit(j, {"refresh_link": True})
    return flow.start_captions_edit(j, b)


@router.post("/api/jobs/{job_id}/shortform/select")
async def api_select(job_id: int, request: Request):
    j = _job(job_id)
    b = await _body(request)
    return flow.select_thumbnail(j, str(b.get("key") or ""))


@router.post("/api/jobs/{job_id}/shortform/platform")
async def api_platform(job_id: int, request: Request):
    j = _job(job_id)
    b = await _body(request)
    return flow.set_platform(j, str(b.get("platform") or ""), bool(b.get("posted")), str(b.get("url") or ""))


@router.post("/api/jobs/{job_id}/shortform/cancel")
def api_cancel(job_id: int):
    _job(job_id)
    return flow.cancel(job_id)


@router.post("/api/jobs/{job_id}/shortform/codex/recheck")
def api_recheck(job_id: int):
    """숏폼 Codex 프로세스 ‘종료 다시 확인’(블로그와 같은 규칙)"""
    _job(job_id)
    return codex_runner.cancel(flow.codex_key(job_id))


@router.get("/api/jobs/{job_id}/shortform/log")
def api_log(job_id: int):
    _job(job_id)
    rows = db.q("SELECT task, kind, state, message, created_at FROM shortform_log WHERE job_id=? ORDER BY id DESC LIMIT 60", (job_id,))
    return rows


@router.get("/api/jobs/{job_id}/shortform/compare")
def api_compare(job_id: int, v: int, base: int | None = None):
    """두 버전 타임라인 비교(수정 전·후)"""
    _job(job_id)
    a = flow.version_row(job_id, v)
    if not a:
        raise HTTPException(404, "버전을 찾을 수 없습니다.")
    base = base or a["parent"]
    b = flow.version_row(job_id, base) if base else None
    if not b:
        return {"version": v, "base": None, "diff": []}
    return {"version": v, "base": base, "diff": timeline.compare(flow.load_timeline(b), flow.load_timeline(a)),
            "request": a["request"], "kind": a["kind"]}


def _vdir(job_id: int, v: int | None) -> Path:
    r = flow.version_row(job_id, v)
    if not r:
        raise HTTPException(404, "숏폼 결과가 없습니다.")
    d = Path(r["dir"])
    if not d.is_dir():
        raise HTTPException(404, f"결과 폴더를 찾을 수 없습니다: {d}")
    return d


def _safe_file(d: Path, rel: str) -> Path:
    p = (d / rel).resolve()
    if not is_within(p, d.resolve()) or not p.is_file():
        raise HTTPException(404, "파일을 찾을 수 없습니다.")
    return p


@router.get("/api/jobs/{job_id}/shortform/file")
def api_file(job_id: int, path: str, v: int | None = None, download: int = 0):
    """버전 폴더 안 파일 보기(영상 재생은 Range 지원)"""
    _job(job_id)
    p = _safe_file(_vdir(job_id, v), path)
    return FileResponse(p, filename=p.name if download else None, headers={"Cache-Control": "no-store"})


@router.get("/api/jobs/{job_id}/shortform/cover")
def api_cover(job_id: int, v: int | None = None):
    """SF-03: 플랫폼별 썸네일·커버 안내 + 미리보기 잘림 검사(읽기만)"""
    _job(job_id)
    return flow.cover_info(job_id, v)


@router.get("/api/jobs/{job_id}/shortform/frame0")
def api_frame0(job_id: int, v: int | None = None):
    """영상 첫 프레임 JPG(미리보기용 — 디코딩만, 파일을 만들지 않음)"""
    import subprocess
    from ..config import ffmpeg_path
    _job(job_id)
    d = _vdir(job_id, v)
    vids = sorted((d / "video").glob("*.mp4"))
    if not vids or not ffmpeg_path():
        raise HTTPException(404, "영상 또는 ffmpeg를 찾을 수 없습니다.")
    r = subprocess.run([ffmpeg_path(), "-v", "error", "-i", str(vids[0]), "-frames:v", "1", "-vf", "scale=540:960", "-q:v", "3",
                        "-f", "image2pipe", "-vcodec", "mjpeg", "-"], capture_output=True, timeout=60,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0 or not r.stdout:
        raise HTTPException(500, "첫 프레임을 읽지 못했습니다.")
    return Response(r.stdout, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/api/jobs/{job_id}/shortform/download")
def api_download(job_id: int, what: str = "all", v: int | None = None, key: str = ""):
    """what: video | thumbs | captions | all — 묶음은 ZIP(원본 파일은 그대로) · thumb — 썸네일 한 장(key 없으면 선택한 썸네일)"""
    j = _job(job_id)
    d = _vdir(job_id, v)
    r = flow.version_row(job_id, v)
    if what == "thumb":
        from urllib.parse import quote
        from ..media import safe_name
        k = (key or r["selected"] or "").strip().upper()
        if not k:
            raise HTTPException(409, "고른 썸네일이 없습니다. 썸네일 후보에서 하나를 고른 뒤 내려받으세요.")
        if k not in assets.standard()["thumbnails"]["keys"]:
            raise HTTPException(400, "썸네일은 A~F 중에서 고르세요.")
        p = _safe_file(d, f"thumbnails/{k}.jpg")
        tag = "선택" if k == (r["selected"] or "") else "후보"
        name = safe_name(f"아래툰숏폼_{j['title']}_v{r['version']:03d}_썸네일{k}_{tag}.jpg")
        return FileResponse(p, media_type="image/jpeg", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})
    files: list[tuple[str, Path]] = []
    if what in ("video", "all"):
        files += [(f"video/{f.name}", f) for f in sorted((d / "video").glob("*.mp4"))]
    if what in ("thumbs", "all"):
        files += [(f"thumbnails/{f.name}", f) for f in sorted((d / "thumbnails").glob("*.jpg"))]
    if what in ("captions", "all"):
        files += [(f"captions/{f.name}", f) for f in sorted((d / "captions").glob("*.txt"))]
    if what == "all":
        files += [(n, d / n) for n in ("timeline.json", "manifest.json", "verification.json", "selection.json") if (d / n).is_file()]
    if not files:
        raise HTTPException(404, "내려받을 파일이 없습니다.")
    if what == "video" and len(files) == 1:
        return FileResponse(files[0][1], filename=files[0][1].name)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for arc, p in files:
            z.write(p, arc)
    from urllib.parse import quote
    from ..media import safe_name
    name = safe_name(f"아래툰숏폼_{j['title']}_v{r['version']:03d}_{ {'thumbs': '썸네일', 'captions': '업로드정보', 'all': '전체'}.get(what, what)}.zip")
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@router.get("/api/jobs/{job_id}/shortform/captions/{platform}")
def api_caption_file(job_id: int, platform: str, v: int | None = None):
    """플랫폼별 업로드 정보 .txt 내려받기"""
    _job(job_id)
    if platform not in captions.PLATFORMS:
        raise HTTPException(404, "알 수 없는 플랫폼입니다.")
    d = _vdir(job_id, v)
    p = _safe_file(d, f"captions/{captions.config()['platforms'][platform]['file']}")
    return FileResponse(p, filename=p.name, media_type="text/plain; charset=utf-8")


@router.get("/api/jobs/{job_id}/shortform/version/{v}")
def api_version(job_id: int, v: int):
    j = _job(job_id)
    r = flow.version_row(job_id, v)
    if not r:
        raise HTTPException(404, "버전을 찾을 수 없습니다.")
    return flow.current_detail(j, r) | {"kind": r["kind"], "parent": r["parent"], "request": r["request"], "changes": r["changes"],
                                        "created_at": r["created_at"], "is_current": r["version"] == flow.row(job_id)["current_version"]}


@router.post("/api/jobs/{job_id}/shortform/current")
async def api_set_current(job_id: int, request: Request):
    """이전 버전을 현재 버전으로(파일은 그대로 — 표시·다운로드 기준만 바꿈)"""
    j = _job(job_id)
    b = await _body(request)
    v = int(b.get("version") or 0)
    if not flow.version_row(job_id, v):
        raise HTTPException(404, "버전을 찾을 수 없습니다.")
    if flow.task_public(job_id) and flow.task_public(job_id)["state"] == "running":
        raise HTTPException(409, "숏폼 작업이 진행 중입니다.")
    flow._save_row(job_id, current_version=v, state="done")
    flow.write_current(j)
    flow.log(job_id, "", "current", "done", f"현재 버전을 v{v:03d}(으)로 바꿈")
    return flow.status(job_id)
