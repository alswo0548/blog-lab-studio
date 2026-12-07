"""v1.0.0 블로그 원고 기반 파생 소재 추천(인스타툰·스레드) — 추천만 한다(제작·저장·게시 아님).

- 원본: 작업의 최신 원고(편별 최신 버전) 또는 사용자가 붙여 넣은 기존 게시 글 본문.
- 같은 원고(내용 해시)+같은 프롬프트 버전이면 다시 부르지 않는다(지문 fingerprint, 강제 다시 추천만 예외).
- 자동 추천(설정 derive_auto, 기본 켬): 블로그 Codex 제작이 정상 완료되고 원고를 실제로 가져왔을 때만 ‘대기’로 한 번 등록.
  대기 작업은 Codex가 쉬고 있을 때만 시작한다(낮은 우선순위 — 사용자가 시작한 작업을 막지 않음). 실패·취소·부분 결과·화면 진입은 등록 안 함.
- 후보 0~5개. 사용자가 고르거나 고친 후보만 소재 보관함에 저장(source='derive'). 고르지 않은 후보는 추천 기록에만 남는다.
- AI는 기존 Codex(ChatGPT 로그인)만 — studio_ai 공용 실행(동시 1개·자동 재시도 없음).
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time

from fastapi import APIRouter, HTTPException, Request

from . import codex_runner, db, source_ctx, studio, studio_ai
from .config import load_settings

router = APIRouter()
PROMPT = "derive_v1.txt"
REQ_FILE = "소재추천요청.json"
OUT_FILE = "소재추천.json"
MAX_SRC = 12000
MAX_ITEMS = 5
TARGETS = ("instatoon", "thread")
FACT_MODES = {"real": "실제 경험", "fiction": "가상", "hypothetical": "가정", "unconfirmed": "미확인"}
STATES = {"queued": "대기", "running": "추천 중", "done": "추천 완료", "failed": "실패", "cancelled": "취소",
          "skipped": "건너뜀", "dismissed": "닫음"}
_q_lock = threading.Lock()
_sched = {"thread": None}


def auto_enabled() -> bool:
    if os.environ.get("BLOGLAB_DERIVE_AUTO") == "0":  # 테스트 환경 전용(기존 테스트가 자동 추천 실행에 영향받지 않게)
        return False
    return bool(load_settings().get("derive_auto", True))


# ───────────────────────── 원본·지문
def _job_text(job_id: int) -> tuple[str, list[int]]:
    rows = db.q("SELECT d.part, d.manuscript FROM drafts d JOIN (SELECT part, MAX(version) v FROM drafts WHERE job_id=? GROUP BY part) x"
                " ON d.part=x.part AND d.version=x.v WHERE d.job_id=? ORDER BY d.part", (job_id, job_id))
    parts = [r["part"] for r in rows if (r["manuscript"] or "").strip()]
    text = "\n\n".join(f"[{r['part']}편]\n{r['manuscript'].strip()}" for r in rows if (r["manuscript"] or "").strip())
    return text, parts


def source_of(job_id: int | None = None, text: str | None = None, title: str = "", post_url: str = "") -> dict:
    if job_id:
        j = db.q1("SELECT id, title, category_id FROM jobs WHERE id=?", (job_id,))
        if not j:
            raise HTTPException(404, "작업을 찾을 수 없습니다.")
        body, parts = _job_text(job_id)
        if not body:
            raise HTTPException(400, "이 작업에는 아직 원고가 없습니다. 원고가 완성된 뒤 추천할 수 있습니다.")
        posts = [r["url"] for r in db.q("SELECT url FROM blog_posts WHERE job_id=? AND url<>'' ORDER BY part", (job_id,))]
        return {"kind": "job", "job_id": j["id"], "title": j["title"], "category": j["category_id"], "parts": parts,
                "text": body, "revision": hashlib.sha256(body.encode("utf-8")).hexdigest()[:16], "post_urls": posts}
    body = str(text or "").strip()
    if len(body) < 30:
        raise HTTPException(400, "추천할 글 본문을 붙여 넣으세요(30자 이상).")
    if post_url and not str(post_url).startswith(("http://", "https://")):
        raise HTTPException(400, "게시물 주소는 http(s)://로 시작해야 합니다.")
    return {"kind": "paste", "job_id": 0, "title": str(title or "").strip()[:200] or body.splitlines()[0][:60], "category": "",
            "parts": [], "text": body, "revision": hashlib.sha256(body.encode("utf-8")).hexdigest()[:16],
            "post_urls": [post_url] if post_url else []}


def fingerprint(src: dict, prompt_version: str) -> str:
    return hashlib.sha256(f"{src['kind']}|{src['job_id']}|{src['revision']}|{prompt_version}".encode()).hexdigest()[:24]


def _pv() -> str:
    return studio_ai.prompt_file(PROMPT)[1]


# ───────────────────────── 기록
def _pub(r: dict | None) -> dict | None:
    if not r:
        return None
    r = dict(r)
    r["items"] = db.jload(r.get("items"), [])
    r["source"] = db.jload(r.get("source"), {})
    r["usage"] = db.jload(r.get("usage"), {})
    r["state_label"] = STATES.get(r["state"], r["state"])
    t = studio_ai.task_of("derive", r["id"])
    r["task"] = t
    return r


def run_row(rid: int) -> dict:
    r = _pub(db.q1("SELECT * FROM derive_runs WHERE id=?", (rid,)))
    if not r:
        raise HTTPException(404, "추천 기록을 찾을 수 없습니다.")
    return r


def runs(job_id: int | None = None, limit: int = 30) -> list[dict]:
    if job_id is None:
        rows = db.q("SELECT * FROM derive_runs ORDER BY id DESC LIMIT ?", (limit,))
    else:
        rows = db.q("SELECT * FROM derive_runs WHERE job_id=? ORDER BY id DESC LIMIT ?", (job_id, limit))
    return [_pub(r) for r in rows]


def _set(rid: int, **kw) -> None:
    kw["updated_at"] = db.now()
    for k in ("items", "usage", "source"):
        if k in kw and not isinstance(kw[k], str):
            kw[k] = db.jdump(kw[k])
    with db.tx() as c:
        c.execute(f"UPDATE derive_runs SET {', '.join(k + '=?' for k in kw)} WHERE id=?", [*kw.values(), rid])


def _insert(src: dict, fp: str, pv: str, trigger: str, state: str, message: str = "") -> int:
    now = db.now()
    meta = {k: src[k] for k in ("kind", "job_id", "title", "category", "parts", "post_urls")}
    with db.tx() as c:
        return c.execute("INSERT INTO derive_runs(job_id, fingerprint, source_revision, prompt_version, trigger, state, items, message, usage,"
                         " source, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                         (src["job_id"], fp, src["revision"], pv, trigger, state, "[]", message, "{}", db.jdump(meta), now, now)).lastrowid


def _same(fp: str) -> dict | None:
    """같은 지문의 쓸 수 있는 기록(완료·대기·진행 중·닫음) — 있으면 다시 부르지 않는다."""
    return db.q1("SELECT * FROM derive_runs WHERE fingerprint=? AND state IN ('done','queued','running','dismissed') ORDER BY id DESC LIMIT 1", (fp,))


# ───────────────────────── 결과 검사
def _existing_keys() -> dict[str, int]:
    return {r["norm_key"]: r["id"] for r in db.q("SELECT id, norm_key FROM materials WHERE norm_key<>''")}


def validate_items(out, text: str) -> tuple[list[dict], list[str]]:
    """Codex 결과 → 후보 목록(0~5) + 알림. 형식이 틀린 후보는 버리고 이유를 남긴다(지어낸 근거는 ‘근거 미확인’ 경고)."""
    if not isinstance(out, dict) or not isinstance(out.get("items"), list):
        raise studio_ai.AIError("추천 결과 형식이 다릅니다({\"items\": [...]}이어야 합니다).", reason="format")
    notes, items, seen = [], [], set()
    keys = _existing_keys()
    flat = " ".join(text.split())
    for i, it in enumerate(out["items"]):
        if len(items) >= MAX_ITEMS:
            notes.append(f"후보가 {MAX_ITEMS}개를 넘어 나머지는 버렸습니다.")
            break
        if not isinstance(it, dict):
            notes.append(f"{i + 1}번째 후보 형식 오류(버림)")
            continue
        title = str(it.get("title") or "").strip()[:200]
        tt = [t for t in (it.get("target_types") or []) if t in TARGETS]
        if not title or not tt:
            notes.append(f"{i + 1}번째 후보: 제목 또는 대상(인스타툰·스레드)이 없어 버림")
            continue
        k = studio.norm_key(title)
        if k in seen:
            notes.append(f"‘{title}’: 같은 제목 후보가 이미 있어 버림")
            continue
        seen.add(k)
        fm = it.get("fact_mode") if it.get("fact_mode") in FACT_MODES else "unconfirmed"
        ev = [str(x)[:200] for x in (it.get("evidence_refs") or []) if str(x).strip()][:5]
        warns = [str(x)[:300] for x in (it.get("warnings") or [])][:5]
        unverified = [e for e in ev if " ".join(e.split()).strip(" \"'“”‘’…") not in flat]
        if unverified:
            warns.append(f"근거 발췌 {len(unverified)}개가 원고에서 그대로 확인되지 않습니다 — 원고와 맞는지 확인하세요.")
        if fm == "real" and not ev:
            warns.append("실제 경험으로 표시됐지만 원고 근거가 없습니다 — 저장 전에 확인하세요.")
        items.append({"idx": len(items), "id": str(it.get("id") or f"c{len(items) + 1}")[:20], "title": title, "targets": tt,
                      "story_direction": str(it.get("story_direction") or "")[:2000], "reason": str(it.get("reason") or "")[:1000],
                      "hook": str(it.get("hook") or "")[:300], "evidence": ev, "fact_mode": fm,
                      "missing_facts": [str(x)[:300] for x in (it.get("missing_facts") or [])][:5], "warnings": warns,
                      "duplicate_of": keys.get(k), "saved_material": None})
    return items, notes


# ───────────────────────── 실행
def _request(src: dict) -> dict:
    mats = [r["title"] for r in db.q("SELECT title FROM materials WHERE archived=0 ORDER BY id DESC LIMIT 200")]
    return {"source": {k: src[k] for k in ("kind", "job_id", "title", "category", "parts", "post_urls")},
            "source_revision": src["revision"], "manuscript": src["text"][:MAX_SRC],
            "manuscript_truncated": len(src["text"]) > MAX_SRC, "saved_material_titles": mats,
            # v1.0.1(검수 4번): 원고만이 아니라 원본 질의응답(답이 있는 칸 — 앞부분)·사진/영상 이름 목록(파일은 보내지 않음)
            "qa_excerpt": source_ctx.qa_excerpt(src["job_id"], 3000) if src["job_id"] else "",
            "media": source_ctx.job_media(src["job_id"], 40) if src["job_id"] else [],
            "limits": {"items_max": MAX_ITEMS, "items_min": 0}}


def _job_for_policy(src: dict) -> dict | None:
    return db.q1("SELECT * FROM jobs WHERE id=?", (src["job_id"],)) if src["job_id"] else None


def _launch(rid: int, src: dict, body: dict, st: dict) -> dict:
    ai = studio_ai.resolve(_job_for_policy(src), "derive", body)
    txt, pv = studio_ai.prompt_file(PROMPT)
    request = {"run_id": rid, "model": ai.get("model"), "effort": ai.get("effort")}

    def fn(task):
        rd = studio_ai.run_dir("derive", rid, task["id"])
        (rd / "자료" / REQ_FILE).write_text(json.dumps(_request(src), ensure_ascii=False, indent=1), encoding="utf-8")
        prompt = txt.replace("{{REQ}}", f"자료/{REQ_FILE}").replace("{{OUT}}", f"결과/{OUT_FILE}")
        out = studio_ai.run_codex(task, rd, prompt, OUT_FILE, ai, st)
        items, notes = validate_items(out, src["text"] + "\n" + (source_ctx.qa_excerpt(src["job_id"], 3000) if src["job_id"] else ""))
        note = str(out.get("note") or "")[:500]
        msg = f"후보 {len(items)}개" + (f" — {note}" if note and not items else "") + (" · " + "; ".join(notes) if notes else "")
        _set(rid, state="done", items=items, message=msg, usage={"codex": task.get("codex"), "model": ai.get("model"), "effort": ai.get("effort")})
        task["message"] = msg
        studio_ai.cleanup(rd)

    def on_end(task):
        if task["state"] in ("failed", "cancelled"):
            _set(rid, state=task["state"], message=task.get("message") or "", usage={"codex": task.get("codex")})
    _set(rid, state="running", message="Codex로 추천 중")
    try:
        return studio_ai.spawn("derive", rid, f"소재 추천 #{rid}", fn, request, on_end)
    except HTTPException as e:
        _set(rid, state="failed", message=str(e.detail))
        raise


def start(src: dict, trigger: str = "manual", force: bool = False, body: dict | None = None) -> dict:
    """사용자가 누른 추천(manual)·붙여 넣은 글(paste). 같은 원고는 기존 추천을 돌려준다(AI 호출 없음)."""
    pv = _pv()
    fp = fingerprint(src, pv)
    if not force:
        same = _same(fp)
        if same:
            return {"reused": True, "run": _pub(same), "message": "같은 원고로 이미 추천했습니다(AI를 다시 부르지 않음). 새로 받으려면 ‘다시 추천’을 누르세요."}
    st = studio_ai.preflight()
    rid = _insert(src, fp, pv, trigger, "queued")
    _launch(rid, src, body or {}, st)
    return {"reused": False, "run": run_row(rid)}


def enqueue_auto(job_id: int) -> dict | None:
    """블로그 제작이 끝난 뒤 한 번 ‘대기’ 등록(같은 원고면 등록 안 함). 실제 실행은 scheduler가 Codex가 쉴 때."""
    if not auto_enabled():
        return None
    try:
        src = source_of(job_id)
    except HTTPException:
        return None
    pv = _pv()
    fp = fingerprint(src, pv)
    with _q_lock:
        if _same(fp):
            return None
        rid = _insert(src, fp, pv, "auto", "queued", "Codex가 쉬는 동안 자동으로 추천합니다(낮은 우선순위).")
    _kick()
    return run_row(rid)


def _kick() -> None:
    with _q_lock:
        t = _sched["thread"]
        if t and t.is_alive():
            return
        t = threading.Thread(target=_loop, daemon=True)
        _sched["thread"] = t
        t.start()


def _loop() -> None:
    """대기 중인 자동 추천을 Codex가 쉴 때 하나씩 시작. 시작 조건이 안 되면(로그인·보호 기록 문제) 그 사유로 건너뜀(자동 재시도 없음)."""
    idle_since = None
    while True:
        r = db.q1("SELECT * FROM derive_runs WHERE state='queued' AND trigger='auto' ORDER BY id LIMIT 1")
        if not r:
            return
        if codex_runner.is_running() or studio_ai.busy() or _other_tasks_busy():
            idle_since = None
            time.sleep(2)
            continue
        idle_since = idle_since or time.time()
        if time.time() - idle_since < 3:  # 블로그 마무리(가져오기·숏폼 이어 제작 시작)가 먼저 끝나도록 잠깐 기다림
            time.sleep(1)
            continue
        if not auto_enabled():
            _set(r["id"], state="skipped", message="자동 추천이 꺼져 있어 건너뛰었습니다.")
            continue
        try:
            src = source_of(r["job_id"])
            if src["revision"] != r["source_revision"]:
                _set(r["id"], state="skipped", message="대기 중에 원고가 바뀌어 건너뛰었습니다(바뀐 원고는 ‘소재 추천’ 버튼으로).")
                continue
            st = studio_ai.preflight()
            _launch(r["id"], src, {}, st)
        except HTTPException as e:
            _set(r["id"], state="skipped", message=f"자동 추천을 시작하지 못했습니다: {e.detail}")
        except Exception as e:  # noqa: BLE001
            _set(r["id"], state="skipped", message=f"자동 추천을 시작하지 못했습니다({e.__class__.__name__}).")
        idle_since = None
        time.sleep(2)


def _other_tasks_busy() -> bool:
    try:
        from .shortform import flow as sf
        return any(t.get("state") == "running" for t in list(sf._tasks.values()))
    except Exception:  # noqa: BLE001
        return False


def startup() -> None:
    """프로그램 시작: 진행 중이던 추천은 ‘중단’(결과 미반영). 대기 중인 자동 추천은 다시 대기열에."""
    for r in db.q("SELECT id FROM derive_runs WHERE state='running'"):
        _set(r["id"], state="failed", message="프로그램이 꺼져 추천이 중단되었습니다. 결과는 반영하지 않았습니다(다시 추천 가능).")
    if db.q1("SELECT id FROM derive_runs WHERE state='queued' AND trigger='auto' LIMIT 1"):
        _kick()


def after_blog(job_id: int, kind: str, rec: dict, manuscript_imported: bool) -> None:
    """codex_flow 블로그 제작 완료 후 호출 — 정상 완료(done)·처음 제작·원고를 실제로 가져왔을 때만."""
    if kind != "initial" or rec.get("state") != "done" or not manuscript_imported:
        return
    enqueue_auto(job_id)


# ───────────────────────── 선택·저장
def select(rid: int, picks: list[dict]) -> dict:
    """고른(또는 고친) 후보만 소재 보관함에 저장. 같은 후보를 두 번 저장하지 않는다(ext_key)."""
    r = run_row(rid)
    if r["state"] != "done":
        raise HTTPException(409, "추천이 끝난 기록에서만 저장할 수 있습니다.")
    items = r["items"]
    saved = []
    for p in picks or []:
        try:
            i = int(p.get("idx"))
        except (TypeError, ValueError):
            raise HTTPException(400, "저장할 후보 번호가 잘못되었습니다.") from None
        if not 0 <= i < len(items):
            raise HTTPException(400, f"후보 {i + 1}번이 없습니다.")
        it = items[i]
        ext = f"derive:{r['fingerprint']}:{i}"
        ex = db.q1("SELECT id FROM materials WHERE ext_key=?", (ext,))
        if ex:
            it["saved_material"] = ex["id"]
            saved.append({"idx": i, "material_id": ex["id"], "existing": True})
            continue
        targets = [t for t in (p.get("targets") or it["targets"]) if t in TARGETS] or it["targets"]
        body = str(p.get("body") if p.get("body") is not None else "\n".join(
            x for x in (it["story_direction"], f"후킹: {it['hook']}" if it["hook"] else "", f"추천 이유: {it['reason']}" if it["reason"] else "") if x))
        src = r["source"]
        try:
            m = studio.add_material({"title": str(p.get("title") or it["title"]), "targets": targets, "body": body,
                                     "job_id": src.get("job_id") or None, "post_url": (src.get("post_urls") or [""])[0],
                                     "fact_mode": it["fact_mode"],
                                     "source_ref": {"derive_run": rid, "item": i, "kind": src.get("kind"), "job_id": src.get("job_id"),
                                                    "title": src.get("title"), "revision": r["source_revision"],
                                                    "evidence": it["evidence"], "edited": bool(p.get("title") or p.get("body") is not None)}},
                                    source="derive", ext_key=ext)
        except studio.StudioError as e:
            raise HTTPException(400, str(e)) from e
        it["saved_material"] = m["id"]
        saved.append({"idx": i, "material_id": m["id"], "existing": False})
    _set(rid, items=items)
    return {"saved": saved, "run": run_row(rid)}


def dismiss(rid: int) -> dict:
    r = run_row(rid)
    if r["state"] in ("running",):
        raise HTTPException(409, "추천 중에는 닫을 수 없습니다. 먼저 취소하세요.")
    if r["state"] == "queued":
        _set(rid, state="skipped", message="사용자가 대기 중인 추천을 취소했습니다.")
    else:
        _set(rid, state="dismissed")
    return run_row(rid)


# ───────────────────────── API
async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except Exception:  # noqa: BLE001
        b = {}
    return b if isinstance(b, dict) else {}


@router.get("/api/jobs/{job_id}/derive")
def api_job_runs(job_id: int):
    if not db.q1("SELECT id FROM jobs WHERE id=?", (job_id,)):
        raise HTTPException(404, "작업을 찾을 수 없습니다.")
    body, parts = _job_text(job_id)
    cur = None
    if body:
        fp = fingerprint({"kind": "job", "job_id": job_id, "revision": hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]}, _pv())
        cur = fp
    return {"auto": auto_enabled(), "has_manuscript": bool(body), "parts": parts, "current_fingerprint": cur,
            "runs": runs(job_id), "fact_modes": FACT_MODES}


@router.post("/api/jobs/{job_id}/derive")
async def api_job_start(job_id: int, request: Request):
    b = await _body(request)
    return start(source_of(job_id), "manual", bool(b.get("force")), b)


@router.post("/api/derive/paste")
async def api_paste(request: Request):
    b = await _body(request)
    return start(source_of(None, b.get("text"), b.get("title") or "", b.get("post_url") or ""), "paste", bool(b.get("force")), b)


@router.get("/api/derive/runs")
def api_runs(limit: int = 30):
    return {"runs": runs(None, max(1, min(100, limit))), "auto": auto_enabled(), "fact_modes": FACT_MODES}


@router.get("/api/derive/{rid}")
def api_run(rid: int):
    return run_row(rid)


@router.post("/api/derive/{rid}/select")
async def api_select(rid: int, request: Request):
    b = await _body(request)
    return select(rid, b.get("picks") or [])


@router.post("/api/derive/{rid}/cancel")
def api_cancel(rid: int):
    r = run_row(rid)
    if r["state"] == "queued":
        return dismiss(rid)
    return studio_ai.cancel("derive", rid)


@router.post("/api/derive/{rid}/dismiss")
def api_dismiss(rid: int):
    return dismiss(rid)
