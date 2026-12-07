"""v1.0.0 인스타툰 자산 — 해석(승인된 ID만)·작품 자산 보관·새 에셋 후보(반자동)·ARAETOON 공식 등록(별도 승인).

- 공식 캐릭터 PNG: ARAETOON 인덱스 키(app.araetoon) — 읽기만.
- araetoon_path: ARAETOON 안의 작품 전용 파일(예: V2의 Edition_02/assets, 승인 대기 coast.png) — 경로+해시로 읽기만.
- work: 사용자가 올린 사진·승인한 새 에셋. DATA/results/instatoon/_assets/<sha256>.<ext>(같은 내용은 한 번만, 덮어쓰기 없음).
  인스타툰에 실제로 쓴 파일만 다시 그릴 수 있게 보관한다(첨부 원본 전체를 옮기지 않음, 원본은 그대로).
- 새 에셋 후보: 자동 생성 기능은 없다(구독 안에서 공식 지원되는 이미지 생성 API를 확인하지 못함). 사용자가 ChatGPT 등에서
  직접 만든 PNG를 올리면 _pending/에 후보로 두고 → 작품 사용 승인(work로) → 공식 등록은 따로 승인(ARAETOON 쓰기).
- 공식 등록: ARAETOON/01_캐릭터_자산/BLOGLAB_registered/<키>.png 복사 + asset_catalog.json에 한 줄 추가(앱 데이터에 인덱스 백업,
  잠금 파일, 읽은 뒤 바뀌었으면 거부, 같은 키·같은 파일 이름 거부, 임시 파일→교체, 실패하면 복사한 PNG 제거).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
from datetime import datetime
from pathlib import Path

from PIL import Image

from .. import araetoon
from ..config import DATA
from ..shortform import assets as sfa

ROOT = DATA / "results" / "instatoon"
WORK_DIR = ROOT / "_assets"
PENDING_DIR = ROOT / "_pending"
CATALOG_BACKUP = DATA / "backups" / "araetoon_catalog"
REGISTER_SUBDIR = "01_캐릭터_자산/BLOGLAB_registered"
DESIGN = json.loads((Path(__file__).with_name("design_v2.json")).read_text(encoding="utf-8"))
IMG_EXT = {".png", ".jpg", ".jpeg", ".webp"}
MAX_UPLOAD = 40 * 1024 * 1024
_reg_lock = threading.Lock()


class ToonAssetError(RuntimeError):
    pass


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def file_sha(p: Path) -> str:
    return sfa._cached_sha(p)  # noqa: SLF001 — 크기·수정 시각 기준 캐시(같은 모듈 계열)


# ───────────────────────── 글꼴
def font_path(style: str) -> Path:
    name = DESIGN["fonts"].get(style)
    if not name:
        raise ToonAssetError(f"알 수 없는 글꼴 역할입니다: {style}")
    try:
        p = sfa.resolve(f"{DESIGN['font_dir']}/{name}")
    except sfa.AssetError as e:
        raise ToonAssetError(str(e)) from e
    if not p.is_file():
        raise ToonAssetError(f"글꼴 파일이 없습니다: ARAETOON/{DESIGN['font_dir']}/{name}")
    return p


def fonts_sig() -> str:
    return "|".join(f"{k}:{DESIGN['fonts'][k]}:{file_sha(font_path(k))[:16]}" for k in sorted(DESIGN["fonts"]))


# ───────────────────────── 해석
def resolve(entry: dict) -> Path:
    src, ref = entry["source"], entry["ref"]
    try:
        if src == "araetoon":
            return araetoon.file(ref)
        if src == "araetoon_path":
            p = sfa.resolve(ref.replace("\\", "/"))
            if not p.is_file():
                raise ToonAssetError(f"ARAETOON 작품 파일이 없습니다(옮겨졌을 수 있음): {ref}")
        elif src == "work":
            p = WORK_DIR / ref
            if not p.is_file():
                raise ToonAssetError(f"작품 자산 파일이 없습니다: {ref[:16]}…")
        else:
            raise ToonAssetError(f"알 수 없는 자산 출처: {src}")
    except sfa.AssetError as e:
        raise ToonAssetError(str(e)) from e
    if entry.get("sha256") and file_sha(p) != entry["sha256"]:
        raise ToonAssetError(f"자산 파일 내용이 기록과 다릅니다(바뀌었거나 교체됨): {Path(ref).name}")
    return p


def entry_sha(entry: dict) -> str:
    return entry.get("sha256") or file_sha(resolve(entry))


def from_index(key: str, kind: str = "actor") -> dict:
    m = araetoon.meta(key)
    return {"source": "araetoon", "ref": key, "sha256": "", "kind": kind, "status": "official", "label": m.get("asset_id", ""), "request_id": ""}


# ───────────────────────── 작품 자산(해시 이름)
def _check_image(data: bytes) -> tuple[str, dict]:
    import io
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.verify()
        with Image.open(io.BytesIO(data)) as im:
            fmt = (im.format or "").lower()
            info = {"w": im.width, "h": im.height, "mode": im.mode,
                    "alpha": im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)}
    except Exception as e:  # noqa: BLE001
        raise ToonAssetError(f"이미지 파일로 읽을 수 없습니다({e.__class__.__name__}).") from e
    ext = {"png": ".png", "jpeg": ".jpg", "webp": ".webp"}.get(fmt)
    if not ext:
        raise ToonAssetError("PNG·JPG·WEBP만 쓸 수 있습니다.")
    return ext, info


def _atomic_write(dst: Path, data: bytes) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        return  # 같은 해시 = 같은 내용 — 덮어쓰지 않는다
    tmp = dst.with_name(dst.name + f".tmp{os.getpid()}")
    tmp.write_bytes(data)
    os.replace(tmp, dst)


def store_work(data: bytes, kind: str = "photo", label: str = "") -> dict:
    if len(data) > MAX_UPLOAD:
        raise ToonAssetError("파일이 너무 큽니다(최대 40MB).")
    ext, info = _check_image(data)
    sha = sha256_bytes(data)
    _atomic_write(WORK_DIR / f"{sha}{ext}", data)
    return {"source": "work", "ref": f"{sha}{ext}", "sha256": sha, "kind": kind, "status": "work", "label": label[:80], "request_id": "", "info": info}


def store_work_file(p: Path, kind: str = "photo", label: str = "") -> dict:
    if p.suffix.lower() not in IMG_EXT:
        raise ToonAssetError(f"이미지가 아닌 첨부는 장면에 넣을 수 없습니다: {p.name}")
    if p.stat().st_size > MAX_UPLOAD:
        raise ToonAssetError(f"파일이 너무 큽니다(최대 40MB): {p.name}")
    return store_work(p.read_bytes(), kind, label or p.name)


# ───────────────────────── 새 에셋 후보(반자동)
def _pending_meta(pid: str) -> Path:
    return PENDING_DIR / f"{pid}.json"


def add_pending(data: bytes, filename: str, request: dict, content_id: int) -> dict:
    """사용자가 직접 만든(또는 고른) 이미지를 새 에셋 후보로 보관 — 아직 작품·공식 라이브러리 어디에도 쓰지 않는다."""
    if len(data) > MAX_UPLOAD:
        raise ToonAssetError("파일이 너무 큽니다(최대 40MB).")
    ext, info = _check_image(data)
    sha = sha256_bytes(data)
    _atomic_write(PENDING_DIR / f"{sha}{ext}", data)
    checks = []
    if request.get("kind", "actor") == "actor" and not info["alpha"]:
        checks.append("투명 배경이 아닙니다 — 캐릭터 합성에는 투명 PNG가 좋습니다.")
    if max(info["w"], info["h"]) < 400:
        checks.append(f"해상도가 낮습니다({info['w']}×{info['h']}).")
    dup = [k for k, m in araetoon.index().items() if m.get("w") == info["w"] and m.get("h") == info["h"]
           and file_sha(araetoon.file(k)) == sha] if info["alpha"] else []
    if dup:
        checks.append(f"공식 인덱스에 같은 파일이 이미 있습니다: {', '.join(dup[:3])} — 그 에셋을 쓰세요.")
    meta = {"id": sha[:16], "file": f"{sha}{ext}", "sha256": sha, "filename": Path(filename or "").name[:120], "info": info,
            "content_id": int(content_id), "request_id": request.get("id", ""), "kind": request.get("kind", "actor"),
            "look": request.get("look", ""), "checks": checks, "duplicate_of": dup[:3], "state": "pending",
            "created_at": datetime.now().isoformat(timespec="seconds"), "registered": None}
    _pending_meta(meta["id"]).write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def pending(pid: str) -> dict:
    p = _pending_meta(re.sub(r"[^0-9a-f]", "", pid)[:16])
    if not p.is_file():
        raise ToonAssetError("새 에셋 후보를 찾을 수 없습니다.")
    return json.loads(p.read_text(encoding="utf-8"))


def pending_file(meta: dict) -> Path:
    return PENDING_DIR / meta["file"]


def _save_pending(meta: dict) -> None:
    p = _pending_meta(meta["id"])
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def list_pending(content_id: int | None = None) -> list[dict]:
    if not PENDING_DIR.is_dir():
        return []
    out = []
    for p in sorted(PENDING_DIR.glob("*.json")):
        try:
            m = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if content_id is None or m.get("content_id") == content_id:
            out.append(m)
    return out


def approve_for_work(meta: dict, label: str = "") -> dict:
    """작품 사용 승인 — 후보를 작품 자산(work)으로. 공식 라이브러리 등록과는 별개."""
    data = pending_file(meta).read_bytes()
    if sha256_bytes(data) != meta["sha256"]:
        raise ToonAssetError("후보 파일이 바뀌었습니다 — 다시 올려 주세요.")
    e = store_work(data, meta.get("kind", "actor"), label or meta.get("look", "")[:80])
    e["status"] = "approved_work"
    e["request_id"] = meta.get("request_id", "")
    meta["state"] = "approved_work"
    _save_pending(meta)
    return e


SAFE_KEY = re.compile(r"^[a-z][a-z0-9_]{2,60}$")


def register_official(meta: dict, b: dict) -> dict:
    """ARAETOON 공식 등록(사용자가 따로 승인했을 때만 호출). 성공하면 인덱스에서 바로 검색·재사용된다."""
    key = str(b.get("key") or "").strip()
    if not SAFE_KEY.match(key):
        raise ToonAssetError("에셋 키는 영문 소문자·숫자·밑줄 3~61자로 정하세요(예: arae_umbrella_run).")
    if meta.get("registered"):
        raise ToonAssetError(f"이미 공식 등록한 후보입니다({meta['registered']['key']}).")
    try:
        root = sfa.root()
        cat_p = sfa.resolve("03_캐릭터_검색시스템/asset_catalog.json")
        dst = sfa.resolve(f"{REGISTER_SUBDIR}/{key}.png")
    except sfa.AssetError as e:
        raise ToonAssetError(str(e)) from e
    src = pending_file(meta)
    data = src.read_bytes()
    if sha256_bytes(data) != meta["sha256"]:
        raise ToonAssetError("후보 파일이 바뀌었습니다 — 다시 올려 주세요.")
    with Image.open(src) as im:
        if im.format != "PNG":
            raise ToonAssetError("공식 등록은 PNG만 받습니다.")
        w, h, alpha = im.width, im.height, im.mode in ("RGBA", "LA")
    lock = cat_p.with_name(cat_p.name + ".bloglab.lock")
    with _reg_lock:
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError as e:
            raise ToonAssetError("다른 등록 작업이 인덱스를 고치는 중입니다(잠금 파일 있음). 잠시 뒤 다시 하세요.") from e
        copied = False
        try:
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            raw = cat_p.read_bytes()
            before = sha256_bytes(raw)
            rows = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(rows, list):
                raise ToonAssetError("ARAETOON 인덱스 형식이 예상과 다릅니다 — 등록하지 않았습니다.")
            if any(Path(r.get("file_name", "")).stem == key for r in rows) or dst.exists():
                raise ToonAssetError(f"같은 이름의 에셋이 이미 있습니다: {key} — 다른 키를 정하세요.")
            CATALOG_BACKUP.mkdir(parents=True, exist_ok=True)
            backup = CATALOG_BACKUP / f"asset_catalog_{datetime.now():%Y%m%d_%H%M%S}_{before[:8]}.json"
            backup.write_bytes(raw)
            rel = f"{REGISTER_SUBDIR}/{key}.png"
            row = {"asset_id": f"BL/{key}", "file_name": f"{key}.png", "relative_path": rel,
                   "character": str(b.get("character") or "")[:20], "phase": 0, "asset_type": "정적 PNG",
                   "emotion": str(b.get("emotion") or "")[:60], "emotion_level": "", "action": str(b.get("action") or "")[:60],
                   "situation": str(b.get("situation") or meta.get("look", ""))[:200], "food": "", "cast": str(b.get("character") or "")[:20],
                   "direction": "", "view": "", "platforms": "인스타툰", "keywords": str(b.get("keywords") or "")[:200],
                   "width": w, "height": h, "has_alpha": alpha, "duration_ms": 0, "frame_count": 0, "loopable": False,
                   "anchor_x": w // 2, "anchor_y": h, "anchor_type": "캔버스 하단 중앙", "source_paths": "", "frames_path": "",
                   "gif_path": "", "webm_path": "", "preview_path": rel, "cast_count": 1,
                   "usage_note": f"BLOG LAB STUDIO에서 사용자 승인 후 등록({datetime.now():%Y-%m-%d}) sha256={meta['sha256'][:16]}"}
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp_png = dst.with_name(dst.name + ".tmp")
            tmp_png.write_bytes(data)
            os.replace(tmp_png, dst)
            copied = True
            if sha256_bytes(cat_p.read_bytes()) != before:
                raise ToonAssetError("등록하는 동안 ARAETOON 인덱스가 바뀌었습니다 — 등록을 취소했습니다.")
            tmp = cat_p.with_name(cat_p.name + ".bloglab.tmp")
            tmp.write_text(json.dumps(rows + [row], ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, cat_p)
        except Exception:
            if copied:
                try:
                    dst.unlink()
                except OSError:
                    pass
            raise
        finally:
            try:
                lock.unlink()
            except OSError:
                pass
    meta["registered"] = {"key": key, "path": rel, "at": datetime.now().isoformat(timespec="seconds"), "backup": str(backup),
                          "root": str(root)}
    meta["state"] = "registered"
    _save_pending(meta)
    return meta
