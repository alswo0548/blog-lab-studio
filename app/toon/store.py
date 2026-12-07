"""v1.0.0 인스타툰 판본 저장 — 작품 문서 + 페이지 PNG를 새 판본 폴더로(이전 판본은 그대로).

- 폴더: DATA/results/instatoon/c<콘텐츠>/v<NNN>/ — toon.json(작품 문서)·manifest.json(페이지별 서명·검사)·pages/NN_<page_id>.png·caption.txt
- 페이지 서명 = 페이지 JSON + 쓴 자산 해시 + 글꼴 + 렌더러 판 (+ 번호 표기를 쓰는 페이지만 번호·총 장수). 부모 판본과 서명이 같으면
  PNG를 그대로 복사(다시 그리지 않음) → 한 줄 수정은 그 페이지만, 순서 이동은 번호 표기 페이지만 다시 그린다.
- 임시 폴더(.tmp-…)에 다 만든 뒤 이름 바꾸기 → DB 기록(content_versions) → 현재 판본 포인터 갱신. 실패하면 이전 포인터 그대로.
- 새 에셋 파일이 아직 없는 페이지는 그리지 않고 needs_asset — 자리표시 그림을 완성으로 치지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
from pathlib import Path

from fastapi import HTTPException

from .. import db
from . import assets as ta
from . import render as tr
from . import schema as ts

_locks: dict[int, threading.Lock] = {}
_glock = threading.Lock()
STATES = {"review": "검수 필요", "needs_asset": "에셋 필요", "error": "고칠 곳 있음", "complete": "완성 확정"}


def lock(cid: int) -> threading.Lock:
    with _glock:
        return _locks.setdefault(int(cid), threading.Lock())


def cdir(cid: int) -> Path:
    return ta.ROOT / f"c{int(cid)}"


def vdir(cid: int, version: int) -> Path:
    return cdir(cid) / f"v{int(version):03}"


def _canon(o) -> str:
    return json.dumps(o, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def page_sig(page: dict, doc: dict, idx: int, total: int, fonts: str) -> str:
    keys = sorted({l["asset"] for l in page["layers"] if l.get("asset")})
    shas = [f"{k}:{ta.entry_sha(doc['assets'][k]) if k in doc['assets'] else 'missing'}" for k in keys]
    num = f"{idx}/{total}" if tr.uses_tokens(page) else ""
    return hashlib.sha256(_canon([page, shas, fonts, tr.RENDERER_VERSION, doc["canvas"], num]).encode()).hexdigest()[:32]


def ctx_for(doc: dict, idx: int, total: int) -> tr.Ctx:
    cache: dict[str, Path] = {}

    def asset(k: str) -> Path:
        if k not in cache:
            cache[k] = ta.resolve(doc["assets"][k])
        return cache[k]
    d = ta.DESIGN
    return tr.Ctx(asset=asset, font=ta.font_path, page_no=idx, total=total, safe_x=d["safe_area"]["x"], safe_y=d["safe_area"]["y"],
                  line_height=d["line_height"], sigma=d["noise"]["sigma"])


def render_one(doc: dict, page: dict, idx: int, total: int):
    """(이미지 또는 None, 문제 목록, 상태) — 자산 누락은 그리지 않는다."""
    miss = ts.missing_assets(page, doc)
    if miss:
        return None, [{"level": "error", "code": "needs_asset", "page_id": page["page_id"], "layer_id": "",
                       "message": "새 에셋이 아직 없습니다: " + ", ".join(miss)}], "needs_asset"
    ctx = ctx_for(doc, idx, total)
    try:
        im = tr.render_page(page, tuple(doc["canvas"]), ctx)
    except ta.ToonAssetError as e:
        return None, [{"level": "error", "code": "asset", "page_id": page["page_id"], "layer_id": "", "message": str(e)}], "error"
    state = "error" if any(i["level"] == "error" for i in ctx.issues) else "ok"
    return im, ctx.issues, state


def render_doc(doc: dict, out: Path, parent: dict | None = None, parent_dir: Path | None = None, force: bool = False) -> dict:
    (out / "pages").mkdir(parents=True, exist_ok=True)
    fonts = ta.fonts_sig()
    prev = {p["page_id"]: p for p in (parent or {}).get("pages", [])}
    total = len(doc["pages"])
    rows, n_r, n_c = [], 0, 0
    for idx, page in enumerate(doc["pages"], 1):
        sig = page_sig(page, doc, idx, total, fonts)
        name = f"{idx:02}_{page['page_id']}.png"
        old = prev.get(page["page_id"])
        row = {"page_id": page["page_id"], "file": name, "sig": sig, "reused": False}
        if (not force and old and old.get("sig") == sig and old.get("file") and parent_dir
                and (parent_dir / "pages" / old["file"]).is_file()):
            shutil.copy2(parent_dir / "pages" / old["file"], out / "pages" / name)
            row.update(state=old["state"], issues=old.get("issues", []), reused=True, sha256=old.get("sha256", ""))
            n_c += 1
        else:
            im, issues, state = render_one(doc, page, idx, total)
            row.update(state=state, issues=issues)
            if im is not None:
                im.save(out / "pages" / name)
                row["sha256"] = hashlib.sha256((out / "pages" / name).read_bytes()).hexdigest()
                n_r += 1
            else:
                row["file"] = ""
        rows.append(row)
    states = {r["state"] for r in rows}
    vstate = "needs_asset" if "needs_asset" in states else "error" if "error" in states else "review"
    return {"schema": ts.SCHEMA, "renderer": tr.RENDERER_VERSION, "fonts": fonts, "pages": rows, "state": vstate,
            "rendered": n_r, "reused": n_c, "checks": ts.mbti_check(doc)}


def current(cid: int) -> dict | None:
    r = db.q1("SELECT * FROM content_versions WHERE content_id=? ORDER BY version DESC LIMIT 1", (cid,))
    c = db.q1("SELECT options FROM contents WHERE id=?", (cid,))
    cur = (db.jload(c["options"], {}) if c else {}).get("toon_current")
    if cur:
        r = db.q1("SELECT * FROM content_versions WHERE content_id=? AND version=?", (cid, int(cur))) or r
    return dict(r) if r else None


def load(cid: int, version: int | None = None) -> tuple[dict, dict, dict]:
    """(판본 기록, 작품 문서, manifest)"""
    r = (db.q1("SELECT * FROM content_versions WHERE content_id=? AND version=?", (cid, int(version))) if version else None) or (
        None if version else current(cid))
    if not r:
        raise HTTPException(404, "인스타툰 판본이 없습니다.")
    d = Path(r["dir"])
    try:
        doc = json.loads((d / "toon.json").read_text(encoding="utf-8"))
        man = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise HTTPException(409, f"판본 v{r['version']:03} 파일을 읽을 수 없습니다(옮겼거나 지워졌을 수 있음).") from e
    return dict(r), doc, man


def _diff(old: dict | None, new: dict) -> list[str]:
    if not old:
        return [p["page_id"] for p in new["pages"]]
    o = {p["page_id"]: _canon(p) for p in old["pages"]}
    ch = [p["page_id"] for p in new["pages"] if o.get(p["page_id"]) != _canon(p)]
    ch += [f"-{pid}" for pid in o if pid not in {p["page_id"] for p in new["pages"]}]
    if [p["page_id"] for p in old["pages"] if p["page_id"] in {q["page_id"] for q in new["pages"]}] != \
            [p["page_id"] for p in new["pages"] if p["page_id"] in o]:
        ch.append("order")
    for k in ("caption", "hashtags", "title", "mbti", "assets", "asset_requests"):
        if _canon(old.get(k)) != _canon(new.get(k)):
            ch.append(k)
    return ch


def save_version(cid: int, raw_doc: dict, kind: str, note: str = "", base: int | None = None, force: bool = False) -> dict:
    """문서 검증 → 렌더(바뀐 페이지만) → 새 판본. base가 현재 판본과 다르면 409(다른 창에서 먼저 저장)."""
    doc, problems, warnings = ts.normalize(raw_doc)
    if problems:
        raise HTTPException(400, {"message": "작품 문서에 고칠 곳이 있어 저장하지 않았습니다.", "problems": problems[:30]})
    with lock(cid):
        cur = current(cid)
        if base is not None and cur and int(base) != cur["version"]:
            raise HTTPException(409, f"다른 곳에서 먼저 새 판본(v{cur['version']:03})을 저장했습니다. 새로 불러온 뒤 다시 고치세요.")
        parent_doc = parent_man = None
        if cur:
            try:
                _, parent_doc, parent_man = load(cid, cur["version"])
            except HTTPException:
                parent_doc = parent_man = None
        ver = (cur["version"] if cur else 0) + 1
        while vdir(cid, ver).exists():  # 기록 없이 남은 폴더(중단 흔적)는 건드리지 않고 다음 번호
            ver += 1
        tmp = cdir(cid) / f".tmp-v{ver:03}-{os.getpid()}-{threading.get_ident()}"
        if tmp.exists():
            shutil.rmtree(tmp)
        try:
            man = render_doc(doc, tmp, parent_man, Path(cur["dir"]) if cur else None, force=force)
            man["warnings"] = warnings
            man["changed"] = _diff(parent_doc, doc)
            (tmp / "toon.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
            (tmp / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
            cap = doc["caption"] + ("\n\n" + " ".join("#" + t for t in doc["hashtags"]) if doc["hashtags"] else "")
            (tmp / "caption.txt").write_text(cap, encoding="utf-8")
            final = vdir(cid, ver)
            os.replace(tmp, final)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        now = db.now()
        with db.tx() as c:
            c.execute("INSERT INTO content_versions(content_id, version, parent, kind, dir, state, changed, note, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                      (cid, ver, cur["version"] if cur else None, kind, str(final), man["state"], db.jdump(man["changed"]), note[:300], now))
            row = c.execute("SELECT options, state FROM contents WHERE id=?", (cid,)).fetchone()
            opts = db.jload(row["options"], {})
            opts.update(toon_current=ver, toon_state=man["state"])
            opts.pop("toon_error", None)
            st = "doing" if row["state"] in ("draft", "made") else row["state"]
            c.execute("UPDATE contents SET options=?, state=?, title=CASE WHEN title='' THEN ? ELSE title END, updated_at=? WHERE id=?",
                      (db.jdump(opts), st, doc["title"] or "인스타툰", now, cid))
        return {"version": ver, "manifest": man, "doc": doc}


def set_opts(cid: int, **kw) -> None:
    with db.tx() as c:
        row = c.execute("SELECT options FROM contents WHERE id=?", (cid,)).fetchone()
        if not row:
            return
        o = db.jload(row["options"], {})
        for k, v in kw.items():
            if v is None:
                o.pop(k, None)
            else:
                o[k] = v
        c.execute("UPDATE contents SET options=?, updated_at=? WHERE id=?", (db.jdump(o), db.now(), cid))


def cleanup_tmp() -> int:
    """시작할 때 — 중단으로 남은 임시 판본 폴더만 지운다(기록된 판본·결과는 건드리지 않음)."""
    n = 0
    if ta.ROOT.is_dir():
        for c in ta.ROOT.glob("c*"):
            for t in c.glob(".tmp-v*"):
                shutil.rmtree(t, ignore_errors=True)
                n += 1
    return n
