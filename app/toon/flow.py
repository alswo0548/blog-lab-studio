"""v1.0.0 인스타툰 자동 제작·자연어 부분 수정(기존 구독 Codex 1회씩) — AI는 장면 JSON만, 그림은 로컬 공용 렌더러.

- 제작: 소재(자유 글·첨부·원고 발췌) + 캐릭터 에셋 후보(인덱스 조건 검색 몇 개씩) → Codex → 결과/인스타툰.json →
  자산 키 확인(인덱스·사진·새 에셋 요청) → 구조 검증 → 렌더 → 새 판본. 에셋이 부족한 페이지는 그리지 않고 ‘에셋 필요’로 남긴다.
- 자연어 수정: 고를 범위(페이지·캡션)만 보내고, 돌아온 결과는 ‘수정 후보’(_candidate/)로만 그린다. 사용자가 적용해야 새 판본.
  범위 밖 페이지 출력은 버린다(경고). 이야기 연결로 다른 페이지 영향이 있으면 알림만.
- 자동 재시도 없음. 실패·취소는 이전 판본 그대로. 프로그램이 꺼지면 ‘중단’ 표시(startup).
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from fastapi import HTTPException

from .. import araetoon, db, derive, studio, studio_ai
from .. import source_ctx
from ..shortform import assets as sfa
from . import assets as ta
from . import schema as ts
from . import store

REQ, OUT = "인스타툰요청.json", "인스타툰.json"
PREQ, POUT = "인스타툰수정요청.json", "인스타툰수정.json"
MAX_PHOTOS = 10
MAX_MS = 8000
CAND = "_candidate"


def content(cid: int) -> dict:
    r = db.q1("SELECT * FROM contents WHERE id=?", (cid,))
    if not r or r["ctype"] != "instatoon":
        raise HTTPException(404, "인스타툰 기록을 찾을 수 없습니다.")
    return studio._row(r, "content")  # noqa: SLF001


def material(c: dict) -> dict | None:
    if not c.get("material_id"):
        return None
    return studio._row(db.q1("SELECT * FROM materials WHERE id=?", (c["material_id"],)), "material")  # noqa: SLF001


def mark_material(c: dict, state: str) -> None:
    if c.get("material_id"):
        try:
            studio.update_material(c["material_id"], {"plat_state": {"instatoon": state}})
        except Exception:  # noqa: BLE001 — 소재 표시 실패가 결과 저장을 막지 않음
            pass


def candidates(text: str) -> dict:
    """캐릭터별 기본 후보 + 소재 단어로 고른 후보 — 키·감정·행동 요약만(이미지·전체 인덱스 아님)."""
    out = {}
    words = " ".join(re.findall(r"[가-힣A-Za-z]{2,}", text or ""))[:400]
    for name in araetoon.CHARS:
        rows = araetoon.search(words, character=name, limit=8) if words else []
        seen = {r["key"] for r in rows}
        rows += [r for r in araetoon.search("", character=name, limit=12) if r["key"] not in seen][:max(0, 8 - len(rows))]
        out[name] = rows
    out["상황"] = araetoon.search(words, limit=8) if words else []
    return out


def _photos(m: dict | None, rd: Path) -> list[dict]:
    out = []
    for a in (m or {}).get("attachments") or []:
        if a.get("kind") not in ("photo", "image_ref") or a.get("missing") or not a.get("path"):
            continue
        p = Path(a["path"])
        if p.suffix.lower() not in ta.IMG_EXT or not p.is_file():
            continue
        pid = f"ph{len(out) + 1}"
        dst = rd / "자료" / "사진" / f"{pid}{p.suffix.lower()}"
        dst.parent.mkdir(exist_ok=True)
        shutil.copy2(p, dst)  # 작업 폴더에만(끝나면 작업 폴더째 정리) — 원본 그대로
        out.append({"id": pid, "file": f"자료/사진/{dst.name}", "name": a.get("name") or p.name, "kind": a["kind"], "_src": str(p)})
        if len(out) >= MAX_PHOTOS:
            break
    return out


def _design() -> dict:
    d = ta.DESIGN
    return {k: d[k] for k in ("canvas", "brand", "font_roles", "palette_hint", "safe_area", "layout_types", "mbti_notice")}


def build_request(c: dict, body: dict, rd: Path) -> tuple[dict, list[dict]]:
    m = material(c)
    text = ""
    ms = {}
    jid = (m or {}).get("job_id") or c.get("job_id")
    if jid:
        try:
            ms = derive.source_of(int(jid))
            text = ms["text"][:MAX_MS]
        except HTTPException:
            ms = {}
    photos = _photos(m, rd)
    mat = {"title": (m or {}).get("title") or c.get("title"), "body": (m or {}).get("body") or "",
           "direction": (m or {}).get("direction") or "", "memo": (m or {}).get("memo") or "",
           "fact_mode": (m or {}).get("fact_mode") or "", "post_url": (m or {}).get("post_url") or "",
           # v1.0.1(검수 4번): 문서는 이름만이 아니라 필요한 앞부분 글자를 한도 안에서(종류 값 ‘doc’ — 예전 ‘document’ 비교로 늘 비어 있던 문제 수정)
           **{k: v for k, v in source_ctx.attachments_ctx(m, budget=6000, per_doc=2500).items()}}
    free = str(body.get("note") or "").strip()[:2000]
    req = {"schema_version": ts.SCHEMA, "design": _design(), "material": mat, "user_note": free,
           "emphasis": str(body.get("emphasis") or "")[:500], "avoid": str(body.get("avoid") or "")[:500],
           "manuscript_excerpt": text, "manuscript_title": ms.get("title", ""),
           "source_qa_excerpt": source_ctx.qa_excerpt(int(jid), 2500) if jid else "",
           "source_media": source_ctx.job_media(int(jid), 30) if jid else [],
           "photos": [{k: v for k, v in p.items() if not k.startswith("_")} for p in photos],
           "asset_candidates": candidates(" ".join([mat["title"] or "", mat["body"], mat["direction"], free])),
           "rules": {"pages": "스토리에 맞게(고정 장수 없음)", "mbti_only_if_mbti_topic": True, "no_image_files": True}}
    return req, photos


def _seed_base() -> int:
    return ta.DESIGN["noise"]["seed_base"]


def assemble(out: dict, photos: list[dict], title: str) -> tuple[dict, list[str]]:
    """Codex 결과 → 작품 문서(자산 키 해석·사진 보관·고정 ID·시드). 인덱스에 없는 키는 새 에셋 요청으로 바꾼다."""
    notes: list[str] = []
    if not isinstance(out, dict) or not isinstance(out.get("pages"), list):
        raise studio_ai.AIError("Codex 결과에 pages 목록이 없습니다.", reason="format")
    reqs = [r for r in (out.get("asset_requests") or []) if isinstance(r, dict)]
    req_keys = {str(r.get("key") or "") for r in reqs}
    by_photo = {p["id"]: p for p in photos}
    assets: dict = {}
    pages = []
    seen_pid: set = set()
    for i, p in enumerate(out["pages"], 1):
        if not isinstance(p, dict):
            continue
        p = dict(p)
        pid = str(p.get("page_id") or "")
        if not ts.ID_RE.match(pid) or pid in seen_pid:
            pid = f"p{i:02}"
            while pid in seen_pid:
                pid += "x"
        seen_pid.add(pid)
        p["page_id"] = pid
        p["seed"] = _seed_base() + i
        layers = []
        for j, l in enumerate(p.get("layers") or [], 1):
            if not isinstance(l, dict):
                continue
            l = dict(l)
            l.setdefault("layer_id", f"L{j:02}")
            a = l.get("asset")
            if isinstance(a, str) and a:
                if a.startswith("photo:"):
                    ph = by_photo.get(a[6:])
                    if not ph:
                        notes.append(f"{pid}: 없는 사진({a})을 가리켜 그 레이어를 뺐습니다.")
                        continue
                    k = f"photo_{ph['id']}"
                    if k not in assets:
                        e = ta.store_work_file(Path(ph["_src"]), "photo", ph["name"])
                        e.pop("info", None)
                        assets[k] = e
                    l["asset"] = k
                elif a in req_keys:
                    pass
                elif araetoon.index().get(a):
                    if a not in assets:
                        assets[a] = ta.from_index(a, "actor" if l.get("type") == "actor" else "photo")
                else:
                    rid = f"R{len(reqs) + 1}"
                    key = f"new_{re.sub(r'[^A-Za-z0-9_]', '_', a)[:40] or rid}"
                    if key not in req_keys:
                        reqs.append({"id": rid, "key": key, "kind": "actor", "purpose": f"{pid} 장면",
                                     "reason": f"AI가 인덱스에 없는 키({a[:40]})를 썼습니다 — 비슷한 기존 에셋으로 바꾸거나 새로 준비하세요.",
                                     "look": a[:200], "pages": [pid]})
                        req_keys.add(key)
                    l["asset"] = key
            layers.append(l)
        p["layers"] = layers
        pages.append(p)
    for r in reqs:
        r["candidates"] = [x["key"] for x in araetoon.search(f"{r.get('look', '')} {r.get('purpose', '')}", limit=6)]
        r.setdefault("status", "open")
        pg = [p["page_id"] for p in pages if any(l.get("asset") == r.get("key") for l in p["layers"])]
        r["pages"] = pg or r.get("pages") or []
    doc = {**{k: out.get(k) for k in ("title", "mbti", "mbti_name", "fact_mode", "story", "caption", "hashtags", "evidence_refs",
                                       "warnings", "qa_notes")},
           "schema": ts.SCHEMA, "canvas": ta.DESIGN["canvas"], "pages": pages, "assets": assets, "asset_requests": reqs}
    doc["title"] = doc.get("title") or title
    return doc, notes


def _ai(c: dict, task_name: str, body: dict) -> dict:
    job = db.q1("SELECT * FROM jobs WHERE id=?", (c["job_id"],)) if c.get("job_id") else None
    return studio_ai.resolve(job, task_name, body)


def _finish_task(cid: int, c: dict):
    def on_end(task):
        if task["state"] in ("failed", "cancelled"):
            store.set_opts(cid, toon_running=None, toon_error=task.get("message") or task["state"],
                           toon_problems=(task.get("problems") or [])[:20])
        else:
            store.set_opts(cid, toon_running=None)
    return on_end


def start_create(cid: int, body: dict) -> dict:
    c = content(cid)
    if not ta.DESIGN:
        raise HTTPException(500, "디자인 규격이 없습니다.")
    try:
        sfa.root()
        ta.font_path("title")
        ta.font_path("dialogue")
    except (sfa.AssetError, ta.ToonAssetError) as e:
        raise HTTPException(400, str(e)) from e
    st = studio_ai.preflight()
    ai = _ai(c, "toon_create", body)
    txt, pv = studio_ai.prompt_file("toon_v1.txt")
    request = {"content_id": cid, "model": ai.get("model"), "effort": ai.get("effort"), "prompt_version": pv}

    def fn(task):
        rd = studio_ai.run_dir("toon", cid, task["id"])
        req, photos = build_request(c, body, rd)
        (rd / "자료" / REQ).write_text(json.dumps(req, ensure_ascii=False, indent=1), encoding="utf-8")
        prompt = txt.replace("{{REQ}}", f"자료/{REQ}").replace("{{OUT}}", f"결과/{OUT}")
        task["stage"] = "codex"
        out = studio_ai.run_codex(task, rd, prompt, OUT, ai, st, images=[str(rd / p["file"]) for p in photos][:MAX_PHOTOS])
        task["stage"] = "validating"
        doc, notes = assemble(out, photos, c.get("title") or "인스타툰")
        doc["warnings"] = (doc.get("warnings") or []) + notes
        task["stage"] = "rendering"
        try:
            res = store.save_version(cid, doc, "create", note=f"Codex 제작({ai.get('model') or '기본'} · {ai.get('effort') or '기본'} · {pv})")
        except HTTPException as e:
            det = e.detail if isinstance(e.detail, dict) else {"message": str(e.detail)}
            raise studio_ai.AIError("Codex가 만든 장면을 저장하지 못했습니다: " + det.get("message", ""), det.get("problems") or [], "schema") from e
        man = res["manifest"]
        mark_material(c, "doing" if man["state"] == "needs_asset" else "review")
        task["message"] = f"v{res['version']:03} — {len(doc['pages'])}장 중 {sum(1 for p in man['pages'] if p['file'])}장 그림" + (
            " · 에셋이 필요한 페이지가 있습니다" if man["state"] == "needs_asset" else "")
        task["result"] = {"version": res["version"], "state": man["state"]}
        studio_ai.cleanup(rd)
    store.set_opts(cid, toon_running="create", toon_error=None, toon_problems=None)
    try:
        return studio_ai.spawn("toon", cid, f"인스타툰 제작 #{cid}", fn, request, _finish_task(cid, c))
    except HTTPException as e:
        store.set_opts(cid, toon_running=None, toon_error=str(e.detail))
        raise


def _outline(doc: dict) -> list[dict]:
    out = []
    for i, p in enumerate(doc["pages"], 1):
        words = [str(l.get("value"))[:40] for l in p["layers"] if l["type"] in ("text", "bubble")][:6]
        actors = [l["asset"] for l in p["layers"] if l["type"] == "actor"][:6]
        out.append({"no": i, "page_id": p["page_id"], "label": p.get("label", ""), "type": p.get("type", ""), "texts": words, "actors": actors})
    return out


def start_patch(cid: int, body: dict) -> dict:
    c = content(cid)
    instr = str(body.get("instruction") or "").strip()
    if len(instr) < 2:
        raise HTTPException(400, "무엇을 어떻게 고칠지 적어 주세요.")
    vr, doc, _man = store.load(cid)
    ids = {p["page_id"] for p in doc["pages"]}
    scope_pages = [str(x) for x in (body.get("pages") or []) if str(x) in ids]
    scope_caption = bool(body.get("caption"))
    if not scope_pages and not scope_caption:
        raise HTTPException(400, "고칠 범위(페이지 또는 캡션)를 고르세요.")
    st = studio_ai.preflight()
    ai = _ai(c, "toon_revise", body)
    txt, pv = studio_ai.prompt_file("toon_patch_v1.txt")
    base = vr["version"]
    request = {"content_id": cid, "base": base, "pages": scope_pages, "caption": scope_caption, "model": ai.get("model"), "effort": ai.get("effort")}

    def fn(task):
        rd = studio_ai.run_dir("toon", cid, task["id"])
        words = " ".join([instr] + [str(l.get("value", "")) for p in doc["pages"] if p["page_id"] in scope_pages for l in p["layers"]])
        req = {"schema_version": ts.SCHEMA, "design": _design(), "instruction": instr[:2000],
               "scope": {"pages": scope_pages, "caption": scope_caption},
               "pages": [p for p in doc["pages"] if p["page_id"] in scope_pages], "outline": _outline(doc),
               "caption": doc["caption"], "hashtags": doc["hashtags"], "mbti": doc["mbti"],
               "assets": {k: {"kind": v["kind"], "label": v["label"], "source": v["source"]} for k, v in doc["assets"].items()},
               "asset_candidates": candidates(words)}
        (rd / "자료" / PREQ).write_text(json.dumps(req, ensure_ascii=False, indent=1), encoding="utf-8")
        prompt = txt.replace("{{REQ}}", f"자료/{PREQ}").replace("{{OUT}}", f"결과/{POUT}")
        out = studio_ai.run_codex(task, rd, prompt, POUT, ai, st)
        task["stage"] = "validating"
        cand, notes = apply_patch(doc, out, scope_pages, scope_caption)
        res = make_candidate(cid, base, cand, instr, notes, out)
        task["message"] = f"수정 후보를 만들었습니다 — {len(res['changed'])}곳. 확인한 뒤 ‘적용’하면 새 판본이 됩니다."
        task["result"] = {"candidate": True}
        studio_ai.cleanup(rd)
    store.set_opts(cid, toon_running="patch", toon_error=None, toon_problems=None)
    try:
        return studio_ai.spawn("toon", cid, f"인스타툰 수정 #{cid}", fn, request, _finish_task(cid, c))
    except HTTPException as e:
        store.set_opts(cid, toon_running=None, toon_error=str(e.detail))
        raise


def apply_patch(doc: dict, out: dict, scope_pages: list[str], scope_caption: bool) -> tuple[dict, list[str]]:
    if not isinstance(out, dict):
        raise studio_ai.AIError("Codex 수정 결과 형식이 잘못되었습니다.", reason="format")
    notes: list[str] = []
    new = json.loads(json.dumps(doc))
    by_id = {p["page_id"]: i for i, p in enumerate(new["pages"])}
    known = set(new["assets"]) | {r["key"] for r in new["asset_requests"]}
    reqs = [r for r in (out.get("asset_requests") or []) if isinstance(r, dict) and r.get("key")]
    for r in reqs:
        if r["key"] not in known:
            r["id"] = f"R{len(new['asset_requests']) + 1}"
            r["candidates"] = [x["key"] for x in araetoon.search(f"{r.get('look', '')} {r.get('purpose', '')}", limit=6)]
            new["asset_requests"].append(r)
            known.add(r["key"])
    got = 0
    for p in out.get("pages") or []:
        if not isinstance(p, dict):
            continue
        pid = p.get("page_id")
        if pid not in scope_pages:
            notes.append(f"범위 밖 페이지({str(pid)[:10]}) 출력은 버렸습니다.")
            continue
        old = new["pages"][by_id[pid]]
        p = {**p, "page_id": pid, "seed": old["seed"]}
        for l in p.get("layers") or []:
            a = l.get("asset") if isinstance(l, dict) else None
            if a and a not in known:
                if araetoon.index().get(a):
                    new["assets"][a] = ta.from_index(a)
                    known.add(a)
                else:
                    notes.append(f"{pid}: 알 수 없는 자산 키({str(a)[:30]})를 쓴 레이어를 뺐습니다.")
                    l["_drop"] = True
        p["layers"] = [l for l in p.get("layers") or [] if isinstance(l, dict) and not l.get("_drop")]
        new["pages"][by_id[pid]] = p
        got += 1
    if scope_caption:
        if isinstance(out.get("caption"), str):
            new["caption"] = out["caption"]
        if isinstance(out.get("hashtags"), list):
            new["hashtags"] = out["hashtags"]
    elif "caption" in out:
        notes.append("캡션은 범위가 아니라 바꾸지 않았습니다.")
    for a in out.get("affects_other_pages") or []:
        if isinstance(a, dict):
            notes.append(f"다른 페이지 영향 알림 — {str(a.get('page_id'))[:10]}: {str(a.get('reason'))[:120]} (바꾸지 않음)")
    if not got and not scope_caption:
        raise studio_ai.AIError("Codex가 고른 범위의 페이지를 돌려주지 않았습니다(수정 없음).", reason="empty")
    return new, notes


def cand_dir(cid: int) -> Path:
    return store.cdir(cid) / CAND


def make_candidate(cid: int, base: int, cand: dict, instruction: str, notes: list[str], raw: dict) -> dict:
    doc, problems, warnings = ts.normalize(cand)
    if problems:
        raise studio_ai.AIError("수정 결과에 고칠 곳이 있어 후보로 만들지 않았습니다.", problems[:20], "schema")
    _, cur_doc, cur_man = store.load(cid, base)
    d = cand_dir(cid)
    tmp = d.with_name(CAND + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    man = store.render_doc(doc, tmp, cur_man, store.vdir(cid, base))
    man["changed"] = store._diff(cur_doc, doc)  # noqa: SLF001
    info = {"base": base, "instruction": instruction[:2000], "notes": notes + warnings, "changed": man["changed"],
            "summary": str(raw.get("notes") or "")[:500], "created_at": db.now()}
    (tmp / "toon.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    (tmp / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    (tmp / "candidate.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    shutil.rmtree(d, ignore_errors=True)
    tmp.rename(d)
    return info


def candidate(cid: int) -> dict | None:
    d = cand_dir(cid)
    if not (d / "candidate.json").is_file():
        return None
    info = json.loads((d / "candidate.json").read_text(encoding="utf-8"))
    info["manifest"] = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    return info


def accept_candidate(cid: int) -> dict:
    d = cand_dir(cid)
    info = candidate(cid)
    if not info:
        raise HTTPException(404, "적용할 수정 후보가 없습니다.")
    doc = json.loads((d / "toon.json").read_text(encoding="utf-8"))
    res = store.save_version(cid, doc, "ai_patch", note="자연어 수정: " + info["instruction"][:200], base=info["base"])
    shutil.rmtree(d, ignore_errors=True)
    return res


def drop_candidate(cid: int) -> dict:
    shutil.rmtree(cand_dir(cid), ignore_errors=True)
    return {"ok": True}


def startup() -> None:
    store.cleanup_tmp()
    for r in db.q("SELECT id, options FROM contents WHERE ctype IN ('instatoon','thread')"):
        o = db.jload(r["options"], {})
        for key in ("toon_running", "thread_running"):
            if o.get(key):
                store.set_opts(r["id"], **{key: None, key.replace("running", "error"): "프로그램이 꺼져 작업이 중단되었습니다. 이전 판본은 그대로입니다 — 다시 시작하세요."})
