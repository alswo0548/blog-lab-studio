"""v0.6.1 회귀 테스트 — 독립 검수에서 찾은 결함 01~07.

각 테스트는 v0.6.0 코드에서는 실패하고 v0.6.1에서 통과해야 한다(결함 재현 → 수정 확인).
네트워크·실제 Codex·실제 OneDrive 폴더를 쓰지 않는다: Codex는 모의 CLI, 블로그 폴더는 임시 폴더(blogroot).
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from test_backend import C, ROOT, _wait_codex, codex, new_job  # noqa: F401
from test_v060 import _create, _rev_job, add_draft, blogroot, png_bytes  # noqa: F401

from app import blog, cleanup, codex_runner, db, folders, music, publish, revise
from app.main import _save_result_image, _save_thumbnail


@pytest.fixture(autouse=True)
def _clean_posts():
    """테스트끼리 같은 DB를 쓰므로, 이 파일에서 만든 게시물·연결을 매번 정리(다른 테스트의 제목 매칭에 섞이지 않게)"""
    yield
    with db.tx() as c:
        c.execute("DELETE FROM music_uses WHERE post_id IN (SELECT id FROM blog_posts WHERE blog_id='tester_61')")
        c.execute("DELETE FROM blog_posts WHERE blog_id='tester_61'")
        c.execute("UPDATE blog_posts SET job_id=NULL, part=NULL, link_state='', folder_path='', url='https://blog.naver.com/tester_03/'||log_no"
                  " WHERE blog_id='tester_03'")


def _ready_rev(jid: int, targets: list[dict]) -> tuple[dict, dict]:
    rv = _create(jid, targets).json()
    st = C.post(f"/api/jobs/{jid}/codex/start", json={"which": "current"})
    assert st.status_code == 200, st.text                     # v0.7.1: 실패 때 원인(409 사유 등)이 보이게 메시지만 추가
    run = _wait_codex(jid)["run"]
    assert run["state"] == "review", run
    rev = C.get(f"/api/jobs/{jid}/revisions").json()[0]
    return rv, {it["type"]: it["id"] for it in rev["items"]}


def _latest_thumb(jid: int, part: int = 1) -> dict:
    return db.q1("SELECT * FROM thumbnails WHERE job_id=? AND part=? ORDER BY id DESC LIMIT 1", (jid, part))


def _img_path(img_id: int) -> str:
    return db.q1("SELECT path FROM result_files WHERE id=?", (img_id,))["path"]


# ───────────────────────── 01 썸네일·이미지 수정 충돌
def test_01_stale_thumbnail_and_image_are_not_applied(codex):
    j, img = _rev_job()
    jid = j["id"]
    rv, ids = _ready_rev(jid, [{"type": "thumbnail", "part": 1}, {"type": "image", "id": img["id"]}])
    # 요청 뒤 사용자가 썸네일을 새로 저장, 이미지 파일 내용도 직접 바꿈
    user_t = _save_thumbnail(jid, 1, png_bytes((1, 2, 3)), ".png", "user")
    n_thumbs = db.q1("SELECT COUNT(*) n FROM thumbnails WHERE job_id=?", (jid,))["n"]
    p = Path(_img_path(img["id"]))
    p.write_bytes(png_bytes((7, 7, 7)))
    a = C.post(f"/api/jobs/{jid}/revisions/{rv['id']}/approve", json={"approve": [ids["thumbnail"], ids["image"]]}).json()
    assert not a["applied"] and len(a["conflict"]) == 2
    assert db.q1("SELECT COUNT(*) n FROM thumbnails WHERE job_id=?", (jid,))["n"] == n_thumbs   # 오래된 후보로 덮지 않음
    assert _latest_thumb(jid)["id"] == user_t["id"]                                             # 최신 썸네일 보호
    assert _img_path(img["id"]) == str(p) and p.read_bytes() == png_bytes((7, 7, 7))            # 최신 이미지 보호


def test_01_restore_protects_later_changes_and_only_one_operation(codex):
    j, img = _rev_job()
    jid = j["id"]
    rv, ids = _ready_rev(jid, [{"type": "thumbnail", "part": 1}, {"type": "image", "id": img["id"]}])
    # 동시에 반영·되돌리기는 하나만
    revise._op_lock.acquire()
    try:
        r = C.post(f"/api/jobs/{jid}/revisions/{rv['id']}/approve", json={"approve": [ids["image"]]})
        assert r.status_code == 400 and "진행 중" in r.json()["detail"]
    finally:
        revise._op_lock.release()
    a = C.post(f"/api/jobs/{jid}/revisions/{rv['id']}/approve", json={"approve": [ids["thumbnail"], ids["image"]]}).json()
    assert len(a["applied"]) == 2 and not a["conflict"]
    applied_img = Path(_img_path(img["id"]))
    # 반영 뒤 사용자가 다시 바꿈 → 되돌리기가 그 변경을 지우지 않는다
    applied_img.write_bytes(png_bytes((5, 5, 5)))
    user_t = _save_thumbnail(jid, 1, png_bytes((4, 4, 4)), ".png", "user")
    r1 = C.post(f"/api/jobs/{jid}/revisions/{rv['id']}/restore", json={"item": ids["image"]})
    r2 = C.post(f"/api/jobs/{jid}/revisions/{rv['id']}/restore", json={"item": ids["thumbnail"]})
    assert r1.status_code == 400 and r2.status_code == 400
    assert _img_path(img["id"]) == str(applied_img) and applied_img.read_bytes() == png_bytes((5, 5, 5))
    assert _latest_thumb(jid)["id"] == user_t["id"]


# ───────────────────────── 02 저장 상태가 이미지 변경을 감지
def test_02_save_signature_detects_image_approve_and_restore(codex):
    j, img = _rev_job()
    jid = j["id"]
    add_draft(jid, 2, "[테스트] 2편 제목\n\n2편 본문.\n\n[사진: 생성 지도.png]")   # 최종 저장에 이미지가 들어가도록 원고에서 사용
    rv, ids = _ready_rev(jid, [{"type": "image", "id": img["id"]}])
    s1 = C.post(f"/api/jobs/{jid}/save-files", json={"photos": False}).json()
    assert s1["files"]
    job = lambda: db.q1("SELECT * FROM jobs WHERE id=?", (jid,))  # noqa: E731
    assert cleanup.saved_state(job())["saved"]
    assert C.post(f"/api/jobs/{jid}/save-files", json={"photos": False}).json().get("unchanged")
    # 이미지 수정 승인(기록 id·개수는 그대로, 파일만 바뀜) → 저장 필요
    C.post(f"/api/jobs/{jid}/revisions/{rv['id']}/approve", json={"approve": [ids["image"]]})
    st = cleanup.saved_state(job())
    assert not st["saved"] and st["changed"]
    s2 = C.post(f"/api/jobs/{jid}/save-files", json={"photos": False}).json()
    assert not s2.get("unchanged") and any("이미지" in f for f in s2["files"])     # 실제 최신 이미지가 다시 저장됨
    saved_img = next(Path(media_base(jid)) / f for f in s2["files"] if "이미지" in f)
    assert saved_img.read_bytes() == Path(_img_path(img["id"])).read_bytes()
    assert cleanup.saved_state(job())["saved"]
    # 되돌리기 → 다시 저장 필요
    C.post(f"/api/jobs/{jid}/revisions/{rv['id']}/restore", json={"item": ids["image"]})
    assert not cleanup.saved_state(job())["saved"]


def media_base(jid: int) -> Path:
    from app.media import results_dir
    return results_dir(jid)


def test_02_legacy_saved_signature_compatible():
    j = new_job()
    add_draft(j["id"], 1, "본문\n\n[사진: 지도.png]")
    _save_result_image(j["id"], 1, png_bytes(), "지도.png", "test")
    sig = cleanup.save_signature(j["id"])
    assert "images_v" in sig
    legacy = {k: v for k, v in sig.items() if k != "images_v"}    # v0.6.0이 남긴 저장 기록
    assert cleanup.sig_equal(legacy, sig)                          # 업데이트만으로 ‘저장 필요’가 되지 않음
    assert not cleanup.sig_equal({**sig, "images_v": "다른값"}, sig)
    assert not cleanup.sig_equal(None, sig)


# ───────────────────────── 03 필요한 편 번호
def _post(log: str, title: str, date: str = "2026-11-20", src: str = "manual") -> dict:
    row, _ = blog.upsert_post("tester_61", log, title=title, category_name="국내여행", date=date, date_source=src, source="manual")
    return row


def test_03_link_rejects_invalid_part_and_status_follows_required_parts():
    j = new_job()
    jid = j["id"]
    add_draft(jid, 1, "[국내여행] 두 편 글 1편\n본문")
    add_draft(jid, 2, "[국내여행] 두 편 글 2편\n본문")
    assert blog.required_parts(jid)["parts"] == [1, 2]
    p1, p2, p3 = _post("610000000001", "두 편 글 1편"), _post("610000000002", "두 편 글 2편"), _post("610000000003", "엉뚱한 글")
    for bad in (98, 99, 3, 0, -1):
        with pytest.raises(blog.BlogError):
            blog.link(p3["id"], jid, bad)
    assert db.q1("SELECT job_id FROM blog_posts WHERE id=?", (p3["id"],))["job_id"] is None
    blog.link(p1["id"], jid, 1)
    st = lambda: db.q1("SELECT publish_status FROM jobs WHERE id=?", (jid,))["publish_status"]  # noqa: E731
    assert st() != "게시완료"                                      # 2편이 아직 없음
    blog.link(p2["id"], jid, 2)
    assert st() == "게시완료" and blog.publish_coverage(jid)["complete"]
    blog.link(p2["id"], None)                                       # 연결 해제 → 자동으로 바꾼 게시 상태도 되돌림
    assert st() == "미게시"
    # 사용자가 직접 게시 완료로 바꾼 작업은 연결 해제로 되돌리지 않음
    C.patch(f"/api/jobs/{jid}", json={"publish_status": "게시완료", "confirm": True})
    blog.link(p1["id"], None)
    assert st() == "게시완료"


def test_03_folder_move_requires_every_part(blogroot):
    root, post = blogroot
    j = new_job()
    jid = j["id"]
    add_draft(jid, 1, "[국내여행] 대관령목장 나들이 1박 2일\n본문")
    add_draft(jid, 2, "[국내여행] 대관령목장 나들이 2편\n본문")
    src = root / "003_업로드예정" / "국내여행" / "대관령목장"
    folders.link(str(src), jid)
    blog.link(post["id"], jid, 1)
    # 이전 버전 데이터처럼 잘못된 편 번호(99)로 연결된 게시물이 있어도 ‘2편’으로 세지 않는다
    bad = _post("610000000099", "대관령목장 2편(잘못 연결)", "2026-11-28")
    with db.tx() as c:
        c.execute("UPDATE blog_posts SET job_id=?, part=99 WHERE id=?", (jid, bad["id"]))
    p = folders.plan_item(str(src))
    assert not p["ok"]
    assert any("2편" in r and "확인되지 않았" in r for r in p["reasons"])
    assert any("작업에 없는 편 번호" in r for r in p["reasons"])
    with db.tx() as c:
        c.execute("UPDATE blog_posts SET job_id=NULL, part=NULL WHERE id=?", (bad["id"],))
    # 2편 게시일이 ‘몇 시간 전’ 같은 대략값이면 확인 필요
    p2 = _post("610000000002", "대관령목장 2편", "2026-11-28T10:00", "relative")
    blog.link(p2["id"], jid, 2)
    p = folders.plan_item(str(src))
    assert not p["ok"] and any("상대 표시" in r for r in p["reasons"])
    blog.upsert_post("tester_61", "610000000002", date="2026-11-28", date_source="manual", source="manual")
    p = folders.plan_item(str(src))
    assert p["ok"], p["reasons"]


# ───────────────────────── 04 블로그 폴더로 최신 결과만
def test_04_export_copies_only_latest_results(blogroot):
    root, post = blogroot
    j = new_job()
    jid = j["id"]
    add_draft(jid, 1, "[국내여행] 옛 원고 v1\n\n[사진: 지도.png]")
    _save_result_image(jid, 1, png_bytes(), "지도.png", "test")
    assert C.post(f"/api/jobs/{jid}/save-files", json={"photos": False}).json()["files"]   # 이전 저장본(저장_시각)
    add_draft(jid, 1, "[국내여행] 새 원고 v2\n\n[사진: 지도.png]")
    cand = media_base(jid) / "_수정후보" / "r1" / "후보.png"
    cand.parent.mkdir(parents=True, exist_ok=True)
    cand.write_bytes(png_bytes((9, 9, 9)))                                                  # 승인 전 후보
    src = root / "003_업로드예정" / "국내여행" / "대관령목장"
    lk = folders.link(str(src), jid)
    before = folders.manifest(src)
    rep = folders.export_results(lk["id"])
    assert not rep["failed"]
    out = src / folders.RESULT_SUB
    files = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    assert {"1편/원고.txt", "1편/게시용원고.txt", "1편/이미지/지도.png", "1편/사진_삽입순서.txt", "1편/검수결과.txt"} <= files
    assert (out / "1편" / "원고.txt").read_text(encoding="utf-8").startswith("[국내여행] 새 원고 v2")
    assert not any("저장_" in f or "_수정후보" in f or "후보.png" in f for f in files)   # 이전 저장본·후보 제외
    assert len(files) == len(rep["copied"])                                               # 중복 없음
    # 원래 폴더의 사진은 그대로(지우거나 덮지 않음)
    assert {k: v for k, v in folders.manifest(src).items() if not k.startswith(folders.RESULT_SUB)} == before
    # 선택: 이전 기록은 검토용 폴더에 따로 — 최신 결과는 같은 파일이라 건너뜀
    rep2 = folders.export_results(lk["id"], history=True)
    files2 = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    hist = [f for f in files2 if f.startswith(folders.HISTORY_SUB + "/")]
    assert hist and any("저장_" in f for f in hist) and not any("_수정후보" in f for f in files2)
    assert set(rep2["skipped"]) >= {"1편/원고.txt", "1편/이미지/지도.png"} and not rep2["renamed"]


# ───────────────────────── 05 폴더 옮기기 기록·복구
def test_05_db_failure_rolls_back_or_marks_recovery(blogroot, monkeypatch):
    root, post = blogroot
    src = root / "003_업로드예정" / "국내여행" / "대관령목장"
    before = folders.manifest(src)
    plan = folders.plan_item(str(src))
    assert plan["ok"] and plan["sig"]

    def boom(*a, **k):
        raise RuntimeError("DB 잠김(테스트)")
    monkeypatch.setattr(folders, "_finish_move", boom)
    r = folders.move([plan])
    res = r["results"][0]
    assert r["failed"] == 1 and "되돌렸습니다" in res["message"]
    assert src.exists() and folders.manifest(src) == before and not Path(plan["dst"]).exists()
    assert db.q1("SELECT state FROM folder_log WHERE id=?", (res["log_id"],))["state"] == "rolled_back"
    # 되돌리기마저 실패 → ‘복구 필요’ + 실제 위치
    real = folders._rename_checked
    calls = {"n": 0}

    def second_fails(a, b):
        calls["n"] += 1
        return real(a, b) if calls["n"] == 1 else (False, "잠김(테스트)")
    monkeypatch.setattr(folders, "_rename_checked", second_fails)
    r = folders.move([folders.plan_item(str(src))])
    res = r["results"][0]
    assert res["state"] == "needs_recovery" and plan["dst"] in res["message"]
    lg = db.q1("SELECT state, message FROM folder_log WHERE id=?", (res["log_id"],))
    assert lg["state"] == "needs_recovery" and plan["dst"] in lg["message"]
    assert Path(plan["dst"]).exists() and folders.manifest(Path(plan["dst"])) == before   # 파일은 잃지 않음


def test_05_crash_recovery_finishes_or_reports(blogroot):
    root, post = blogroot
    j = new_job()
    src = root / "003_업로드예정" / "국내여행" / "대관령목장"
    with db.tx() as c:
        c.execute("INSERT INTO media(job_id, original_name, stored_name, kind, src_path, created_at) VALUES(?,?,?,?,?,?)",
                  (j["id"], "IMG_0.jpg", "", "image", str(src / "IMG_0.jpg"), db.now()))
    plan = folders.plan_item(str(src))
    dst = Path(plan["dst"])
    # 이름 바꾸기 직후 프로그램이 꺼진 상황: 기록은 ‘진행 중’, 폴더는 대상 위치
    lg = folders._log("move", str(src), str(dst), plan["files"], plan["bytes"], "pending", "옮기는 중",
                      job_id=None, detail={"post_ids": [post["id"]]})
    dst.parent.mkdir(parents=True, exist_ok=True)
    os.rename(src, dst)
    # 원래 위치에만 있는 기록(옮기기 전 종료)
    other = root / "003_업로드예정" / "맛집" / "모르는 가게"
    lg2 = folders._log("move", str(other), str(root / "000_업로드된블로그글" / "x"), 1, 1, "moved", "옮기는 중")
    # 두 위치 모두 없음
    lg3 = folders._log("move", str(root / "없음1"), str(root / "없음2"), 0, 0, "pending", "옮기는 중")
    folders.recover_pending()
    s = lambda i: db.q1("SELECT state, message FROM folder_log WHERE id=?", (i,))  # noqa: E731
    assert s(lg)["state"] == "done" and str(dst) in s(lg)["message"]
    assert db.q1("SELECT src_path FROM media WHERE job_id=?", (j["id"],))["src_path"] == str(dst / "IMG_0.jpg")
    assert db.q1("SELECT folder_path FROM blog_posts WHERE id=?", (post["id"],))["folder_path"] == str(dst)
    assert s(lg2)["state"] == "failed" and other.exists()
    assert s(lg3)["state"] == "needs_recovery"
    # 완료로 바뀐 기록은 되돌리기 가능
    assert C.post(f"/api/folders/undo/{lg}").json()["undone"] and src.exists()


def test_05_changed_after_approval_running_job_and_outside_root(blogroot, monkeypatch, tmp_path):
    root, post = blogroot
    src = root / "003_업로드예정" / "국내여행" / "대관령목장"
    plan = folders.plan_item(str(src))
    (src / "나중에 추가.jpg").write_bytes(b"new")                 # 승인 뒤 폴더 내용 변경
    r = folders.move([plan])
    assert r["skipped"] == 1 and "바뀌었습니다" in r["results"][0]["message"] and src.exists()
    nosig = {k: v for k, v in folders.plan_item(str(src)).items() if k != "sig"}
    assert folders.move([nosig])["skipped"] == 1                   # 확인값 없는 요청은 옮기지 않음
    # 승인 뒤 게시물 연결 정보(주소)가 바뀌어도 건너뜀
    plan = folders.plan_item(str(src))
    with db.tx() as c:
        c.execute("UPDATE blog_posts SET url=? WHERE id=?", ("https://blog.naver.com/tester_03/300000000009", post["id"]))
    assert folders.move([plan])["skipped"] == 1 and src.exists()
    # 실행 중인 AI 작업이 이 폴더의 사진을 쓰면 옮기지 않음
    j = new_job()
    with db.tx() as c:
        c.execute("INSERT INTO media(job_id, original_name, stored_name, kind, src_path, created_at) VALUES(?,?,?,?,?,?)",
                  (j["id"], "IMG_1.jpg", "", "image", str(src / "IMG_1.jpg"), db.now()))
    monkeypatch.setitem(codex_runner._runs, j["id"], {"state": "running"})
    p = folders.plan_item(str(src))
    assert not p["ok"] and any("실행 중" in x for x in p["reasons"])
    monkeypatch.delitem(codex_runner._runs, j["id"])
    # 설정된 블로그 폴더 밖으로는 옮기지 않음
    fresh = folders.plan_item(str(src))
    out = folders._move_one(dict(fresh, dst=str(tmp_path / "밖" / "대관령목장")))
    assert out["state"] == "skipped" and src.exists() and not (tmp_path / "밖").exists()


# ───────────────────────── 06 음악 게시 확인
def test_06_unverified_song_is_not_published_until_confirmed():
    j = new_job()
    jid = j["id"]
    add_draft(jid, 1, "[국내여행] 음악 확인 글\n본문\n🎧 오늘의 아래 PICK\n테스트가수61 – 확인곡61")
    music.mark_produced(jid)
    u = db.q1("SELECT * FROM music_uses WHERE job_id=?", (jid,))
    assert u["state"] == "produced"
    p = _post("610000000010", "[국내여행] 음악 확인 글")             # 게시물 안의 곡은 아직 확인 못 함
    blog.link(p["id"], jid, 1)
    u = db.q1("SELECT * FROM music_uses WHERE id=?", (u["id"],))
    assert u["state"] == "produced" and u["verify"] == "pending" and u["post_id"] == p["id"]   # 자동 게시 완료 아님
    m = next(x for x in music.list_music()["items"] if x["title"] == "확인곡61")
    assert m["use_count"] == 0 and m["pending"] and "곡 확인 필요" in m["state_label"]
    assert m["id"] not in music.available_ids()                    # 중복 추천 방지는 그대로
    assert C.post(f"/api/music/uses/{u['id']}/confirm").status_code == 200
    u = db.q1("SELECT * FROM music_uses WHERE id=?", (u["id"],))
    assert u["state"] == "published" and u["verify"] == "user"
    assert C.post(f"/api/music/uses/{u['id']}/confirm").status_code == 400


def test_06_post_verified_song_and_unlink_relink():
    j = new_job()
    jid = j["id"]
    add_draft(jid, 1, "[국내여행] 음악 연결 글\n본문\n🎧 오늘의 아래 PICK\n테스트가수62 – 확인곡62")
    music.mark_produced(jid)
    p = _post("610000000011", "[국내여행] 음악 연결 글")
    blog.link(p["id"], jid, 1)
    post = db.q1("SELECT * FROM blog_posts WHERE id=?", (p["id"],))
    music.record_post_song(post, "테스트가수62", "확인곡62")          # 실제 게시물에서 곡 확인
    ju = db.q1("SELECT * FROM music_uses WHERE job_id=?", (jid,))
    assert ju["state"] == "published" and ju["verify"] == "post"
    pub = lambda: db.q("SELECT * FROM music_uses WHERE post_id=? AND state='published'", (p["id"],))  # noqa: E731
    assert len(pub()) == 1
    # 연결 해제: 작업 기록은 원고 제작 완료로, 게시물에서 확인한 곡 기록은 게시물 쪽에 남음
    blog.link(p["id"], None)
    ju = db.q1("SELECT * FROM music_uses WHERE id=?", (ju["id"],))
    assert ju["state"] == "produced" and ju["post_id"] is None
    rest = pub()
    assert len(rest) == 1 and rest[0]["job_id"] is None and rest[0]["verify"] == "post"
    # 다시 연결: 하나로 합쳐짐(중복 게시 기록 없음)
    blog.link(p["id"], jid, 1)
    rest = pub()
    assert len(rest) == 1 and rest[0]["id"] == ju["id"] and rest[0]["verify"] == "post"
    m = next(x for x in music.list_music()["items"] if x["title"] == "확인곡62")
    assert m["use_count"] == 1


# ───────────────────────── 07 게시용 원고
MD7 = """[국내여행] 특수문자 확인 글
본문 **강조** 와 *기울임* 😀
[사진: IMG_*_01.jpg]
[사진: my__photo__1.jpg]
[사진: a*b*c.jpg]
[YouTube에서 듣기](https://ex.com/watch?v=a_b__c__d*e*)
맨 주소 https://ex.com/x*y*z_1__2__ 끝
계산 2**3 과 `code**x`

#해시태그 #두번째"""


def test_07_publish_keeps_filenames_links_and_code():
    t = publish.to_plain(MD7)
    for line in ("[사진: IMG_*_01.jpg]", "[사진: my__photo__1.jpg]", "[사진: a*b*c.jpg]"):
        assert line in t                                               # 사진 파일명 한 글자도 안 바뀜
    assert "YouTube에서 듣기\nhttps://ex.com/watch?v=a_b__c__d*e*" in t
    assert "https://ex.com/x*y*z_1__2__ 끝" in t
    assert "2**3" in t and "code**x" in t                             # 의미 있는 기호·코드 유지
    assert "본문 강조 와 기울임 😀" in t and "#해시태그 #두번째" in t and "\n\n" in t
    h = publish.to_html(MD7)
    assert "[사진: IMG_*_01.jpg]" in h and 'href="https://ex.com/watch?v=a_b__c__d*e*"' in h
    c = publish.convert(MD7)
    assert [b["text"] for b in c["blocks"] if b["kind"] == "media"] == ["[사진: IMG_*_01.jpg]", "[사진: my__photo__1.jpg]", "[사진: a*b*c.jpg]"]
    assert "[사진:" not in publish.to_plain(MD7, media=False)


def test_07_result_screen_opens_publish_tab_first():
    s = (ROOT / "web" / "js" / "views" / "job_result.js").read_text(encoding="utf-8")
    assert "let tab = job.drafts.some(d => d.version) ? 'publish' : 'manuscript';" in s
    assert s.index("['publish', '게시용 원고']") < s.index("['manuscript', '원고 편집·검수']")
