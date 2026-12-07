"""v0.9.0 Phase 4 — 08 AI·개발 공부일지·09 AI 관련정보(주간 뉴스)·10 프로젝트 개발기록.

- 세 카테고리 활성(스펙 전용), ‘준비 중’ 목록은 비어 있음. 09 는 홈 카드에서 주간 주차 게이트로(weekly 표시).
- 질문지: 정형 XLSX 없음 → 자유 입력(08·10 6항목, 09 3항목 — 09 원고에는 PICK(추천곡)이 없어 질문도 없음).
- 카테고리마다 모의 Codex 구조화 원고 → 원고 검수 오류 0 → 승인 디자인 HTML·TXT 백업.
- 제작 자료에 ‘08_기존글_중복확인.md’(같은 카테고리 기존 작업·블로그 글, 09 는 주차·기간·이전 주차 원고) — 읽기 전용.
- 09 는 음악 자동 예약을 하지 않는다(음악 목록에 미사용 곡이 있어도).
"""
from __future__ import annotations

import copy
import json

import pytest

from test_backend import C, SPEC_CATS, color_plate, codex  # noqa: F401
from test_v090_production import _no_music_auto, run_codex_json  # noqa: F401
from app.production import manuscript, registry

NEW = {"ai_study": "ai_study@1.0", "ai_info": "ai_info@1.0", "dev_log": "dev_log@1.0"}


def _real(spec) -> dict:
    d = json.loads((spec.dir / "03_data" / "example_demo.json").read_text(encoding="utf-8"))
    d["demo"] = False
    d["title"] = d["title"].replace(" (구조 검수 예시)", "")
    d["thumbnail"] = "썸네일_1편.png"
    for i, s in enumerate(d["sections"], 1):  # 09 실제 뉴스: https 공식 출처·발표일·게시일(가상 출처 주소는 검수에서 막힘)
        if s.get("kind") == "news":
            s.update(source_url=f"https://openai.com/index/mock-news-{i}", event_date="2026-11-23", published_date="2026-11-24")
    if "song" in d:
        d["song"] = "모의가수 – 모의 곡"
        d["song_reason"] = "이번 글과 어울리는 곡"
    return d


def _job(cid, title="[테스트] 08~10"):
    if cid == "ai_info":  # v0.9.1 FIX-04: 09 주간 AI 뉴스는 주차 게이트로만 만든다(일반 생성 API 는 409)
        from app import db
        with db.tx() as c:  # 테스트마다 새 주차처럼(이전 테스트의 이번 주 기록을 비움)
            c.execute("DELETE FROM weekly_runs")
        r = C.post("/api/weekly/ai_info/start", json={})
        assert r.status_code == 200, r.text
        jid = r.json()["job_id"]
        with db.tx() as c:
            c.execute("UPDATE jobs SET title=?, is_test=1 WHERE id=?", (title, jid))
        return C.get(f"/api/jobs/{jid}").json()
    return C.post("/api/jobs", json={"category_id": cid, "title": title, "is_test": True}).json()


def test_notes_categories_active_and_planned_empty():
    cats = {c["id"]: c for c in C.get("/api/categories").json()}
    assert [c for c in SPEC_CATS if c in NEW] == list(NEW)
    assert C.get("/api/categories-planned").json() == []
    assert cats["ai_info"].get("weekly") is True and not cats["ai_study"].get("weekly")
    for cid, sid in NEW.items():
        j = _job(cid)
        assert j["extra"]["production"]["spec_id"] == sid
        # 기존 방식(legacy) 요청 거절 — 09 는 일반 생성 자체가 막힘(409, v0.9.1)
        assert C.post("/api/jobs", json={"category_id": cid, "title": "x", "is_test": True, "engine": "legacy"}).status_code == (409 if cid == "ai_info" else 400)


@pytest.mark.parametrize("cid,n,pick", [("ai_study", 6, True), ("ai_info", 3, False), ("dev_log", 6, True)])
def test_notes_questionnaires(cid, n, pick):
    q = C.get(f"/api/jobs/{_job(cid)['id']}/category").json()["questions"]
    qs = [b for s in q["sheets"] for b in s["blocks"] if b["type"] == "question"]
    assert len(qs) == n and q["source_xlsx"] is None
    assert any("PICK" in b["question"] for b in qs) is pick


@pytest.mark.parametrize("cid", list(NEW))
def test_notes_flow_json_to_approved_html(cid, codex, tmp_path):
    spec = registry.get(NEW[cid])
    d = _real(spec)
    spec.validate(copy.deepcopy(d))
    j = _job(cid)
    media = [s["media"] for s in d["sections"] if s.get("media")]
    if media:
        files = [("files", color_plate(n.split("/")[-1], (40 + 30 * i, 120, 160))) for i, n in enumerate(media)]
        assert C.post(f"/api/jobs/{j['id']}/media", files=files).status_code == 200
    run = run_codex_json(j["id"], d, codex, tmp_path, music_key="song")
    assert run["state"] in ("done", "review"), run
    job = C.get(f"/api/jobs/{j['id']}").json()
    ms = next(x for x in job["drafts"] if x["part"] == 1)["manuscript"]
    assert ms.strip() == manuscript.to_manuscript(spec.family, d).strip()
    items = C.get(f"/api/jobs/{j['id']}/review-status").json()["parts"][0]["review"]["items"]
    assert not [i for i in items if i["level"] == "error"], items
    r = spec.render(d)
    assert C.get(f"/api/jobs/{j['id']}/production/html?part=1").text == r.html
    t = C.get(f"/api/jobs/{j['id']}/production/html?part=1&format=txt")
    if r.text:
        assert t.status_code == 200 and t.text == r.text


def _materials(jid):
    from app import db, package
    job = db.q1("SELECT * FROM jobs WHERE id=?", (jid,))
    return package.run_dir(jid, db.jload(job["gen_state"])["run"]) / "자료"


def test_existing_posts_material_lists_same_category_jobs():
    old = _job("dev_log", "[테스트] 이전 개발기록 — 비동기 처리")
    from app import db
    with db.tx() as c:  # 이전 작업에 원고가 있으면 원고 제목·소제목까지 목록에 들어간다
        c.execute("UPDATE jobs SET is_test=0 WHERE id=?", (old["id"],))
        c.execute("INSERT INTO drafts(job_id, part, version, source, manuscript, created_at) VALUES(?,?,?,?,?,?)",
                  (old["id"], 1, 1, "test", "프로젝트 개발기록｜비동기 처리\n\n## 이벤트 루프 정리\n\n## 재시도 설계", db.now()))
    other = _job("ai_study", "[테스트] 다른 카테고리 글")
    j = _job("dev_log", "[테스트] 새 개발기록")
    assert C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"}).status_code == 200
    mat = _materials(j["id"])
    h = (mat / "08_기존글_중복확인.md").read_text(encoding="utf-8")
    assert f"작업 #{old['id']}" in h and "이벤트 루프 정리 / 재시도 설계" in h
    assert f"작업 #{other['id']}" not in h and f"작업 #{j['id']} " not in h  # 다른 카테고리·자기 자신 제외
    assert "확인 필요" in h and "완전하지 않을 수 있습니다" in h
    start = (mat.parent / "START_작업지시.md").read_text(encoding="utf-8")
    assert "08_기존글_중복확인.md" in start
    assert "=== 08 기존 글 중복 확인 ===" in (mat / "외부AI_전체프롬프트.txt").read_text(encoding="utf-8")
    with db.tx() as c:
        c.execute("UPDATE jobs SET is_test=1 WHERE id=?", (old["id"],))


def test_legacy_and_other_spec_jobs_have_no_history_file():
    j = _job("stay_review")
    assert C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"}).status_code == 200
    assert not (_materials(j["id"]) / "08_기존글_중복확인.md").exists()


def test_ai_info_never_reserves_music():
    before = C.get("/api/settings").json().get("music_auto", True)
    C.put("/api/settings", json={"music_auto": True})
    try:
        C.post("/api/music", json={"title": "주간뉴스 금지곡", "artist": "테스트가수 P4"})
        j = _job("ai_info")
        assert C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"}).status_code == 200
        assert not [p for p in C.get(f"/api/jobs/{j['id']}/music").json()["parts"] if p.get("music")]
        assert not (_materials(j["id"]) / "07_추천곡.md").exists()
    finally:
        C.put("/api/settings", json={"music_auto": before})


def test_week_label_matches_existing_weekly_posts():
    from app.production.history import week_label
    assert week_label("2026-11-28") == "2026년 11월 4주차"  # 기존 Work 결과 표기
    assert week_label("2026-11-21") == "2026년 11월 3주차"
    assert week_label("2026-12-05") == "2026년 12월 1주차"
    assert week_label("2026-08-29") == "2026년 8월 5주차"
