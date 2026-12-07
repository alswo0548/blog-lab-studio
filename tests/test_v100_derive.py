"""v1.0.0 파생 소재 추천·소재 보관함 확장(모의 Codex — 실제 Codex 호출 없음)."""
from __future__ import annotations

import time as _time

import pytest

from test_backend import C, _codex_job, _wait_codex, codex, new_job  # noqa: F401
from app import db

MS = ("[테스트] 담양 당일치기\n[썸네일]\n죽녹원 대나무숲을 걸으니 바람 소리가 정말 시원했어요.\n"
      "떡갈비 집은 웨이팅이 40분이라 미리 줄을 서는 게 좋아요.\n메타프로방스는 사진보다 작아서 조금 놀랐어요.")


def _wait_run(rid, timeout=60):
    end = _time.time() + timeout
    while _time.time() < end:
        r = C.get(f"/api/derive/{rid}").json()
        if r["state"] not in ("queued", "running"):
            return r
        _time.sleep(0.25)
    raise AssertionError(f"추천이 끝나지 않음: {r}")


def _blog(codex, cid="restaurant"):
    codex.setenv("MOCK_CODEX_MS", MS)
    j = _codex_job(cid)
    assert C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new"}).status_code == 200
    assert _wait_codex(j["id"])["run"]["state"] == "done"
    return j["id"]


def test_manual_derive_dedupe_select_only_picked(codex):
    codex.setenv("MOCK_STUDIO", "ok")
    jid = _blog(codex)
    assert not db.q("SELECT id FROM derive_runs WHERE job_id=?", (jid,))  # 테스트 환경은 자동 추천 꺼짐(BLOGLAB_DERIVE_AUTO=0)
    r = C.post(f"/api/jobs/{jid}/derive", json={})
    assert r.status_code == 200, r.text
    run = _wait_run(r.json()["run"]["id"])
    assert run["state"] == "done", run
    assert [i["targets"] for i in run["items"]] == [["instatoon"], ["thread"], ["instatoon", "thread"]]
    assert run["items"][2]["fact_mode"] == "hypothetical" and run["usage"]["effort"] == "medium"
    assert not any("확인되지 않습니다" in w for w in run["items"][0]["warnings"])  # 실제 원고 문장 근거
    # 같은 원고 → AI를 다시 부르지 않고 기존 추천
    n = len(db.q("SELECT id FROM derive_runs"))
    again = C.post(f"/api/jobs/{jid}/derive", json={}).json()
    assert again["reused"] and again["run"]["id"] == run["id"] and len(db.q("SELECT id FROM derive_runs")) == n
    # 고른(고친) 후보만 저장 — 고르지 않은 후보는 소재 보관함에 없음
    before = len(db.q("SELECT id FROM materials"))
    s = C.post(f"/api/derive/{run['id']}/select", json={"picks": [{"idx": 0, "title": "고친 제목 — 기대와 현실"}, {"idx": 1}]}).json()
    assert [x["existing"] for x in s["saved"]] == [False, False]
    assert len(db.q("SELECT id FROM materials")) == before + 2
    m = C.get(f"/api/materials/{s['saved'][0]['material_id']}").json()
    assert m["title"] == "고친 제목 — 기대와 현실" and m["source"] == "derive" and m["targets"] == ["instatoon"]
    assert m["job_id"] == jid and m["source_ref"]["derive_run"] == run["id"] and m["source_ref"]["edited"] and m["fact_mode"] == "real"
    assert m["source_ref"]["evidence"] and m["plat_state"] == {"instatoon": "todo"}
    # 같은 후보를 다시 저장해도 하나만
    s2 = C.post(f"/api/derive/{run['id']}/select", json={"picks": [{"idx": 0}]}).json()
    assert s2["saved"][0]["existing"] and len(db.q("SELECT id FROM materials")) == before + 2
    # 다시 추천(강제) → 새 기록, 이미 저장한 제목은 모의 추천에서 빠짐(중복 줄이기)
    r3 = C.post(f"/api/jobs/{jid}/derive", json={"force": True}).json()
    run3 = _wait_run(r3["run"]["id"])
    assert run3["id"] != run["id"] and run3["state"] == "done"
    assert all(i["title"] != run["items"][1]["title"] for i in run3["items"])


def test_auto_derive_once_after_successful_blog_only(codex):
    codex.setenv("MOCK_STUDIO", "ok")
    codex.setenv("BLOGLAB_DERIVE_AUTO", "1")
    jid = _blog(codex)
    end = _time.time() + 60
    rows = []
    while _time.time() < end:
        rows = db.q("SELECT * FROM derive_runs WHERE job_id=?", (jid,))
        if rows and rows[0]["state"] not in ("queued", "running"):
            break
        _time.sleep(0.3)
    assert len(rows) == 1 and rows[0]["trigger"] == "auto" and rows[0]["state"] == "done", [dict(r) for r in rows]
    from app import derive
    assert derive.enqueue_auto(jid) is None  # 같은 원고는 다시 등록 안 함
    # 설정에서 끄면 등록 안 함
    assert C.put("/api/settings", json={"derive_auto": False}).status_code == 200
    codex.setenv("MOCK_CODEX_MS", MS + "\n새 문장이 추가된 원고예요.")
    j2 = _codex_job()
    assert C.post(f"/api/jobs/{j2['id']}/codex/start", json={"which": "new"}).status_code == 200
    assert _wait_codex(j2["id"])["run"]["state"] == "done"
    _time.sleep(1.5)
    assert not db.q("SELECT id FROM derive_runs WHERE job_id=?", (j2["id"],))
    assert C.put("/api/settings", json={"derive_auto": True}).status_code == 200
    # 부분 완료(요청한 편 일부만)는 자동 추천 등록 안 함
    codex.setenv("MOCK_CODEX_POSTS", "1")
    j3 = _codex_job("domestic_travel")
    C.put(f"/api/jobs/{j3['id']}/answers", json={"answers": {"국내여행!D30": "2편"}})
    assert C.post(f"/api/jobs/{j3['id']}/codex/start", json={"which": "new"}).status_code == 200
    assert _wait_codex(j3["id"])["run"]["state"] == "partial"
    _time.sleep(1.5)
    assert not db.q("SELECT id FROM derive_runs WHERE job_id=?", (j3["id"],))


def test_bad_zero_noout_outputs(codex):
    jid = _blog(codex)
    codex.setenv("MOCK_STUDIO", "bad")
    run = _wait_run(C.post(f"/api/jobs/{jid}/derive", json={}).json()["run"]["id"])
    assert run["state"] == "done" and len(run["items"]) <= 5
    titles = [i["title"] for i in run["items"]]
    assert "대상 없는 후보" not in titles and len(titles) == len(set(titles))
    fake = next(i for i in run["items"] if i["title"] == "지어낸 근거")
    assert any("확인되지 않습니다" in w for w in fake["warnings"])
    assert "버림" in run["message"] or "버렸습니다" in run["message"]
    assert next(i for i in run["items"] if i["title"].startswith("넘치는"))["fact_mode"] == "unconfirmed"  # 모르는 값은 미확인
    codex.setenv("MOCK_STUDIO", "zero")
    z = _wait_run(C.post(f"/api/jobs/{jid}/derive", json={"force": True}).json()["run"]["id"])
    assert z["state"] == "done" and z["items"] == [] and "찾지 못했어요" in z["message"]
    codex.setenv("MOCK_STUDIO", "noout")
    n = _wait_run(C.post(f"/api/jobs/{jid}/derive", json={"force": True}).json()["run"]["id"])
    assert n["state"] == "failed" and "만들지 않았습니다" in n["message"] and "다시 시도하지 않습니다" in n["message"]
    assert C.post(f"/api/derive/{n['id']}/select", json={"picks": [{"idx": 0}]}).status_code == 409


def test_cancel_and_paste_source(codex):
    codex.setenv("MOCK_STUDIO", "ok")
    codex.setenv("MOCK_CODEX_MODE", "hang")
    r = C.post("/api/derive/paste", json={"title": "예전 게시 글", "text": MS, "post_url": "https://blog.naver.com/x/1"})
    assert r.status_code == 200, r.text
    rid = r.json()["run"]["id"]
    _time.sleep(1.0)
    assert C.post(f"/api/derive/{rid}/cancel").json()["ok"]
    c = _wait_run(rid)
    assert c["state"] == "cancelled" and c["items"] == []
    codex.setenv("MOCK_CODEX_MODE", "ok")
    p = _wait_run(C.post("/api/derive/paste", json={"title": "예전 게시 글", "text": MS, "post_url": "https://blog.naver.com/x/1",
                                                      "force": True}).json()["run"]["id"])
    assert p["state"] == "done" and p["source"]["kind"] == "paste" and p["job_id"] == 0
    s = C.post(f"/api/derive/{p['id']}/select", json={"picks": [{"idx": 1, "targets": ["thread"]}]}).json()
    m = C.get(f"/api/materials/{s['saved'][0]['material_id']}").json()
    assert m["post_url"] == "https://blog.naver.com/x/1" and m["job_id"] is None and m["source_ref"]["kind"] == "paste"
    assert C.post("/api/derive/paste", json={"text": "짧음"}).status_code == 400


def test_materials_extension_attachments_targets_states(tmp_path):
    from PIL import Image
    img = tmp_path / "원본 사진.jpg"
    Image.new("RGB", (64, 64), (200, 100, 50)).save(img)
    doc = tmp_path / "메모.txt"
    doc.write_text("메모", encoding="utf-8")
    r = C.post("/api/materials", json={"title": "비 오는 날 우산 소동", "targets": ["instatoon", "thread"], "body": "자유 메모\n여러 줄",
                                       "fact_mode": "real", "attachments": [{"path": str(img), "note": "대표"}, {"path": str(doc)},
                                                                             {"url": "https://example.com/ref"}, {"path": str(img)}]})
    assert r.status_code == 200, r.text
    m = r.json()
    assert m["targets"] == ["instatoon", "thread"] and m["ctype"] == "instatoon"
    kinds = [a["kind"] for a in m["attachments"]]
    assert kinds == ["photo", "doc", "link"]  # 같은 경로 중복은 한 번
    a0 = m["attachments"][0]
    assert a0["original"] and not a0["owned"] and len(a0["sha256"]) == 64 and a0["path"] == str(img)
    assert C.get(f"/api/materials/{m['id']}/attachment/{a0['id']}").status_code == 200
    assert C.get(f"/api/materials/{m['id']}/attachment/{m['attachments'][1]['id']}").status_code == 404  # 문서는 내보내지 않음
    assert img.is_file() and img.read_bytes()  # 원본 그대로(복사·이동 없음)
    # 플랫폼별 상태: 바꾼 플랫폼만
    p = C.patch(f"/api/materials/{m['id']}", json={"plat_state": {"thread": "doing"}}).json()
    assert p["plat_state"] == {"instatoon": "todo", "thread": "doing"}
    p = C.patch(f"/api/materials/{m['id']}", json={"plat_state": {"instatoon": "posted"}}).json()
    assert p["plat_state"] == {"instatoon": "posted", "thread": "doing"}
    assert C.patch(f"/api/materials/{m['id']}", json={"plat_state": {"shorts": "doing"}}).status_code == 400
    # 대상 필터(여러 대상 중 하나라도)·기존 한 종류 기록 호환·본문 검색
    legacy = C.post("/api/materials", json={"title": "옛 스레드 소재", "ctype": "thread"}).json()
    assert legacy["targets"] == ["thread"]
    ids = {x["id"] for x in C.get("/api/materials?target=thread").json()["items"]}
    assert {m["id"], legacy["id"]} <= ids
    assert m["id"] in {x["id"] for x in C.get("/api/materials?q=여러 줄").json()["items"]}
    # 보관(숨김) — 기본 목록에서 빠지고, 보관 목록에만
    C.patch(f"/api/materials/{m['id']}", json={"archived": True})
    assert m["id"] not in {x["id"] for x in C.get("/api/materials").json()["items"]}
    assert m["id"] in {x["id"] for x in C.get("/api/materials?archived=1").json()["items"]}
    # 원본이 옮겨지면 기록은 그대로·연결 끊김 표시
    img.unlink()
    g = C.get(f"/api/materials/{m['id']}").json()
    assert g["attachments"][0]["missing"] and g["attachments"][0]["sha256"] == a0["sha256"]
    assert C.patch(f"/api/materials/{m['id']}", json={"attachments": g["attachments"]}).status_code == 200  # 끊긴 첨부도 다시 저장 가능
    # 경로 검사·잘못된 값
    assert C.post("/api/materials", json={"title": "x", "attachments": [{"path": "상대경로.jpg"}]}).status_code == 400
    assert C.post("/api/materials", json={"title": "x", "targets": ["shorts"]}).status_code == 400
    assert C.post("/api/materials", json={"title": "x", "fact_mode": "maybe"}).status_code == 400
    assert C.get("/api/materials/similar?title=비 오는 날").status_code == 200  # 경로 순서(similar가 {mid}에 먹히지 않음)
