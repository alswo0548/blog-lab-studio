"""v0.9.1 FIX-01 — AI·개발 공부일지 주제 추천·선택(제작과 분리된 단계).

- 학습 자료 등록(읽기 전용·복사 없음, 인증 정보 파일 제외) → 실제 코드·문서에서 함수·클래스·제목·라이브러리 추출
- 후보마다 이유·근거(파일·줄·발췌)·기존 글과의 차이·겹침 상태, 이미 쓴 주제는 뒤로·선택 시 확인 필요
- 분석 결과 저장·재사용(바뀐 파일만 다시 읽음, 같은 자료·기존 글이면 다시 계산하지 않음)
- 사용자가 고르거나 고친 주제만 제작 자료(10_주제_선택.md)로, 직접 입력(C6)도 그대로
- 시리즈 회차 번호 중복 방지(동시 요청 포함), 고르기 전에는 제작 시작 안 함(409 topic_missing)
"""
from __future__ import annotations

import threading
from pathlib import Path

import pytest

from test_backend import C, codex  # noqa: F401
from test_v090_production import _no_music_auto  # noqa: F401
from app import db, package
from app.production import topics

CODE = '''"""재시도 큐 예제"""
import sqlite3
import threading


class RetryQueue:
    """실패한 작업을 지수 백오프로 다시 시도한다"""

    def push(self, item):
        self.items.append(item)

    def pop_ready(self, now):
        out = []
        for it in self.items:
            if it.due <= now:
                out.append(it)
        return out

    def backoff(self, n):
        return min(60, 2 ** n)


def connect_db(path):
    """SQLite 연결을 연다"""
    con = sqlite3.connect(path)
    if path == ":memory:":
        return con
    for _ in range(3):
        try:
            con.execute("PRAGMA journal_mode=WAL")
            break
        except sqlite3.Error:
            continue
    API_KEY = "sk-abcdefghijklmnopqrstuvwx"
    return con


def worker_loop(q):
    """작업 스레드"""
    t = threading.Thread(target=q.pop_ready)
    t.start()
    while True:
        if not q:
            break
        for x in q:
            if x:
                pass
'''
JS = '''import express from 'express';
import sqlite3 from 'sqlite3';

// 요청을 검증하고 응답을 만든다
export async function handleRequest(req, res) {
  if (!req.body) { return res.status(400).end(); }
  for (const k of Object.keys(req.body)) {
    if (k.startsWith('_')) continue;
  }
  switch (req.method) { case 'GET': break; default: break; }
  return res.json({ ok: true });
}
'''
DOC = "# 이벤트 루프 이해하기\n\n내용\n\n## 마이크로태스크와 매크로태스크\n\n설명\n"


@pytest.fixture()
def proj(tmp_path):
    root = tmp_path / "study_proj"
    (root / "src").mkdir(parents=True)
    (root / "node_modules" / "x").mkdir(parents=True)
    (root / "src" / "queue.py").write_text(CODE, encoding="utf-8")
    (root / "src" / "server.js").write_text(JS, encoding="utf-8")
    (root / "src" / "db2.py").write_text("import sqlite3\n\ndef q():\n    return sqlite3\n", encoding="utf-8")
    (root / "notes.md").write_text(DOC, encoding="utf-8")
    (root / ".env").write_text("OPENAI_API_KEY=sk-should-not-be-read-123456", encoding="utf-8")
    (root / "src" / "credentials.json").write_text("{}", encoding="utf-8")
    (root / "node_modules" / "x" / "lib.js").write_text("export function nope(){}", encoding="utf-8")
    (root / "photo.jpg").write_bytes(b"\xff\xd8\xff")
    return root


def _job(title="[테스트] 공부일지", series=None, direct=None):
    j = C.post("/api/jobs", json={"category_id": "ai_study", "title": title, "is_test": True}).json()
    ans = {}
    if series is not None:
        ans[topics.SERIES_CELL] = series
    if direct is not None:
        ans[topics.DIRECT_CELL] = direct
    if ans:
        assert C.put(f"/api/jobs/{j['id']}/answers", json={"answers": ans}).status_code == 200
    return j


def _status(jid):
    return C.get(f"/api/jobs/{jid}/topic").json()


def _analyze(jid, force=False):
    r = C.post(f"/api/jobs/{jid}/topic/analyze", json={"force": force})
    assert r.status_code == 200, r.text
    return r.json()


# ───────────────────────── 자료 등록·분석

def test_sources_read_only_and_secrets_excluded(proj):
    j = _job()
    before = {p: p.read_bytes() for p in proj.rglob("*") if p.is_file()}
    r = C.post(f"/api/jobs/{j['id']}/topic/sources", json={"paths": [str(proj), str(proj / "없는폴더")]}).json()
    rels = {s["rel"] for s in _status(j["id"])["sources"]}
    assert rels == {"study_proj/src/queue.py", "study_proj/src/server.js", "study_proj/src/db2.py", "study_proj/notes.md"}
    reasons = " ".join(x["reason"] for x in r["skipped"])
    assert "인증 정보" in reasons and "찾을 수 없습니다" in reasons  # .env·credentials.json 제외, 없는 경로 알림
    assert not any("node_modules" in x for x in rels)
    # 같은 폴더를 다시 등록해도 중복 없음
    assert C.post(f"/api/jobs/{j['id']}/topic/sources", json={"paths": [str(proj)]}).json()["added"] == 0
    r = C.post(f"/api/jobs/{j['id']}/topic/sources", json={"paths": [str(proj / "photo.jpg")]}).json()
    assert r["added"] == 0 and "형식" in r["skipped"][0]["reason"]
    _analyze(j["id"])
    assert {p: p.read_bytes() for p in proj.rglob("*") if p.is_file()} == before  # 원본 그대로


def test_candidates_from_real_code_with_evidence(proj):
    j = _job()
    C.post(f"/api/jobs/{j['id']}/topic/sources", json={"paths": [str(proj)]})
    a = _analyze(j["id"])
    assert a["stats"]["files"] == 4 and a["stats"]["parsed"] + a["stats"]["reused"] == 4
    by = {c["topic_id"]: c for c in a["candidates"]}
    assert "code:queue.retryqueue" in by and "code:queue.connect_db" in by and "code:server.handlerequest" in by
    assert "doc:이벤트 루프 이해하기" in by and "lib:sqlite3" in by  # 문서 제목·여러 파일에서 쓰는 라이브러리
    rq = by["code:queue.retryqueue"]
    assert rq["title"].startswith("RetryQueue — 실패한 작업을 지수 백오프로") and "push" in rq["question"]
    ev = rq["evidence_refs"][0]
    assert ev["path"] == "study_proj/src/queue.py" and ev["line"] == 6 and "class RetryQueue" in ev["excerpt"]
    assert rq["reason"] and rq["novelty_reason"] and rq["status"] == "new"
    cd = by["code:queue.connect_db"]["evidence_refs"][0]["excerpt"]
    assert "sk-abcdef" not in cd and "‹가림›" in cd  # 키처럼 보이는 값은 발췌에서 가림
    ids = [c["candidate_id"] for c in a["candidates"]]
    assert len(ids) == len(set(ids))
    assert "code:db2.q" not in by  # 너무 작은 함수는 후보로 올리지 않음


def test_analysis_saved_and_reused_only_changed_files_reparsed(proj):
    j = _job()
    C.post(f"/api/jobs/{j['id']}/topic/sources", json={"paths": [str(proj)]})
    a1 = _analyze(j["id"])
    a2 = _analyze(j["id"])
    assert a2["reused_analysis"] is True and a2["stats"]["parsed"] == 0 and a2["candidates"] == a1["candidates"]
    (proj / "src" / "server.js").write_text(JS + "\nexport function extraHelperWithBranches(a){ if(a){} if(a){} if(a){} if(a){} if(a){} return a; }\n",
                                            encoding="utf-8")
    a3 = _analyze(j["id"])
    assert a3["reused_analysis"] is False and a3["stats"]["parsed"] == 1 and a3["stats"]["reused"] == 3
    # 다른 작업에서 같은 자료 → 파일 분석 결과(내용 해시 저장)를 그대로 다시 씀
    j2 = _job()
    C.post(f"/api/jobs/{j2['id']}/topic/sources", json={"paths": [str(proj)]})
    assert _analyze(j2["id"])["stats"]["parsed"] == 0
    # 재시작 대신: 저장된 분석이 DB 기록에 남아 있음
    assert db.jload(db.q1("SELECT extra FROM jobs WHERE id=?", (j["id"],))["extra"])["study_analysis"]["sig"] == a3["sig"]


def test_overlap_with_existing_and_planned_posts(proj):
    old = _job("[테스트] 이전 공부일지")
    C.post(f"/api/jobs/{old['id']}/topic/sources", json={"paths": [str(proj)]})
    cand = next(c for c in _analyze(old["id"])["candidates"] if c["topic_id"] == "code:queue.retryqueue")
    assert C.post(f"/api/jobs/{old['id']}/topic/select", json={"candidate_id": cand["candidate_id"]}).status_code == 200
    other = _job("[테스트] SQLite 연결 정리")
    with db.tx() as c:
        c.execute("INSERT INTO drafts(job_id, part, version, source, manuscript, created_at) VALUES(?,?,?,?,?,?)",
                  (other["id"], 1, 1, "test", "공부일지｜connect db\n\n## SQLite 연결 열기\n\n## WAL 모드", db.now()))
    j = _job()
    C.post(f"/api/jobs/{j['id']}/topic/sources", json={"paths": [str(proj)]})
    a = _analyze(j["id"])
    by = {c["topic_id"]: c for c in a["candidates"]}
    assert by["code:queue.retryqueue"]["status"] == "written" and f"job:{old['id']}" in by["code:queue.retryqueue"]["overlap_post_ids"]
    assert by["code:queue.connect_db"]["status"] == "suspect" and f"job:{other['id']}" in by["code:queue.connect_db"]["overlap_post_ids"]
    assert "공통 핵심어" in by["code:queue.connect_db"]["novelty_reason"]
    order = [c["status"] for c in a["candidates"]]
    assert order == sorted(order, key={"new": 0, "suspect": 1, "written": 2}.get)  # 안 쓴 후보 먼저
    assert "확인 필요" in by["code:server.handlerequest"]["verification_status"] or a["history_complete"]
    # 이미 쓴 주제는 확인 없이 고를 수 없음
    r = C.post(f"/api/jobs/{j['id']}/topic/select", json={"candidate_id": by["code:queue.retryqueue"]["candidate_id"]})
    assert r.status_code == 409 and "이미 쓴" in r.json()["detail"]
    r = C.post(f"/api/jobs/{j['id']}/topic/select", json={"candidate_id": by["code:queue.retryqueue"]["candidate_id"], "allow_overlap": True})
    assert r.status_code == 200


# ───────────────────────── 선택·제작 연결

def test_gate_then_selected_topic_only_reaches_package(proj, codex):
    j = _job()
    r = C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"})
    assert r.status_code == 409 and r.json()["code"] == "topic_missing"
    assert C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new"}).json()["code"] == "topic_missing"
    C.post(f"/api/jobs/{j['id']}/topic/sources", json={"paths": [str(proj)]})
    a = _analyze(j["id"])
    pick = next(c for c in a["candidates"] if c["topic_id"] == "code:server.handlerequest")
    r = C.post(f"/api/jobs/{j['id']}/topic/select", json={"candidate_id": pick["candidate_id"], "title": "Express 요청 검증 흐름 정리"})
    assert r.status_code == 200
    sel = r.json()["selected"]
    assert sel["source"] == "edited" and sel["title"] == "Express 요청 검증 흐름 정리" and sel["topic_id"] == "code:server.handlerequest"
    assert C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"}).status_code == 200
    job = db.q1("SELECT * FROM jobs WHERE id=?", (j["id"],))
    rd = package.run_dir(j["id"], db.jload(job["gen_state"])["run"])
    md = (rd / "자료" / topics.TOPIC_FILE).read_text(encoding="utf-8")
    assert "Express 요청 검증 흐름 정리" in md and "study_proj/src/server.js 5행" in md and "export async function handleRequest" in md
    others = [c["title"] for c in a["candidates"] if c["candidate_id"] != pick["candidate_id"]]
    assert not any(t in md for t in others if len(t) > 8)  # 고르지 않은 후보는 넣지 않음
    assert "10_주제_선택.md" in (rd / package.START_FILE).read_text(encoding="utf-8")
    assert "=== 10 이번 글의 주제(사용자 확정) ===" in (rd / "자료" / "외부AI_전체프롬프트.txt").read_text(encoding="utf-8")


def test_direct_input_topic_kept():
    j = _job(direct="파이썬 GIL 은 왜 있을까")
    assert C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"}).status_code == 200
    sel = _status(j["id"])["selected"]
    assert sel["source"] == "direct" and sel["title"] == "파이썬 GIL 은 왜 있을까" and sel["evidence_refs"] == []


def test_series_episode_numbers_unique():
    a = _job(series="FastAPI 공부")
    b = _job(series="  fastapi   공부 ")  # 같은 시리즈(공백·대소문자 무시)
    c = _job(series="React 공부")
    assert C.post(f"/api/jobs/{a['id']}/topic/select", json={"title": "라우터"}).json()["selected"]["episode"] == 1
    assert _status(b["id"])["next_episode"] == 2 and _status(b["id"])["used_episodes"] == [1]
    r = C.post(f"/api/jobs/{b['id']}/topic/select", json={"title": "의존성 주입", "episode": 1})
    assert r.status_code == 409 and "다음 빈 번호: 2" in r.json()["detail"]
    assert C.post(f"/api/jobs/{b['id']}/topic/select", json={"title": "의존성 주입"}).json()["selected"]["episode"] == 2
    assert C.post(f"/api/jobs/{c['id']}/topic/select", json={"title": "훅"}).json()["selected"]["episode"] == 1
    # 같은 작업이 주제를 다시 정해도 자기 번호는 그대로 쓸 수 있음
    assert C.post(f"/api/jobs/{a['id']}/topic/select", json={"title": "라우터 2", "episode": 1}).status_code == 200
    for bad in (-1, "x"):  # 0·빈 값은 ‘자동’
        assert C.post(f"/api/jobs/{c['id']}/topic/select", json={"title": "훅", "episode": bad}).status_code == 400
    nos = _job()
    assert C.post(f"/api/jobs/{nos['id']}/topic/select", json={"title": "x", "episode": 3}).status_code == 400  # 시리즈 없이 번호 불가
    # 작업을 지우면 그 번호를 다시 쓸 수 있음
    assert C.delete(f"/api/jobs/{a['id']}?confirm=1").status_code == 200
    assert _status(b["id"])["used_episodes"] == []


def test_concurrent_same_episode_one_wins():
    js = [_job(series="동시성 시리즈") for _ in range(4)]
    codes = []

    def go(j):
        codes.append(C.post(f"/api/jobs/{j['id']}/topic/select", json={"title": "같은 번호", "episode": 7}).status_code)

    ts = [threading.Thread(target=go, args=(j,)) for j in js]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(codes) == [200, 409, 409, 409]


def test_not_for_other_categories_and_running_blocked(monkeypatch, proj):
    r = C.post("/api/jobs", json={"category_id": "restaurant", "title": "x", "is_test": True}).json()
    assert _status(r["id"]) == {"enabled": False}
    assert C.post(f"/api/jobs/{r['id']}/topic/sources", json={"paths": [str(proj)]}).status_code == 400
    assert C.post(f"/api/jobs/{r['id']}/package", json={"mode": "codex"}).status_code == 200  # 다른 카테고리는 막지 않음
    j = _job()
    from app import codex_runner
    monkeypatch.setattr(codex_runner, "is_running", lambda jid: jid == j["id"])
    assert C.post(f"/api/jobs/{j['id']}/topic/select", json={"title": "x"}).status_code == 409
    assert _status(j["id"])["selected"] is None
    r = C.post(f"/api/jobs/{j['id']}/topic/analyze", json={})
    assert r.status_code == 400 and "자료" in r.json()["detail"]  # 자료 없이 분석 불가
    assert C.post(f"/api/jobs/{j['id']}/topic/select", json={"candidate_id": "c_없음"}).status_code in (400, 409)


def test_history_material_lists_other_chosen_topics():
    old = _job("[테스트] 공부일지 이전 회차", series="Rust 공부")
    with db.tx() as c:
        c.execute("UPDATE jobs SET is_test=0 WHERE id=?", (old["id"],))
    C.post(f"/api/jobs/{old['id']}/topic/select", json={"title": "소유권과 빌림"})
    j = _job(direct="수명 표기")
    assert C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"}).status_code == 200
    job = db.q1("SELECT * FROM jobs WHERE id=?", (j["id"],))
    h = (package.run_dir(j["id"], db.jload(job["gen_state"])["run"]) / "자료" / package.HISTORY_FILE).read_text(encoding="utf-8")
    assert "확정 주제: 소유권과 빌림 (Rust 공부 1회)" in h
    with db.tx() as c:
        c.execute("UPDATE jobs SET is_test=1 WHERE id=?", (old["id"],))


def test_cache_location_is_data_dir(proj):
    j = _job()
    C.post(f"/api/jobs/{j['id']}/topic/sources", json={"paths": [str(proj / "src" / "queue.py")]})
    _analyze(j["id"])
    from app.config import DATA
    assert list((DATA / "cache" / "study_index").rglob("*.json"))
    assert not str(proj) in str(DATA)
    assert Path(topics._cache_dir()).is_dir()
