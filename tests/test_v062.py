"""v0.6.2 회귀 테스트 — v0.6.1 독립 재검수에서 찾은 결함 3가지.

01 블로그 폴더 결과 저장 반복 시 같은 내용 사본(‘원고 (3).txt’ 등) 생성
02 AI 실행 중인 작업의 폴더도 되돌리기(undo)로 옮겨짐 · 되돌리기 중단·실패 기록
03 이전 버전(이미지 요약 없음) 저장 기록이 이미지 변경을 놓침

실제 OneDrive·실제 Codex를 쓰지 않는다(임시 폴더 blogroot, 모의 Codex CLI). test_backend·test_v060·test_v061과 같은 임시 데이터.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from test_backend import C, _wait_codex, codex, new_job  # noqa: F401
from test_v060 import _create, _rev_job, add_draft, blogroot, png_bytes  # noqa: F401

from app import cleanup, codex_runner, db, folders
from app.main import _save_result_image, _save_thumbnail
from app.media import results_dir


@pytest.fixture(autouse=True)
def _reset_blog_post():
    yield
    with db.tx() as c:
        c.execute("UPDATE blog_posts SET job_id=NULL, part=NULL, link_state='', folder_path='', url='https://blog.naver.com/tester_03/'||log_no"
                  " WHERE blog_id='tester_03'")


def _files(out: Path) -> dict[str, bytes]:
    return {p.relative_to(out).as_posix(): p.read_bytes() for p in out.rglob("*") if p.is_file()}


def _family(files: dict[str, bytes], rel: str) -> list[str]:
    stem, suf = rel.rsplit(".", 1)
    return sorted(k for k in files if k == rel or (k.startswith(stem + " (") and k.endswith(")." + suf)))


# ───────────────────────── 01 반복 저장 중복 방지
def test_01_export_edit_reexport_and_repeat_makes_no_duplicate(blogroot):
    root, post = blogroot
    j = new_job()
    jid = j["id"]
    add_draft(jid, 1, "[국내여행] 첫 원고\n\n[사진: 지도.png]")
    img = _save_result_image(jid, 1, png_bytes((10, 10, 10)), "지도.png", "test")
    _save_thumbnail(jid, 1, png_bytes((0, 0, 200)), ".png", "test")
    src = root / "003_업로드예정" / "국내여행" / "대관령목장"
    photos_before = {k: v for k, v in folders.manifest(src).items()}
    lk = folders.link(str(src), jid)
    out = src / folders.RESULT_SUB
    r1 = folders.export_results(lk["id"])
    assert r1["copied"] and not r1["renamed"]
    # 원고 수정 → 다시 저장: 원고·게시용 원고는 새 이름 하나씩
    add_draft(jid, 1, "[국내여행] 고친 원고\n\n[사진: 지도.png]")
    r2 = folders.export_results(lk["id"])
    assert {"1편/원고.txt", "1편/게시용원고.txt"} <= set(r2["copied"])
    # 변경 없이 다시 저장: 아무것도 새로 만들지 않음(‘원고 (3).txt’가 생기던 결함)
    r3 = folders.export_results(lk["id"])
    assert not r3["copied"] and not r3["renamed"] and not r3["failed"]
    f = _files(out)
    for rel in ("1편/원고.txt", "1편/게시용원고.txt", "1편/게시용원고_사진표시없음.txt"):
        fam = _family(f, rel)
        assert len(fam) == 2, fam                                          # 처음 것 + 고친 것뿐
        assert len({f[k] for k in fam}) == 2                               # 같은 내용 사본 없음
    assert r3["latest"]["1편/원고.txt"] == "1편/원고 (2).txt"
    assert f["1편/원고 (2).txt"].decode("utf-8").startswith("[국내여행] 고친 원고")
    assert len(_family(f, "1편/썸네일.png")) == 1 and len(_family(f, "1편/이미지/지도.png")) == 1
    # 최신 파일 안내: 최신·이전 버전 구분
    guide = (src / folders.INDEX_NAME).read_text(encoding="utf-8-sig")
    assert "1편/원고.txt  →  최신: BLOG LAB 결과/1편/원고 (2).txt" in guide and "이전 버전: BLOG LAB 결과/1편/원고.txt" in guide
    # 예전 원고로 되돌린 뒤 저장: 이미 있는 원고.txt를 최신으로 — 새 사본 없음
    add_draft(jid, 1, "[국내여행] 첫 원고\n\n[사진: 지도.png]")
    r4 = folders.export_results(lk["id"])
    assert "1편/원고.txt" not in r4["copied"] and r4["latest"]["1편/원고.txt"] == "1편/원고.txt"
    assert len(_family(_files(out), "1편/원고.txt")) == 2
    # 썸네일·이미지도 같은 정책: 바뀌면 새 이름 하나, 반복 저장은 그대로
    _save_thumbnail(jid, 1, png_bytes((200, 0, 0)), ".png", "test")
    newimg = Path(img["path"]).with_name("지도_수정.png")
    newimg.write_bytes(png_bytes((99, 99, 99)))
    with db.tx() as c:
        c.execute("UPDATE result_files SET path=? WHERE id=?", (str(newimg), img["id"]))
    r5 = folders.export_results(lk["id"])
    assert {"1편/썸네일.png", "1편/이미지/지도.png"} <= set(r5["copied"])
    r6 = folders.export_results(lk["id"])
    assert not r6["copied"] and not r6["renamed"]
    f = _files(out)
    assert len(_family(f, "1편/썸네일.png")) == 2 and len(_family(f, "1편/이미지/지도.png")) == 2
    assert f[r6["latest"]["1편/이미지/지도.png"]] == png_bytes((99, 99, 99))
    # 사용자 사진은 그대로, 지운 파일 없음
    now = folders.manifest(src)
    assert all(now.get(k) == v for k, v in photos_before.items())


def test_01_user_edited_guide_and_results_are_never_overwritten(blogroot):
    root, post = blogroot
    j = new_job()
    jid = j["id"]
    add_draft(jid, 1, "[국내여행] 안내 파일 확인\n본문")
    src = root / "003_업로드예정" / "국내여행" / "대관령목장"
    lk = folders.link(str(src), jid)
    folders.export_results(lk["id"])
    guide = src / folders.INDEX_NAME
    guide.write_text("사용자가 적은 메모", encoding="utf-8")                  # 사용자가 안내 파일을 고침
    ms = src / folders.RESULT_SUB / "1편" / "원고.txt"
    ms.write_text("사용자가 직접 고친 원고", encoding="utf-8")               # 사용자가 결과 파일을 고침
    add_draft(jid, 1, "[국내여행] 안내 파일 확인 v2\n본문")
    r = folders.export_results(lk["id"])
    assert guide.read_text(encoding="utf-8") == "사용자가 적은 메모"          # 덮어쓰지 않고
    assert Path(r["index"]).name != folders.INDEX_NAME and Path(r["index"]).is_file()   # 새 이름으로
    assert ms.read_text(encoding="utf-8") == "사용자가 직접 고친 원고"
    assert r["latest"]["1편/원고.txt"] == "1편/원고 (2).txt"
    # 앱이 쓴 안내 파일(새 이름)은 그 뒤 변경 때 그 자리에서 갱신 — 안내 파일 사본이 계속 늘지 않음
    add_draft(jid, 1, "[국내여행] 안내 파일 확인 v3\n본문")
    r2 = folders.export_results(lk["id"])
    assert r2["index"] == r["index"]
    assert len([p for p in src.iterdir() if p.name.startswith(folders.RESULT_SUB + "_최신파일_안내")]) == 2


# ───────────────────────── 02 되돌리기 안전성
def _moved(root: Path, jid: int) -> tuple[Path, Path, int]:
    src = root / "003_업로드예정" / "국내여행" / "대관령목장"
    with db.tx() as c:
        c.execute("INSERT INTO media(job_id, original_name, stored_name, kind, src_path, created_at) VALUES(?,?,?,?,?,?)",
                  (jid, "IMG_0.jpg", "", "image", str(src / "IMG_0.jpg"), db.now()))
    plan = folders.plan_item(str(src))
    assert plan["ok"], plan["reasons"]
    r = folders.move([plan])
    assert r["done"] == 1, r
    return src, Path(plan["dst"]), r["results"][0]["log_id"]


def _src_path(jid: int) -> str:
    return db.q1("SELECT src_path FROM media WHERE job_id=?", (jid,))["src_path"]


def test_02_undo_blocked_while_ai_running_or_unconfirmed(blogroot, monkeypatch):
    root, post = blogroot
    j = new_job()
    src, dst, lg = _moved(root, j["id"])
    for rec in ({"state": "running"}, {"state": "cancelled", "kill_confirmed": False}):   # 실행 중 / 종료 미확인
        monkeypatch.setitem(codex_runner._runs, j["id"], rec)
        r = C.post(f"/api/folders/undo/{lg}")
        assert r.status_code == 400 and "실행 중" in r.json()["detail"]
        assert dst.is_dir() and not src.exists() and _src_path(j["id"]) == str(dst / "IMG_0.jpg")   # 파일·기록 그대로
        monkeypatch.delitem(codex_runner._runs, j["id"])
    monkeypatch.setattr(codex_runner, "guard_problem", lambda: {"kind": "corrupt"})            # 보호 기록 확인 불가
    assert C.post(f"/api/folders/undo/{lg}").status_code == 400 and dst.is_dir()
    monkeypatch.undo()
    # 정리·AI 시작과 동시에 하지 않음, 다른 폴더 작업과도
    cleanup._op_lock.acquire()
    try:
        assert C.post(f"/api/folders/undo/{lg}").status_code == 409 and dst.is_dir()
    finally:
        cleanup._op_lock.release()
    folders._lock.acquire()
    try:
        assert C.post(f"/api/folders/undo/{lg}").status_code == 400 and dst.is_dir()
    finally:
        folders._lock.release()
    # 보호가 풀리면 되돌리기 → 파일과 기록이 함께 원래대로
    u = C.post(f"/api/folders/undo/{lg}").json()
    assert u["undone"] and src.is_dir() and not dst.exists() and _src_path(j["id"]) == str(src / "IMG_0.jpg")
    assert db.q1("SELECT state FROM folder_log WHERE id=?", (lg,))["state"] == "undone"
    assert db.q1("SELECT state FROM folder_log WHERE id=?", (u["log_id"],))["state"] == "done"
    assert C.post(f"/api/folders/undo/{lg}").status_code == 400                              # 다시 확인: 두 번 되돌리지 않음


def test_02_move_blocked_while_cleanup_or_ai_start(blogroot):
    root, post = blogroot
    src = root / "003_업로드예정" / "국내여행" / "대관령목장"
    plan = folders.plan_item(str(src))
    cleanup._op_lock.acquire()
    try:
        with pytest.raises(cleanup.CleanupBusy):
            folders.move([plan])
    finally:
        cleanup._op_lock.release()
    assert src.is_dir() and not Path(plan["dst"]).exists()


def test_02_undo_failure_rolls_back_or_reports_location(blogroot, monkeypatch):
    root, post = blogroot
    j = new_job()
    src, dst, lg = _moved(root, j["id"])

    def boom(*a, **k):
        raise RuntimeError("DB 잠김(테스트)")
    monkeypatch.setattr(folders, "_finish_undo", boom)
    with pytest.raises(folders.FolderError) as e:
        folders.undo(lg)
    assert str(dst) in str(e.value)
    assert dst.is_dir() and not src.exists() and _src_path(j["id"]) == str(dst / "IMG_0.jpg")   # 파일·기록 일치
    assert db.q1("SELECT state FROM folder_log WHERE id=?", (lg,))["state"] == "done"          # 다시 되돌릴 수 있음
    ul = db.q1("SELECT * FROM folder_log WHERE action='undo' ORDER BY id DESC LIMIT 1")
    assert ul["state"] == "rolled_back"
    # 원래대로 돌리기마저 실패 → 복구 필요 + 실제 위치, 그 뒤 되돌리기는 막음
    real = folders._rename_checked
    calls = {"n": 0}

    def second_fails(a, b):
        calls["n"] += 1
        return real(a, b) if calls["n"] == 1 else (False, "잠김(테스트)")
    monkeypatch.setattr(folders, "_rename_checked", second_fails)
    with pytest.raises(folders.FolderError) as e:
        folders.undo(lg)
    assert str(src) in str(e.value)                                                              # 파일은 원래 위치에 있음
    ul = db.q1("SELECT * FROM folder_log WHERE action='undo' ORDER BY id DESC LIMIT 1")
    assert ul["state"] == "needs_recovery" and str(src) in ul["message"]
    monkeypatch.undo()
    with pytest.raises(folders.FolderError, match="끝나지 않았"):
        folders.undo(lg)


def test_02_undo_interrupted_is_recovered(blogroot):
    root, post = blogroot
    j = new_job()
    src, dst, lg = _moved(root, j["id"])
    # 되돌리기 도중(이름만 바뀐 뒤) 프로그램 종료 상황
    ul = folders._log("undo", str(dst), str(src), 4, 0, "moved", "되돌리는 중", detail={"undo_of": lg})
    os.rename(dst, src)
    folders.recover_pending()
    assert db.q1("SELECT state FROM folder_log WHERE id=?", (ul,))["state"] == "done"
    assert db.q1("SELECT state FROM folder_log WHERE id=?", (lg,))["state"] == "undone"
    assert _src_path(j["id"]) == str(src / "IMG_0.jpg")
    # 되돌리기 전에 종료(폴더는 아직 게시 완료 쪽) → 실패로, 폴더·기록 그대로
    j2 = new_job()
    with db.tx() as c:
        c.execute("DELETE FROM media WHERE job_id=?", (j["id"],))
    src2, dst2, lg2 = _moved(root, j2["id"])
    ul2 = folders._log("undo", str(dst2), str(src2), 4, 0, "pending", "되돌리는 중", detail={"undo_of": lg2})
    folders.recover_pending()
    st = db.q1("SELECT state, message FROM folder_log WHERE id=?", (ul2,))
    assert st["state"] == "failed" and str(dst2) in st["message"]
    assert db.q1("SELECT state FROM folder_log WHERE id=?", (lg2,))["state"] == "done" and dst2.is_dir()


# ───────────────────────── 03 이전 버전 저장 기록
def _job(jid: int) -> dict:
    return db.q1("SELECT * FROM jobs WHERE id=?", (jid,))


def _make_legacy(jid: int) -> None:
    """v0.6.0 이하가 남긴 것과 같은 저장 기록(이미지 요약 없음)으로 바꿈 — 테스트 데이터만"""
    with db.tx() as c:
        extra = db.jload(c.execute("SELECT extra FROM jobs WHERE id=?", (jid,)).fetchone()[0])
        extra["saved_sig"].pop("images_v", None)
        c.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(extra), jid))


def test_03_legacy_signature_detects_image_record_change():
    j = new_job()
    jid = j["id"]
    add_draft(jid, 1, "[국내여행] 이전 기록\n\n[사진: 지도.png]")
    img = _save_result_image(jid, 1, png_bytes((1, 1, 1)), "지도.png", "test")
    assert C.post(f"/api/jobs/{jid}/save-files", json={"photos": False}).json()["files"]
    _make_legacy(jid)
    assert cleanup.saved_state(_job(jid))["saved"]                       # 저장 폴더 사본과 같으면 그대로 ‘저장됨’(호환)
    # 이전 버전 기록 상태에서 이미지 경로가 바뀜(검수 재현) → 저장 필요
    newp = Path(img["path"]).with_name("지도_새.png")
    newp.write_bytes(png_bytes((2, 2, 2)))
    with db.tx() as c:
        c.execute("UPDATE result_files SET path=? WHERE id=?", (str(newp), img["id"]))
    st = cleanup.saved_state(_job(jid))
    assert st["saved"] is False and st["changed"] is True
    p = cleanup.plan(jid)
    assert not p["results_saved"] and any("다시 저장" in w for w in p["warnings"])   # 정리 화면에서 보호 안내
    row = next(x for x in C.get("/api/storage").json()["jobs"] if x["id"] == jid)
    assert row["saved"] is False and any("최신 결과 저장 전" in n for n in row["notes"])
    # 다시 저장 → 새 형식 기록, 최신 이미지가 실제로 저장됨
    s = C.post(f"/api/jobs/{jid}/save-files", json={"photos": False}).json()
    assert not s.get("unchanged")
    saved = next(results_dir(jid) / x for x in s["files"] if "이미지" in x)
    assert saved.read_bytes() == png_bytes((2, 2, 2))
    assert "images_v" in db.jload(_job(jid)["extra"])["saved_sig"] and cleanup.saved_state(_job(jid))["saved"]


def test_03_legacy_signature_after_revise_approve_and_restore(codex):
    j, img = _rev_job()
    jid = j["id"]
    add_draft(jid, 2, "[테스트] 2편 제목\n\n2편 본문.\n\n[사진: 생성 지도.png]")
    rv = _create(jid, [{"type": "image", "id": img["id"]}]).json()
    assert C.post(f"/api/jobs/{jid}/codex/start", json={"which": "current"}).status_code == 200
    assert _wait_codex(jid)["run"]["state"] == "review"
    item = C.get(f"/api/jobs/{jid}/revisions").json()[0]["items"][0]["id"]
    assert C.post(f"/api/jobs/{jid}/save-files", json={"photos": False}).json()["files"]
    _make_legacy(jid)
    assert cleanup.saved_state(_job(jid))["saved"]
    C.post(f"/api/jobs/{jid}/revisions/{rv['id']}/approve", json={"approve": [item]})
    st = cleanup.saved_state(_job(jid))
    assert not st["saved"] and st["changed"]                              # 이미지 수정 승인 → 저장 필요
    C.post(f"/api/jobs/{jid}/save-files", json={"photos": False})
    assert cleanup.saved_state(_job(jid))["saved"]
    _make_legacy(jid)
    C.post(f"/api/jobs/{jid}/revisions/{rv['id']}/restore", json={"item": item})
    assert not cleanup.saved_state(_job(jid))["saved"]                    # 되돌리기 → 저장 필요


def test_03_legacy_zip_record_with_images_asks_to_save_again():
    j = new_job()
    jid = j["id"]
    add_draft(jid, 1, "[국내여행] ZIP 기록\n본문")
    assert C.post(f"/api/jobs/{jid}/mark-saved?confirm=true").status_code == 200
    _make_legacy(jid)
    assert cleanup.saved_state(_job(jid))["saved"]                        # 이미지가 없으면 예전과 같이 ‘저장됨’
    _save_result_image(jid, 1, png_bytes((3, 3, 3)), "표.png", "test")
    with db.tx() as c:                                                    # 이미지가 있던 시점에 ZIP으로 저장한 이전 기록처럼
        extra = db.jload(c.execute("SELECT extra FROM jobs WHERE id=?", (jid,)).fetchone()[0])
        sig = cleanup.save_signature(jid)
        sig.pop("images_v")
        extra["saved_sig"] = sig
        c.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(extra), jid))
    st = cleanup.saved_state(_job(jid))
    assert not st["saved"] and st["changed"]                              # 저장본을 확인할 수 없으면 안전하게 다시 저장 안내
