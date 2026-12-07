"""v0.7.1 — 독립 검수 결함 BUG-01~10 회귀 테스트. 실제 AI·네트워크·실제 블로그 호출 없음(모의 데이터·임시 폴더만).

각 테스트는 잘못된 입력·충돌·실패·선택 보존·중복 실행·DB 되돌리기·파일 이동 안전성 중 해당하는 것을 함께 확인한다.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

from test_backend import C, VALID, new_job, _draft  # noqa: F401
from test_v060 import blogroot, png_bytes, tree_hash  # noqa: F401
from app import blog, db, folders, music, studio


def _extra(jid):
    return db.jload(db.q1("SELECT extra FROM jobs WHERE id=?", (jid,))["extra"])


def _arc(**params):
    return C.get("/api/archive", params=params).json()["items"]


def _pend(root, name="대관령목장"):
    src = root / "003_업로드예정" / "국내여행" / name
    src.mkdir(parents=True, exist_ok=True)
    for i in range(3):
        (src / f"IMG_{i}.jpg").write_bytes(png_bytes((10 * i, 120, 200)))
    return src


def _publish(jid, date, **kw):
    r = C.patch(f"/api/jobs/{jid}", json={"publish_status": "게시완료", "confirm": True, "published_at": date, **kw})
    assert r.status_code == 200, r.text
    return r.json()


# ───────────────────────── BUG-01 링크 없는 게시 완료의 게시일
def test_bug01_linkless_publish_date_in_archive_detail_and_filter():
    j = new_job()
    jid = j["id"]
    _draft(jid, 1, VALID)
    s = _publish(jid, "2026-10-03")
    assert s["published_at"] == "2026-10-03" and s["publish_date_source"] == "user"
    row = next(i for i in _arc() if i.get("id") == jid)
    assert row["published_at"] == "2026-10-03" and not row["posts"]               # 링크 없어도 목록에 게시일
    assert any(i.get("id") == jid for i in _arc(date_from="2026-10-03", date_to="2026-10-03"))   # 날짜 필터 포함
    # 게시일 수정 → 목록·상세·필터 모두 새 날짜
    C.patch(f"/api/jobs/{jid}", json={"published_at": "2026-10-04"})
    assert C.get(f"/api/jobs/{jid}").json()["published_at"] == "2026-10-04"
    assert not any(i.get("id") == jid for i in _arc(date_from="2026-10-03", date_to="2026-10-03"))
    assert any(i.get("id") == jid for i in _arc(date_from="2026-10-04", date_to="2026-10-04"))
    assert C.get(f"/api/jobs/{jid}/publish-check").json()["published_at"] == "2026-10-04"
    # 잘못된 날짜는 아무것도 바꾸지 않음
    assert C.patch(f"/api/jobs/{jid}", json={"published_at": "10월 5일"}).status_code == 400
    assert C.get(f"/api/jobs/{jid}").json()["published_at"] == "2026-10-04"


def test_bug01_priority_user_date_over_post_date_and_auto_uses_earliest():
    # ① 사용자가 정한 게시일이 연결 게시물 날짜와 다르면: 사용자 날짜 + 충돌 표시
    j = new_job()
    jid = j["id"]
    _draft(jid, 1, VALID)
    row, _ = blog.upsert_post("tester_71", "710000000101", title="v071 우선순위 1", date="2026-10-01T09:00", date_source="rss")
    blog.link(row["id"], jid, 1)                                           # 1편 연결 → 동기화 규칙으로 자동 게시 완료
    a = next(i for i in _arc() if i.get("id") == jid)
    assert a["published_at"] == "2026-10-01T09:00" and a["publish_date_source"] == "post"
    C.patch(f"/api/jobs/{jid}", json={"published_at": "2026-10-02"})          # 사용자가 게시일을 고침
    a = next(i for i in _arc() if i.get("id") == jid)
    assert a["published_at"] == "2026-10-02" and a["publish_date_source"] == "user" and a["publish_date_conflict"]
    assert any(w["code"] == "date_conflict" for w in C.get(f"/api/jobs/{jid}/publish-check").json()["warnings"])
    # ② 여러 편이 자동으로 게시 완료되면 가장 이른 게시물 날짜(MIN)로 기록
    j2 = new_job()
    _draft(j2["id"], 1, VALID)
    _draft(j2["id"], 2, VALID)
    p1, _ = blog.upsert_post("tester_71", "710000000102", title="v071 우선순위 2-1", date="2026-10-07", date_source="rss")
    p2, _ = blog.upsert_post("tester_71", "710000000103", title="v071 우선순위 2-2", date="2026-10-05", date_source="rss")
    blog.link(p1["id"], j2["id"], 1)
    blog.link(p2["id"], j2["id"], 2)
    assert db.q1("SELECT published_at FROM jobs WHERE id=?", (j2["id"],))["published_at"] == "2026-10-05"
    assert next(i for i in _arc() if i.get("id") == j2["id"])["published_at"][:10] == "2026-10-05"


# ───────────────────────── BUG-03 게시일·주소 수정 → 추천곡 기록
def test_bug03_publish_edit_updates_auto_music_record_only():
    j = new_job()
    jid = j["id"]
    _draft(jid, 1, VALID)                                                   # 원고 곡 ‘테스트 가수 – 테스트 곡’
    _publish(jid, "2026-10-10", post_url="https://blog.naver.com/tester_71/710000000201")
    mine = db.q1("SELECT * FROM music_uses WHERE job_id=? AND state='published'", (jid,))
    assert mine["published_at"][:10] == "2026-10-10" and mine["verify"] == "status"
    mid = mine["music_id"]
    other = music.mark_external(mid, "v071 다른 게시물", "https://blog.naver.com/tester_71/799", "2026-01-01")   # 따로 등록한 실제 사용 기록
    ext = db.q1("SELECT * FROM music_uses WHERE music_id=? AND job_id IS NULL AND post_title='v071 다른 게시물'", (mid,))
    C.patch(f"/api/music/{mid}", json={"state": "published"})              # 사용자가 직접 정한 곡 상태
    before_manual = db.q1("SELECT manual_state, manual_at FROM music WHERE id=?", (mid,))
    # 게시일·주소 수정 → 이 작업이 게시 완료로 남긴 기록만 같은 값으로
    C.patch(f"/api/jobs/{jid}", json={"published_at": "2026-10-12", "post_url": "https://blog.naver.com/tester_71/710000000202"})
    u = db.q1("SELECT * FROM music_uses WHERE id=?", (mine["id"],))
    assert u["published_at"] == "2026-10-12" and u["post_url"].endswith("710000000202")
    # 주소 지우기도 반영
    C.patch(f"/api/jobs/{jid}", json={"published_at": "2026-10-12", "post_url": "", "clear_post_url": True})
    assert db.q1("SELECT post_url FROM music_uses WHERE id=?", (mine["id"],))["post_url"] == ""
    assert C.get(f"/api/jobs/{jid}").json()["post_url"] == ""
    # 따로 등록한 기록·수동 상태는 그대로
    e2 = db.q1("SELECT * FROM music_uses WHERE id=?", (ext["id"],))
    assert e2["published_at"] == ext["published_at"] and e2["post_url"] == ext["post_url"]
    assert db.q1("SELECT manual_state, manual_at FROM music WHERE id=?", (mid,)) == before_manual
    log = _extra(jid)["publish_log"]
    edits = [x for x in log if x["action"] == "edit"]
    assert len(edits) == 2 and edits[0]["before"]["date"] == "2026-10-10" and edits[0]["date"] == "2026-10-12"
    # 바뀐 것이 없으면 기록하지 않음
    C.patch(f"/api/jobs/{jid}", json={"published_at": "2026-10-12"})
    assert len([x for x in _extra(jid)["publish_log"] if x["action"] == "edit"]) == 2
    assert other  # mark_external 반환값(곡) 사용


def test_bug03_related_post_history_editable_only_for_direct_records():
    m = music.add("v071 관련곡", "v071가수R")
    music.mark_external(m["id"], "v071 앱 밖 게시물", "", "2026-09-01")
    row = next(x for x in C.get("/api/music", params={"q": "v071 관련곡"}).json()["items"])
    p = row["posts"][0]
    assert p["editable"] and p["use_id"]
    r = C.patch(f"/api/music/uses/{p['use_id']}", json={"post_title": "v071 고친 제목", "post_url": "https://blog.naver.com/tester_71/7",
                                                       "published_at": "2026-09-02"})
    assert r.status_code == 200 and r.json()["post_title"] == "v071 고친 제목" and r.json()["published_at"] == "2026-09-02"
    assert C.patch(f"/api/music/uses/{p['use_id']}", json={"published_at": "어제"}).status_code == 400
    assert C.patch(f"/api/music/uses/{p['use_id']}", json={"post_url": "ftp://x"}).status_code == 400
    assert C.patch(f"/api/music/uses/{p['use_id']}", json={"release": True}).json()["state"] == "released"   # 행은 남김
    assert db.q1("SELECT id FROM music_uses WHERE id=?", (p["use_id"],))
    # 작업에 연결된 기록은 작업 화면에서만
    j = new_job()
    _draft(j["id"], 1, VALID)
    _publish(j["id"], "2026-10-11")
    ju = db.q1("SELECT id FROM music_uses WHERE job_id=? AND state='published'", (j["id"],))
    r = C.patch(f"/api/music/uses/{ju['id']}", json={"published_at": "2026-01-01"})
    assert r.status_code == 400 and "게시 정보" in r.json()["detail"]


# ───────────────────────── BUG-04 누락건 등록 원자성
def _counts():
    return (db.q1("SELECT COUNT(*) n FROM blog_posts")["n"], db.q1("SELECT COUNT(*) n FROM music_uses")["n"],
            db.q1("SELECT COUNT(*) n FROM music")["n"])


def test_bug04_missing_post_validates_before_save():
    base = _counts()
    for body in ({"title": "v071 없는 작업", "job_id": 999999, "part": 1, "artist": "v071가수X", "song": "v071 저장 안 될 곡"},
                 {"url": "https://blog.naver.com/tester_71/710000000301", "title": "v071 없는 작업 주소", "job_id": 999999},
                 {"title": "v071 날짜 틀림", "date": "언젠가"},
                 {"title": "v071 곡명 없음", "artist": "v071가수Y"},
                 {"url": "https://example.com/not-naver", "title": "x"}):
        r = C.post("/api/blog/missing", json=body)
        assert r.status_code == 400, (body, r.text)
        assert _counts() == base, body                                       # 게시물·곡·사용 기록 아무것도 남지 않음
    j = new_job()
    _draft(j["id"], 1, VALID)
    assert C.post("/api/blog/missing", json={"title": "v071 없는 편", "job_id": j["id"], "part": 7}).status_code == 400
    assert C.post("/api/blog/missing", json={"title": "v071 정상", "job_id": j["id"], "part": 1}).status_code == 200
    n = _counts()
    r = C.post("/api/blog/missing", json={"title": "v071 같은 편 다른 글", "job_id": j["id"], "part": 1})
    assert r.status_code == 400 and "이미 다른 게시물" in r.json()["detail"] and _counts() == n


def test_bug04_failure_after_insert_rolls_back_everything(monkeypatch):
    j = new_job()
    _draft(j["id"], 1, VALID)
    base = _counts()

    def boom(*a, **k):
        raise blog.BlogError("연결 중 실패(테스트)")
    monkeypatch.setattr(blog, "link", boom)
    r = C.post("/api/blog/missing", json={"title": "v071 중간 실패", "job_id": j["id"], "part": 1, "artist": "v071가수Z", "song": "v071 중간 실패 곡"})
    assert r.status_code == 400
    assert _counts() == base                                                 # 게시물·새 곡·사용 기록 모두 되돌림(한 트랜잭션)
    assert not db.q1("SELECT id FROM blog_posts WHERE title='v071 중간 실패'")


def test_nested_tx_is_one_transaction():
    """v0.7.1: 안쪽 tx()는 저장점 — 바깥이 실패하면 안쪽 변경도 되돌리고, 안쪽만 실패하면 안쪽만 되돌린다."""
    with pytest.raises(RuntimeError):
        with db.tx() as c:
            c.execute("INSERT INTO music(title, norm_key, created_at, updated_at) VALUES('v071 tx 바깥', 'v071tx1', '', '')")
            with db.tx() as c2:
                c2.execute("INSERT INTO music(title, norm_key, created_at, updated_at) VALUES('v071 tx 안쪽', 'v071tx2', '', '')")
            raise RuntimeError("바깥 실패")
    assert not db.q("SELECT id FROM music WHERE norm_key IN ('v071tx1','v071tx2')")
    with db.tx() as c:
        c.execute("INSERT INTO music(title, norm_key, created_at, updated_at) VALUES('v071 tx 유지', 'v071tx3', '', '')")
        try:
            with db.tx() as c2:
                c2.execute("INSERT INTO music(title, norm_key, created_at, updated_at) VALUES('v071 tx 취소', 'v071tx4', '', '')")
                raise ValueError("안쪽 실패")
        except ValueError:
            pass
    assert [r["norm_key"] for r in db.q("SELECT norm_key FROM music WHERE norm_key IN ('v071tx3','v071tx4')")] == ["v071tx3"]
    assert db._depth == 0


# ───────────────────────── BUG-05 블로그/쇼츠 음악 분리
def test_bug05_shorts_music_never_enters_blog_flows():
    s = C.post("/api/music", json={"title": "v071 쇼츠곡", "artist": "v071가수S", "scope": "shorts"}).json()
    sid = s["id"]
    lib0 = None
    j = new_job()
    jid = j["id"]
    st0 = C.get(f"/api/jobs/{jid}/music").json() if C.get(f"/api/jobs/{jid}/music").status_code == 200 else music.job_status(jid)
    lib0 = st0["library"]
    # 직접 지정·이전 게시물 기록(API 직접 호출 포함) 모두 거부
    r = C.post(f"/api/jobs/{jid}/music/assign", json={"part": 1, "music_id": sid})
    assert r.status_code == 400 and "쇼츠" in r.json()["detail"]
    assert C.post(f"/api/music/{sid}/published", json={"post_title": "x"}).status_code == 400
    assert not db.q("SELECT id FROM music_uses WHERE music_id=?", (sid,))
    with pytest.raises(music.MusicError):
        music._use(sid, jid, 1, "auto", "reserved")
    # 무작위 후보·곡 수·직접 넣은 곡 수에서 제외
    assert sid not in music.available_ids()
    cur = music.curated_count()
    C.post("/api/music", json={"title": "v071 쇼츠곡2", "artist": "v071가수S", "scope": "shorts"})
    assert music.curated_count() == cur and music.job_status(jid)["library"] == lib0
    # 곡 검색(작업 화면) — scope=blog 목록에 쇼츠 곡 없음
    assert all(x["scope"] == "blog" for x in C.get("/api/music", params={"q": "v071 쇼츠곡", "scope": "blog"}).json()["items"])
    # 같은 곡을 블로그에도 등록하면 각각 독립(상태·이력)
    b = C.post("/api/music", json={"title": "v071 쇼츠곡", "artist": "v071가수S", "scope": "blog"}).json()
    assert b["id"] != sid
    C.patch(f"/api/music/{sid}", json={"state": "published"})
    items = {x["id"]: x for x in C.get("/api/music", params={"q": "v071 쇼츠곡"}).json()["items"]}
    assert items[sid]["state"] == "published" and items[b["id"]]["state"] == "unused" and b["id"] in music.available_ids()
    # 질문지 곡 = 쇼츠 곡과 같은 이름이어도 블로그 곡으로만 예약
    assert music.find_or_add("v071 쇼츠곡", "v071가수S") == b["id"]
    # 블로그 사용 기록이 생긴 곡은 쇼츠로 옮기지 않음(이력 보존)
    assert C.post(f"/api/jobs/{jid}/music/assign", json={"part": 1, "music_id": b["id"]}).status_code == 200
    r = C.patch(f"/api/music/{b['id']}", json={"scope": "shorts"})
    assert r.status_code == 400 and db.q1("SELECT scope FROM music WHERE id=?", (b["id"],))["scope"] == "blog"


def test_bug05_questionnaire_plan_ignores_shorts_row():
    s = music.add("v071 질문지곡", "v071가수Q", scope="shorts")
    j = new_job()
    jid = j["id"]
    job = db.q1("SELECT * FROM jobs WHERE id=?", (jid,))
    sheet_cell = None
    from app.categories import get_category
    for sh in get_category(job["category_id"])["questions"]["sheets"]:
        for bl in sh["blocks"]:
            if bl.get("type") == "question" and ("추천곡" in (bl.get("question") or "") or "PICK" in (bl.get("question") or "")):
                sheet_cell = f"{sh['name']}!{bl['cell']}"
                break
        if sheet_cell:
            break
    if not sheet_cell:
        pytest.skip("이 카테고리 질문지에 추천곡 질문 없음")
    C.put(f"/api/jobs/{jid}/answers", json={"answers": {sheet_cell: "v071가수Q – v071 질문지곡"}})
    pl = music._plan(jid)
    assert pl["qplan"] and all(q["music_id"] != s["id"] for q in pl["qplan"])
    r = music.auto_assign(jid)
    used = {u["music_id"] for u in db.q("SELECT music_id FROM music_uses WHERE job_id=?", (jid,))}
    assert s["id"] not in used and r["questionnaire"]


# ───────────────────────── BUG-06 같은 초 안의 수동 ‘미사용’ → 새 예약
def test_bug06_same_second_unused_then_reserved_is_not_available(monkeypatch):
    monkeypatch.setattr(db, "now", lambda: "2026-12-01T10:00:00")           # 모든 기록이 같은 초
    m = music.add("v071 같은초곡", "v071가수T")
    j1, j2 = new_job(), new_job()
    assert C.post(f"/api/jobs/{j1['id']}/music/assign", json={"part": 1, "music_id": m["id"]}).status_code == 200
    assert m["id"] not in music.available_ids()
    C.patch(f"/api/music/{m['id']}", json={"state": "unused"})               # 사용자가 다시 쓸 수 있게
    assert m["id"] in music.available_ids()
    # 같은 초에 새 작업에 예약(의도한 재사용 — 허용)
    r = C.post(f"/api/jobs/{j2['id']}/music/assign", json={"part": 1, "music_id": m["id"], "allow_reuse": True})
    assert r.status_code == 200
    assert m["id"] not in music.available_ids()                              # 다른 작업에 또 자동 예약되지 않음
    row = next(x for x in C.get("/api/music", params={"q": "v071 같은초곡"}).json()["items"])
    assert row["state"] == "reserved"                                        # 목록에서도 ‘미사용’으로 남지 않음
    j3 = new_job()
    music.auto_assign(j3["id"])
    assert not db.q1("SELECT id FROM music_uses WHERE job_id=? AND music_id=?", (j3["id"], m["id"]))


# ───────────────────────── BUG-07 업그레이드 전 백업
def _v5_db(path: Path, music_rows: int = 2, jobs_rows: int = 0) -> None:
    c = sqlite3.connect(path)
    for part in (db.SCHEMA, db.SCHEMA_V4, db.SCHEMA_V5):
        c.executescript(part)
    for i in range(music_rows):
        c.execute("INSERT INTO music(title, norm_key, created_at, updated_at) VALUES(?,?,?,?)", (f"곡{i}", f"k{i}", "2026", "2026"))
    for i in range(jobs_rows):
        c.execute("INSERT INTO jobs(category_id, created_at, updated_at) VALUES('domestic_travel','2026','2026')")
    c.execute("PRAGMA user_version = 5")
    c.commit()
    c.close()


def test_bug07_backup_when_jobs_empty_but_user_data_and_restorable(tmp_path, monkeypatch):
    f = tmp_path / "old.db"
    _v5_db(f, music_rows=3, jobs_rows=0)
    c = sqlite3.connect(f)
    out = db._backup_before_upgrade(c, 5)
    c.close()
    assert out and Path(out).exists()                                        # 작업 0개여도 음악이 있으면 백업
    b = sqlite3.connect(out)
    assert b.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert b.execute("SELECT COUNT(*) FROM music").fetchone()[0] == 3 and b.execute("PRAGMA user_version").fetchone()[0] == 5
    b.close()
    # 복원 가능: 사본을 새 위치로 복사해 열면 같은 데이터
    restored = tmp_path / "restored.db"
    restored.write_bytes(Path(out).read_bytes())
    r = sqlite3.connect(restored)
    assert [x[0] for x in r.execute("SELECT title FROM music ORDER BY id")] == ["곡0", "곡1", "곡2"]
    r.close()
    # 빈 DB는 백업하지 않음
    e = sqlite3.connect(tmp_path / "empty.db")
    assert db._backup_before_upgrade(e, 0) is None
    e.close()
    # 사본 확인 실패 → BackupError(구조를 바꾸지 않음)
    calls = {"n": 0}
    real = db._user_tables

    def flaky(conn):
        calls["n"] += 1
        got = real(conn)
        return got if calls["n"] == 1 else {**got, "music": -1}
    monkeypatch.setattr(db, "_user_tables", flaky)
    c = sqlite3.connect(f)
    with pytest.raises(db.BackupError):
        db._backup_before_upgrade(c, 5)
    c.close()


def test_bug07_full_upgrade_keeps_data_and_rolls_back_on_failure(tmp_path, monkeypatch):
    old_con, old_info = db._con, dict(db.MIGRATION_INFO)
    try:
        f = tmp_path / "blog_lab.db"
        _v5_db(f, music_rows=2, jobs_rows=0)
        h0 = f.read_bytes()
        # 업그레이드 중간 실패 → 전부 되돌림(버전·표 그대로), 백업은 남음
        monkeypatch.setattr(db, "DB_PATH", f)
        monkeypatch.setattr(db, "_con", None)
        monkeypatch.setattr(db, "SCHEMA_V6", db.SCHEMA_V6 + "\nCREATE TABLE 잘못된 구문 (;\n")
        with pytest.raises(RuntimeError) as ei:
            db.con()
        assert "업데이트 전 사본" in str(ei.value)
        c = sqlite3.connect(f)
        assert c.execute("PRAGMA user_version").fetchone()[0] == 5
        assert c.execute("SELECT COUNT(*) FROM music").fetchone()[0] == 2
        assert not c.execute("SELECT name FROM sqlite_master WHERE name='materials'").fetchone()
        c.close()
        # 정상 업그레이드: 5 → 6, 데이터 보존, 업그레이드 전 사본(백업 API) 생성
        monkeypatch.undo()
        monkeypatch.setattr(db, "DB_PATH", f)
        monkeypatch.setattr(db, "_con", None)
        c = db.con()
        try:
            assert c.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
            assert c.execute("SELECT COUNT(*) FROM music").fetchone()[0] == 2
            assert db.MIGRATION_INFO["backup"] and Path(db.MIGRATION_INFO["backup"]).exists()
            cols = {r[1] for r in c.execute("PRAGMA table_info(music)")}
            assert {"scope", "manual_state", "manual_seq"} <= cols
        finally:
            c.close()
        assert h0  # 원본 바이트를 읽어 둔 것(복원 비교용)
    finally:
        monkeypatch.undo()
        db._con = old_con
        db.MIGRATION_INFO.clear()
        db.MIGRATION_INFO.update(old_info)


# ───────────────────────── BUG-08 프롬프트 버전 번호
def test_bug08_prompt_version_numbers_never_repeat_after_trim():
    it = studio.save_prompt("new", {"name": "v071 버전 테스트", "ctype": "common"})
    pid = it["id"]
    for i in range(35):
        it = studio.save_prompt(pid, {"text": f"내용 {i}"})
    vs = [v["v"] for v in it["versions"]]
    assert len(vs) == 30 and vs == list(range(6, 36)) and len(set(vs)) == 30
    it = studio.save_prompt(pid, {"text": "내용 34"})                        # 같은 내용 → 새 버전 없음
    assert [v["v"] for v in it["versions"]][-1] == 35
    it = studio.save_prompt(pid, {"text": "새 내용"})
    assert [v["v"] for v in it["versions"]][-2:] == [35, 36]


# ───────────────────────── BUG-09 직접 등록(링크 없음) ↔ 동기화 게시물
def test_bug09_manual_post_then_sync_candidates_and_confirmed_merge():
    j = new_job()
    jid = j["id"]
    _draft(jid, 1, VALID)
    r = C.post("/api/blog/missing", json={"title": "v071 강릉 당일치기 후기", "date": "2026-10-05", "category": "국내여행",
                                          "job_id": jid, "part": 1, "artist": "v071가수G", "song": "v071 강릉곡"}).json()
    manual = r["post"]
    assert manual["log_no"] == "" and manual["job_id"] == jid
    # 동기화가 같은 글을 실제 글 번호로 찾음 → 새 줄(아직 합치지 않음)
    real, created = blog.upsert_post("tester_71", "710000000401", title="v071 강릉 당일치기 후기", category_name="국내여행",
                                     date="2026-10-05T09:30", date_source="rss")
    assert created
    music.record_post_song(real, "v071가수G", "v071 강릉곡")
    decoy, _ = blog.upsert_post("tester_71", "710000000402", title="v071 전혀 다른 맛집", category_name="국내여행",
                                date="2026-10-05T12:00", date_source="rss")   # 날짜·카테고리만 같음
    cands = blog.merge_candidates(manual["id"])
    ids = [c["id"] for c in cands[0]["candidates"]]
    assert ids == [real["id"]] and decoy["id"] not in ids                   # 제목 근거 없는 글은 후보도 아님
    assert set(cands[0]["candidates"][0]["reasons"]) >= {"제목 같음", "게시일 같음"}
    assert db.q1("SELECT COUNT(*) n FROM blog_posts WHERE title='v071 강릉 당일치기 후기'")["n"] == 2   # 자동으로 합치지 않음
    # 확인 없이는 합치지 않음
    assert C.post("/api/blog/merge", json={"manual_id": manual["id"], "post_id": real["id"]}).status_code == 400
    m = C.post("/api/blog/merge", json={"manual_id": manual["id"], "post_id": real["id"], "confirm": True})
    assert m.status_code == 200, m.text
    merged = db.q1("SELECT * FROM blog_posts WHERE id=?", (manual["id"],))
    gone = db.q1("SELECT * FROM blog_posts WHERE id=?", (real["id"],))
    assert merged["log_no"] == "710000000401" and merged["job_id"] == jid and merged["part"] == 1   # 작업 연결 유지
    assert gone and gone["link_state"] == "merged" and gone["log_no"] == ""                       # 지우지 않고 ‘합쳐짐’
    song = db.q1("SELECT id FROM music WHERE title='v071 강릉곡'")
    act = db.q("SELECT * FROM music_uses WHERE music_id=? AND state='published'", (song["id"],))
    assert len(act) == 1 and act[0]["post_id"] == manual["id"]                                   # 중복 사용 기록 없음
    # 목록·보관함에는 한 줄, 다시 동기화해도 새 줄이 생기지 않음
    assert sum(1 for p in blog.list_posts() if p["title"] == "v071 강릉 당일치기 후기") == 1
    arc = [i for i in _arc() if i["kind"] == "external" and i["title"] == "v071 강릉 당일치기 후기"]
    assert not arc and next(i for i in _arc() if i.get("id") == jid)["posts"][0]["id"] == manual["id"]
    again, created = blog.upsert_post("tester_71", "710000000401", title="v071 강릉 당일치기 후기", date="2026-10-05T09:30", date_source="rss")
    assert not created and again["id"] == manual["id"]
    assert not blog.merge_candidates(manual["id"])


def test_bug09_merge_blocked_when_real_post_linked_elsewhere_and_url_dedupe():
    ja, jb = new_job(), new_job()
    _draft(ja["id"], 1, VALID)
    _draft(jb["id"], 1, VALID)
    man = C.post("/api/blog/missing", json={"title": "v071 다른작업 글", "date": "2026-10-06", "job_id": ja["id"], "part": 1}).json()["post"]
    real, _ = blog.upsert_post("tester_71", "710000000501", title="v071 다른작업 글", date="2026-10-06", date_source="rss")
    blog.link(real["id"], jb["id"], 1)
    c = blog.merge_candidates(man["id"])[0]["candidates"][0]
    assert c["blocked"]
    r = C.post("/api/blog/merge", json={"manual_id": man["id"], "post_id": real["id"], "confirm": True})
    assert r.status_code == 400 and db.q1("SELECT log_no FROM blog_posts WHERE id=?", (man["id"],))["log_no"] == ""
    # 글 번호 없이 주소만 남은 이전 기록 → 같은 게시물 주소로 다시 들어오면 그 줄을 쓴다
    with db.tx() as cx:
        rid = cx.execute("INSERT INTO blog_posts(blog_id, log_no, url, title, source, created_at, updated_at) VALUES('', '', ?, 'v071 주소만', 'manual', ?, ?)",
                         ("https://m.blog.naver.com/tester_71/710000000509", db.now(), db.now())).lastrowid
    row, created = blog.upsert_post("tester_71", "710000000509", title="v071 주소만")
    assert row["id"] == rid and not created and row["log_no"] == "710000000509"


# ───────────────────────── BUG-02 여러 편 글의 폴더 옮기기
def test_bug02_multi_part_needs_explicit_all_parts_confirmation(blogroot):
    root, _post = blogroot
    src = _pend(root)
    j = new_job()
    jid = j["id"]
    _draft(jid, 1, VALID)
    _draft(jid, 2, VALID)
    C.post(f"/api/jobs/{jid}/media/from-folder", json={"path": str(src)})
    _publish(jid, "2026-11-30")                                              # 링크 없이 게시 완료(게시 상태는 그대로 저장)
    assert C.get(f"/api/jobs/{jid}").json()["publish_status"] == "게시완료"
    pl = C.get(f"/api/jobs/{jid}/folder-plan").json()
    it = pl["items"][0]
    assert not pl["all_posted"] and not it["ok"] and any("1편, 2편 게시가 확인되지" in x for x in it["reasons"])
    assert not C.get(f"/api/jobs/{jid}/folder-plan", params={"parts": "1"}).json()["items"][0]["ok"]   # 한 편만 확인
    pv = C.get(f"/api/jobs/{jid}/folder-plan", params={"parts": "1,2"}).json()
    assert pv["all_posted"] and pv["items"][0]["ok"]
    # 없는 편 번호는 거부(아무것도 저장하지 않음)
    assert C.patch(f"/api/jobs/{jid}", json={"parts_posted": [1, 3]}).status_code == 400
    assert "parts_posted" not in _extra(jid)
    # 1편은 실제 게시물 연결, 2편은 사용자 확인 → 옮길 수 있음(링크 강제 없음)
    row, _ = blog.upsert_post("tester_71", "710000000601", title="v071 여러편 1편", date="2026-11-30", date_source="rss")
    blog.link(row["id"], jid, 1)
    assert not C.get(f"/api/jobs/{jid}/folder-plan").json()["items"][0]["ok"]
    C.patch(f"/api/jobs/{jid}", json={"parts_posted": [2]})
    fresh = C.get(f"/api/jobs/{jid}/folder-plan").json()["items"][0]
    assert fresh["ok"], fresh["reasons"]
    r = C.post("/api/folders/move", json={"confirm": True, "items": [{"src": fresh["src"], "dst": fresh["dst"], "sig": fresh["sig"],
                                                                      "files_sig": fresh["files_sig"]}]}).json()
    assert r["done"] == 1 and r["results"][0]["location"] == "dst"


# ───────────────────────── BUG-10 폴더 옮기기 보호
def test_bug10_folder_linked_to_other_job_needs_approval(blogroot):
    root, _post = blogroot
    src = _pend(root)
    a, b = new_job(), new_job()
    assert C.post(f"/api/jobs/{a['id']}/media/from-folder", json={"path": str(src)}).status_code == 200
    r = C.post(f"/api/jobs/{b['id']}/media/from-folder", json={"path": str(src)})
    assert r.status_code == 409 and r.json()["code"] == "folder_linked_other" and r.json()["job_id"] == a["id"]
    assert db.q1("SELECT COUNT(*) n FROM media WHERE job_id=?", (b["id"],))["n"] == 0          # 승인 전에는 사진도 등록하지 않음
    assert db.q1("SELECT job_id FROM folder_links WHERE path=?", (str(src),))["job_id"] == a["id"]
    r = C.post("/api/folders/link", json={"path": str(src), "job_id": b["id"]})
    assert r.status_code == 409 and db.q1("SELECT job_id FROM folder_links WHERE path=?", (str(src),))["job_id"] == a["id"]
    r = C.post(f"/api/jobs/{b['id']}/media/from-folder", json={"path": str(src), "relink": True})
    assert r.status_code == 200 and db.q1("SELECT job_id FROM folder_links WHERE path=?", (str(src),))["job_id"] == b["id"]


def test_bug10_files_changed_after_approval_needs_reconfirm_and_status_change_does_not(blogroot):
    root, _post = blogroot
    src = _pend(root)
    j = new_job()
    jid = j["id"]
    _draft(jid, 1, VALID)
    C.post(f"/api/jobs/{jid}/media/from-folder", json={"path": str(src)})
    seen = C.get(f"/api/jobs/{jid}/folder-plan", params={"date": "2026-11-30"}).json()["items"][0]   # 확인 창에서 승인한 계획
    assert seen["ok"] and seen["files_sig"]
    _publish(jid, "2026-11-30")                                              # 게시 상태 변화(파일은 그대로)
    fresh = C.get(f"/api/jobs/{jid}/folder-plan").json()["items"][0]
    assert fresh["files_sig"] == seen["files_sig"] and fresh["dst"] == seen["dst"]
    # 승인 뒤 파일이 바뀜 → 옮기지 않음(다시 확인 필요), 원래 위치 그대로
    (src / "추가된 사진.jpg").write_bytes(png_bytes((1, 1, 1)))
    h0 = tree_hash(root)
    r = C.post("/api/folders/move", json={"confirm": True, "items": [{"src": fresh["src"], "dst": fresh["dst"], "sig": fresh["sig"],
                                                                      "files_sig": seen["files_sig"]}]}).json()
    assert r["skipped"] == 1 and r["results"][0]["reason"] == "files_changed" and r["results"][0]["location"] == "src"
    assert tree_hash(root) == h0 and src.exists()
    # 바뀐 내용을 다시 확인(새 계획)한 뒤에는 옮길 수 있음
    again = C.get(f"/api/jobs/{jid}/folder-plan").json()["items"][0]
    before = folders.manifest(src)
    r = C.post("/api/folders/move", json={"confirm": True, "items": [{"src": again["src"], "dst": again["dst"], "sig": again["sig"],
                                                                      "files_sig": again["files_sig"]}]}).json()
    assert r["done"] == 1 and folders.manifest(Path(again["dst"])) == before and not src.exists()


def test_bug10_failure_reports_real_location_and_safe_retry(blogroot, monkeypatch):
    root, _post = blogroot
    src = _pend(root)
    j = new_job()
    jid = j["id"]
    _draft(jid, 1, VALID)
    C.post(f"/api/jobs/{jid}/media/from-folder", json={"path": str(src)})
    _publish(jid, "2026-11-30")
    it = C.get(f"/api/jobs/{jid}/folder-plan").json()["items"][0]
    before = folders.manifest(src)

    def locked(a, b):
        raise PermissionError(32, "다른 프로세스가 사용 중")
    monkeypatch.setattr(folders.os, "rename", locked)
    r = C.post("/api/folders/move", json={"confirm": True, "items": [{"src": it["src"], "dst": it["dst"], "sig": it["sig"], "files_sig": it["files_sig"]}]}).json()
    res = r["results"][0]
    assert r["failed"] == 1 and res["state"] == "failed" and res["location"] == "src"
    assert folders.manifest(src) == before and not Path(it["dst"]).exists()   # 복사·삭제 없음, 원본 그대로
    monkeypatch.undo()
    # 다시 시도: 지금 계획으로 다시(같은 요청을 그대로 재사용하지 않음) → 성공
    it2 = C.get(f"/api/jobs/{jid}/folder-plan").json()["items"][0]
    r = C.post("/api/folders/move", json={"confirm": True, "items": [{"src": it2["src"], "dst": it2["dst"], "sig": it2["sig"], "files_sig": it2["files_sig"]}]}).json()
    assert r["done"] == 1 and r["results"][0]["location"] == "dst" and folders.manifest(Path(it2["dst"])) == before
    # 같은 승인으로 두 번째 요청 → 건너뜀(이미 옮김), 대상 폴더 그대로
    r = C.post("/api/folders/move", json={"confirm": True, "items": [{"src": it2["src"], "dst": it2["dst"], "sig": it2["sig"], "files_sig": it2["files_sig"]}]}).json()
    assert r["skipped"] == 1 and Path(it2["dst"]).exists()


def test_bug10_screen_keeps_deselection_and_compares_approved_plan():
    """화면 코드 구조 확인(브라우저 검수는 별도): 계획을 다시 받아도 사용자가 끈 선택 유지, 승인한 파일 확인값으로 비교."""
    src = (Path(__file__).resolve().parents[1] / "web" / "js" / "views" / "publish_folder.js").read_text(encoding="utf-8")
    assert "userOff" in src and "userOn" in src and "!userOff.has(it.src)" in src
    assert "files_sig: seen.files_sig" in src and "f.files_sig !== seen.files_sig" in src
    assert "WHERE[x.location]" in src and "retryMove" in src
    assert "(원래 위치에 그대로 있습니다. 블로그 폴더 화면에서 다시 시도할 수 있습니다.)" not in src   # v0.7.0의 결과와 무관한 고정 문구 없음


# ───────────────────────── 회귀 6건 분석: Codex 중복 실행 방지(결정적 모의 테스트 — 시간 경쟁에 기대지 않음)
from test_backend import _codex_job, _wait_codex, _wait_pid, codex  # noqa: E402,F401

_START = {"which": "new", "model": "model-top", "effort": "medium"}


def _own_songs(n, tag):
    """v0.7.2: 이 테스트가 쓸 미사용 블로그 곡을 직접 등록(공유 테스트 DB의 곡이 앞 테스트에서 다 쓰이면 ‘추천곡 부족’ 409가 나는 순서 의존 제거)"""
    for i in range(n):
        assert C.post("/api/music", json={"title": f"{tag} 곡{i}", "artist": f"{tag} 가수{i}", "scope": "blog"}).status_code == 200


def _runs_dirs(jid):
    wd = Path(C.get(f"/api/jobs/{jid}").json()["work_dir"]) / "회차"
    return sorted(p.name for p in wd.iterdir()) if wd.exists() else []


def test_dup_start_rejected_while_running_then_next_job_runs_after_cancel(codex):
    """‘hang’ 모의 실행이 확실히 살아 있는 동안(PID 확인 뒤) 같은 작업·다른 작업·동시 요청 묶음은 모두 409, 진단 기록 남김.
    취소로 종료가 확인되면 잠금이 풀려 다음 작업이 정상 실행된다."""
    import concurrent.futures as cf
    import json as _json
    from app import codex_runner
    from app.config import DATA
    log = DATA / "logs" / "codex_start_409.jsonl"
    log.unlink(missing_ok=True)
    codex.setenv("MOCK_CODEX_MODE", "hang")
    _own_songs(3, "v071중복")
    a, b = _codex_job()["id"], _codex_job()["id"]
    assert C.post(f"/api/jobs/{a}/codex/start", json=_START).status_code == 200
    try:
        _wait_pid(a)
        assert C.get(f"/api/jobs/{a}/codex").json()["run"]["state"] in codex_runner.ACTIVE   # 첫 실행이 아직 진행 중임을 먼저 확인
        same = C.post(f"/api/jobs/{a}/codex/start", json=_START)
        other = C.post(f"/api/jobs/{b}/codex/start", json=_START)
        assert same.status_code == 409 and other.status_code == 409                       # 동시 1개(작업이 달라도)
        with cf.ThreadPoolExecutor(6) as ex:                                                # 동시에 몰린 요청
            codes = list(ex.map(lambda jid: C.post(f"/api/jobs/{jid}/codex/start", json=_START).status_code, [a, b, a, b, a, b]))
        assert codes == [409] * 6
        assert len(_runs_dirs(a)) == 1 and _runs_dirs(b) == []                            # 실행·회차는 하나뿐
        recs = [_json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
        assert len(recs) == 8 and all(str(a) in r["busy_runs"] for r in recs)            # 거부마다 진단 기록(원인: 실행 중인 a)
    finally:
        c = C.post(f"/api/jobs/{a}/codex/cancel").json()
        assert c["kill_confirmed"] is True
    assert _wait_codex(a)["run"]["state"] == "cancelled" and not codex_runner.is_running()
    codex.setenv("MOCK_CODEX_MODE", "ok")
    assert C.post(f"/api/jobs/{b}/codex/start", json=_START).status_code == 200           # 잠금 해제 → 다음 작업 정상
    assert _wait_codex(b)["run"]["state"] == "done"


def test_failed_run_releases_lock_and_quick_finish_is_not_a_duplicate(codex):
    """실패로 끝난 실행 뒤에도 다음 실행은 정상. 첫 실행이 이미 끝난 뒤의 두 번째 시작(200)은 ‘중복 실행’이 아니라 순서대로 한 실행이다
    — 두 번째 요청 전에 모의 실행이 끝났는지, 실제로 중복 방지가 실패했는지를 실행 상태로 구분한다."""
    from app import codex_runner
    codex.setenv("MOCK_CODEX_MODE", "limit")
    _own_songs(4, "v071순서")
    jid = _codex_job()["id"]
    r0 = C.post(f"/api/jobs/{jid}/codex/start", json=_START)
    assert r0.status_code == 200, r0.text
    assert _wait_codex(jid)["run"]["state"] == "failed" and not codex_runner.is_running()
    codex.setenv("MOCK_CODEX_MODE", "ok")
    r1 = C.post(f"/api/jobs/{jid}/codex/start", json=_START)
    assert r1.status_code == 200, r1.text
    first = _wait_codex(jid)["run"]
    assert first["state"] == "done" and not codex_runner.is_running()                       # 끝난 상태
    r = C.post(f"/api/jobs/{jid}/codex/start", json=_START)
    assert r.status_code == 200, r.text                                                     # 끝난 뒤 시작은 허용(중복 아님)
    second = _wait_codex(jid)["run"]
    assert second["state"] == "done" and second["run"] != first["run"]
    assert len(_runs_dirs(jid)) == 3                                                        # 실패 1 + 완료 2, 겹친 실행 없음
