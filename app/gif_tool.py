"""v0.7.0(BL-04) 작업과 무관한 단독 영상 → GIF 변환기.

- 올린 영상은 data/work/gif_tool/ 아래 사본으로만 둔다(원본 파일은 PC에서 그대로). 임시 자료 정리 대상.
- 변환 결과는 저장 위치(설정 gif_tool_dir, 비우면 결과 폴더/GIF 변환)에 새 이름으로 만든다 — 같은 이름이 있으면 덮어쓰지 않고 번호를 붙인다.
- FFmpeg(무료)를 그대로 쓴다(app.gif.make_gif). 한 번에 하나씩 변환한다(동시 변환으로 PC가 느려지지 않게).
- 작업 안의 GIF 기능(/api/media/{id}/gif)은 그대로 둔다.
"""
from __future__ import annotations

import io
import os
import secrets
import sys
import threading
import zipfile
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response

from . import gif, media
from .config import VIDEO_EXT, WORK, check_results_dir, load_settings, results_root

router = APIRouter()
UPLOADS = WORK / "gif_tool"
_lock = threading.Lock()
MAX_UPLOAD = 2 * 1024**3
# 블로그에 맞는 기본값: 가로 480px · 12fps · 최대 6초(네이버 블로그 GIF는 용량이 크면 느려진다)
DEFAULTS = {"width": 480, "fps": 12, "seconds": 6, "colors": 128}


def out_dir() -> Path:
    s = (load_settings().get("gif_tool_dir") or "").strip()
    p = check_results_dir(Path(s)) if s else results_root() / "GIF 변환"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _item_dir(item_id: str) -> Path:
    if not item_id.isalnum() or len(item_id) > 40:
        raise HTTPException(400, "잘못된 항목입니다.")
    d = UPLOADS / item_id
    if not d.is_dir():
        raise HTTPException(404, "올린 영상을 찾을 수 없습니다(정리되었을 수 있습니다). 다시 올려 주세요.")
    return d


def _src(item_id: str) -> Path:
    d = _item_dir(item_id)
    vids = [p for p in d.iterdir() if p.suffix.lower() in VIDEO_EXT]
    if not vids:
        raise HTTPException(404, "영상 파일이 없습니다.")
    return vids[0]


@router.get("/api/gif-tool/settings")
def api_settings():
    try:
        d = str(out_dir())
        err = ""
    except ValueError as e:
        d, err = "", str(e)
    return {"defaults": DEFAULTS, "out_dir": d, "error": err, "custom": bool(load_settings().get("gif_tool_dir"))}


@router.post("/api/gif-tool/upload")
async def api_upload(files: list[UploadFile] = File(...)):
    """영상 여러 개 올리기(끌어다 놓기·파일 선택). 사본만 만들고 원본은 건드리지 않는다."""
    out, skipped = [], []
    UPLOADS.mkdir(parents=True, exist_ok=True)
    for f in files:
        name = media.safe_name(media.fix_mojibake(Path(f.filename or "video.mp4").name))
        if Path(name).suffix.lower() not in VIDEO_EXT:
            skipped.append({"name": name, "reason": "MP4·MOV·M4V 영상만 변환할 수 있습니다."})
            continue
        iid = secrets.token_hex(8)
        d = UPLOADS / iid
        d.mkdir(parents=True)
        dst = d / name
        size = 0
        with open(dst, "wb") as w:
            while chunk := await f.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    break
                w.write(chunk)
        if size > MAX_UPLOAD:
            dst.unlink(missing_ok=True)
            d.rmdir()
            skipped.append({"name": name, "reason": "영상 하나는 2GB 이하만 올릴 수 있습니다."})
            continue
        info = media.video_info(dst)
        out.append({"id": iid, "name": name, "size": size, "duration": info.get("duration"),
                    "width": info.get("width"), "height": info.get("height")})
    return {"items": out, "skipped": skipped}


@router.get("/api/gif-tool/source/{item_id}")
def api_source(item_id: str):
    return FileResponse(_src(item_id))


@router.post("/api/gif-tool/convert/{item_id}")
async def api_convert(item_id: str, request: Request):
    b = await request.json()
    src = _src(item_id)
    if not _lock.acquire(timeout=600):
        raise HTTPException(409, "다른 영상을 변환하는 중입니다. 잠시 뒤 다시 시도하세요.")
    try:
        start = float(b.get("start", 0))
        end = float(b.get("end", start + DEFAULTS["seconds"]))
        d = out_dir()
        tmp = UPLOADS / item_id / "out"
        made = gif.make_gif(src, tmp, str(b.get("name") or src.stem), start, end,
                            int(b.get("width", DEFAULTS["width"])), int(b.get("fps", DEFAULTS["fps"])),
                            int(b.get("colors", DEFAULTS["colors"])))
        final = media.unique_path(d, made.name)  # 같은 이름이 있으면 번호를 붙인다(덮어쓰지 않음)
        if made.drive == final.drive:
            os.replace(made, final)
        else:
            _copy(made, final)
    except gif.GifError as e:
        raise HTTPException(400, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    finally:
        _lock.release()
    return _gif_row(final)


def _copy(a: Path, b: Path) -> None:
    import shutil
    shutil.copyfile(a, b)
    a.unlink(missing_ok=True)


def _gif_row(p: Path) -> dict:
    st = p.stat()
    return {"name": p.name, "size": st.st_size, "mtime": st.st_mtime, "url": f"/api/gif-tool/file?name={_q(p.name)}"}


def _q(s: str) -> str:
    from urllib.parse import quote
    return quote(s)


@router.delete("/api/gif-tool/upload/{item_id}")
def api_remove_upload(item_id: str):
    """올린 영상 사본만 지운다(만든 GIF와 PC의 원본 영상은 그대로)."""
    import shutil
    d = _item_dir(item_id)
    shutil.rmtree(d, ignore_errors=True)
    return {"removed": True}


@router.get("/api/gif-tool/results")
def api_results():
    try:
        d = out_dir()
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    rows = sorted((p for p in d.glob("*.gif") if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
    return {"dir": str(d), "items": [_gif_row(p) for p in rows[:200]]}


def _result_file(name: str) -> Path:
    d = out_dir()
    p = d / Path(name).name
    if Path(name).name != name or p.suffix.lower() != ".gif" or not p.is_file():
        raise HTTPException(404, "GIF를 찾을 수 없습니다.")
    return p


@router.get("/api/gif-tool/file")
def api_file(name: str, download: int = 0):
    p = _result_file(name)
    return FileResponse(p, media_type="image/gif", filename=p.name if download else None,
                        content_disposition_type="attachment" if download else "inline")


@router.post("/api/gif-tool/zip")
async def api_zip(request: Request):
    """여러 GIF 한 번에 내려받기(ZIP, GIF는 이미 압축된 형식이라 저장 방식)"""
    names = [str(n) for n in (await request.json()).get("names", [])][:200]
    if not names:
        raise HTTPException(400, "내려받을 GIF를 고르세요.")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for n in names:
            p = _result_file(n)
            z.write(p, p.name)
    from urllib.parse import quote
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote('GIF 변환.zip')}"})


@router.post("/api/gif-tool/open")
def api_open():
    d = out_dir()
    if sys.platform == "win32":
        os.startfile(str(d))  # noqa: S606 — 로컬 탐색기 열기
    return {"dir": str(d)}
