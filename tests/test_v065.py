"""v0.6.5 — 기준 미충족 썸네일을 버리지 않고 검토용 후보로 저장(모의 Codex만 사용, 실제 AI 호출 0회).

- Codex 지시: 기준을 모두 충족한 것만 최종 이름(썸네일_N편.png), 나머지는 결과/후보/썸네일후보_N편_k.png + 사유 .txt.
- 앱: 결과/후보/ 파일은 절대 자동으로 썸네일·본문 이미지로 가져오지 않는다(이름에 ‘썸네일’이 있어도).
  사용자가 썸네일 탭에서 사유를 보고 직접 고른 것만 새 썸네일 기록으로 추가한다. 기존 썸네일은 덮어쓰지 않는다.
"""
from __future__ import annotations

from pathlib import Path

from test_backend import C, VALID, _codex_job, _wait_codex, codex  # noqa: F401


def _start(jid, which="new", effort="medium"):
    r = C.post(f"/api/jobs/{jid}/codex/start", json={"which": which, "model": "model-top", "effort": effort})
    assert r.status_code == 200, r.text
    return _wait_codex(jid)["run"]


def test_candidate_files_are_never_auto_imported_and_need_user_choice(codex):
    codex.setenv("MOCK_CODEX_MODE", "candsave")
    j = _codex_job("restaurant")
    jid = j["id"]
    run = _start(jid)
    assert run["state"] == "partial", run                                    # 최종 썸네일 없음 → 완료 아님
    assert run["import"]["generated_images"] == 1                            # 같은 이미지(기본 위치·후보 파일)는 한 번만
    assert "검토용 썸네일 후보 1장" in run["message"]
    assert not any("후보" in x for x in run["import"]["imported"])
    job = C.get(f"/api/jobs/{jid}").json()
    assert not job["thumbnails"] and not job.get("result_images")            # 후보가 썸네일·본문 이미지로 들어가지 않음
    scan = C.get(f"/api/jobs/{jid}/results/scan").json()
    cand_rows = [f for f in scan["files"] if f["name"].startswith("후보/")]
    assert cand_rows and all(f["kind"] == "other" and f.get("candidate") for f in cand_rows)

    g = C.get(f"/api/jobs/{jid}/codex/generated").json()
    shown = [x for x in g["items"] if not x["saved_in_results"]]
    assert len(shown) == 1 and shown[0]["source"] == "results" and "간판" in shown[0]["reason"]
    assert any(x["source"] == "generated" and x["saved_in_results"] for x in g["items"])   # 중복은 숨김 대상
    cid = shown[0]["id"]
    assert cid.split("/")[1] == "후보"
    assert C.get(f"/api/jobs/{jid}/codex/generated/file", params={"id": cid}).status_code == 200
    assert C.post(f"/api/jobs/{jid}/codex/generated/adopt", json={"id": cid, "part": 1}).status_code == 400   # 확인 없이는 안 됨
    r = C.post(f"/api/jobs/{jid}/codex/generated/adopt", json={"id": cid, "part": 1, "confirm": True})
    assert r.status_code == 200, r.text
    job = C.get(f"/api/jobs/{jid}").json()
    assert job["thumbnails"]["1"]["source"] == "codex_generated"
    assert (Path(job["work_dir"]) / "회차" / run["run"] / "결과" / "후보" / "썸네일후보_1편_1.png").is_file()  # 후보 파일은 그대로


def test_existing_thumbnail_is_not_overwritten_by_candidates(codex):
    j = _codex_job("restaurant")
    jid = j["id"]
    assert _start(jid)["state"] == "done"                                    # 기준 충족 → 최종 썸네일
    before = C.get(f"/api/jobs/{jid}").json()
    t0 = before["thumbnails"]["1"]
    rv = C.post(f"/api/jobs/{jid}/revision", json={"part": 1, "scope": "thumbnail", "request": "글씨만 고치기", "mode": "codex"}).json()
    codex.setenv("MOCK_CODEX_MODE", "candsave")
    run = _start(jid, "current", "low")
    assert run["state"] in ("failed", "partial") and run["state"] != "done"
    after = C.get(f"/api/jobs/{jid}").json()
    assert after["thumbnails"]["1"]["id"] == t0["id"] and Path(t0["file"]).is_file()        # 현재 썸네일 그대로
    assert Path(t0["file"]).read_bytes() == Path(before["thumbnails"]["1"]["file"]).read_bytes()
    assert [(d["part"], d["version"]) for d in after["drafts"]] == [(d["part"], d["version"]) for d in before["drafts"]]
    g = C.get(f"/api/jobs/{jid}/codex/generated").json()
    assert any(x["run"] == rv["run"] and x["source"] == "results" for x in g["items"])


def test_candidate_ids_are_confined(codex):
    codex.setenv("MOCK_CODEX_MODE", "candsave")
    j = _codex_job("restaurant")
    jid = j["id"]
    run = _start(jid)["run"]
    rd = Path(C.get(f"/api/jobs/{jid}").json()["work_dir"]) / "회차" / run / "결과"
    (rd / "몰래.png").write_bytes((rd / "후보" / "썸네일후보_1편_1.png").read_bytes())  # 후보 폴더 밖 파일
    for bad in (f"{run}/후보/../몰래.png", f"{run}/후보/a/b.png", f"{run}/후보/", f"{run}/결과/몰래.png",
                f"{run}/후보/썸네일후보_1편_1.txt", f"../{run}/후보/썸네일후보_1편_1.png"):
        assert C.get(f"/api/jobs/{jid}/codex/generated/file", params={"id": bad}).status_code == 404, bad


def test_prompt_keeps_criteria_and_adds_candidate_rules():
    from app import package
    for kind, scope in (("initial", None), ("revision", "thumbnail"), ("revise", None)):
        p = package.codex_prompt("1129-000000", kind, scope)
        assert "제작 기준(디자인·글꼴·레이아웃·원본 사진 보존)은 그대로 지킵니다" in p
        assert "최대 5장" in p and "레이아웃 이미지는 열어 보기만" in p
        assert "최대 2회" in p and "더 만들지 말고" in p
        assert "결과/후보/썸네일후보_1편_1.png" in p and "충족하지 못한 기준" in p
        assert "버리거나 저장을 생략하지 마세요" in p and "덮어쓰거나" in p
        assert "코드로 그려서 대체하지 마세요" in p                          # 대체 썸네일 금지 유지
    assert "6번처럼 결과/후보/에 후보로 저장" in package.codex_prompt("1129-000000", "revise")


def test_work_mode_instructions_unchanged_by_candidate_rules():
    """Work 방식 지시(사용자가 ChatGPT에서 직접 실행)는 바꾸지 않는다."""
    from app import package
    assert "결과/후보" not in package.instruction("work", "1129-000000")
    assert "결과/후보" not in package.OUTPUT_RULES


def test_manuscript_scan_ignores_candidate_text_files(codex):
    codex.setenv("MOCK_CODEX_MODE", "candsave")
    j = _codex_job("restaurant")
    jid = j["id"]
    C.post(f"/api/jobs/{jid}/drafts", json={"part": 1, "manuscript": VALID})
    run = _start(jid)
    assert not any(x.endswith(".txt") and "후보" in x for x in run["import"]["imported"])


def test_candidates_cannot_be_imported_through_generic_import(codex):
    """일반 ‘결과 가져오기’로는 후보를 썸네일·이미지로 넣을 수 없다(‘그래도 가져오기’ force로도 불가)."""
    codex.setenv("MOCK_CODEX_MODE", "candsave")
    j = _codex_job("restaurant")
    jid = j["id"]
    _start(jid)
    for action in ("thumbnail", "image"):
        for force in (False, True):
            r = C.post(f"/api/jobs/{jid}/results/import",
                       json={"items": [{"name": "후보/썸네일후보_1편_1.png", "action": action, "part": 1}], "force": force})
            assert r.status_code == 400 and "썸네일 후보" in r.text, (action, force, r.text)
    job = C.get(f"/api/jobs/{jid}").json()
    assert not job["thumbnails"] and not job.get("result_images")


def test_cleanup_plan_warns_about_unchosen_candidates(codex):
    """회차 폴더를 정리하면 후보가 사라지므로 정리 전에 알린다(차단은 아님). 고르고 나면 경고가 줄어든다."""
    codex.setenv("MOCK_CODEX_MODE", "candsave")
    j = _codex_job("restaurant")
    jid = j["id"]
    _start(jid)
    w = [x for x in C.get(f"/api/jobs/{jid}/cleanup").json()["warnings"] if "썸네일 후보" in x]
    assert w and "1장" in w[0]
    cid = next(x["id"] for x in C.get(f"/api/jobs/{jid}/codex/generated").json()["items"] if not x["saved_in_results"])
    assert C.post(f"/api/jobs/{jid}/codex/generated/adopt", json={"id": cid, "part": 1, "confirm": True}).status_code == 200
    plan = C.get(f"/api/jobs/{jid}/cleanup").json()
    assert not any("썸네일 후보" in x for x in plan["warnings"])


def test_start_409_writes_diagnostic_log_without_changing_policy(codex):
    """간헐적 409 재발 추적용 진단 기록(정책은 그대로: 실행 중이면 두 번째 시작은 409)."""
    import json as _json
    from app.config import DATA
    log = DATA / "logs" / "codex_start_409.jsonl"
    log.unlink(missing_ok=True)
    codex.setenv("MOCK_CODEX_MODE", "hang")
    j = _codex_job("restaurant")
    jid = j["id"]
    assert C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new", "model": "model-top", "effort": "medium"}).status_code == 200
    import time as _t
    for _ in range(50):
        if C.get(f"/api/jobs/{jid}/codex").json()["run"].get("pid"):
            break
        _t.sleep(0.1)
    try:
        r = C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new", "model": "model-top", "effort": "medium"})
        assert r.status_code == 409
        rec = _json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
        assert rec["job_id"] == jid and rec["detail"] and str(jid) in rec["busy_runs"] and "version" in rec
    finally:
        assert C.post(f"/api/jobs/{jid}/codex/cancel").json()["kill_confirmed"] is True
        assert _wait_codex(jid)["run"]["state"] == "cancelled"
