"""v0.9.0 Phase 5 — 재사용 콘텐츠 5종(작업보관함 전용 — 11번째 일반 카테고리가 아님).

- 홈·새 작업 목록에 나오지 않고 일반 작업 생성 API 로는 만들 수 없다(작업보관함 ‘재사용 콘텐츠 만들기’로만).
- 원본은 게시 완료된 작업만, 읽기 전용 스냅샷(원고·답변·사진 목록·해시·링크). 원본 작업·원고·사진·게시 상태는 바뀌지 않는다.
- 02 오전/오후 단일 선택(만들 때 고른 값이 질문지에 미리), TOP5 가 아닌 개수는 직접 승인, 같은 유형·같은 원본은 중복 경고(확인 후 허용).
- 결과 원고는 스냅샷·요청과 대조: 원본 목록·실제 링크·원본 사진·유형·시간대·개수·사용자 후보 확인. TOP5 고정 안내(순위 아님).
"""
from __future__ import annotations

import copy
import hashlib
import json

import pytest

from test_backend import C, color_plate, codex  # noqa: F401
from test_v090_production import _no_music_auto, run_codex_json  # noqa: F401
from app import db
from app.production import manuscript, registry, reuse_flow
from app.production.renderers.reuse import TYPES

SPEC = registry.get("reuse@1.0")


def _posted(title, n_media=3, url=None, cid="restaurant", tag="s", places=None):
    """게시 완료 원본. places 가 있으면 장소마다 소제목·사진·지도 삽입 줄이 있는 원고(v0.9.1 후보 추출용)."""
    j = C.post("/api/jobs", json={"category_id": cid, "title": title, "is_test": True}).json()
    names = [f"{tag}{j['id']}_{i}.jpg" for i in range(n_media)]
    body = f"{title}\n\n## 방문 기록\n실제 방문 원고"
    if places:
        body = title + "\n\n" + "\n\n".join(f"## {p}\n[사진: {names[i]}]\n{p}은(는) 국물이 진하고 든든해서 또 가고 싶었어요.\n[네이버 지도 삽입: {p}]"
                                               for i, p in enumerate(places))
    files = [("files", color_plate(n, (30 + 40 * i, 90, 140))) for i, n in enumerate(names)]
    assert C.post(f"/api/jobs/{j['id']}/media", files=files).status_code == 200
    with db.tx() as c:
        ex = db.jload(c.execute("SELECT extra FROM jobs WHERE id=?", (j["id"],)).fetchone()[0])
        if url:
            ex["post_url"] = url
        c.execute("UPDATE jobs SET publish_status='게시완료', extra=? WHERE id=?", (db.jdump(ex), j["id"]))
        c.execute("INSERT INTO drafts(job_id, part, version, source, manuscript, created_at) VALUES(?,?,?,?,?,?)",
                  (j["id"], 1, 1, "work", body, db.now()))
    return j["id"], names


def _fingerprint(jid):
    """원본 불변 확인용: 작업 행·원고·사진 행·사진 파일 해시"""
    from app.media import media_path
    row = dict(db.q1("SELECT * FROM jobs WHERE id=?", (jid,)))
    row.pop("updated_at", None)
    drafts = [dict(r) for r in db.q("SELECT * FROM drafts WHERE job_id=? ORDER BY id", (jid,))]
    media = [dict(r) for r in db.q("SELECT * FROM media WHERE job_id=? ORDER BY id", (jid,))]
    files = [hashlib.sha256(media_path(m).read_bytes()).hexdigest() for m in media]
    return json.dumps([row, drafts, media, files], ensure_ascii=False, sort_keys=True, default=str)


def _start(**kw):
    return C.post("/api/reuse/start", json=kw)


def _answer(jid, key, value):
    q = C.get(f"/api/jobs/{jid}/category").json()["questions"]
    cell = next(b["cell"] for b in q["sheets"][0]["blocks"] if b.get("key") == key)
    ans = C.get(f"/api/jobs/{jid}").json()["answers"]
    ans[f"{reuse_flow.SHEET}!{cell}"] = value
    assert C.put(f"/api/jobs/{jid}/answers", json={"answers": ans}).status_code == 200


def test_reuse_is_archive_only_not_a_category():
    assert "reuse" not in [c["id"] for c in C.get("/api/categories").json()]
    r = C.post("/api/jobs", json={"category_id": "reuse", "title": "x", "is_test": True})
    assert r.status_code == 400 and "작업보관함" in r.json()["detail"]
    types = C.get("/api/reuse/types").json()
    assert [t["id"] for t in types] == list(TYPES) and [t["period"] for t in types] == [False, True, False, False, False]


def test_reuse_sources_only_published():
    pid, _ = _posted("[테스트] 게시한 맛집", 1)
    draft = C.post("/api/jobs", json={"category_id": "restaurant", "title": "[테스트] 미게시", "is_test": True}).json()
    ids = [s["id"] for s in C.get("/api/reuse/sources?type=01_food_top5&include_test=true").json()]
    assert pid in ids and draft["id"] not in ids
    assert pid not in [s["id"] for s in C.get("/api/reuse/sources?type=01_food_top5").json()]  # 테스트 글은 기본 목록에서 제외
    s = next(x for x in C.get("/api/reuse/sources?type=01_food_top5&include_test=true").json() if x["id"] == pid)
    assert s["suggested"] and s["has_manuscript"] and s["media_present"] == 1


def test_reuse_start_rules():
    pid, _ = _posted("[테스트] 규칙 원본", 1)
    draft = C.post("/api/jobs", json={"category_id": "restaurant", "title": "[테스트] 미게시 원본", "is_test": True}).json()
    assert _start(type="01_food_top5", source_ids=[]).status_code == 400
    r = _start(type="01_food_top5", source_ids=[draft["id"]])
    assert r.status_code == 400 and "게시 완료" in r.json()["detail"]
    r = _start(type="02_time", source_ids=[pid])
    assert r.status_code == 400 and "오전·오후" in r.json()["detail"]
    r = _start(type="01_food_top5", source_ids=[pid], target_count=4)
    assert r.status_code == 400 and "승인" in r.json()["detail"]
    a = _start(type="03_rain", source_ids=[pid])
    assert a.status_code == 200
    d = _start(type="03_rain", source_ids=[pid])
    assert d.status_code == 409 and d.json()["detail"]["duplicates"][0]["id"] == a.json()["job_id"]
    assert _start(type="03_rain", source_ids=[pid], confirm_duplicate=True).status_code == 200  # 사용자가 다른 의도로 확인
    # 02 는 시간대 하나만 — 오전·오후 각각은 서로 다른 작업
    m = _start(type="02_time", source_ids=[pid], period="오전").json()
    assert _start(type="02_time", source_ids=[pid], period="오후").status_code == 200
    q = C.get(f"/api/jobs/{m['job_id']}/category").json()["questions"]
    pb = next(b for b in q["sheets"][0]["blocks"] if b.get("key") == "period")
    assert pb["input"] == "select" and pb["options"] == ["오전", "오후"]
    assert C.get(f"/api/jobs/{m['job_id']}").json()["answers"][f"{reuse_flow.SHEET}!{pb['cell']}"] == "오전"


def _pick(jid, names, region="부산"):
    """v0.9.1 FIX-03: 원본 분석 → 이름으로 후보 확정 → 부족한 정보(지역 등)만 답함. 확정 후보 목록을 돌려준다."""
    st = C.post(f"/api/jobs/{jid}/reuse/candidates/analyze", json={}).json()["status"]
    by = {c["name"]: c["id"] for c in st["analysis"]["candidates"]}
    r = C.post(f"/api/jobs/{jid}/reuse/candidates/select", json={"ids": [by[n] for n in names]})
    assert r.status_code == 200, r.text
    st = r.json()
    ans, job = {}, {}
    for q in st["pending"]:
        if q["candidate_id"] is None:
            job[q["field"]] = region
        else:
            ans.setdefault(q["candidate_id"], {})[q["field"]] = (q["options"] or ["원본 확인 답변"])[0]
    if ans or job:
        st = C.post(f"/api/jobs/{jid}/reuse/candidates/answers", json={"answers": ans, "job": job}).json()
    assert st["ready"], st["pending"]
    return st["confirmed"]


def _food_doc(snap, places, keyword="부산맛집"):
    d = json.loads((SPEC.dir / "03_data" / "01_food_top5_검수예시.json").read_text(encoding="utf-8"))
    d.update(is_demo=False, main_keyword_source="user", candidate_review_approved=True,
             source_posts=[{"id": p["id"], "status": p["status"], "url": p["url"], "media_files": p["media_files"],
                            "title": p["title"]} for p in snap["posts"]])
    pool = [(p["id"], f) for p in snap["posts"] for f in p["media_files"]]
    hero_src, hero = pool.pop()
    d["hero_filename"] = hero
    d["hero_media"] = {"kind": "real", "role": "실제 사진", "filename": hero, "source_id": hero_src}
    d["thumbnail_filename"] = "재사용_썸네일_1편.png"
    d["music"] = {"track": "모의가수 – 모의 곡", "reason": "목록과 어울리는 곡"}
    d["closing"]["media"] = []
    if places and isinstance(places[0], dict):  # 확정 후보(v0.9.1): 후보 ID·이름·그 후보의 사진
        used = {c["photos"][0]["filename"] for c in places}
        hero_src, hero = next((p["id"], f) for p in snap["posts"] for f in p["media_files"] if f not in used)
        d["hero_filename"] = hero
        d["hero_media"] = {"kind": "real", "role": "실제 사진", "filename": hero, "source_id": hero_src}
        pool = [(c["photos"][0]["source_id"], c["photos"][0]["filename"]) for c in places]
    for n, (it, name) in enumerate(zip(d["items"], places)):
        sid, fn = pool.pop(0)
        if isinstance(name, dict):
            it["id"], name = name["id"], name["name"]
        it.update(name=name, basis="experience", source_ids=[sid], evidence=[{"claim": "직접 방문", "basis": "experience"}],
                  media=[{"role": "실제 사진", "filename": fn, "source_id": sid, "kind": "real"}],
                  source_links=[{"source_id": sid, "url": next(p["url"] for p in snap["posts"] if p["id"] == sid)}]
                  if next(p["url"] for p in snap["posts"] if p["id"] == sid) else [])
    return d


PLACES = ["해운대 국밥집", "서면 돼지갈비", "광안리 횟집", "남포동 밀면", "기장 장어집"]


def test_reuse_food_top5_flow_keeps_sources_unchanged(codex, tmp_path):
    a, _ = _posted("[테스트] 부산 맛집 1", 3, url="https://blog.naver.com/arae/111", tag="a", places=PLACES[:3])
    b, _ = _posted("[테스트] 부산 맛집 2", 3, url=None, tag="b", places=PLACES[3:])
    before = {x: _fingerprint(x) for x in (a, b)}
    r = _start(type="01_food_top5", source_ids=[a, b])
    assert r.status_code == 200, r.text
    jid = r.json()["job_id"]
    job = C.get(f"/api/jobs/{jid}").json()
    assert job["category_id"] == "reuse" and job["extra"]["production"]["spec_id"] == "reuse@1.0"
    assert job["publish_status"] == "미게시" and job["extra"]["reuse"]["source_ids"] == [a, b]
    info = C.get(f"/api/jobs/{jid}/reuse").json()
    assert [s["state"] for s in info["sources"]] == ["ok", "ok"] and not info["snapshot_error"]
    _answer(jid, "main_keyword_mode", "직접 지정")
    _answer(jid, "main_keyword", "부산맛집")
    cands = _pick(jid, PLACES)
    snap = reuse_flow.load_snapshot(db.q1("SELECT * FROM jobs WHERE id=?", (jid,)))
    assert [p["url"] for p in snap["posts"]] == ["https://blog.naver.com/arae/111", None]
    assert all(f["sha256"] and f["available"] for p in snap["posts"] for f in p["files"])
    d = _food_doc(snap, cands)
    SPEC.validate(copy.deepcopy(d))
    run = run_codex_json(jid, d, codex, tmp_path, music_key="music")
    assert run["state"] in ("done", "review"), run.get("message")
    from app import package
    rd = package.run_dir(jid, db.jload(db.q1("SELECT gen_state FROM jobs WHERE id=?", (jid,))["gen_state"])["run"])
    req = (rd / "자료" / "09_재사용_요청.md").read_text(encoding="utf-8")
    assert "순위가 아닙니다" in req and "01_food_top5" in req
    assert all(c["id"] in req for c in cands)  # v0.9.1: 확정 후보 ID 가 제작 자료에
    fixed = json.loads((rd / "자료" / "10_확정_후보.json").read_text(encoding="utf-8"))
    assert [c["id"] for c in fixed["candidates"]] == [c["id"] for c in cands]
    assert json.loads((rd / "자료" / "08_원본_스냅샷.json").read_text(encoding="utf-8"))["sha256"] == snap["sha256"]
    own = db.q("SELECT original_name, rel_path, source FROM media WHERE job_id=?", (jid,))  # 원본 사진은 새 작업의 사본으로
    assert sorted(m["original_name"] for m in own) == sorted(f for p in snap["posts"] for f in p["media_files"])
    assert {m["rel_path"] for m in own} == {f"원본_S{a}", f"원본_S{b}"} and {m["source"] for m in own} == {"reuse"}
    assert "공통_제작프롬프트" in (rd / "자료" / "01_제작기준_프롬프트.txt").read_text(encoding="utf-8")
    ms = next(x for x in C.get(f"/api/jobs/{jid}").json()["drafts"] if x["part"] == 1)["manuscript"]
    assert ms.strip() == manuscript.to_manuscript("reuse", d).strip()
    assert "실제 순위가 아닌" in ms and "1위" not in ms
    items = C.get(f"/api/jobs/{jid}/review-status").json()["parts"][0]["review"]["items"]
    assert not [i for i in items if i["level"] == "error"], items
    assert C.get(f"/api/jobs/{jid}/production/html?part=1").text == SPEC.render(d).html
    assert {x: _fingerprint(x) for x in (a, b)} == before  # 원본 작업·원고·사진·게시 상태 그대로


@pytest.mark.parametrize("bad,msg", [
    ("url", "원본 링크"), ("place", "확정 후보에 없는 항목"), ("name", "확정 이름"), ("source", "원본 목록"), ("count", "항목 수"),
])
def test_reuse_result_must_match_snapshot(bad, msg, codex, tmp_path):
    a, _ = _posted("[테스트] 대조 원본 1", 3, url="https://blog.naver.com/arae/222", tag="c", places=PLACES[:3])
    b, _ = _posted("[테스트] 대조 원본 2", 3, tag="d", places=PLACES[3:])
    jid = _start(type="01_food_top5", source_ids=[a, b], confirm_duplicate=True).json()["job_id"]
    cands = _pick(jid, PLACES)
    snap = reuse_flow.load_snapshot(db.q1("SELECT * FROM jobs WHERE id=?", (jid,)))
    d = _food_doc(snap, cands)
    if bad == "url":  # 원본 링크를 지어냄
        d["source_posts"][1]["url"] = "https://blog.naver.com/arae/999"
    elif bad == "place":  # 확정하지 않은 후보(ID·이름 모두 지어냄)
        d["items"][4]["id"], d["items"][4]["name"] = "P-0000000000", "확인 안 한 식당"
    elif bad == "name":  # 후보 ID 는 맞지만 이름을 바꿈 — 문자열 포함이 아니라 정확히 비교
        d["items"][4]["name"] = d["items"][4]["name"] + " 본점"
    elif bad == "source":  # 고르지 않은 원본을 끼워 넣음
        d["source_posts"].append({"id": "S999999", "status": "published", "url": None, "media_files": [], "title": "다른 글"})
    elif bad == "count":
        d["target_count"] = 4
        d["count_change_approved"] = True
        d["items"] = d["items"][:4]
    SPEC.validate(copy.deepcopy(d))  # 스펙 검수만으로는 통과하는 원고 — 앱의 스냅샷 대조가 막아야 한다
    run = run_codex_json(jid, d, codex, tmp_path, music_key="music")
    assert run["state"] in ("failed", "review", "partial") and msg in run["message"], run
    assert not C.get(f"/api/jobs/{jid}").json()["drafts"]  # 가져오지 않음


def test_reuse_link_status_marks_missing_only():
    """원본이 게시 취소·삭제되면 재사용 작업 화면은 ‘누락’만 표시 — 재사용 작업·스냅샷은 그대로(재연결·삭제 없음)."""
    a, _ = _posted("[테스트] 연결 원본 A", 1, url="https://blog.naver.com/x/1")
    b, _ = _posted("[테스트] 연결 원본 B", 1, url="https://blog.naver.com/x/2")
    jid = _start(type="03_rain", source_ids=[a, b]).json()["job_id"]
    r = C.get(f"/api/jobs/{jid}/reuse").json()
    assert [s["state"] for s in r["sources"]] == ["ok", "ok"] and not r["snapshot_error"]
    assert [p["id"] for p in r["snapshot"]] == [f"S{a}", f"S{b}"]
    with db.tx() as c:
        c.execute("UPDATE jobs SET publish_status='미게시' WHERE id=?", (a,))
    assert C.delete(f"/api/jobs/{b}?confirm=true&work_done=true").status_code == 200
    r = C.get(f"/api/jobs/{jid}/reuse").json()
    assert [s["state"] for s in r["sources"]] == ["unpublished", "missing"]
    assert [p["id"] for p in r["snapshot"]] == [f"S{a}", f"S{b}"] and not r["snapshot_error"]  # 스냅샷은 그대로
    assert C.get(f"/api/jobs/{a}").status_code == 200  # 재사용 쪽은 원본을 건드리지 않음
    assert C.get(f"/api/jobs/{a}/reuse").status_code == 404


def test_reuse_sources_region_from_answers():
    """지역·국가 필터용 region = 질문지의 지역 답변(없으면 빈 값 — 추측하지 않음)."""
    pid, _ = _posted("[테스트] 지역 원본", 1)
    none = next(x for x in C.get("/api/reuse/sources?type=01_food_top5&include_test=true").json() if x["id"] == pid)
    assert none["region"] == ""
    ans = C.get(f"/api/jobs/{pid}").json()["answers"]
    ans["맛집질문지!D11"] = "부산\n해운대"
    assert C.put(f"/api/jobs/{pid}/answers", json={"answers": ans}).status_code == 200
    s = next(x for x in C.get("/api/reuse/sources?type=01_food_top5&include_test=true").json() if x["id"] == pid)
    assert s["region"] == "부산 해운대"
