"""v0.6.4 — Codex 썸네일 미저장 대응·Codex CLI 업데이트 대비(모의 Codex만 사용, 실제 AI 호출 0회).

작업 #9 실제 로그: Codex가 1254×1254 이미지를 3장 만들었지만(`~/.codex/generated_images/<thread_id>/`)
‘원본 사진과 세부가 다르다’며 결과 폴더에 저장하지 않았다. 앱은 썸네일 없음(부분 완료·실패)을 정확히 표시했지만,
만들어진 이미지를 볼 방법이 없어 같은 요청을 다시 실행해야 했다.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from test_backend import C, ROOT, _codex_job, _wait_codex, codex  # noqa: F401


def _home() -> Path:
    return Path(os.environ["CODEX_HOME"])


def _compat_path() -> Path:
    from app.config import DATA
    return DATA / "codex_compat.json"


def test_generated_images_offered_as_candidates_never_auto_adopted(codex):
    codex.setenv("MOCK_CODEX_MODE", "imgnosave")
    j = _codex_job("restaurant")
    jid = j["id"]
    assert C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new", "model": "model-top", "effort": "medium"}).status_code == 200
    run = _wait_codex(jid)["run"]
    # 썸네일이 없으면 완료가 아니다(부분 완료) — 그리고 Codex가 만든 이미지 수와 직접 고르는 방법을 알린다
    assert run["state"] == "partial", run
    assert run["import"]["generated_images"] == 2
    assert "검토용 썸네일 후보 2장" in run["message"]                          # v0.6.5 문구(후보 파일·저장 안 된 생성 이미지 합계)
    job = C.get(f"/api/jobs/{jid}").json()
    assert not job["thumbnails"]                                            # 자동으로 썸네일이 되지 않음
    assert job["drafts"]                                                    # 원고는 그대로 가져옴(재생성 없음)

    g = C.get(f"/api/jobs/{jid}/codex/generated").json()
    assert g["available"] and len(g["items"]) == 2 and not any(x["used"] or x["saved_in_results"] for x in g["items"])
    cid = g["items"][0]["id"]
    r = C.get(f"/api/jobs/{jid}/codex/generated/file", params={"id": cid})
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG")

    # 사용자 확인 없이는 반영하지 않음
    assert C.post(f"/api/jobs/{jid}/codex/generated/adopt", json={"id": cid, "part": 1}).status_code == 400
    assert C.post(f"/api/jobs/{jid}/codex/generated/adopt", json={"id": cid, "part": 9, "confirm": True}).status_code == 400  # 없는 편
    ok = C.post(f"/api/jobs/{jid}/codex/generated/adopt", json={"id": cid, "part": 1, "confirm": True})
    assert ok.status_code == 200, ok.text
    assert ok.json()["thumbnail"]["source"] == "codex_generated"
    assert C.post(f"/api/jobs/{jid}/codex/generated/adopt", json={"id": cid, "part": 1, "confirm": True}).status_code == 409  # 같은 것 두 번
    job = C.get(f"/api/jobs/{jid}").json()
    assert job["thumbnails"]["1"]["source"] == "codex_generated" and job["thumbnails"]["1"]["exists"]
    # Codex 폴더의 원본은 옮기거나 지우지 않는다
    tid_dirs = list((_home() / "generated_images").iterdir())
    assert any(len(list(d.glob("*.png"))) == 2 for d in tid_dirs)
    g2 = C.get(f"/api/jobs/{jid}/codex/generated").json()
    assert sum(1 for x in g2["items"] if x["used"]) == 1


def test_thumbnail_only_retry_keeps_manuscript_and_offers_candidates(codex):
    """썸네일만 다시: 본문은 그대로, 다시 실패해도 만든 이미지는 후보로(완료 처리 안 함)."""
    j = _codex_job("restaurant")
    jid = j["id"]
    codex.setenv("MOCK_CODEX_MODE", "imgnosave")
    C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new", "model": "model-top", "effort": "medium"})
    assert _wait_codex(jid)["run"]["state"] == "partial"
    before = C.get(f"/api/jobs/{jid}").json()
    rv = C.post(f"/api/jobs/{jid}/revision", json={"part": 1, "scope": "thumbnail", "request": "썸네일 새로 만들기", "mode": "codex"}).json()
    codex.setenv("MOCK_CODEX_GEN_N", "1")
    assert C.post(f"/api/jobs/{jid}/codex/start", json={"which": "current", "model": "model-top", "effort": "low"}).status_code == 200
    run = _wait_codex(jid)["run"]
    assert run["state"] in ("failed", "partial") and run["state"] != "done"
    assert run["import"]["generated_images"] == 1
    after = C.get(f"/api/jobs/{jid}").json()
    assert [(d["part"], d["version"], d["manuscript"]) for d in after["drafts"]] == [(d["part"], d["version"], d["manuscript"]) for d in before["drafts"]]
    g = C.get(f"/api/jobs/{jid}/codex/generated").json()
    assert {x["run"] for x in g["items"]} >= {rv["run"]} and len(g["items"]) == 3   # 두 회차의 이미지 모두(최신 회차 먼저)
    assert g["items"][0]["run"] == rv["run"]


def test_generated_candidate_paths_are_confined(codex):
    codex.setenv("MOCK_CODEX_MODE", "imgnosave")
    j = _codex_job("restaurant")
    jid = j["id"]
    C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new", "model": "model-top", "effort": "medium"})
    _wait_codex(jid)
    run = C.get(f"/api/jobs/{jid}/codex/generated").json()["items"][0]["run"]
    outside = _home() / "secret.png"
    outside.write_bytes((ROOT / "tests" / "mock_codex.py").read_bytes())
    for bad in ("../x.png", f"{run}/../secret.png", f"{run}/..\\secret.png", f"{run}/", "", "a/b/c.png", f"{run}/models_cache.json"):
        assert C.get(f"/api/jobs/{jid}/codex/generated/file", params={"id": bad}).status_code == 404, bad
        assert C.post(f"/api/jobs/{jid}/codex/generated/adopt", json={"id": bad, "part": 1, "confirm": True}).status_code == 404, bad


def test_no_thread_or_no_folder_means_no_candidates(codex):
    """Codex 기록이 없거나(Work 회차) 저장 위치가 바뀐 버전: 후보 없음으로만 표시(오류·가짜 후보 없음)."""
    j = _codex_job("restaurant")
    jid = j["id"]
    C.post(f"/api/jobs/{jid}/package", json={"mode": "work"})
    g = C.get(f"/api/jobs/{jid}/codex/generated").json()
    assert g["items"] == [] and g["runs_checked"] == 0
    from app import codex_images
    assert codex_images.thread_id(Path("없는폴더")) is None


def test_prompt_mentions_reference_image_limit():
    from app import package
    p = package.codex_prompt("1129-000000", "initial")
    assert "referenced_image_paths" in p and "최대 5장" in p
    assert "코드로 그려서 대체하지 마세요" in p                                    # 대체 썸네일 금지는 그대로


def test_compat_records_verified_version_and_detects_change_without_blocking(codex):
    from app import codex_compat, codex_runner
    cp = _compat_path()
    cp.unlink(missing_ok=True)
    codex_compat._feat_cache.clear()
    st = C.get("/api/codex/status?refresh=1").json()
    assert st["compat"]["state"] == "first" and st["compat"]["current"] == "0.172.0-mock"
    assert st["compat"]["features"]["items"]["image_generation"]["enabled"] is True
    j = _codex_job("restaurant")
    C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new", "model": "model-top", "effort": "medium"})
    assert _wait_codex(j["id"])["run"]["state"] == "done"
    rec = json.loads(cp.read_text(encoding="utf-8"))
    assert rec["verified"]["version"] == "0.172.0-mock" and rec["models_ok"]["model-top"]["version"] == "0.172.0-mock"
    codex_runner._status_cache.clear()
    assert C.get("/api/codex/status?refresh=1").json()["compat"]["state"] == "same"
    # 다른 버전으로 확인된 기록 → ‘바뀜’ 알림만, 실행은 그대로 가능
    rec["verified"]["version"] = "0.171.0"
    cp.write_text(json.dumps(rec), encoding="utf-8")
    codex_runner._status_cache.clear()
    st = C.get("/api/codex/status?refresh=1").json()
    assert st["compat"]["state"] == "changed" and st["ready"] is True
    j2 = _codex_job("restaurant")
    assert C.post(f"/api/jobs/{j2['id']}/codex/start", json={"which": "new", "model": "model-top", "effort": "medium"}).status_code == 200
    assert _wait_codex(j2["id"])["run"]["state"] == "done"
    assert json.loads(cp.read_text(encoding="utf-8"))["verified"]["version"] == "0.172.0-mock"


def test_compat_failure_and_feature_states(codex):
    from app import codex_compat, codex_runner
    cp = _compat_path()
    cp.write_text(json.dumps({"verified": {"version": "0.172.0-mock", "at": "2026-01-01T00:00:00"}}), encoding="utf-8")
    codex.setenv("MOCK_CODEX_MODE", "limit")
    j = _codex_job("restaurant")
    C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new", "model": "model-top", "effort": "medium"})
    assert _wait_codex(j["id"])["run"]["state"] == "failed"
    rec = json.loads(cp.read_text(encoding="utf-8"))
    assert rec["last_failure"]["reason"] == "limit" and rec["verified"]["at"] == "2026-01-01T00:00:00"  # 실패는 정상 실행으로 기록 안 함
    codex_runner._status_cache.clear()
    assert C.get("/api/codex/status?refresh=1").json()["compat"]["failed_after_change"] is True
    for val, expect in (("false", False), ("absent", None)):
        codex.setenv("MOCK_CODEX_IMAGEGEN", val)
        codex_compat._feat_cache.clear()
        codex_runner._status_cache.clear()
        f = C.get("/api/codex/status?refresh=1").json()["compat"]["features"]
        if expect is None:
            assert "image_generation" in f["missing"]
        else:
            assert f["items"]["image_generation"]["enabled"] is False
    codex_compat._feat_cache.clear()


def test_compat_corrupt_record_is_never_overwritten(codex):
    from app import codex_compat, codex_runner
    cp = _compat_path()
    cp.write_text("{깨진 기록", encoding="utf-8")
    j = _codex_job("restaurant")
    C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new", "model": "model-top", "effort": "medium"})
    assert _wait_codex(j["id"])["run"]["state"] == "done"                  # 기록 문제로 실행을 막지 않음
    assert cp.read_text(encoding="utf-8") == "{깨진 기록"                     # 덮어쓰지 않음
    codex_runner._status_cache.clear()
    assert C.get("/api/codex/status?refresh=1").json()["compat"]["record_error"]
    cp.unlink()
    codex_compat._feat_cache.clear()


def test_ui_wires_candidates_and_compat():
    tr = (ROOT / "web" / "js" / "views" / "thumb_review.js").read_text(encoding="utf-8")
    assert "/codex/generated" in tr and "confirm: true" in tr and "confirmDialog(" in tr
    cp = (ROOT / "web" / "js" / "views" / "codex_panel.js").read_text(encoding="utf-8")
    assert "compatLine(st.compat)" in cp and "compatNotice(st.compat)" in cp and "generated_images" in cp
    assert "docs/업데이트_복구_안내.md" in cp
