"""v0.7.2 — BUG-02A: 미게시로 되돌린 뒤 이전 편별 게시 확인(parts_posted)이 남아 다시 게시 완료할 때 확인 없이 폴더 이동이 가능하던 문제.
실제 AI·네트워크·실제 블로그·실제 OneDrive 없음(임시 폴더·모의 데이터만)."""
from __future__ import annotations

from pathlib import Path

from test_backend import C, VALID, new_job, _draft  # noqa: F401
from test_v060 import blogroot  # noqa: F401
from test_v071 import _extra, _pend, _publish
from app import blog, db


def _two_part_job(root):
    src = _pend(root)
    jid = new_job()["id"]
    _draft(jid, 1, VALID)
    _draft(jid, 2, VALID)
    assert C.post(f"/api/jobs/{jid}/media/from-folder", json={"path": str(src)}).status_code == 200   # 업로드 예정 폴더 연결
    return jid, src


def _plan(jid, **params):
    return C.get(f"/api/jobs/{jid}/folder-plan", params=params).json()


def test_bug02a_unpublish_clears_manual_parts_and_republish_needs_reconfirm(blogroot):
    """독립 검수 재현 절차 그대로: 2편 작업 → 폴더 연결 → parts_posted=[1,2]로 게시 완료 → 미게시 → 편 확인 없이 다시 게시 완료 → 폴더 계획"""
    root, _post = blogroot
    jid, _src = _two_part_job(root)
    _publish(jid, "2026-12-01", parts_posted=[1, 2])
    pl = _plan(jid)
    assert pl["all_posted"] and pl["items"][0]["ok"]                                  # 모든 편 확인 → 옮길 수 있음
    r = C.patch(f"/api/jobs/{jid}", json={"publish_status": "미게시"})
    assert r.status_code == 200 and r.json()["publish_status"] == "미게시"
    assert "parts_posted" not in _extra(jid)                                          # 직접 확인한 편 정보 초기화
    log = _extra(jid)["publish_log"]
    assert log[-1]["action"] == "unpublish" and log[-1]["before"] == {"parts_posted": [1, 2]}   # 지운 값은 기록에 남김
    # 편 확인 없이 다시 게시 완료 → 게시 상태는 사용자 판단대로 저장되지만 폴더 이동은 막힘
    j = _publish(jid, "2026-12-02")
    assert j["publish_status"] == "게시완료"
    pl = _plan(jid)
    it = pl["items"][0]
    assert not pl["all_posted"] and not it["ok"] and any("1편, 2편 게시가 확인되지" in x for x in it["reasons"])
    assert pl["parts_unconfirmed"] == [1, 2]
    chk = C.get(f"/api/jobs/{jid}/publish-check").json()
    assert chk["parts_posted"] == [] and chk["parts_need"] == [1, 2]                 # 확인 창은 체크 없이 다시 묻는다
    # 다시 모든 편을 확인하면 옮길 수 있음
    C.patch(f"/api/jobs/{jid}", json={"parts_posted": [1, 2]})
    assert _plan(jid)["items"][0]["ok"]


def test_bug02a_unpublish_request_with_parts_does_not_store_them(blogroot):
    """미게시 전환 요청에 parts_posted가 함께 와도(이전 화면·직접 호출) 저장하지 않는다. 잘못된 편 번호여도 되돌리기는 막지 않음."""
    root, _post = blogroot
    jid, _src = _two_part_job(root)
    _publish(jid, "2026-12-01", parts_posted=[1, 2])
    r = C.patch(f"/api/jobs/{jid}", json={"publish_status": "미게시", "parts_posted": [1, 2]})
    assert r.status_code == 200 and "parts_posted" not in _extra(jid)
    _publish(jid, "2026-12-02", parts_posted=[1])
    r = C.patch(f"/api/jobs/{jid}", json={"publish_status": "미게시", "parts_posted": [9]})
    assert r.status_code == 200 and "parts_posted" not in _extra(jid)
    _publish(jid, "2026-12-03")
    assert not _plan(jid)["items"][0]["ok"]


def test_bug02a_linked_post_evidence_kept_and_moved_folder_not_reverted(blogroot):
    """실제 게시물과 연결된 편은 미게시 뒤에도 근거로 남고, 이미 옮긴 폴더는 미게시로 되돌려도 그대로 둔다. 추천곡 기록 정책은 기존 그대로."""
    root, _post = blogroot
    jid, src = _two_part_job(root)
    row, _ = blog.upsert_post("tester_72", "720000000101", title="v072 두편 1편", date="2026-12-01", date_source="rss")
    blog.link(row["id"], jid, 1)                                                     # 1편은 실제 게시물 연결
    _publish(jid, "2026-12-01", parts_posted=[2])
    fresh = _plan(jid)["items"][0]
    assert fresh["ok"]
    mv = C.post("/api/folders/move", json={"confirm": True, "items": [{"src": fresh["src"], "dst": fresh["dst"], "sig": fresh["sig"],
                                                                         "files_sig": fresh["files_sig"]}]}).json()
    assert mv["done"] == 1
    dst = Path(fresh["dst"])
    assert dst.exists() and not src.exists()
    uses_before = db.q("SELECT music_id, state, verify FROM music_uses WHERE job_id=? ORDER BY id", (jid,))
    assert C.patch(f"/api/jobs/{jid}", json={"publish_status": "미게시"}).status_code == 200
    assert dst.exists() and not src.exists()                                          # 옮긴 폴더는 그대로(자동 되돌리기 없음)
    assert "parts_posted" not in _extra(jid)
    assert db.q1("SELECT job_id, part FROM blog_posts WHERE id=?", (row["id"],)) == {"job_id": jid, "part": 1}   # 게시물 연결 유지
    # 기존 되돌리기 정책(music.mark_published): 게시물·사용자 확인(post/user)이 아닌 ‘게시 완료’ 기록만 원고 제작 완료로(확인 표시 비움)
    expect = [dict(u, state="produced", verify="") if u["state"] == "published" and u["verify"] not in ("post", "user") else u
              for u in uses_before]
    assert uses_before and any(u["state"] == "published" for u in uses_before)
    assert db.q("SELECT music_id, state, verify FROM music_uses WHERE job_id=? ORDER BY id", (jid,)) == expect     # 기존 되돌리기 정책 그대로
    _publish(jid, "2026-12-02")
    pc = C.get(f"/api/jobs/{jid}/publish-check").json()
    assert pc["parts_linked"] == [1] and pc["parts_posted"] == []                    # 연결된 1편은 근거 유지, 2편은 다시 확인 필요


def test_start_409_log_keeps_every_record_under_concurrency():
    """v0.7.2: 동시에 거부된 Codex 시작 요청의 진단 기록이 Windows에서 서로 덮여 사라지던 것(120건 중 4건 유실 재현) — 모두 남는다."""
    import json
    import threading
    from app import main
    from app.config import DATA
    log = DATA / "logs" / "codex_start_409.jsonl"
    log.unlink(missing_ok=True)
    for rnd in range(20):
        ts = [threading.Thread(target=main._log_start_409, args=(rnd * 10 + i, "동시 거부")) for i in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
    recs = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
    assert len(recs) == 120 and len({r["job_id"] for r in recs}) == 120
    log.unlink()
