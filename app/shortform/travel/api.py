"""여행 쇼츠 API(/api/jobs/{id}/travel/…). 블로그 상태·원고·맛집 숏폼은 바꾸지 않는다."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response

from ... import db
from ...config import is_within
from . import flow as F

router = APIRouter()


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


@router.get("/api/jobs/{job_id}/travel")
def api_status(job_id: int):
    j = _job(job_id)
    F.eligible(j)
    return F.status(j)


@router.get("/api/jobs/{job_id}/travel/analyze")
def api_analyze(job_id: int):
    """일차·장소·미디어 자동 분석과 단위 제안(AI 없음 · 아무것도 바꾸지 않음)"""
    return F.analyze(_job(job_id))


@router.get("/api/jobs/{job_id}/travel/media")
def api_media(job_id: int):
    """찾은 사진·영상(원본 위치는 읽기만) — 여행 기준(일차·장소)으로 센다(맛집 사진 표 기준이 아님)."""
    j = _job(job_id)
    F.eligible(j)
    md = F.media_dir(j)
    if not md:
        return {"media_dir": "", "items": [], "missing": [], "unassigned": 0}
    an = F.analyze(j)
    return {"media_dir": str(md), "items": an["media"], "missing": an["missing"],
            "unassigned": sum(1 for m in an["media"] if not m.get("day"))}


@router.post("/api/jobs/{job_id}/travel/media-dir")
async def api_media_dir(job_id: int, request: Request):
    """원본 사진·영상 폴더 지정(맛집 숏폼과 같은 저장 칸 — 여행 작업에서만 이 경로로 바꾼다)"""
    from .. import flow as sf
    j = _job(job_id)
    F.eligible(j)
    F._busy_guard(j)
    b = await _body(request)
    return sf.set_media_dir(j, str(b.get("path") or ""))


@router.get("/api/jobs/{job_id}/travel/media-places")
def api_media_places(job_id: int):
    """v1.0.1 미디어 장소 확인 목록 — 장소 미확인 영상·사진, 후보(근거 문장), 사용자 확인 기록(AI 없음·바꾸지 않음)"""
    return F.media_places(_job(job_id))


@router.post("/api/jobs/{job_id}/travel/media-place")
async def api_media_place(job_id: int, request: Request):
    """사용자 확인: {media, day, place(장소 이름 — 비우면 일차만), exclude} — 원본 파일은 그대로, 이 작업의 확인 기록에만 저장"""
    return F.confirm_media_place(_job(job_id), await _body(request))


@router.post("/api/jobs/{job_id}/travel/media-use")
async def api_media_use(job_id: int, request: Request):
    """v1.0.1 보완 — 파일 이름 용도 결정: {media, use: all|shorts_only|banned|''(파일 이름 기준으로 되돌림)}. 원본 파일·이름은 그대로"""
    return F.decide_media_use(_job(job_id), await _body(request))


@router.get("/api/jobs/{job_id}/travel/media-frame/{mid}")
def api_media_frame(job_id: int, mid: str, t: float = 0.0):
    return Response(F.media_frame(_job(job_id), mid, t), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.post("/api/jobs/{job_id}/travel/units")
async def api_units(job_id: int, request: Request):
    """사용자가 확인한 일차 단위 만들기 — {"groups": [[1], [2, 3]]}(합치기는 확인한 것만)"""
    b = await _body(request)
    return F.save_units(_job(job_id), b.get("groups") or [])


@router.delete("/api/jobs/{job_id}/travel/units/{key}")
def api_unit_delete(job_id: int, key: str):
    return F.remove_unit(_job(job_id), key)


@router.post("/api/jobs/{job_id}/travel/{key}/auto")
async def api_auto(job_id: int, key: str, request: Request):
    """기본 자동 구성(AI 0회) → 초안"""
    b = await _body(request)
    return F.auto_draft(_job(job_id), key, float(b.get("target_sec") or 22))


@router.get("/api/jobs/{job_id}/travel/{key}/draft")
def api_draft(job_id: int, key: str):
    return F.draft_view(_job(job_id), key)


@router.post("/api/jobs/{job_id}/travel/{key}/edit")
async def api_edit(job_id: int, key: str, request: Request):
    """직접 수정(AI 0회) — {"edits": [...], "target_sec": 22}"""
    b = await _body(request)
    edits = b.get("edits")
    if not isinstance(edits, list) or not edits:
        raise HTTPException(400, "바꿀 내용(edits)이 없습니다.")
    return F.edit_draft(_job(job_id), key, edits, b.get("target_sec"))


@router.post("/api/jobs/{job_id}/travel/{key}/ai")
async def api_ai(job_id: int, key: str, request: Request):
    """AI 자동 구성 또는 자연어 수정 요청(Codex 1회, 결과는 초안에만) — {"request": "…", "model", "effort"}"""
    b = await _body(request)
    return F.start_ai(_job(job_id), key, b)


@router.post("/api/jobs/{job_id}/travel/{key}/render")
async def api_render(job_id: int, key: str, request: Request):
    """초안 렌더 → 자동 검수 → 새 버전(AI 0회 · 바뀐 조각만 새로 그림)"""
    b = await _body(request)
    return F.start_render(_job(job_id), key, b)


@router.post("/api/jobs/{job_id}/travel/cancel")
def api_cancel(job_id: int):
    return F.cancel(_job(job_id))


@router.post("/api/jobs/{job_id}/travel/{key}/restore/{v}")
def api_restore(job_id: int, key: str, v: int):
    return F.restore(_job(job_id), key, v)


@router.post("/api/jobs/{job_id}/travel/{key}/cover")
async def api_cover(job_id: int, key: str, request: Request):
    b = await _body(request)
    return F.select_cover(_job(job_id), key, str(b.get("key") or ""))


def _safe(d: Path, rel: str) -> Path:
    p = (d / rel).resolve()
    if not is_within(p, d.resolve()) or not p.is_file():
        raise HTTPException(404, "파일을 찾을 수 없습니다.")
    return p


@router.get("/api/jobs/{job_id}/travel/{key}/file")
def api_file(job_id: int, key: str, path: str, v: int | None = None, download: int = 0):
    j = _job(job_id)
    p = _safe(F.version_dir(j, key, v), path)
    return FileResponse(p, filename=p.name if download else None, headers={"Cache-Control": "no-store"})


@router.get("/api/jobs/{job_id}/travel/{key}/media/{mid}")
def api_media_thumb(job_id: int, key: str, mid: str):
    """초안의 미디어 미리보기(사진은 축소 JPG, 영상은 첫 장면) — 원본은 읽기만."""
    from PIL import Image, ImageOps
    from . import render as R
    j = _job(job_id)
    u = F.unit(j["id"], key)
    m = (u["plan"] or {}).get("media", {}).get(mid)
    if not m:
        raise HTTPException(404, "미디어를 찾을 수 없습니다.")
    try:
        if m["kind"] == "image":
            with Image.open(m["path"]) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
                im.thumbnail((360, 640))
        else:
            im = R.media_frame(m, min(1.0, float(m.get("duration") or 1) / 2), .5).convert("RGB")
            im.thumbnail((360, 640))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(404, f"미리보기를 만들지 못했습니다({e.__class__.__name__}).") from e
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=80)
    return Response(buf.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/api/jobs/{job_id}/travel/download")
def api_download(job_id: int, unit: str = "", what: str = "all"):
    """unit 지정: 그 일차 현재 버전(what=video|covers|all), 비우면 모든 일차 현재 버전 ZIP. 원본 파일은 그대로."""
    from ...media import safe_name
    j = _job(job_id)
    keys = [unit] if unit else [u["unit_key"] for u in F.units(j["id"]) if u["current_version"]]
    if not keys:
        raise HTTPException(404, "내려받을 결과가 없습니다.")
    files: list[tuple[str, Path]] = []
    for k in keys:
        u = F.unit(j["id"], k)
        v = F.version_row(u)
        if not v:
            continue
        d = Path(v["dir"])
        pre = f"{k}_v{v['version']:03d}/"
        if what in ("video", "all") and (d / "video.mp4").is_file():
            files.append((pre + f"{k}.mp4", d / "video.mp4"))
        if what in ("covers", "all"):
            files += [(pre + f"covers/{p.name}", p) for p in sorted((d / "covers").glob("*.jpg"))]
        if what == "all":
            files += [(pre + n, d / n) for n in ("plan.json", "manifest.json", "verification.json") if (d / n).is_file()]
    if not files:
        raise HTTPException(404, "내려받을 파일이 없습니다.")
    if unit and what == "video" and len(files) == 1:
        return FileResponse(files[0][1], filename=safe_name(f"아래툰여행_{j['title']}_{unit}.mp4"))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for arc, p in files:
            z.write(p, arc)
    name = safe_name(f"아래툰여행_{j['title']}_{unit or '전체일차'}.zip")
    return Response(buf.getvalue(), media_type="application/zip", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})
