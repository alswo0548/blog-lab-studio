"""v1.0.0 인스타툰 API — 제작·수정 후보·직접 편집(AI 0회)·판본·새 에셋·완성·게시 기록·내보내기."""
from __future__ import annotations

import base64
import io
import json
import re
import zipfile
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response

from .. import araetoon, db, studio, studio_ai, trial
from ..shortform import assets as sfa
from . import assets as ta
from . import flow, store
from . import schema as ts
from . import v2

router = APIRouter()


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except Exception:  # noqa: BLE001
        b = {}
    return b if isinstance(b, dict) else {}


def _summary(c: dict) -> dict:
    o = c["options"]
    cur = store.current(c["id"])
    return {**{k: c[k] for k in ("id", "title", "state", "state_label", "material_id", "job_id", "created_at", "updated_at", "platforms")},
            "version": cur["version"] if cur else None, "toon_state": o.get("toon_state", ""),
            "toon_state_label": store.STATES.get(o.get("toon_state", ""), "제작 전" if not cur else ""),
            "running": o.get("toon_running"), "error": o.get("toon_error"), "complete_version": o.get("toon_complete"),
            "task": studio_ai.task_of("toon", c["id"])}


@router.get("/api/toon")
def api_list(material_id: int = 0):
    sql, args = "SELECT * FROM contents WHERE ctype='instatoon'", []
    if material_id:
        sql += " AND material_id=?"
        args.append(material_id)
    return {"items": [_summary(studio._row(r, "content")) for r in db.q(sql + " ORDER BY updated_at DESC", args)]}  # noqa: SLF001


@router.post("/api/toon")
async def api_new(request: Request):
    b = await _body(request)
    mid = int(b.get("material_id") or 0)
    title = str(b.get("title") or "").strip()
    if mid:
        m = db.q1("SELECT title FROM materials WHERE id=?", (mid,))
        if not m:
            raise HTTPException(404, "소재를 찾을 수 없습니다.")
        title = title or m["title"]
    try:
        c = studio.add_content({"ctype": "instatoon", "title": title or "새 인스타툰", "material_id": mid or None})
    except studio.StudioError as e:
        raise HTTPException(400, str(e)) from e
    flow.mark_material(c, "doing")
    return _summary(c)


@router.get("/api/toon/{cid:int}")
def api_get(cid: int, version: int = 0):
    c = flow.content(cid)
    out = {"content": _summary(c), "material": flow.material(c), "doc": None, "manifest": None, "version": None,
           "versions": [dict(r) for r in db.q("SELECT version, parent, kind, state, changed, note, created_at FROM content_versions "
                                               "WHERE content_id=? ORDER BY version DESC", (cid,))],
           "candidate": flow.candidate(cid), "pending": ta.list_pending(cid), "design": flow._design(),  # noqa: SLF001
           "problems": c["options"].get("toon_problems") or []}
    for v in out["versions"]:
        v["changed"] = db.jload(v["changed"], [])
    if out["versions"]:
        vr, doc, man = store.load(cid, version or None)
        out.update(doc=doc, manifest=man, version=vr["version"], dir=vr["dir"])
    return out


@router.post("/api/toon/{cid:int}/create")
async def api_create(cid: int, request: Request):
    return flow.start_create(cid, await _body(request))


@router.post("/api/toon/{cid:int}/patch")
async def api_patch(cid: int, request: Request):
    return flow.start_patch(cid, await _body(request))


@router.get("/api/toon/{cid:int}/task")
def api_task(cid: int):
    return {"task": studio_ai.task_of("toon", cid), "content": _summary(flow.content(cid))}


@router.post("/api/toon/{cid:int}/cancel")
def api_cancel(cid: int):
    return studio_ai.cancel("toon", cid)


@router.post("/api/toon/{cid:int}/candidate/accept")
def api_cand_accept(cid: int):
    r = flow.accept_candidate(cid)
    return {"version": r["version"], "manifest": r["manifest"]}


@router.delete("/api/toon/{cid:int}/candidate")
def api_cand_drop(cid: int):
    return flow.drop_candidate(cid)


@router.put("/api/toon/{cid:int}/doc")
async def api_save(cid: int, request: Request):
    """직접 편집 저장(AI 0회) — 바뀐 페이지(와 번호 표기 페이지)만 다시 그려 새 판본."""
    flow.content(cid)
    b = await _body(request)
    if not isinstance(b.get("doc"), dict):
        raise HTTPException(400, "작품 문서(doc)가 없습니다.")
    base = b.get("base")
    r = store.save_version(cid, b["doc"], "edit", note=str(b.get("note") or "직접 편집")[:200], base=int(base) if base else None)
    return {"version": r["version"], "manifest": r["manifest"], "doc": r["doc"]}


@router.post("/api/toon/{cid:int}/preview")
async def api_preview(cid: int, request: Request):
    """편집 중 한 페이지 미리보기(저장 안 함) — 축소 JPEG + 검사 결과."""
    flow.content(cid)
    b = await _body(request)
    doc_in = b.get("doc")
    if not isinstance(doc_in, dict):
        raise HTTPException(400, "작품 문서(doc)가 없습니다.")
    doc, problems, _w = ts.normalize(doc_in)
    pid = str(b.get("page_id") or "")
    idx = next((i for i, p in enumerate(doc["pages"], 1) if p["page_id"] == pid), 0)
    if not idx:
        raise HTTPException(400, {"message": "페이지를 고칠 곳이 있어 그릴 수 없습니다.", "problems": problems[:20]})
    page = doc["pages"][idx - 1]
    im, issues, state = store.render_one(doc, page, idx, len(doc["pages"]))
    data = ""
    if im is not None:
        scale = min(1.0, max(0.2, float(b.get("scale") or 0.5)))
        if scale < 1:
            im = im.resize((round(im.width * scale), round(im.height * scale)))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=88)
        data = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    return {"image": data, "issues": issues, "state": state, "problems": [p for p in problems if p.startswith(pid)][:20]}


@router.post("/api/toon/{cid:int}/rerender")
async def api_rerender(cid: int, request: Request):
    b = await _body(request)
    _vr, doc, _m = store.load(cid)
    r = store.save_version(cid, doc, "rerender", note="전체 다시 그리기", base=b.get("base"), force=True)
    return {"version": r["version"], "manifest": r["manifest"]}


@router.post("/api/toon/{cid:int}/restore")
async def api_restore(cid: int, request: Request):
    b = await _body(request)
    _vr, doc, _m = store.load(cid, int(b.get("version") or 0) or None)
    r = store.save_version(cid, doc, "restore", note=f"v{int(b.get('version') or 0):03} 되살리기")
    return {"version": r["version"], "manifest": r["manifest"]}


def _vfile(cid: int, version: int, name: str, cand: bool = False) -> Path:
    if not re.fullmatch(r"\d{2}_[A-Za-z0-9_\-]{1,40}\.png", name):
        raise HTTPException(400, "파일 이름이 잘못되었습니다.")
    d = flow.cand_dir(cid) if cand else Path(store.load(cid, version)[0]["dir"])
    p = d / "pages" / name
    if not p.is_file():
        raise HTTPException(404, "페이지 이미지가 없습니다.")
    return p


@router.get("/api/toon/{cid:int}/v/{version:int}/{name}")
def api_page(cid: int, version: int, name: str):
    return FileResponse(_vfile(cid, version, name), media_type="image/png", headers={"Cache-Control": "no-cache"})


@router.get("/api/toon/{cid:int}/candidate/{name}")
def api_cand_page(cid: int, name: str):
    return FileResponse(_vfile(cid, 0, name, cand=True), media_type="image/png", headers={"Cache-Control": "no-store"})


@router.get("/api/toon/{cid:int}/export")
def api_export(cid: int, version: int = 0):
    vr, doc, man = store.load(cid, version or None)
    d = Path(vr["dir"])
    missing = [p["page_id"] for p in man["pages"] if not p["file"]]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for i, p in enumerate(man["pages"], 1):
            if p["file"]:
                z.write(d / "pages" / p["file"], f"{i:02}.png")
        z.write(d / "caption.txt", "caption.txt")
        if missing:
            z.writestr("미완성_안내.txt", "아직 에셋이 없어 그리지 않은 페이지: " + ", ".join(missing))
    name = f"instatoon_c{cid}_v{vr['version']:03}.zip"
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f"attachment; filename={name}", "X-Missing-Pages": str(len(missing))})


# ───────────────────────── 자산(편집기)
@router.get("/api/toon/assets/search")
def api_asset_search(q: str = "", character: str = "", limit: int = 16):
    try:
        return {"items": araetoon.search(q, character=character, limit=limit)}
    except sfa.AssetError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/api/toon/assets/file")
def api_asset_file(key: str):
    try:
        return FileResponse(araetoon.file(key), media_type="image/png", headers={"Cache-Control": "max-age=3600"})
    except sfa.AssetError as e:
        raise HTTPException(404, str(e)) from e


@router.get("/api/toon/{cid:int}/asset/{key}")
def api_doc_asset(cid: int, key: str, version: int = 0):
    _vr, doc, _m = store.load(cid, version or None)
    e = doc["assets"].get(key)
    if not e:
        raise HTTPException(404, "작품에 없는 자산입니다.")
    try:
        return FileResponse(ta.resolve(e), headers={"Cache-Control": "max-age=600"})
    except ta.ToonAssetError as ex:
        raise HTTPException(404, str(ex)) from ex


@router.post("/api/toon/{cid:int}/upload-photo")
async def api_upload_photo(cid: int, file: UploadFile = File(...)):
    """편집기에서 실제 사진·참고 이미지 추가 — 작품 자산(해시 이름)으로 보관만, 문서에는 편집기가 넣고 저장."""
    flow.content(cid)
    try:
        e = ta.store_work(await file.read(), "photo", file.filename or "")
    except ta.ToonAssetError as ex:
        raise HTTPException(400, str(ex)) from ex
    return e


@router.post("/api/toon/{cid:int}/material-photo")
async def api_material_photo(cid: int, request: Request):
    c = flow.content(cid)
    b = await _body(request)
    m = flow.material(c)
    a = next((x for x in (m or {}).get("attachments") or [] if x.get("id") == b.get("attachment_id")), None)
    if not a or a.get("kind") not in ("photo", "image_ref") or a.get("missing"):
        raise HTTPException(404, "소재의 사진 첨부를 찾을 수 없습니다(원본이 옮겨졌을 수 있음).")
    try:
        return ta.store_work_file(Path(a["path"]), "photo", a.get("name") or "")
    except ta.ToonAssetError as ex:
        raise HTTPException(400, str(ex)) from ex


# ───────────────────────── 새 에셋 요청(반자동)
def _req(doc: dict, rid: str) -> dict:
    r = next((x for x in doc["asset_requests"] if x["id"] == rid), None)
    if not r:
        raise HTTPException(404, "에셋 요청을 찾을 수 없습니다.")
    return r


@router.post("/api/toon/{cid:int}/requests/{rid}/upload")
async def api_req_upload(cid: int, rid: str, file: UploadFile = File(...)):
    _vr, doc, _m = store.load(cid)
    r = _req(doc, rid)
    try:
        return ta.add_pending(await file.read(), file.filename or "", r, cid)
    except ta.ToonAssetError as ex:
        raise HTTPException(400, str(ex)) from ex


@router.post("/api/toon/{cid:int}/requests/{rid}/use")
async def api_req_use(cid: int, rid: str, request: Request):
    """기존 공식 에셋으로 대신 — 새로 만들지 않는다(생성 0회)."""
    b = await _body(request)
    vr, doc, _m = store.load(cid)
    r = _req(doc, rid)
    try:
        doc["assets"][r["key"]] = ta.from_index(str(b.get("key") or ""), r["kind"] if r["kind"] in ("actor", "photo") else "actor")
    except sfa.AssetError as e:
        raise HTTPException(400, str(e)) from e
    r["status"] = "replaced"
    res = store.save_version(cid, doc, "asset", note=f"에셋 요청 {rid} → 기존 {b.get('key')}", base=vr["version"])
    return {"version": res["version"], "manifest": res["manifest"]}


@router.post("/api/toon/{cid:int}/requests/{rid}/drop")
def api_req_drop(cid: int, rid: str):
    """요청 취소 — 그 자리 레이어를 장면에서 뺀다(새 판본, 이전 판본 그대로)."""
    vr, doc, _m = store.load(cid)
    r = _req(doc, rid)
    r["status"] = "dropped"
    for p in doc["pages"]:
        p["layers"] = [l for l in p["layers"] if l.get("asset") != r["key"]]
    res = store.save_version(cid, doc, "asset", note=f"에셋 요청 {rid} 취소(자리 레이어 제거)", base=vr["version"])
    return {"version": res["version"], "manifest": res["manifest"]}


@router.post("/api/toon/pending/{pid}/approve")
async def api_pending_approve(pid: str, request: Request):
    """작품 사용 승인 — 이 작품에서만 쓴다(ARAETOON 공식 등록은 따로)."""
    try:
        meta = ta.pending(pid)
    except ta.ToonAssetError as e:
        raise HTTPException(404, str(e)) from e
    cid = int(meta["content_id"])
    vr, doc, _m = store.load(cid)
    r = _req(doc, meta["request_id"])
    try:
        e = ta.approve_for_work(meta)
    except ta.ToonAssetError as ex:
        raise HTTPException(400, str(ex)) from ex
    e.pop("info", None)
    doc["assets"][r["key"]] = e
    r["status"] = "approved"
    r["pending_id"] = meta["id"]
    res = store.save_version(cid, doc, "asset", note=f"새 에셋 {r['key']} 작품 사용 승인", base=vr["version"])
    return {"version": res["version"], "manifest": res["manifest"]}


@router.post("/api/toon/pending/{pid}/register")
async def api_pending_register(pid: str, request: Request):
    """ARAETOON 공식 라이브러리 등록 — 사용자가 따로 승인(confirm)했을 때만. 시험 환경에서는 거부."""
    b = await _body(request)
    if b.get("confirm") is not True:
        raise HTTPException(400, "공식 등록은 확인(confirm)이 필요합니다.")
    if trial.active():
        raise HTTPException(409, "시험 환경에서는 ARAETOON에 등록하지 않습니다(운영 프로그램에서만).")
    try:
        meta = ta.pending(pid)
        if meta.get("state") not in ("approved_work", "pending"):
            raise ta.ToonAssetError("등록할 수 없는 상태의 후보입니다.")
        return ta.register_official(meta, b)
    except ta.ToonAssetError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/api/toon/pending/{pid}/file")
def api_pending_file(pid: str):
    try:
        return FileResponse(ta.pending_file(ta.pending(pid)))
    except ta.ToonAssetError as e:
        raise HTTPException(404, str(e)) from e


# ───────────────────────── 완성·게시 기록(게시는 사용자가 직접)
@router.post("/api/toon/{cid:int}/complete")
async def api_complete(cid: int, request: Request):
    c = flow.content(cid)
    b = await _body(request)
    vr, doc, man = store.load(cid)
    if b.get("undo"):
        store.set_opts(cid, toon_complete=None)
        studio.update_content(cid, {"state": "doing"})
        flow.mark_material(c, "review")
        return _summary(flow.content(cid))
    if man["state"] != "review":
        raise HTTPException(409, "아직 그리지 못했거나 고칠 곳이 있는 페이지가 있어 완성으로 확정할 수 없습니다.")
    store.set_opts(cid, toon_complete=vr["version"])
    studio.update_content(cid, {"state": "made"})
    with db.tx() as cx:
        cx.execute("UPDATE content_versions SET state='complete' WHERE content_id=? AND version=?", (cid, vr["version"]))
    flow.mark_material(c, "made")
    return {**_summary(flow.content(cid)), "checks": ts.mbti_check(doc)}


@router.post("/api/toon/{cid:int}/publish")
async def api_publish(cid: int, request: Request):
    c = flow.content(cid)
    b = await _body(request)
    plat = dict(c["platforms"])
    if b.get("posted"):
        url = str(b.get("url") or "").strip()
        if url and not url.startswith(("http://", "https://")):
            raise HTTPException(400, "게시물 주소는 http(s)://로 시작해야 합니다.")
        ver = int(b.get("version") or c["options"].get("toon_complete") or (store.current(cid) or {}).get("version") or 0)
        plat["instagram"] = {"state": "posted", "url": url, "date": str(b.get("date") or db.now()[:10])[:10], "version": ver}
        state, mstate = "posted", "posted"
    else:
        plat.pop("instagram", None)
        state, mstate = ("made" if c["options"].get("toon_complete") else "doing"), ("made" if c["options"].get("toon_complete") else "review")
    with db.tx() as cx:
        cx.execute("UPDATE contents SET platforms=?, state=?, updated_at=? WHERE id=?", (json.dumps(plat, ensure_ascii=False), state, db.now(), cid))
    flow.mark_material(c, mstate)
    return _summary(flow.content(cid))


@router.post("/api/toon/import-v2")
async def api_import_v2(request: Request):
    """V2 폴더(scenes/·ASSET_USAGE.json)를 새 인스타툰으로 가져오기 — 원본 폴더는 읽기만."""
    b = await _body(request)
    folder = Path(str(b.get("folder") or ""))
    if not (folder / "scenes").is_dir() or not (folder / "ASSET_USAGE.json").is_file():
        raise HTTPException(400, "V2 형식 폴더(scenes/, ASSET_USAGE.json)가 아닙니다.")
    try:
        doc = v2.import_dir(folder)
    except (ta.ToonAssetError, sfa.AssetError, KeyError, ValueError) as e:
        raise HTTPException(400, f"가져오지 못했습니다: {e}") from e
    c = studio.add_content({"ctype": "instatoon", "title": doc["title"]})
    r = store.save_version(c["id"], doc, "import", note=f"V2 가져오기({folder.name})")
    return {"content": _summary(flow.content(c["id"])), "version": r["version"], "manifest": r["manifest"]}


@router.get("/api/ai/choice")
def api_ai_choice_free(task: str):
    """작업(블로그 회차)에 묶이지 않은 제작(인스타툰·스레드)의 확인 창용 추천 — 지난 선택은 저장하지 않는다."""
    from .. import model_policy
    return {"task": task, "recommend": model_policy.recommend(task), "saved": None}
