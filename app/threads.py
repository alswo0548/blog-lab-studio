"""v1.0.0 스레드 — 소재로 독립 짧은 글(기본 한 편, 필요할 때만 연결 글) 작성·직접 수정(AI 0회)·블록 자연어 수정 후보·판본·게시 기록.

- Codex(기존 구독)는 ‘자동 작성’·‘수정 후보 받기’를 눌렀을 때만 1회. 자동 재시도·자동 게시 없음.
- 같은 소재의 인스타툰과는 별개 콘텐츠(contents 행·판본·게시 상태 따로). 인스타툰 대사·블로그 원고를 그대로 옮기지 않게 지시한다.
- 길이: 100~300자 권장(강제 아님). 플랫폼 공식 글자 한도는 앱이 단정하지 않는다 — 설정의 ‘경고 기준’(기본 500자)을 넘으면
  경고와 ‘문단으로 나누기’ 제안만, 글을 자르지 않는다.
- 사진은 소재 첨부 중 고른 것의 연결(ID)만 기록 — 새 이미지 생성·복사 없음.
- 판본: DATA/results/thread/c<콘텐츠>/v<NNN>/thread.json·thread.txt(덮어쓰기 없음) + content_versions.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import threading
import zipfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from . import db, derive, studio, studio_ai
from . import source_ctx
from .config import DATA, load_settings

router = APIRouter()
ROOT = DATA / "results" / "thread"
SCHEMA = "thread-v1"
REQ, OUT = "스레드요청.json", "스레드.json"
PREQ, POUT = "스레드수정요청.json", "스레드수정.json"
NARRATORS = ("auto", "아래", "요래", "그래", "몰래")
TONES = {"auto": "자동", "experience": "경험담", "empathy": "공감", "info": "정보·팁", "humor": "유머", "mood": "감성"}
FACT_MODES = ("", "real", "mixed", "fiction", "hypothetical", "unconfirmed")
ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,30}$")
MAX_BLOCKS = 10
MAX_TEXT = 3000
REC_MIN, REC_MAX = 100, 300
_locks: dict[int, threading.Lock] = {}
_glock = threading.Lock()


def warn_chars() -> int:
    try:
        v = int(load_settings().get("thread_warn_chars") or 500)
    except (TypeError, ValueError):
        v = 500
    return max(50, min(5000, v))


def _lock(cid: int) -> threading.Lock:
    with _glock:
        return _locks.setdefault(int(cid), threading.Lock())


def cdir(cid: int) -> Path:
    return ROOT / f"c{int(cid)}"


# ───────────────────────── 문서 검증
def normalize(doc: dict) -> tuple[dict, list[str], list[str]]:
    problems: list[str] = []
    warnings: list[str] = []
    if not isinstance(doc, dict):
        return {}, ["스레드 문서가 JSON 객체가 아닙니다."], []
    posts_in = doc.get("posts")
    if not isinstance(posts_in, list) or not posts_in:
        problems.append("글(posts)이 없습니다.")
        posts_in = []
    if len(posts_in) > MAX_BLOCKS:
        problems.append(f"연결 글이 너무 많습니다(최대 {MAX_BLOCKS}개).")
        posts_in = posts_in[:MAX_BLOCKS]
    posts, seen = [], set()
    for i, p in enumerate(posts_in, 1):
        if isinstance(p, str):
            p = {"text": p}
        if not isinstance(p, dict):
            problems.append(f"{i}번째 글 형식이 잘못되었습니다.")
            continue
        bid = str(p.get("block_id") or f"b{i}")
        if not ID_RE.match(bid) or bid in seen:
            bid = f"b{i}"
            while bid in seen:
                bid += "x"
        seen.add(bid)
        text = str(p.get("text") or "").replace("\r\n", "\n").strip()
        if not text:
            problems.append(f"{i}번째 글이 비어 있습니다.")
            continue
        if len(text) > MAX_TEXT:
            problems.append(f"{i}번째 글이 너무 깁니다({len(text)}자, 앱 저장 한도 {MAX_TEXT}자).")
            continue
        posts.append({"block_id": bid, "text": text})
    mode = "chain" if len(posts) > 1 else "single"
    tag = str(doc.get("topic_tag") or "").strip().lstrip("#").replace(" ", "")[:40]
    out = {"schema": SCHEMA, "title": str(doc.get("title") or "").strip()[:80], "mode": mode,
           "narrator": doc.get("narrator") if doc.get("narrator") in NARRATORS else "auto",
           "tone": doc.get("tone") if doc.get("tone") in TONES else "auto", "posts": posts, "topic_tag": tag,
           "media_refs": [str(m)[:40] for m in (doc.get("media_refs") or []) if isinstance(m, (str, int))][:10],
           "evidence_refs": [str(e)[:300] for e in (doc.get("evidence_refs") or [])][:20],
           "fact_mode": doc.get("fact_mode") if doc.get("fact_mode") in FACT_MODES else "unconfirmed",
           "warnings": [str(w)[:300] for w in (doc.get("warnings") or [])][:20],
           "questions": [str(w)[:300] for w in (doc.get("questions") or [])][:10]}
    return out, problems, warnings


def checks(doc: dict) -> list[dict]:
    """길이 안내(자르지 않음). level warn = 경고 기준 초과(나누기 제안), info = 권장 범위 밖."""
    lim = warn_chars()
    out = []
    for i, p in enumerate(doc.get("posts") or [], 1):
        n = len(p["text"])
        if n > lim:
            out.append({"level": "warn", "block_id": p["block_id"], "message": f"{i}번째 글 {n}자 — 앱 경고 기준 {lim}자를 넘습니다. 실제 게시 화면에서 한도를 확인하고, 필요하면 ‘문단으로 나누기’로 연결 글을 만드세요(앱은 글을 자르지 않습니다)."})
        elif doc.get("mode") == "single" and not (REC_MIN <= n <= REC_MAX) and n > 40:
            out.append({"level": "info", "block_id": p["block_id"], "message": f"{n}자 — 권장 {REC_MIN}~{REC_MAX}자 밖입니다(강제 아님)."})
    if len(doc.get("posts") or []) > 4:
        out.append({"level": "info", "block_id": "", "message": "연결 글이 4개를 넘습니다 — 2~4개가 읽기 편합니다(강제 아님)."})
    return out


def as_text(doc: dict, numbered: bool = False) -> str:
    ps = doc.get("posts") or []
    parts = [(f"[{i}/{len(ps)}]\n" if numbered and len(ps) > 1 else "") + p["text"] for i, p in enumerate(ps, 1)]
    body = "\n\n———\n\n".join(parts) if len(ps) > 1 else (parts[0] if parts else "")
    if doc.get("topic_tag"):
        body += f"\n\n#{doc['topic_tag']}"
    return body


# ───────────────────────── 판본
def current(cid: int) -> dict | None:
    c = db.q1("SELECT options FROM contents WHERE id=?", (cid,))
    cur = (db.jload(c["options"], {}) if c else {}).get("thread_current")
    r = db.q1("SELECT * FROM content_versions WHERE content_id=? AND version=?", (cid, int(cur))) if cur else None
    r = r or db.q1("SELECT * FROM content_versions WHERE content_id=? ORDER BY version DESC LIMIT 1", (cid,))
    return dict(r) if r else None


def load(cid: int, version: int | None = None) -> tuple[dict, dict]:
    r = db.q1("SELECT * FROM content_versions WHERE content_id=? AND version=?", (cid, int(version))) if version else current(cid)
    if not r:
        raise HTTPException(404, "스레드 판본이 없습니다.")
    try:
        doc = json.loads((Path(r["dir"]) / "thread.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise HTTPException(409, f"판본 v{r['version']:03} 파일을 읽을 수 없습니다(옮겼거나 지워졌을 수 있음).") from e
    return dict(r), doc


def _changed(old: dict | None, new: dict) -> list[str]:
    if not old:
        return [p["block_id"] for p in new["posts"]]
    o = {p["block_id"]: p["text"] for p in old["posts"]}
    ch = [p["block_id"] for p in new["posts"] if o.get(p["block_id"]) != p["text"]]
    ch += [f"-{b}" for b in o if b not in {p["block_id"] for p in new["posts"]}]
    if [p["block_id"] for p in old["posts"] if p["block_id"] in {q["block_id"] for q in new["posts"]}] != \
            [p["block_id"] for p in new["posts"] if p["block_id"] in o]:
        ch.append("order")
    for k in ("topic_tag", "media_refs", "narrator", "tone", "title"):
        if old.get(k) != new.get(k):
            ch.append(k)
    return ch


def save_version(cid: int, raw: dict, kind: str, note: str = "", base: int | None = None) -> dict:
    doc, problems, _w = normalize(raw)
    if problems:
        raise HTTPException(400, {"message": "스레드에 고칠 곳이 있어 저장하지 않았습니다.", "problems": problems[:20]})
    with _lock(cid):
        cur = current(cid)
        if base is not None and cur and int(base) != cur["version"]:
            raise HTTPException(409, f"다른 곳에서 먼저 새 판본(v{cur['version']:03})을 저장했습니다. 새로 불러온 뒤 다시 고치세요.")
        old = None
        if cur:
            try:
                old = load(cid, cur["version"])[1]
            except HTTPException:
                old = None
        ch = _changed(old, doc)
        if old is not None and not ch and kind == "edit":
            raise HTTPException(400, "바뀐 내용이 없습니다.")
        ver = (cur["version"] if cur else 0) + 1
        while (cdir(cid) / f"v{ver:03}").exists():
            ver += 1
        tmp = cdir(cid) / f".tmp-v{ver:03}-{os.getpid()}-{threading.get_ident()}"
        try:
            tmp.mkdir(parents=True)
            (tmp / "thread.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
            (tmp / "thread.txt").write_text(as_text(doc), encoding="utf-8")
            final = cdir(cid) / f"v{ver:03}"
            os.replace(tmp, final)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        now = db.now()
        with db.tx() as c:
            c.execute("INSERT INTO content_versions(content_id, version, parent, kind, dir, state, changed, note, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                      (cid, ver, cur["version"] if cur else None, kind, str(final), "review", db.jdump(ch), note[:300], now))
            row = c.execute("SELECT options, state FROM contents WHERE id=?", (cid,)).fetchone()
            o = db.jload(row["options"], {})
            o.update(thread_current=ver)
            o.pop("thread_error", None)
            st = "doing" if row["state"] in ("draft", "made") else row["state"]
            c.execute("UPDATE contents SET options=?, state=?, title=CASE WHEN title='' THEN ? ELSE title END, updated_at=? WHERE id=?",
                      (db.jdump(o), st, doc["title"] or "스레드", now, cid))
        return {"version": ver, "doc": doc, "changed": ch, "checks": checks(doc)}


def _opts(cid: int, **kw) -> None:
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


# ───────────────────────── AI
def content(cid: int) -> dict:
    r = db.q1("SELECT * FROM contents WHERE id=?", (cid,))
    if not r or r["ctype"] != "thread":
        raise HTTPException(404, "스레드 기록을 찾을 수 없습니다.")
    return studio._row(r, "content")  # noqa: SLF001


def material(c: dict) -> dict | None:
    if not c.get("material_id"):
        return None
    return studio._row(db.q1("SELECT * FROM materials WHERE id=?", (c["material_id"],)), "material")  # noqa: SLF001


def mark_material(c: dict, state: str) -> None:
    if c.get("material_id"):
        try:
            studio.update_material(c["material_id"], {"plat_state": {"thread": state}})
        except Exception:  # noqa: BLE001
            pass


def _ai(c: dict, task: str, body: dict) -> dict:
    job = db.q1("SELECT * FROM jobs WHERE id=?", (c["job_id"],)) if c.get("job_id") else None
    return studio_ai.resolve(job, task, body)


def _end(cid: int):
    def on_end(task):
        if task["state"] in ("failed", "cancelled"):
            _opts(cid, thread_running=None, thread_error=task.get("message") or task["state"], thread_problems=(task.get("problems") or [])[:20])
        else:
            _opts(cid, thread_running=None)
    return on_end


def build_request(c: dict, body: dict) -> dict:
    m = material(c)
    ms = {}
    jid = (m or {}).get("job_id") or c.get("job_id")
    if jid:
        try:
            ms = derive.source_of(int(jid))
        except HTTPException:
            ms = {}
    photos = [{"id": a["id"], "name": a.get("name"), "note": a.get("note", "")} for a in (m or {}).get("attachments") or []
              if a.get("kind") in ("photo", "image_ref") and not a.get("missing")][:20]
    return {"schema_version": SCHEMA,
            "material": {"title": (m or {}).get("title") or c.get("title"), "body": (m or {}).get("body") or "",
                         "direction": (m or {}).get("direction") or "", "memo": (m or {}).get("memo") or "",
                         "fact_mode": (m or {}).get("fact_mode") or "", "post_url": (m or {}).get("post_url") or ""},
            "manuscript_excerpt": (ms.get("text") or "")[:6000], "photos_available": photos,
            # v1.0.1(검수 4번): 원본 질의응답·첨부 문서의 필요한 부분만(글 중심 — 이미지 생성 없음)
            "source_qa_excerpt": source_ctx.qa_excerpt(int(jid), 1500) if jid else "",
            "attachments": source_ctx.attachments_ctx(m, budget=3000, per_doc=1500),
            "options": {"narrator": body.get("narrator") if body.get("narrator") in NARRATORS else "auto",
                        "tone": body.get("tone") if body.get("tone") in TONES else "auto",
                        "allow_chain": bool(body.get("allow_chain", True)), "note": str(body.get("note") or "")[:1000]},
            "length": {"recommended": [REC_MIN, REC_MAX], "app_warn_chars": warn_chars(),
                       "note": "권장일 뿐 강제 아님. 플랫폼 공식 한도라고 쓰지 말 것."},
            "rules": {"no_instatoon_dialogue_copy": True, "no_blog_summary": True, "topic_tag_max": 1, "no_new_images": True}}


def start_create(cid: int, body: dict) -> dict:
    c = content(cid)
    st = studio_ai.preflight()
    ai = _ai(c, "thread_create", body)
    txt, pv = studio_ai.prompt_file("thread_v1.txt")
    request = {"content_id": cid, "model": ai.get("model"), "effort": ai.get("effort"), "prompt_version": pv}

    def fn(task):
        rd = studio_ai.run_dir("thread", cid, task["id"])
        (rd / "자료" / REQ).write_text(json.dumps(build_request(c, body), ensure_ascii=False, indent=1), encoding="utf-8")
        prompt = txt.replace("{{REQ}}", f"자료/{REQ}").replace("{{OUT}}", f"결과/{OUT}")
        out = studio_ai.run_codex(task, rd, prompt, OUT, ai, st)
        task["stage"] = "validating"
        if not isinstance(out, dict):
            raise studio_ai.AIError("Codex 결과 형식이 잘못되었습니다.", reason="format")
        out.setdefault("title", c.get("title"))
        ids = {a["id"] for a in (material(c) or {}).get("attachments") or []}
        out["media_refs"] = [m for m in (out.get("optional_media_refs") or out.get("media_refs") or []) if m in ids]
        out["topic_tag"] = out.get("optional_topic_tag") or out.get("topic_tag") or ""
        try:
            res = save_version(cid, out, "create", note=f"Codex 작성({ai.get('model') or '기본'} · {ai.get('effort') or '기본'} · {pv})")
        except HTTPException as e:
            det = e.detail if isinstance(e.detail, dict) else {"message": str(e.detail)}
            raise studio_ai.AIError("Codex가 쓴 글을 저장하지 못했습니다: " + det.get("message", ""), det.get("problems") or [], "schema") from e
        mark_material(c, "review")
        task["message"] = f"v{res['version']:03} — 글 {len(res['doc']['posts'])}개" + (" · 길이 경고 있음" if any(x["level"] == "warn" for x in res["checks"]) else "")
        studio_ai.cleanup(rd)
    _opts(cid, thread_running="create", thread_error=None, thread_problems=None)
    try:
        return studio_ai.spawn("thread", cid, f"스레드 작성 #{cid}", fn, request, _end(cid))
    except HTTPException as e:
        _opts(cid, thread_running=None, thread_error=str(e.detail))
        raise


def cand_path(cid: int) -> Path:
    return cdir(cid) / "_candidate.json"


def start_patch(cid: int, body: dict) -> dict:
    c = content(cid)
    instr = str(body.get("instruction") or "").strip()
    if len(instr) < 2:
        raise HTTPException(400, "무엇을 어떻게 고칠지 적어 주세요.")
    vr, doc = load(cid)
    ids = [p["block_id"] for p in doc["posts"]]
    blocks = [b for b in (body.get("blocks") or []) if b in ids]
    if not blocks:
        raise HTTPException(400, "고칠 글(블록)을 고르세요.")
    st = studio_ai.preflight()
    ai = _ai(c, "thread_revise", body)
    txt, pv = studio_ai.prompt_file("thread_patch_v1.txt")
    request = {"content_id": cid, "base": vr["version"], "blocks": blocks, "model": ai.get("model"), "effort": ai.get("effort")}

    def fn(task):
        rd = studio_ai.run_dir("thread", cid, task["id"])
        req = {"instruction": instr[:2000], "blocks": [p for p in doc["posts"] if p["block_id"] in blocks],
               "others": [{"block_id": p["block_id"], "text": p["text"][:400]} for p in doc["posts"] if p["block_id"] not in blocks],
               "narrator": doc["narrator"], "tone": doc["tone"], "topic_tag": doc["topic_tag"],
               "length": {"recommended": [REC_MIN, REC_MAX], "app_warn_chars": warn_chars()}}
        (rd / "자료" / PREQ).write_text(json.dumps(req, ensure_ascii=False, indent=1), encoding="utf-8")
        prompt = txt.replace("{{REQ}}", f"자료/{PREQ}").replace("{{OUT}}", f"결과/{POUT}")
        out = studio_ai.run_codex(task, rd, prompt, POUT, ai, st)
        task["stage"] = "validating"
        new, notes = apply_patch(doc, out, blocks)
        nd, problems, _w = normalize(new)
        if problems:
            raise studio_ai.AIError("수정 결과에 고칠 곳이 있어 후보로 만들지 않았습니다.", problems, "schema")
        info = {"base": vr["version"], "instruction": instr[:2000], "doc": nd, "changed": _changed(doc, nd), "notes": notes,
                "summary": str(out.get("notes") or "")[:500] if isinstance(out, dict) else "", "created_at": db.now()}
        cdir(cid).mkdir(parents=True, exist_ok=True)
        tmp = cand_path(cid).with_suffix(".tmp")
        tmp.write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, cand_path(cid))
        task["message"] = f"수정 후보 — {len([x for x in info['changed'] if not x.startswith('-')])}곳. 확인한 뒤 ‘적용’하면 새 판본이 됩니다."
        studio_ai.cleanup(rd)
    _opts(cid, thread_running="patch", thread_error=None, thread_problems=None)
    try:
        return studio_ai.spawn("thread", cid, f"스레드 수정 #{cid}", fn, request, _end(cid))
    except HTTPException as e:
        _opts(cid, thread_running=None, thread_error=str(e.detail))
        raise


def apply_patch(doc: dict, out: dict, blocks: list[str]) -> tuple[dict, list[str]]:
    if not isinstance(out, dict) or not isinstance(out.get("posts"), list):
        raise studio_ai.AIError("Codex 수정 결과에 posts가 없습니다.", reason="format")
    notes = []
    new = json.loads(json.dumps(doc))
    idx = {p["block_id"]: i for i, p in enumerate(new["posts"])}
    got = 0
    for p in out["posts"]:
        if not isinstance(p, dict):
            continue
        b = p.get("block_id")
        if b not in blocks:
            notes.append(f"고르지 않은 글({str(b)[:10]}) 출력은 버렸습니다.")
            continue
        t = str(p.get("text") or "").strip()
        if t:
            new["posts"][idx[b]]["text"] = t
            got += 1
    for a in out.get("affects_other_blocks") or []:
        if isinstance(a, dict):
            notes.append(f"다른 글 영향 알림 — {str(a.get('block_id'))[:10]}: {str(a.get('reason'))[:120]} (바꾸지 않음)")
    if not got:
        raise studio_ai.AIError("Codex가 고른 글을 돌려주지 않았습니다(수정 없음).", reason="empty")
    return new, notes


def candidate(cid: int) -> dict | None:
    p = cand_path(cid)
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ───────────────────────── API
async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except Exception:  # noqa: BLE001
        b = {}
    return b if isinstance(b, dict) else {}


def _summary(c: dict) -> dict:
    o = c["options"]
    cur = current(c["id"])
    return {**{k: c[k] for k in ("id", "title", "state", "state_label", "material_id", "job_id", "created_at", "updated_at", "platforms")},
            "version": cur["version"] if cur else None, "running": o.get("thread_running"), "error": o.get("thread_error"),
            "problems": o.get("thread_problems") or [], "complete_version": o.get("thread_complete"),
            "task": studio_ai.task_of("thread", c["id"])}


@router.get("/api/thread")
def api_list(material_id: int = 0):
    sql, args = "SELECT * FROM contents WHERE ctype='thread'", []
    if material_id:
        sql += " AND material_id=?"
        args.append(material_id)
    return {"items": [_summary(studio._row(r, "content")) for r in db.q(sql + " ORDER BY updated_at DESC", args)],  # noqa: SLF001
            "tones": TONES, "narrators": list(NARRATORS)}


@router.post("/api/thread")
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
        c = studio.add_content({"ctype": "thread", "title": title or "새 스레드", "material_id": mid or None})
    except studio.StudioError as e:
        raise HTTPException(400, str(e)) from e
    mark_material(c, "doing")
    return _summary(c)


@router.get("/api/thread/{cid:int}")
def api_get(cid: int, version: int = 0):
    c = content(cid)
    out = {"content": _summary(c), "material": material(c), "doc": None, "version": None, "checks": [], "warn_chars": warn_chars(),
           "recommended": [REC_MIN, REC_MAX], "tones": TONES, "narrators": list(NARRATORS), "candidate": candidate(cid),
           "versions": [dict(r, changed=db.jload(r["changed"], [])) for r in db.q(
               "SELECT version, parent, kind, state, changed, note, created_at FROM content_versions WHERE content_id=? ORDER BY version DESC", (cid,))]}
    if out["versions"]:
        vr, doc = load(cid, version or None)
        out.update(doc=doc, version=vr["version"], dir=vr["dir"], checks=checks(doc), text=as_text(doc))
    return out


@router.post("/api/thread/{cid:int}/create")
async def api_create(cid: int, request: Request):
    return start_create(cid, await _body(request))


@router.post("/api/thread/{cid:int}/patch")
async def api_patch(cid: int, request: Request):
    return start_patch(cid, await _body(request))


@router.get("/api/thread/{cid:int}/task")
def api_task(cid: int):
    return {"task": studio_ai.task_of("thread", cid), "content": _summary(content(cid))}


@router.post("/api/thread/{cid:int}/cancel")
def api_cancel(cid: int):
    return studio_ai.cancel("thread", cid)


@router.put("/api/thread/{cid:int}/doc")
async def api_save(cid: int, request: Request):
    """직접 수정 저장(AI 0회) — 새 판본."""
    content(cid)
    b = await _body(request)
    if not isinstance(b.get("doc"), dict):
        raise HTTPException(400, "스레드 문서(doc)가 없습니다.")
    base = b.get("base")
    return save_version(cid, b["doc"], "edit", note=str(b.get("note") or "직접 수정")[:200], base=int(base) if base else None)


@router.post("/api/thread/{cid:int}/candidate/accept")
def api_cand_accept(cid: int):
    info = candidate(cid)
    if not info:
        raise HTTPException(404, "적용할 수정 후보가 없습니다.")
    r = save_version(cid, info["doc"], "ai_patch", note="자연어 수정: " + info["instruction"][:200], base=info["base"])
    cand_path(cid).unlink(missing_ok=True)
    return r


@router.delete("/api/thread/{cid:int}/candidate")
def api_cand_drop(cid: int):
    cand_path(cid).unlink(missing_ok=True)
    return {"ok": True}


@router.post("/api/thread/{cid:int}/restore")
async def api_restore(cid: int, request: Request):
    b = await _body(request)
    _vr, doc = load(cid, int(b.get("version") or 0) or None)
    return save_version(cid, doc, "restore", note=f"v{int(b.get('version') or 0):03} 되살리기")


@router.get("/api/thread/{cid:int}/export")
def api_export(cid: int, version: int = 0, fmt: str = "txt"):
    vr, doc = load(cid, version or None)
    name = f"thread_c{cid}_v{vr['version']:03}"
    if fmt == "zip":  # 블록별 TXT + 전체(번호는 메타데이터로만 — 본문에 넣지 않음)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for i, p in enumerate(doc["posts"], 1):
                z.writestr(f"{i:02}.txt", p["text"] + (f"\n\n#{doc['topic_tag']}" if doc["topic_tag"] and i == len(doc["posts"]) else ""))
            z.writestr("전체.txt", as_text(doc))
        return Response(buf.getvalue(), media_type="application/zip", headers={"Content-Disposition": f"attachment; filename={name}.zip"})
    return Response(as_text(doc).encode("utf-8"), media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename={name}.txt"})


@router.post("/api/thread/{cid:int}/complete")
async def api_complete(cid: int, request: Request):
    c = content(cid)
    b = await _body(request)
    vr, _doc = load(cid)
    if b.get("undo"):
        _opts(cid, thread_complete=None)
        studio.update_content(cid, {"state": "doing"})
        mark_material(c, "review")
    else:
        _opts(cid, thread_complete=vr["version"])
        studio.update_content(cid, {"state": "made"})
        with db.tx() as cx:
            cx.execute("UPDATE content_versions SET state='complete' WHERE content_id=? AND version=?", (cid, vr["version"]))
        mark_material(c, "made")
    return _summary(content(cid))


@router.post("/api/thread/{cid:int}/publish")
async def api_publish(cid: int, request: Request):
    c = content(cid)
    b = await _body(request)
    plat = dict(c["platforms"])
    if b.get("posted"):
        url = str(b.get("url") or "").strip()
        if url and not url.startswith(("http://", "https://")):
            raise HTTPException(400, "게시물 주소는 http(s)://로 시작해야 합니다.")
        ver = int(b.get("version") or c["options"].get("thread_complete") or (current(cid) or {}).get("version") or 0)
        plat["threads"] = {"state": "posted", "url": url, "date": str(b.get("date") or db.now()[:10])[:10], "version": ver}
        state, ms = "posted", "posted"
    else:
        plat.pop("threads", None)
        done = c["options"].get("thread_complete")
        state, ms = ("made", "made") if done else ("doing", "review")
    with db.tx() as cx:
        cx.execute("UPDATE contents SET platforms=?, state=?, updated_at=? WHERE id=?", (json.dumps(plat, ensure_ascii=False), state, db.now(), cid))
    mark_material(c, ms)
    return _summary(content(cid))
