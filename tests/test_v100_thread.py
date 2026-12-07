"""v1.0.0 — 스레드: Codex 작성(모의 — 실제 호출 없음)·연결 글·길이 경고(자르지 않음)·직접 수정(AI 0회)·블록 수정 후보·판본·
게시 기록·내보내기·같은 소재 인스타툰과 독립."""
from __future__ import annotations

import io
import json
import time as _time
import zipfile

import pytest

from test_backend import C, FAKE_MODELS, MOCK  # noqa: F401
from app import codex_runner


@pytest.fixture(scope="module")
def th(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("thread")
    home = tmp / "codex_home"
    home.mkdir()
    (home / "models_cache.json").write_text(json.dumps(FAKE_MODELS), encoding="utf-8")
    (home / "config.toml").write_text('[windows]\nsandbox = "elevated"\n', encoding="utf-8")
    mp = pytest.MonkeyPatch()
    for k, v in {"CODEX_HOME": str(home), "MOCK_CODEX_MODE": "ok", "MOCK_CODEX_AUTH": "chatgpt", "MOCK_STUDIO": "ok"}.items():
        mp.setenv(k, v)
    codex_runner._status_cache.clear()
    assert C.put("/api/settings", json={"codex_path": str(MOCK), "codex_model": "", "codex_effort": ""}).status_code == 200
    yield {"mp": mp, "tmp": tmp}
    for _ in range(100):
        if not codex_runner.is_running():
            break
        _time.sleep(0.2)
    C.put("/api/settings", json={"codex_path": ""})
    codex_runner._status_cache.clear()
    mp.undo()


def _wait(cid, timeout=60):
    end = _time.time() + timeout
    while _time.time() < end:
        t = C.get(f"/api/thread/{cid}/task").json()["task"]
        if t and t["state"] != "running":
            return t
        _time.sleep(0.25)
    raise AssertionError("스레드 작업이 끝나지 않음")


def _mat(th, title="[테스트] 담양 죽녹원 산책"):
    from PIL import Image
    p = th["tmp"] / "photo.jpg"
    Image.new("RGB", (400, 300), "green").save(p)
    r = C.post("/api/materials", json={"title": title, "body": "대나무숲 바람이 시원했어요.", "targets": ["instatoon", "thread"],
                                       "attachments": [{"kind": "photo", "path": str(p)}]})
    assert r.status_code == 200, r.text
    return r.json()


def _new(mid):
    r = C.post("/api/thread", json={"material_id": mid})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_create_single_then_edit_patch_publish(th):
    m = _mat(th)
    cid = _new(m["id"])
    assert C.post(f"/api/thread/{cid}/create", json={"narrator": "요래", "tone": "humor"}).status_code == 200
    t = _wait(cid)
    assert t["state"] == "done", (t["message"], t.get("problems"))
    assert t["request"]["effort"] == "medium"
    g = C.get(f"/api/thread/{cid}").json()
    d = g["doc"]
    assert g["version"] == 1 and d["mode"] == "single" and len(d["posts"]) == 1 and d["narrator"] == "요래" and d["tone"] == "humor"
    assert d["topic_tag"] == "담양여행" and d["media_refs"] == [m["attachments"][0]["id"]]  # 없는 사진 ID는 버림
    assert C.get(f"/api/materials/{m['id']}").json()["plat_state"] == {"instatoon": "todo", "thread": "review"}
    # 직접 수정(AI 0회) → 새 판본, 바뀐 블록만 기록
    d["posts"].append({"block_id": "b2", "text": "덧붙임: 입구 주차장이 편했어요."})
    d["posts"][0]["text"] += " 진짜예요."
    r = C.put(f"/api/thread/{cid}/doc", json={"doc": d, "base": 1}).json()
    assert r["version"] == 2 and r["doc"]["mode"] == "chain" and set(r["changed"]) == {"b1", "b2"}
    assert C.put(f"/api/thread/{cid}/doc", json={"doc": d, "base": 1}).status_code == 409  # 오래된 기준
    assert C.put(f"/api/thread/{cid}/doc", json={"doc": r["doc"], "base": 2}).status_code == 400  # 바뀐 것 없음
    # 블록 자연어 수정 → 후보(판본 그대로) → 적용, 고르지 않은 블록 출력은 버림
    th["mp"].setenv("MOCK_STUDIO", "outscope")
    assert C.post(f"/api/thread/{cid}/patch", json={"instruction": "첫 글을 더 밝게", "blocks": ["b2"]}).status_code == 200
    t = _wait(cid)
    th["mp"].setenv("MOCK_STUDIO", "ok")
    assert t["state"] == "done" and t["request"]["effort"] == "low"
    g = C.get(f"/api/thread/{cid}").json()
    cand = g["candidate"]
    assert g["version"] == 2 and cand["changed"] == ["b2"] and any("고르지 않은" in n for n in cand["notes"])
    a = C.post(f"/api/thread/{cid}/candidate/accept").json()
    assert a["version"] == 3 and a["doc"]["posts"][1]["text"].endswith("(고침)") and not a["doc"]["posts"][0]["text"].endswith("(고침)")
    assert C.get(f"/api/thread/{cid}").json()["candidate"] is None
    assert C.post(f"/api/thread/{cid}/patch", json={"instruction": "x고침", "blocks": []}).status_code == 400
    # 내보내기: 번호는 본문에 넣지 않음
    txt = C.get(f"/api/thread/{cid}/export").content.decode("utf-8")
    assert "———" in txt and "[1/2]" not in txt and txt.endswith("#담양여행")
    z = zipfile.ZipFile(io.BytesIO(C.get(f"/api/thread/{cid}/export?fmt=zip").content))
    assert z.namelist() == ["01.txt", "02.txt", "전체.txt"]
    # 되살리기·완성·게시 기록(직접 게시 후 기록만)
    assert C.post(f"/api/thread/{cid}/restore", json={"version": 1}).json()["version"] == 4
    c = C.post(f"/api/thread/{cid}/complete", json={}).json()
    assert c["state"] == "made" and c["complete_version"] == 4
    p = C.post(f"/api/thread/{cid}/publish", json={"posted": True, "url": "https://www.threads.net/@x/post/1"}).json()
    assert p["state"] == "posted" and p["platforms"]["threads"]["version"] == 4
    assert C.get(f"/api/materials/{m['id']}").json()["plat_state"]["thread"] == "posted"
    assert C.post(f"/api/thread/{cid}/publish", json={"posted": True, "url": "ftp://x"}).status_code == 400


def test_long_text_warns_not_truncated_and_chain(th):
    cid = _new(_mat(th, "[테스트] 긴 글")["id"])
    th["mp"].setenv("MOCK_STUDIO", "long")
    C.post(f"/api/thread/{cid}/create", json={})
    assert _wait(cid)["state"] == "done"
    th["mp"].setenv("MOCK_STUDIO", "ok")
    g = C.get(f"/api/thread/{cid}").json()
    n = len(g["doc"]["posts"][0]["text"])
    assert n > g["warn_chars"] and any(c["level"] == "warn" for c in g["checks"])  # 경고만, 자르지 않음
    assert "공식" not in " ".join(c["message"] for c in g["checks"])
    cid2 = _new(_mat(th, "[테스트] 연결 글")["id"])
    th["mp"].setenv("MOCK_STUDIO", "chain")
    C.post(f"/api/thread/{cid2}/create", json={"allow_chain": True})
    assert _wait(cid2)["state"] == "done"
    th["mp"].setenv("MOCK_STUDIO", "ok")
    d = C.get(f"/api/thread/{cid2}").json()["doc"]
    assert d["mode"] == "chain" and [p["block_id"] for p in d["posts"]] == ["b1", "b2", "b3"]


def test_bad_output_and_independent_from_instatoon(th):
    m = _mat(th, "[테스트] 같은 소재 두 콘텐츠")
    cid = _new(m["id"])
    th["mp"].setenv("MOCK_STUDIO", "bad")
    C.post(f"/api/thread/{cid}/create", json={})
    t = _wait(cid)
    th["mp"].setenv("MOCK_STUDIO", "ok")
    assert t["state"] == "failed" and C.get(f"/api/thread/{cid}").json()["version"] is None
    # 같은 소재로 인스타툰 기록 — 스레드와 별개(상태·판본 따로)
    toon = C.post("/api/toon", json={"material_id": m["id"]}).json()
    assert toon["id"] != cid
    C.post(f"/api/thread/{cid}/create", json={})
    assert _wait(cid)["state"] == "done"
    ms = C.get(f"/api/materials/{m['id']}").json()["plat_state"]
    assert ms == {"instatoon": "doing", "thread": "review"}
    assert C.get("/api/toon", params={"material_id": m["id"]}).json()["items"][0]["version"] is None


def test_task_state_published_after_on_end():
    """v1.0.0 경쟁 조건: on_end(상태 저장)가 끝나기 전에는 ‘완료’로 보이지 않고, 그동안 다른 AI 작업도 시작되지 않는다."""
    import threading
    from fastapi import HTTPException
    from app import studio_ai
    gate, seen = threading.Event(), {}

    def on_end(task):
        seen["view_state"] = task["state"]
        seen["public_state"] = studio_ai.task_of("test", 1)["state"]
        try:
            studio_ai.spawn("test", 2, "겹침", lambda t: None, {})
            seen["second"] = "started"
        except HTTPException as e:
            seen["second"] = e.status_code
        gate.set()
    studio_ai.spawn("test", 1, "경쟁 조건", lambda t: None, {}, on_end)
    assert gate.wait(10)
    end = _time.time() + 5
    while studio_ai.task_of("test", 1)["state"] == "running" and _time.time() < end:
        _time.sleep(0.02)
    assert seen == {"view_state": "done", "public_state": "running", "second": 409}
    assert studio_ai.task_of("test", 1)["state"] == "done" and studio_ai.task_of("test", 1)["stage"] == "done"
