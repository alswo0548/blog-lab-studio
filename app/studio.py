"""v0.7.0 통합 콘텐츠 스튜디오 기반(§14 소재 보관함 · §25 화면·기반).

완성 기능
- 콘텐츠 소재 보관함(materials): 추가·수정·삭제·검색·필터·즐겨찾기·상태, 인스타툰/스레드 구분,
  비슷한 제목 알림(막지 않음), 원본 작업으로 이동, 결과 연결.

화면·기반만(실제 자동 제작 아님 — 버튼이 있어도 ‘준비 중’으로 표시)
- 쇼츠·인스타툰·스레드 제작 기록(contents): 제목·소재·옵션·플랫폼 상태(릴스/유튜브 쇼츠/네이버 클립)·메모.
  게시 링크는 선택, 자동 게시 없음.
- 블로그 파생 소재 JSON 가져오기: 형식 검사·중복 제거·미리 보기(dry_run). 블로그 프롬프트에는 연결하지 않는다.
- 공통 프롬프트 라이브러리: data/prompt_library.json(버전 기록, ‘준비 중’ 상태) — 코드 수정 없이 화면에서 편집.
  내용은 사용자가 쓴다(앱이 새 카테고리·콘텐츠 프롬프트를 지어내지 않음).
- 캐릭터 에셋 라이브러리: 설정 character_dir의 asset_catalog.csv와 이미지 목록을 읽기만 한다(쓰기·덮어쓰기 없음).
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import threading
import unicodedata
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from . import db
from .config import DATA, is_within, load_settings

router = APIRouter()

CTYPES = {"instatoon": "인스타툰", "thread": "스레드", "shorts": "쇼츠"}
MATERIAL_STATES = {"todo": "미제작", "doing": "제작 중", "made": "제작 완료", "posted": "게시 완료"}
CONTENT_STATES = {"draft": "기획", "doing": "제작 중", "made": "제작 완료", "posted": "게시 완료"}
SHORTS_PLATFORMS = {"reels": "인스타 릴스", "youtube": "유튜브 쇼츠", "clip": "네이버 클립"}
PLATFORM_STATES = {"none": "올리지 않음", "planned": "올릴 예정", "posted": "게시 완료"}
# 쇼츠 방향(확정 아님 — 기본 옵션으로만 보여 주고 사용자가 바꾼다)
SHORTS_DEFAULTS = {"narration": False, "bgm": False, "footage": "real", "photo_motion": True, "handwritten": True,
                   "characters": "아래툰", "ratio": "9:16", "size": "1080x1920", "watermark": False}
MAX_TITLE = 200
MAX_MEMO = 4000
# v1.0.0 소재 보관함 확장 — 기존 ctype(한 종류)·state는 그대로 두고 targets(여러 대상)·플랫폼별 상태를 더한다
TARGETS = {"instatoon": "인스타툰", "thread": "스레드"}
PLAT_STATES = {"todo": "미제작", "doing": "진행 중", "review": "검수", "made": "완료", "posted": "게시"}
FACT_MODES = {"": "미지정", "real": "실제 경험", "mixed": "실제+가상", "fiction": "가상", "hypothetical": "가정", "unconfirmed": "미확인"}
ATTACH_KINDS = {"photo": "사진", "video": "영상", "image_ref": "참고 이미지", "doc": "문서", "link": "링크"}
_EXT_KIND = {".jpg": "photo", ".jpeg": "photo", ".png": "photo", ".webp": "photo", ".heic": "photo", ".gif": "photo",
             ".mp4": "video", ".mov": "video", ".m4v": "video", ".avi": "video", ".mkv": "video",
             ".pdf": "doc", ".txt": "doc", ".md": "doc", ".docx": "doc", ".xlsx": "doc", ".hwp": "doc", ".pptx": "doc"}
MAX_BODY = 20000
MAX_ATTACH = 30


class StudioError(ValueError):
    pass


# ───────────────────────── 공통
def norm_key(title: str) -> str:
    """중복 알림용 비교 키: 유니코드 정규화·소문자·공백·기호 제거"""
    s = unicodedata.normalize("NFKC", title or "").lower()
    return re.sub(r"[\W_]+", "", s)


def _clean_url(v) -> str:
    s = str(v or "").strip()
    if s and not re.match(r"^https?://", s):
        raise StudioError("게시물 주소는 http(s)://로 시작해야 합니다.")
    return s[:500]


def _row(r: dict | None, kind: str) -> dict | None:
    if not r:
        return None
    r = dict(r)
    r["results"] = db.jload(r.get("results"), [])
    if kind == "material":
        r["favorite"] = bool(r["favorite"])
        r["targets"] = [t for t in db.jload(r.get("targets"), []) if t in TARGETS] or ([r["ctype"]] if r.get("ctype") in TARGETS else [])
        r["attachments"] = [_ai_note(dict(a, missing=bool(a.get("path")) and not Path(a["path"]).exists())) for a in db.jload(r.get("attachments"), [])]
        r["source_ref"] = db.jload(r.get("source_ref"), {})
        ps = db.jload(r.get("plat_state"), {})
        r["plat_state"] = {t: (ps.get(t) if ps.get(t) in PLAT_STATES else "todo") for t in r["targets"]}
        r["archived"] = bool(r.get("archived"))
        r["fact_label"] = FACT_MODES.get(r.get("fact_mode") or "", r.get("fact_mode") or "")
        r["state_label"] = MATERIAL_STATES.get(r["state"], r["state"])
        r["ctype_label"] = CTYPES.get(r["ctype"], r["ctype"])
        if r.get("job_id"):
            j = db.q1("SELECT id, title, category_id FROM jobs WHERE id=?", (r["job_id"],))
            r["job"] = j
    else:
        r["options"] = db.jload(r.get("options"), {})
        r["platforms"] = db.jload(r.get("platforms"), {})
        r["state_label"] = CONTENT_STATES.get(r["state"], r["state"])
        r["ctype_label"] = CTYPES.get(r["ctype"], r["ctype"])
    return r


# ───────────────────────── 소재 보관함
def _material_fields(b: dict, partial: bool) -> dict:
    out = {}
    if "title" in b or not partial:
        t = str(b.get("title") or "").strip()
        if not t:
            raise StudioError("소재 제목을 입력하세요.")
        out["title"] = t[:MAX_TITLE]
        out["norm_key"] = norm_key(t)
    if "ctype" in b or not partial:
        ct = str(b.get("ctype") or "instatoon")
        if ct not in CTYPES:
            raise StudioError("소재 종류는 인스타툰·스레드·쇼츠 중 하나입니다.")
        out["ctype"] = ct
    if "state" in b:
        if b["state"] not in MATERIAL_STATES:
            raise StudioError("알 수 없는 상태입니다.")
        out["state"] = b["state"]
    if "direction" in b:
        out["direction"] = str(b.get("direction") or "")[:MAX_MEMO]
    if "memo" in b:
        out["memo"] = str(b.get("memo") or "")[:MAX_MEMO]
    if "post_url" in b:
        out["post_url"] = _clean_url(b.get("post_url"))
    if "favorite" in b:
        out["favorite"] = 1 if b.get("favorite") else 0
    if "body" in b:
        out["body"] = str(b.get("body") or "")[:MAX_BODY]
    if "targets" in b:
        tg = b.get("targets") or []
        if not isinstance(tg, list) or any(t not in TARGETS for t in tg):
            raise StudioError("제작 대상은 인스타툰·스레드 중에서 고르세요.")
        out["targets"] = db.jdump(list(dict.fromkeys(tg)))
        if tg and "ctype" not in b:  # 기존 한 종류 필터와 호환(첫 대상)
            out["ctype"] = tg[0]
    elif not partial and out.get("ctype") in TARGETS:
        out["targets"] = db.jdump([out["ctype"]])
    if "attachments" in b:
        out["attachments"] = db.jdump(_attachments(b.get("attachments")))
    if "source_ref" in b:
        sr = b.get("source_ref") or {}
        if not isinstance(sr, dict):
            raise StudioError("원본 근거 형식이 잘못되었습니다.")
        txt = db.jdump(sr)
        if len(txt) > 8000:
            raise StudioError("원본 근거 정보가 너무 깁니다.")
        out["source_ref"] = txt
    if "fact_mode" in b:
        if b.get("fact_mode") not in FACT_MODES:
            raise StudioError("사실 구분은 실제 경험·실제+가상·가상·가정·미확인 중 하나입니다.")
        out["fact_mode"] = b.get("fact_mode") or ""
    if "plat_state" in b:
        ps = b.get("plat_state") or {}
        if not isinstance(ps, dict) or any(k not in TARGETS or v not in PLAT_STATES for k, v in ps.items()):
            raise StudioError("플랫폼별 상태 형식이 잘못되었습니다.")
        out["plat_state"] = ps  # update_material에서 기존 값과 합친다
    if "archived" in b:
        out["archived"] = 1 if b.get("archived") else 0
    if "job_id" in b:
        jid = b.get("job_id")
        if jid in (None, "", 0):
            out["job_id"] = None
        else:
            jid = int(jid)
            if not db.q1("SELECT id FROM jobs WHERE id=?", (jid,)):
                raise StudioError("원본 작업을 찾을 수 없습니다.")
            out["job_id"] = jid
    if "results" in b:
        res = b.get("results") or []
        if not isinstance(res, list):
            raise StudioError("결과 연결 형식이 잘못되었습니다.")
        out["results"] = db.jdump([{"label": str(x.get("label") or "")[:100], "url": str(x.get("url") or "")[:500],
                                    "content_id": x.get("content_id")} for x in res[:30] if isinstance(x, dict)])
    return out


def _file_sig(p: Path) -> dict:
    """원본 파일 확인값(원본은 읽기만 — 복사·이동하지 않음). 50MB 이하는 전체 SHA-256, 넘으면 앞 4MB만(partial 표시)."""
    import hashlib
    st = p.stat()
    h = hashlib.sha256()
    limit = None if st.st_size <= 50 * 1024**2 else 4 * 1024**2
    with open(p, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
            if limit is not None and fh.tell() >= limit:
                break
    return {"size": st.st_size, "sha256": h.hexdigest(), "hash_partial": limit is not None}


def _ai_note(a: dict) -> dict:
    """v1.0.1(검수 4번): AI가 이 첨부를 내용까지 읽을 수 있는지 화면에 알린다(읽지 못하는 종류를 숨기지 않음)."""
    from . import source_ctx
    ok, why = source_ctx.readable(a)
    if a.get("missing"):
        ok, why = False, "원본 파일을 찾을 수 없습니다(연결 끊김)."
    a["ai_readable"], a["ai_note"] = ok, why
    return a


def _attachments(items) -> list[dict]:
    """첨부: 사진·영상·참고 이미지·문서는 원본 경로 참조만(복사 없음), 링크는 주소만. 같은 경로·주소는 한 번."""
    if not isinstance(items, list):
        raise StudioError("첨부 형식이 잘못되었습니다.")
    if len(items) > MAX_ATTACH:
        raise StudioError(f"첨부는 {MAX_ATTACH}개까지입니다.")
    out, seen = [], set()
    for i, a in enumerate(items):
        if not isinstance(a, dict):
            raise StudioError(f"{i + 1}번째 첨부 형식이 잘못되었습니다.")
        url, path = str(a.get("url") or "").strip(), str(a.get("path") or "").strip().strip('"')
        note = str(a.get("note") or "")[:300]
        if url:
            if not re.match(r"^https?://", url):
                raise StudioError("링크는 http(s)://로 시작해야 합니다.")
            if url in seen:
                continue
            seen.add(url)
            out.append({"id": a.get("id") or f"a{len(out) + 1}", "kind": "link", "url": url[:1000], "name": str(a.get("name") or url)[:200],
                        "note": note, "original": False})
            continue
        if not path:
            raise StudioError(f"{i + 1}번째 첨부: 파일 경로 또는 링크를 적으세요.")
        p = Path(path)
        if not p.is_absolute():
            raise StudioError(f"‘{path}’: 파일은 전체 경로로 적어 주세요.")
        key = os.path.normcase(str(p))
        if key in seen:
            continue
        seen.add(key)
        kind = a.get("kind") if a.get("kind") in ATTACH_KINDS and a.get("kind") != "link" else _EXT_KIND.get(p.suffix.lower(), "doc")
        prev = {k: a[k] for k in ("size", "sha256", "hash_partial", "added_at") if k in a}
        if p.is_file():
            sig = _file_sig(p) if not prev.get("sha256") else prev
        elif prev.get("sha256"):
            sig = prev  # 이미 등록한 첨부의 원본이 옮겨졌거나 지워짐 — 기록은 그대로(연결 끊김으로 표시)
        else:
            raise StudioError(f"‘{p.name}’ 파일을 찾을 수 없습니다.")
        out.append({"id": a.get("id") or f"a{len(out) + 1}", "kind": kind, "path": str(p), "name": p.name, "note": note,
                    "original": True, "owned": False, **{k: sig[k] for k in ("size", "sha256", "hash_partial") if k in sig},
                    "added_at": prev.get("added_at") or db.now()})
    return out


def similar(title: str, exclude_id: int | None = None) -> list[dict]:
    """비슷한 제목(정규화 키가 같거나 한쪽이 다른 쪽을 포함) — 알림용, 막지 않는다"""
    k = norm_key(title)
    if len(k) < 2:
        return []
    out = []
    for r in db.q("SELECT id, title, ctype, state, norm_key FROM materials"):
        if r["id"] == exclude_id or not r["norm_key"]:
            continue
        if r["norm_key"] == k or (min(len(k), len(r["norm_key"])) >= 4 and (k in r["norm_key"] or r["norm_key"] in k)):
            out.append({"id": r["id"], "title": r["title"], "ctype": r["ctype"], "state": r["state"], "same": r["norm_key"] == k})
    return out[:10]


def list_materials(q: str = "", ctype: str = "", state: str = "", favorite: bool = False, job_id: int | None = None,
                   sort: str = "updated", target: str = "", archived: str = "0", source: str = "") -> list[dict]:
    sql, args = "SELECT * FROM materials WHERE 1=1", []
    if archived in ("0", "1"):
        sql += " AND archived=?"
        args.append(int(archived))
    if ctype:
        sql += " AND ctype=?"
        args.append(ctype)
    if target in TARGETS:  # 여러 대상 중 하나라도(기존 한 종류 기록도 포함)
        sql += " AND (targets LIKE ? OR ((targets='[]' OR targets='') AND ctype=?))"
        args += [f'%"{target}"%', target]
    if source:
        sql += " AND source=?"
        args.append(source)
    if state:
        sql += " AND state=?"
        args.append(state)
    if favorite:
        sql += " AND favorite=1"
    if job_id:
        sql += " AND job_id=?"
        args.append(job_id)
    if q:
        sql += " AND (title LIKE ? OR direction LIKE ? OR memo LIKE ? OR body LIKE ?)"
        args += [f"%{q}%"] * 4
    order = {"created": "created_at DESC", "title": "title COLLATE NOCASE"}.get(sort, "updated_at DESC")
    return [_row(r, "material") for r in db.q(f"{sql} ORDER BY favorite DESC, {order}, id DESC LIMIT 1000", args)]


def add_material(b: dict, source: str = "manual", ext_key: str = "") -> dict:
    f = _material_fields(b, partial=False)
    f.setdefault("state", "todo")
    if "plat_state" in f:
        f["plat_state"] = db.jdump(f["plat_state"])
    now = db.now()
    cols = {**f, "source": source, "ext_key": ext_key, "created_at": now, "updated_at": now}
    with db.tx() as c:
        mid = c.execute(f"INSERT INTO materials({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})", list(cols.values())).lastrowid
    return _row(db.q1("SELECT * FROM materials WHERE id=?", (mid,)), "material")


def update_material(mid: int, b: dict) -> dict:
    if not db.q1("SELECT id FROM materials WHERE id=?", (mid,)):
        raise HTTPException(404, "소재를 찾을 수 없습니다.")
    f = _material_fields(b, partial=True)
    if "plat_state" in f:  # 바꾼 플랫폼만 — 다른 플랫폼 상태는 그대로
        cur = db.jload(db.q1("SELECT plat_state FROM materials WHERE id=?", (mid,))["plat_state"], {})
        f["plat_state"] = db.jdump({**cur, **f["plat_state"]})
    if f:
        f["updated_at"] = db.now()
        with db.tx() as c:
            c.execute(f"UPDATE materials SET {', '.join(k + '=?' for k in f)} WHERE id=?", [*f.values(), mid])
    return _row(db.q1("SELECT * FROM materials WHERE id=?", (mid,)), "material")


# ───────────────────────── 블로그 파생 소재 JSON(형식·검사·중복 제거) — 블로그 프롬프트와 연결하지 않음
MATERIAL_JSON_SPEC = {
    "format": "bloglab.materials",
    "version": 1,
    "items": [{"key": "(선택) 원본에서 정한 고유 키 — 같은 키는 한 번만 가져옴", "title": "(필수) 소재 제목",
               "type": "instatoon | thread | shorts", "direction": "(선택) 방향·메모", "job_id": "(선택) 원본 작업 번호",
               "post_url": "(선택) 원본 게시물 주소 http(s)://", "memo": "(선택)"}],
}


def validate_import(data) -> dict:
    """JSON 소재 목록 검사 → {ok: [...], invalid: [{index, reason}], duplicates: [{index, title, reason, existing_id}]}"""
    if not isinstance(data, dict) or data.get("format") != "bloglab.materials":
        raise StudioError("형식이 다릅니다: {\"format\": \"bloglab.materials\", \"version\": 1, \"items\": [...]} 이어야 합니다.")
    if data.get("version") != 1:
        raise StudioError("지원하지 않는 버전입니다(version 1만 가능).")
    items = data.get("items")
    if not isinstance(items, list):
        raise StudioError("items 목록이 없습니다.")
    if len(items) > 500:
        raise StudioError("한 번에 500개까지만 가져올 수 있습니다.")
    existing_ext = {r["ext_key"]: r["id"] for r in db.q("SELECT id, ext_key FROM materials WHERE ext_key!=''")}
    existing_norm = {r["norm_key"]: r["id"] for r in db.q("SELECT id, norm_key FROM materials WHERE norm_key!=''")}
    ok, invalid, dups = [], [], []
    seen_ext, seen_norm = set(), set()
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            invalid.append({"index": i, "reason": "항목이 객체가 아닙니다."})
            continue
        title = str(it.get("title") or "").strip()
        ct = str(it.get("type") or "instatoon")
        key = str(it.get("key") or "").strip()[:200]
        if not title:
            invalid.append({"index": i, "reason": "title이 비었습니다."})
            continue
        if ct not in CTYPES:
            invalid.append({"index": i, "title": title, "reason": f"알 수 없는 type: {ct}"})
            continue
        try:
            url = _clean_url(it.get("post_url"))
            jid = int(it["job_id"]) if it.get("job_id") not in (None, "") else None
        except (StudioError, ValueError, TypeError) as e:
            invalid.append({"index": i, "title": title, "reason": str(e) or "job_id가 숫자가 아닙니다."})
            continue
        if jid and not db.q1("SELECT id FROM jobs WHERE id=?", (jid,)):
            invalid.append({"index": i, "title": title, "reason": f"작업 {jid}이 없습니다."})
            continue
        nk = norm_key(title)
        if key and (key in existing_ext or key in seen_ext):
            dups.append({"index": i, "title": title, "reason": "같은 key를 이미 가져왔습니다.", "existing_id": existing_ext.get(key)})
            continue
        if nk in existing_norm or nk in seen_norm:
            dups.append({"index": i, "title": title, "reason": "같은 제목의 소재가 있습니다.", "existing_id": existing_norm.get(nk)})
            continue
        seen_ext.add(key)
        seen_norm.add(nk)
        ok.append({"key": key, "title": title, "ctype": ct, "direction": str(it.get("direction") or ""), "job_id": jid,
                   "post_url": url, "memo": str(it.get("memo") or "")})
    return {"ok": ok, "invalid": invalid, "duplicates": dups}


def import_materials(data, dry_run: bool = True) -> dict:
    v = validate_import(data)
    added = []
    if not dry_run:
        for it in v["ok"]:
            key = it.pop("key")
            added.append(add_material(it, source="import", ext_key=key)["id"])
    return {"valid": len(v["ok"]), "invalid": v["invalid"], "duplicates": v["duplicates"], "added": added, "dry_run": dry_run,
            "preview": v["ok"][:50]}


# ───────────────────────── 쇼츠·인스타툰·스레드 제작 기록(화면·기반)
def _content_fields(b: dict, partial: bool) -> dict:
    out = {}
    if "ctype" in b or not partial:
        ct = str(b.get("ctype") or "")
        if ct not in CTYPES:
            raise StudioError("콘텐츠 종류는 쇼츠·인스타툰·스레드 중 하나입니다.")
        out["ctype"] = ct
    if "title" in b or not partial:
        out["title"] = str(b.get("title") or "").strip()[:MAX_TITLE]
        if not out["title"]:
            raise StudioError("제목을 입력하세요.")
    if "state" in b:
        if b["state"] not in CONTENT_STATES:
            raise StudioError("알 수 없는 상태입니다.")
        out["state"] = b["state"]
    if "note" in b:
        out["note"] = str(b.get("note") or "")[:MAX_MEMO]
    if "material_id" in b:
        mid = b.get("material_id")
        if mid in (None, "", 0):
            out["material_id"] = None
        else:
            if not db.q1("SELECT id FROM materials WHERE id=?", (int(mid),)):
                raise StudioError("소재를 찾을 수 없습니다.")
            out["material_id"] = int(mid)
    if "job_id" in b:
        jid = b.get("job_id")
        out["job_id"] = int(jid) if jid not in (None, "", 0) else None
    if "options" in b:
        o = b.get("options") or {}
        if not isinstance(o, dict):
            raise StudioError("옵션 형식이 잘못되었습니다.")
        out["options"] = db.jdump({str(k)[:40]: v for k, v in list(o.items())[:40] if isinstance(v, (str, int, float, bool))})
    if "platforms" in b:
        p = b.get("platforms") or {}
        if not isinstance(p, dict):
            raise StudioError("플랫폼 형식이 잘못되었습니다.")
        clean = {}
        for k, v in p.items():
            if k not in SHORTS_PLATFORMS or not isinstance(v, dict):
                continue
            st = v.get("state") or "none"
            if st not in PLATFORM_STATES:
                raise StudioError("알 수 없는 플랫폼 상태입니다.")
            clean[k] = {"state": st, "url": _clean_url(v.get("url")), "date": str(v.get("date") or "")[:10]}
        out["platforms"] = db.jdump(clean)
    return out


def add_content(b: dict) -> dict:
    f = _content_fields(b, partial=False)
    if "options" not in f and f["ctype"] == "shorts":
        f["options"] = db.jdump(SHORTS_DEFAULTS)
    now = db.now()
    cols = {**f, "created_at": now, "updated_at": now}
    with db.tx() as c:
        cid = c.execute(f"INSERT INTO contents({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})", list(cols.values())).lastrowid
        if f.get("material_id"):
            c.execute("UPDATE materials SET state=CASE WHEN state='todo' THEN 'doing' ELSE state END, updated_at=? WHERE id=?", (now, f["material_id"]))
    return _row(db.q1("SELECT * FROM contents WHERE id=?", (cid,)), "content")


def update_content(cid: int, b: dict) -> dict:
    if not db.q1("SELECT id FROM contents WHERE id=?", (cid,)):
        raise HTTPException(404, "콘텐츠 기록을 찾을 수 없습니다.")
    f = _content_fields(b, partial=True)
    f.pop("ctype", None)  # 종류는 바꾸지 않는다
    if f:
        f["updated_at"] = db.now()
        with db.tx() as c:
            c.execute(f"UPDATE contents SET {', '.join(k + '=?' for k in f)} WHERE id=?", [*f.values(), cid])
    return _row(db.q1("SELECT * FROM contents WHERE id=?", (cid,)), "content")


# ───────────────────────── 공통 프롬프트 라이브러리(data/prompt_library.json)
PROMPTS_PATH = DATA / "prompt_library.json"
_plock = threading.Lock()
# 처음 열 때 만드는 빈 항목(내용은 사용자가 채운다 — 앱이 지어내지 않음). 모두 ‘준비 중’
PROMPT_SEED = [("shorts_common", "쇼츠 공통", "shorts"), ("instatoon_common", "인스타툰 공통", "instatoon"),
               ("thread_common", "스레드 공통", "thread")]
PROMPT_STATUS = {"draft": "준비 중", "ready": "사용 가능", "archived": "보관"}


def _load_prompts() -> dict:
    if PROMPTS_PATH.exists():
        try:
            d = json.loads(PROMPTS_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict) and isinstance(d.get("items"), list):
                return d
        except (OSError, json.JSONDecodeError) as e:
            raise StudioError(f"프롬프트 라이브러리 파일을 읽지 못했습니다({type(e).__name__}) — 파일을 덮어쓰지 않았습니다: {PROMPTS_PATH}") from e
        raise StudioError(f"프롬프트 라이브러리 파일 형식이 다릅니다 — 덮어쓰지 않았습니다: {PROMPTS_PATH}")
    return {"version": 1, "items": [{"id": k, "name": n, "ctype": t, "status": "draft", "versions": []} for k, n, t in PROMPT_SEED]}


def _save_prompts(d: dict) -> None:
    PROMPTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PROMPTS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, PROMPTS_PATH)


def prompts() -> dict:
    d = _load_prompts()
    for it in d["items"]:
        it["status_label"] = PROMPT_STATUS.get(it.get("status"), it.get("status"))
        it["current"] = it["versions"][-1] if it.get("versions") else None
    return d


def save_prompt(pid: str, b: dict) -> dict:
    """새 버전 저장(이전 버전은 그대로 남김) 또는 이름·상태 변경. 새 항목은 pid='new'."""
    with _plock:
        d = _load_prompts()
        if pid == "new":
            name = str(b.get("name") or "").strip()[:80]
            if not name:
                raise StudioError("이름을 입력하세요.")
            ct = str(b.get("ctype") or "common")
            pid = "p" + str(int(max([0] + [int(x["id"][1:]) for x in d["items"] if re.fullmatch(r"p\d+", x["id"])])) + 1)
            d["items"].append({"id": pid, "name": name, "ctype": ct if ct in CTYPES else "common", "status": "draft", "versions": []})
        it = next((x for x in d["items"] if x["id"] == pid), None)
        if not it:
            raise HTTPException(404, "프롬프트를 찾을 수 없습니다.")
        if "name" in b and str(b["name"]).strip():
            it["name"] = str(b["name"]).strip()[:80]
        if "status" in b:
            if b["status"] not in PROMPT_STATUS:
                raise StudioError("알 수 없는 상태입니다.")
            it["status"] = b["status"]
        if "text" in b:
            text = str(b.get("text") or "")
            if len(text) > 50000:
                raise StudioError("프롬프트가 너무 깁니다(5만 자 이하).")
            last = it["versions"][-1]["text"] if it["versions"] else None
            if text != last:
                # v0.7.1 BUG-08: 30개만 남긴 뒤에도 번호가 겹치지 않게 ‘마지막 번호 + 1’(개수 + 1이 아님)
                nv = max((int(x.get("v") or 0) for x in it["versions"]), default=0) + 1
                it["versions"].append({"v": nv, "text": text, "note": str(b.get("note") or "")[:200], "at": db.now()})
                it["versions"] = it["versions"][-30:]
        _save_prompts(d)
    return next(x for x in prompts()["items"] if x["id"] == pid)


# ───────────────────────── 캐릭터 에셋 라이브러리(읽기 전용)
IMG_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}


def character_dir() -> Path | None:
    s = (load_settings().get("character_dir") or "").strip()
    return Path(s) if s else None


def characters() -> dict:
    d = character_dir()
    if not d:
        return {"enabled": False, "message": "설정에서 캐릭터 에셋 폴더를 연결하세요(읽기 전용).", "items": [], "columns": []}
    if not d.is_dir():
        return {"enabled": False, "message": f"캐릭터 에셋 폴더를 찾을 수 없습니다: {d}", "items": [], "columns": []}
    cat = d / "asset_catalog.csv"
    items, columns, problems = [], [], []
    if cat.is_file():
        raw = cat.read_bytes()
        text = None
        for enc in ("utf-8-sig", "cp949"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            problems.append("asset_catalog.csv 글자 인코딩을 읽지 못했습니다(UTF-8·CP949 아님).")
        else:
            rd = csv.DictReader(io.StringIO(text))
            columns = [c for c in (rd.fieldnames or []) if c]
            fcol = next((c for c in columns if c.lower() in ("file", "filename", "path", "파일", "파일명", "경로")), None)
            for n, row in enumerate(rd):
                if n >= 5000:
                    problems.append("5000줄까지만 읽었습니다.")
                    break
                rel = (row.get(fcol) or "").strip() if fcol else ""
                p = (d / rel) if rel else None
                ok = bool(p and p.is_file() and is_within(p, d))
                items.append({"row": {k: (v or "") for k, v in row.items() if k}, "file": rel if ok else "", "missing": bool(rel) and not ok})
    else:
        problems.append("asset_catalog.csv가 없어 폴더의 이미지 파일 목록만 보여 줍니다.")
        for p in sorted(d.rglob("*")):
            if len(items) >= 2000:
                break
            if p.is_file() and p.suffix.lower() in IMG_EXT:
                rel = p.relative_to(d).as_posix()
                items.append({"row": {"파일": rel, "폴더": p.parent.relative_to(d).as_posix()}, "file": rel, "missing": False})
        columns = ["파일", "폴더"]
    group = next((c for c in columns if c.lower() in ("category", "type", "group", "분류", "종류", "카테고리", "character", "캐릭터")), None)
    return {"enabled": True, "dir": str(d), "catalog": cat.is_file(), "columns": columns, "group_by": group, "items": items, "problems": problems}


def character_file(rel: str) -> Path:
    d = character_dir()
    if not d:
        raise HTTPException(404, "캐릭터 에셋 폴더가 연결되지 않았습니다.")
    p = (d / rel)
    if not p.is_file() or not is_within(p, d) or p.suffix.lower() not in IMG_EXT:
        raise HTTPException(404, "파일을 찾을 수 없습니다.")
    return p


# ───────────────────────── API
def _q(request: Request, key: str, default: str = "") -> str:
    return request.query_params.get(key, default)


@router.get("/api/materials")
def api_materials(request: Request):
    jid = _q(request, "job_id")
    return {"items": list_materials(_q(request, "q"), _q(request, "ctype"), _q(request, "state"), _q(request, "favorite") == "1",
                                    int(jid) if jid.isdigit() else None, _q(request, "sort", "updated"), _q(request, "target"),
                                    _q(request, "archived", "0"), _q(request, "source")),
            "states": MATERIAL_STATES, "ctypes": CTYPES, "targets": TARGETS, "plat_states": PLAT_STATES, "fact_modes": FACT_MODES,
            "attach_kinds": ATTACH_KINDS}


@router.get("/api/materials/source-media")
def api_source_media(job_id: int):
    """v1.0.1 ‘원본 글 사진 불러오기’: 연결한 블로그 작업의 실제 사진 경로(찾은 것만, 썸네일 후보 먼저 12장) — 첨부 편집기에 넣을 후보만 돌려준다.
    저장은 사용자가 소재를 저장할 때(복사·이동 없음, 경로만 기록)."""
    from . import source_ctx
    if not db.q1("SELECT id FROM jobs WHERE id=?", (job_id,)):
        raise HTTPException(404, "작업을 찾을 수 없습니다.")
    return {"items": source_ctx.source_media_attachments(job_id)}


@router.get("/api/materials/{mid:int}")
def api_material_get(mid: int):
    r = _row(db.q1("SELECT * FROM materials WHERE id=?", (mid,)), "material")
    if not r:
        raise HTTPException(404, "소재를 찾을 수 없습니다.")
    r["contents"] = [_row(c, "content") for c in db.q("SELECT * FROM contents WHERE material_id=? ORDER BY id DESC", (mid,))]
    return r


@router.get("/api/materials/{mid:int}/attachment/{aid}")
def api_material_attachment(mid: int, aid: str):
    """첨부 미리보기(원본 읽기만). 사진·참고 이미지·영상만 — 문서·임의 파일은 내보내지 않는다."""
    r = db.q1("SELECT attachments FROM materials WHERE id=?", (mid,))
    if not r:
        raise HTTPException(404, "소재를 찾을 수 없습니다.")
    a = next((x for x in db.jload(r["attachments"], []) if x.get("id") == aid), None)
    if not a or not a.get("path") or a.get("kind") not in ("photo", "image_ref", "video"):
        raise HTTPException(404, "미리 볼 수 있는 첨부가 아닙니다.")
    p = Path(a["path"])
    if not p.is_file():
        raise HTTPException(404, "원본 파일을 찾을 수 없습니다(옮겨졌거나 지워짐 — 연결 끊김).")
    return FileResponse(p)


@router.get("/api/materials/similar")
def api_materials_similar(title: str, exclude: int = 0):
    return {"items": similar(title, exclude or None)}


@router.post("/api/materials")
async def api_material_add(request: Request):
    b = await request.json()
    m = add_material(b)
    return m | {"similar": similar(m["title"], m["id"])}


@router.patch("/api/materials/{mid}")
async def api_material_update(mid: int, request: Request):
    return update_material(mid, await request.json())


@router.delete("/api/materials/{mid}")
def api_material_delete(mid: int):
    """소재 기록만 지운다(원본 작업·게시물·파일은 그대로, 이 소재로 만든 콘텐츠 기록은 연결만 끊음)."""
    if not db.q1("SELECT id FROM materials WHERE id=?", (mid,)):
        raise HTTPException(404, "소재를 찾을 수 없습니다.")
    with db.tx() as c:
        c.execute("UPDATE contents SET material_id=NULL WHERE material_id=?", (mid,))
        c.execute("DELETE FROM materials WHERE id=?", (mid,))
    return {"deleted": True}


@router.get("/api/materials/import-spec")
def api_material_spec():
    return MATERIAL_JSON_SPEC


@router.post("/api/materials/import")
async def api_material_import(request: Request):
    b = await request.json()
    return import_materials(b.get("data"), dry_run=b.get("confirm") is not True)


@router.get("/api/contents")
def api_contents(ctype: str = "", q: str = ""):
    sql, args = "SELECT * FROM contents WHERE 1=1", []
    if ctype:
        sql += " AND ctype=?"
        args.append(ctype)
    if q:
        sql += " AND (title LIKE ? OR note LIKE ?)"
        args += [f"%{q}%"] * 2
    return {"items": [_row(r, "content") for r in db.q(sql + " ORDER BY updated_at DESC, id DESC LIMIT 1000", args)],
            "states": CONTENT_STATES, "platforms": SHORTS_PLATFORMS, "platform_states": PLATFORM_STATES, "shorts_defaults": SHORTS_DEFAULTS}


@router.post("/api/contents")
async def api_content_add(request: Request):
    return add_content(await request.json())


@router.patch("/api/contents/{cid}")
async def api_content_update(cid: int, request: Request):
    return update_content(cid, await request.json())


@router.delete("/api/contents/{cid}")
def api_content_delete(cid: int):
    if not db.q1("SELECT id FROM contents WHERE id=?", (cid,)):
        raise HTTPException(404, "콘텐츠 기록을 찾을 수 없습니다.")
    with db.tx() as c:
        c.execute("DELETE FROM contents WHERE id=?", (cid,))
    return {"deleted": True}


@router.get("/api/prompts")
def api_prompts():
    return prompts()


@router.put("/api/prompts/{pid}")
async def api_prompt_save(pid: str, request: Request):
    return save_prompt(pid, await request.json())


@router.get("/api/characters")
def api_characters():
    return characters()


@router.get("/api/characters/file")
def api_character_file(rel: str):
    return FileResponse(character_file(rel))


@router.post("/api/characters/open")
def api_character_open():
    """연결한 캐릭터 에셋 폴더를 탐색기로 열기(설정한 폴더만)"""
    d = character_dir()
    if not d or not d.is_dir():
        raise HTTPException(404, "캐릭터 에셋 폴더가 연결되지 않았습니다.")
    import sys
    if sys.platform == "win32" and not os.environ.get("BLOGLAB_NO_OPEN"):
        os.startfile(str(d))  # noqa: S606 — 로컬 탐색기 열기
    return {"dir": str(d)}
