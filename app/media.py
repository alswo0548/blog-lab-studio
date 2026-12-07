"""사진·영상 등록, ZIP 안전 해제, 미리보기 생성.

일회성 처리 원칙
- 사진·영상 바이너리는 DB에 넣지 않는다(DB에는 이름·크기·표시 정보만).
- 'PC에서 선택'으로 등록하면 원본은 원래 폴더에 그대로 두고 경로만 기록한다(복사 없음).
- 끌어다 놓기·ZIP은 브라우저가 경로를 주지 않으므로 작업별 임시 폴더(data/work/<작업ID>/media)에 사본을 둔다.
- 미리보기·변환본은 data/work/<작업ID>/cache 에만 만든다. 작업 정리 시 data/work/<작업ID> 전체를 지운다.
- 사용자의 원래 파일(src_path)은 어떤 경우에도 수정·삭제하지 않는다.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath

from PIL import Image, ImageOps

from . import db
from .config import (ALLOWED_EXT, IMAGE_EXT, VIDEO_EXT, WORK, ZIP_MAX_ENTRIES, ZIP_MAX_FILE,
                     ZIP_MAX_RATIO, ZIP_MAX_TOTAL, ffmpeg_path, results_root)

THUMB_CAND_RE = re.compile(r"썸네일\s*후보")
DAY_RE = re.compile(r"(\d{1,2})\s*일차")
SKIP_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}


class MediaError(ValueError):
    pass


class DuplicateMedia(MediaError):
    pass


def job_uid(job_id: int) -> str:
    r = db.q1("SELECT uid FROM jobs WHERE id=?", (int(job_id),))
    return (r or {}).get("uid") or f"job{int(job_id)}"


def job_dir(job_id: int) -> Path:
    """작업별 임시 폴더(정리 대상)"""
    return WORK / job_uid(job_id)


def results_dir(job_id: int) -> Path:
    """작업별 최종 결과 폴더(정리 대상 아님)"""
    d = results_root() / job_uid(job_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def originals_dir(job_id: int) -> Path:
    """끌어다 놓기·ZIP으로 받은 사진의 임시 사본 위치"""
    d = job_dir(job_id) / "media"
    d.mkdir(parents=True, exist_ok=True)
    return d


def previews_dir(job_id: int) -> Path:
    d = job_dir(job_id) / "cache" / "preview"
    d.mkdir(parents=True, exist_ok=True)
    return d


def dir_size(p: Path, seen: set | None = None) -> tuple[int, int]:
    """(바이트, 파일 수). 하드 링크로 같은 파일이 여러 곳에 있으면 한 번만 센다(seen을 넘기면 여러 폴더에 걸쳐)."""
    seen = set() if seen is None else seen
    total = n = 0
    if p.exists():
        for f in p.rglob("*"):
            try:
                if not f.is_file() or f.is_symlink():
                    continue
                st = f.stat()
            except OSError:
                continue
            key = (st.st_dev, st.st_ino)
            if st.st_ino and key in seen:
                continue
            seen.add(key)
            total += st.st_size
            n += 1
    return total, n


def fix_mojibake(name: str) -> str:
    """일부 도구가 cp949 바이트로 보낸 한글 파일명이 latin-1로 깨진 경우 복원"""
    if any("\u0080" <= ch <= "ÿ" for ch in name) and not any("가" <= ch <= "힣" for ch in name):
        try:
            fixed = name.encode("latin-1").decode("cp949")
            if any("가" <= ch <= "힣" for ch in fixed):
                return fixed
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return name


def safe_name(name: str) -> str:
    """Windows에서 쓸 수 없는 문자만 바꾸고 한글·공백은 유지"""
    name = unicodedata.normalize("NFC", name)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().rstrip(".")
    return name[:180] or "file"


def _unique_path(d: Path, name: str) -> Path:
    p = d / name
    if not p.exists():
        return p
    stem, suf = Path(name).stem, Path(name).suffix
    i = 2
    while (d / f"{stem} ({i}){suf}").exists():
        i += 1
    return d / f"{stem} ({i}){suf}"


unique_path = _unique_path


def kind_of(name: str) -> str | None:
    ext = Path(name).suffix.lower()
    if ext == ".gif":
        return "gif"
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    return None


def _zip_name(info: zipfile.ZipInfo) -> str:
    """한글 파일명 복원: UTF-8 플래그가 없으면 cp949(Windows 압축)로 해석"""
    name = info.filename
    if not (info.flag_bits & 0x800):
        try:
            name = name.encode("cp437").decode("cp949")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return unicodedata.normalize("NFC", name)


def fingerprint(path: Path) -> str:
    """같은 파일 중복 등록 감지용(크기 + 앞뒤 1MB 해시). 파일 내용은 저장하지 않는다."""
    size = path.stat().st_size
    h = hashlib.sha1(str(size).encode())
    with open(path, "rb") as f:
        h.update(f.read(1024 * 1024))
        if size > 2 * 1024 * 1024:
            f.seek(-1024 * 1024, 2)
            h.update(f.read())
    return h.hexdigest()


def _dedupe(job_id: int, original_name: str, fp: str) -> tuple[str, str | None]:
    """이미 같은 파일이면 DuplicateMedia, 이름만 같은 다른 파일이면 '이름 (2).jpg'로 구분한다.
    원고의 [사진: 파일명] 표시가 한 파일만 가리키도록 작업 안에서 이름을 유일하게 유지한다."""
    rows = db.q("SELECT original_name, fingerprint FROM media WHERE job_id=?", (job_id,))
    for r in rows:
        # 같은 이름 + 같은 내용 = 같은 파일을 다시 올린 것. (이름이 다른 같은 사진은 ‘썸네일 후보’ 사본일 수 있어 허용)
        if r["fingerprint"] and r["fingerprint"] == fp and r["original_name"].lower() == original_name.lower():
            raise DuplicateMedia("이미 등록된 파일입니다(같은 이름·같은 내용)")
    names = {r["original_name"].lower() for r in rows}
    if original_name.lower() not in names:
        return original_name, None
    stem, suf = Path(original_name).stem, Path(original_name).suffix
    i = 2
    while f"{stem} ({i}){suf}".lower() in names:
        i += 1
    return f"{stem} ({i}){suf}", original_name


def register_file(job_id: int, src: Path, original_name: str, rel_path: str = "", source: str = "upload") -> dict:
    """임시 사본으로 등록(끌어다 놓기·ZIP·GIF 결과)"""
    original_name = unicodedata.normalize("NFC", original_name)
    kind = kind_of(original_name)
    if not kind:
        raise MediaError(f"지원하지 않는 형식: {original_name}")
    fp = fingerprint(src)
    name, renamed = _dedupe(job_id, original_name, fp)
    dest = _unique_path(originals_dir(job_id), safe_name(name))
    shutil.copyfile(src, dest)
    rec = _insert(job_id, dest, name, rel_path, kind, source, fp=fp)
    return {**rec, "renamed_from": renamed} if renamed else rec


def register_path(job_id: int, path: Path, rel_path: str = "") -> dict:
    """PC의 원본 파일을 복사하지 않고 경로만 등록"""
    path = Path(path).resolve()
    if not path.is_file():
        raise MediaError(f"파일을 찾을 수 없습니다: {path.name}")
    original_name = unicodedata.normalize("NFC", path.name)
    kind = kind_of(original_name)
    if not kind:
        raise MediaError(f"지원하지 않는 형식: {original_name}")
    if WORK.resolve() in path.parents:
        raise MediaError("앱 임시 폴더 안의 파일은 등록할 수 없습니다.")
    fp = fingerprint(path)
    name, renamed = _dedupe(job_id, original_name, fp)
    rec = _insert(job_id, path, name, rel_path, kind, "pc", fp=fp, src_path=str(path))
    return {**rec, "renamed_from": renamed} if renamed else rec


def _insert(job_id, dest: Path, original_name, rel_path, kind, source, fp="", src_path="") -> dict:
    w = h = None
    if kind in ("image", "gif"):
        try:
            with Image.open(dest) as im:
                im = ImageOps.exif_transpose(im)
                w, h = im.size
        except Exception as e:  # 손상 파일
            if not src_path:  # 사용자 원본은 절대 지우지 않는다
                dest.unlink(missing_ok=True)
            raise MediaError(f"이미지를 열 수 없습니다: {original_name} ({e.__class__.__name__})") from e
    part = None
    m = DAY_RE.search(rel_path or "")
    if m:
        part = int(m.group(1))
    sort = (db.q1("SELECT COALESCE(MAX(sort),0)+1 AS s FROM media WHERE job_id=?", (job_id,)) or {"s": 1})["s"]
    with db.tx() as c:
        cur = c.execute(
            "INSERT INTO media(job_id, original_name, rel_path, stored_name, kind, size, width, height, sort,"
            " thumb_candidate, part, source, src_path, fingerprint, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (job_id, original_name, rel_path, "" if src_path else dest.name, kind, dest.stat().st_size, w, h, sort,
             1 if THUMB_CAND_RE.search(original_name) else 0, part, source, src_path, fp, db.now()))
        mid = cur.lastrowid
    make_preview(job_id, mid)
    return db.q1("SELECT * FROM media WHERE id=?", (mid,))


def extract_zip(job_id: int, zip_path: Path, zip_label: str) -> dict:
    added, skipped = [], []
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as e:
        raise MediaError(f"ZIP 파일을 열 수 없습니다: {zip_label}") from e
    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > ZIP_MAX_ENTRIES:
            raise MediaError(f"ZIP 안의 파일이 너무 많습니다({len(infos)}개, 최대 {ZIP_MAX_ENTRIES}개).")
        declared = sum(i.file_size for i in infos)
        if declared > ZIP_MAX_TOTAL:
            raise MediaError("ZIP 압축 해제 용량이 한도(6GB)를 넘습니다.")
        total = 0
        tmp_dir = job_dir(job_id) / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        for info in infos:
            name = _zip_name(info)
            pp = PurePosixPath(name.replace("\\", "/"))
            base = pp.name
            # 경로 탈출 차단: 저장 위치는 항상 작업 폴더 + 파일명. 상위 경로 요소가 있으면 건너뛴다.
            if any(part in ("..", "") for part in pp.parts) or pp.is_absolute() or ":" in name:
                skipped.append({"name": name, "reason": "허용되지 않는 경로"})
                continue
            if "__MACOSX" in pp.parts or base.lower() in SKIP_NAMES or base.startswith("._"):
                continue
            if not kind_of(base):
                skipped.append({"name": name, "reason": "지원하지 않는 형식"})
                continue
            if info.file_size > ZIP_MAX_FILE:
                skipped.append({"name": name, "reason": "파일 1개 용량 한도 초과"})
                continue
            if info.file_size > 1024**2 and info.compress_size and info.file_size / info.compress_size > ZIP_MAX_RATIO:
                skipped.append({"name": name, "reason": "비정상적인 압축비(압축 폭탄 의심)"})
                continue
            tmp = tmp_dir / "extract.bin"
            written = 0
            with zf.open(info) as src, open(tmp, "wb") as out:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    total += len(chunk)
                    if written > ZIP_MAX_FILE or total > ZIP_MAX_TOTAL:
                        out.close()
                        tmp.unlink(missing_ok=True)
                        raise MediaError("압축 해제 중 용량 한도를 넘어 중단했습니다.")
                    out.write(chunk)
            rel = str(pp.parent) if str(pp.parent) != "." else ""
            try:
                added.append(register_file(job_id, tmp, base, rel_path=f"{zip_label}/{rel}".rstrip("/"), source="zip"))
            except MediaError as e:
                skipped.append({"name": name, "reason": str(e)})
            finally:
                tmp.unlink(missing_ok=True)
    return {"added": added, "skipped": skipped}


def make_preview(job_id: int, media_id: int) -> None:
    m = db.q1("SELECT * FROM media WHERE id=?", (media_id,))
    if not m:
        return
    src = media_path(m)
    if not src.exists():
        return
    out = previews_dir(job_id) / f"{media_id}.jpg"
    try:
        if m["kind"] in ("image", "gif"):
            with Image.open(src) as im:
                im = ImageOps.exif_transpose(im)
                im.thumbnail((640, 640))
                im.convert("RGB").save(out, "JPEG", quality=82)
        elif m["kind"] == "video":
            ff = ffmpeg_path()
            if ff:
                subprocess.run([ff, "-y", "-loglevel", "error", "-ss", "0.5", "-i", str(src), "-frames:v", "1",
                                "-vf", "scale=640:-2", str(out)], timeout=60, check=False,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        pass


def video_info(path: Path) -> dict:
    ff = ffmpeg_path()
    if not ff:
        return {}
    probe = Path(ff).with_name("ffprobe.exe" if ff.lower().endswith(".exe") else "ffprobe")
    if not probe.exists():
        return {}
    r = subprocess.run([str(probe), "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height:format=duration", "-of", "default=nw=1", str(path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    info = {}
    for line in r.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            try:
                info[k] = float(v)
            except ValueError:
                pass
    return info


def media_path(m: dict) -> Path:
    if m.get("src_path"):
        return Path(m["src_path"])
    return WORK / job_uid(m["job_id"]) / "media" / m["stored_name"]


def available(m: dict) -> bool:
    return media_path(m).is_file()


def scan_folder(folder: Path) -> list[tuple[Path, str]]:
    """폴더 안의 지원 형식 파일(하위 폴더 포함) → [(경로, 상대 폴더)]"""
    out = []
    folder = Path(folder)
    for f in sorted(folder.rglob("*")):
        if f.is_file() and kind_of(f.name) and f.name.lower() not in SKIP_NAMES and not f.name.startswith("._"):
            rel = f.parent.relative_to(folder).as_posix()
            out.append((f, folder.name if rel == "." else f"{folder.name}/{rel}"))
    return out


def delete_media(m: dict) -> None:
    """작업에서 빼기: 앱 임시 사본만 지운다. PC에서 선택한 원본(src_path)은 건드리지 않는다."""
    if not m.get("src_path"):
        p = media_path(m)
        rp = Path(os.path.realpath(p))
        if p.exists() and not os.path.islink(p) and Path(os.path.realpath(WORK)) in rp.parents:
            p.unlink()
    (previews_dir(m["job_id"]) / f"{m['id']}.jpg").unlink(missing_ok=True)
    with db.tx() as c:
        c.execute("DELETE FROM media WHERE id=?", (m["id"],))


ALLOWED = ALLOWED_EXT
