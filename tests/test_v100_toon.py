"""v1.0.0 — 인스타툰: V2 픽셀 재현, 직접 편집(AI 0회·바뀐 페이지만), 페이지 추가·삭제·순서, 판본·되살리기, 검사·완성·게시 기록,
Codex 제작·자연어 수정 후보(모의 Codex — 실제 호출 없음), 새 에셋 요청 → 후보 → 작품 사용 승인 → 공식 등록(임시 ARAETOON 사본에만).

ARAETOON 원본은 읽기만 한다 — 테스트 전후 인덱스·V2 폴더 해시 비교.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import time as _time
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from test_backend import C, FAKE_MODELS, MOCK, tree_hash  # noqa: F401
from app import codex_runner, db

ARAE = Path(os.environ.get("BLOGLAB_TEST_ARAETOON", r"C:\Projects\ARAETOON"))
ED2 = ARAE / "05_인스타툰_제작" / "ISFJ_Travel_Pilot_01" / "Edition_02"
pytestmark = pytest.mark.skipif(not (ED2 / "scenes").is_dir() or not (ARAE / "02_공용_제작_자산" / "Fonts").is_dir(),
                                reason="ARAETOON V2(Edition_02)·글꼴 없음(인스타툰 테스트 생략)")
V2_SHA = {"p01": "97e937713dfe58ef", "p02": "444b08f75879f300", "p03": "a95338909323b7b6", "p04": "87d89401cc2ef51a",
          "p05": "d3898c292151e5db", "p06": "92497eca7dcda699", "p07": "9ccc6b228b97c8b7"}


@pytest.fixture(scope="module")
def tv(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("toon")
    home = tmp / "codex_home"
    home.mkdir()
    (home / "models_cache.json").write_text(json.dumps(FAKE_MODELS), encoding="utf-8")
    (home / "config.toml").write_text('[windows]\nsandbox = "elevated"\n', encoding="utf-8")
    mp = pytest.MonkeyPatch()
    for k, v in {"CODEX_HOME": str(home), "MOCK_CODEX_MODE": "ok", "MOCK_CODEX_AUTH": "chatgpt", "MOCK_STUDIO": "ok"}.items():
        mp.setenv(k, v)
    codex_runner._status_cache.clear()
    before = {"ed2": tree_hash(ED2), "index": tree_hash(ARAE / "03_캐릭터_검색시스템"), "fonts": tree_hash(ARAE / "02_공용_제작_자산" / "Fonts")}
    assert C.put("/api/settings", json={"codex_path": str(MOCK), "codex_model": "", "codex_effort": "", "araetoon_dir": str(ARAE)}).status_code == 200
    yield {"mp": mp, "tmp": tmp}
    for _ in range(100):
        if not codex_runner.is_running():
            break
        _time.sleep(0.2)
    C.put("/api/settings", json={"codex_path": "", "araetoon_dir": ""})
    codex_runner._status_cache.clear()
    mp.undo()
    assert tree_hash(ED2) == before["ed2"], "ARAETOON V2 폴더가 바뀌었습니다!"
    assert tree_hash(ARAE / "03_캐릭터_검색시스템") == before["index"], "아래툰 캐릭터 인덱스가 바뀌었습니다!"
    assert tree_hash(ARAE / "02_공용_제작_자산" / "Fonts") == before["fonts"]


def _get(cid, **kw):
    r = C.get(f"/api/toon/{cid}", params=kw)
    assert r.status_code == 200, r.text
    return r.json()


def _shas(man):
    return {p["page_id"]: (p.get("sha256") or "")[:16] for p in man["pages"]}


def _wait(cid, timeout=60):
    end = _time.time() + timeout
    while _time.time() < end:
        t = C.get(f"/api/toon/{cid}/task").json()["task"]
        if t and t["state"] != "running":
            return t
        _time.sleep(0.25)
    raise AssertionError("인스타툰 작업이 끝나지 않음")


@pytest.fixture(scope="module")
def v2c(tv):
    r = C.post("/api/toon/import-v2", json={"folder": str(ED2)})
    assert r.status_code == 200, r.text
    return r.json()["content"]["id"]


def test_v2_pixel_identical_with_new_renderer(v2c):
    g = _get(v2c)
    assert g["version"] == 1 and g["manifest"]["state"] == "review" and g["manifest"]["rendered"] == 7
    assert _shas(g["manifest"]) == V2_SHA  # V2 render.py 결과(PROGRESS.json sha256)와 픽셀까지 같음
    assert all(not p["issues"] for p in g["manifest"]["pages"])
    doc = g["doc"]
    assert [p["seed"] for p in doc["pages"]] == list(range(741, 748))
    assert doc["mbti"] and doc["hashtags"] == ["아래툰", "인스타툰", "ISFJ", "여행툰", "ISFJ공감"]
    assert doc["assets"]["coast"]["status"] == "pending_official" and doc["assets"]["coast"]["source"] == "araetoon_path"
    assert doc["pages"][1]["layers"][1]["value"] == "{{page}} / {{total}}"  # ‘02 / 07’ → 번호 표기(그린 결과는 같음)


def test_direct_edit_rerenders_only_changed_page(v2c):
    g = _get(v2c)
    doc, base = g["doc"], g["version"]
    b = next(l for l in doc["pages"][2]["layers"] if l["type"] in ("text", "bubble") and "{{" not in l["value"])
    b["value"] = b["value"][:3] + "!"
    r = C.put(f"/api/toon/{v2c}/doc", json={"doc": doc, "base": base})
    assert r.status_code == 200, r.text
    man = r.json()["manifest"]
    assert man["rendered"] == 1 and man["reused"] == 6 and man["changed"] == ["p03"]
    s = _shas(man)
    assert s["p03"] != V2_SHA["p03"] and all(s[k] == V2_SHA[k] for k in V2_SHA if k != "p03")
    # 이전 판본 파일은 그대로
    assert _shas(_get(v2c, version=1)["manifest"]) == V2_SHA
    # 오래된 기준(base)으로 저장 → 409(다른 창에서 먼저 저장)
    assert C.put(f"/api/toon/{v2c}/doc", json={"doc": doc, "base": base}).status_code == 409


def test_reorder_add_delete_only_number_pages(v2c):
    g = _get(v2c)
    doc, base = g["doc"], g["version"]
    tok = {p["page_id"] for p in doc["pages"] if any("{{" in str(l.get("value", "")) for l in p["layers"])}
    pages = doc["pages"]
    pages.insert(1, pages.pop(6))  # p07을 두 번째로
    r = C.put(f"/api/toon/{v2c}/doc", json={"doc": doc, "base": base}).json()
    order = [p["page_id"] for p in r["doc"]["pages"]]
    moved = {pid for i, pid in enumerate(order, 1) if pid in tok and i != int(pid[1:])}
    assert r["manifest"]["rendered"] == len(moved) and "order" in r["manifest"]["changed"]
    # 페이지 삭제 → 총 장수 바뀜 → 번호 표기 페이지만 다시(삭제한 페이지는 이 판본에서만 빠지고 이전 판본에 남음)
    doc = r["doc"]
    doc["pages"] = [p for p in doc["pages"] if p["page_id"] != "p04"]
    r2 = C.put(f"/api/toon/{v2c}/doc", json={"doc": doc, "base": r["version"]}).json()
    assert r2["manifest"]["rendered"] == len(tok - {"p04"}) and "-p04" in r2["manifest"]["changed"]
    # 새 페이지 추가(고정 ID·자기 시드) → 총 장수 다시 바뀜 → 번호 표기 페이지 + 새 페이지
    doc = r2["doc"]
    doc["pages"].append({"page_id": "p99", "label": "추가", "type": "A", "background": "#fbf5e8", "seed": 900,
                         "layers": [{"layer_id": "L01", "type": "text", "x": 540, "y": 600, "value": "끝!", "size": 80, "style": "title"}]})
    r3 = C.put(f"/api/toon/{v2c}/doc", json={"doc": doc, "base": r2["version"]}).json()
    assert r3["manifest"]["rendered"] == len(tok - {"p04"}) + 1 and len(r3["doc"]["pages"]) == 7
    assert any(p["page_id"] == "p04" for p in _get(v2c, version=r["version"])["doc"]["pages"])
    # 되살리기 → 새 판본(원래 v001과 같은 그림)
    rs = C.post(f"/api/toon/{v2c}/restore", json={"version": 1}).json()
    assert _shas(rs["manifest"]) == V2_SHA and rs["version"] == r3["version"] + 1


def test_invalid_doc_rejected_no_new_version(v2c):
    g = _get(v2c)
    n = len(g["versions"])
    for bad in ({"type": "script", "value": "x"}, {"type": "actor", "asset": "../../Windows/x.png", "x": 1, "bottom": 1, "w": 10, "h": 10},
                {"type": "rect", "coords": [500, 10, 100, 20]}):
        doc = json.loads(json.dumps(g["doc"]))
        doc["pages"][0]["layers"].append({"layer_id": "ZZ", **bad})
        r = C.put(f"/api/toon/{v2c}/doc", json={"doc": doc})
        assert r.status_code == 400 and r.json()["detail"]["problems"], bad
    doc = json.loads(json.dumps(g["doc"]))
    doc["assets"]["x"] = {"source": "work", "ref": "C:/Windows/notepad.exe", "sha256": "0" * 64}
    assert C.put(f"/api/toon/{v2c}/doc", json={"doc": doc}).status_code == 400
    assert len(_get(v2c)["versions"]) == n


def test_checks_block_complete_then_publish_record(v2c):
    g = _get(v2c)
    doc = g["doc"]
    doc["pages"][0]["layers"].append({"layer_id": "OUT", "type": "text", "x": 1070, "y": 600, "value": "밖으로 나가는 글자", "size": 60})
    pv = C.post(f"/api/toon/{v2c}/preview", json={"doc": doc, "page_id": doc["pages"][0]["page_id"]}).json()
    assert pv["image"].startswith("data:image/jpeg") and any(i["code"] == "text_outside" for i in pv["issues"])
    assert len(_get(v2c)["versions"]) == len(g["versions"])  # 미리보기는 저장 안 함
    r = C.put(f"/api/toon/{v2c}/doc", json={"doc": doc, "base": g["version"]}).json()
    assert r["manifest"]["state"] == "error"
    assert C.post(f"/api/toon/{v2c}/complete", json={}).status_code == 409
    doc["pages"][0]["layers"] = [l for l in doc["pages"][0]["layers"] if l["layer_id"] != "OUT"]
    r = C.put(f"/api/toon/{v2c}/doc", json={"doc": doc, "base": r["version"]}).json()
    assert r["manifest"]["state"] == "review" and r["manifest"]["rendered"] == 1  # 고친 그 페이지만 다시(바로 앞 판본 기준)
    c = C.post(f"/api/toon/{v2c}/complete", json={}).json()
    assert c["state"] == "made" and c["complete_version"] == r["version"] and c["checks"] == []
    p = C.post(f"/api/toon/{v2c}/publish", json={"posted": True, "url": "https://www.instagram.com/p/test/"}).json()
    assert p["state"] == "posted" and p["platforms"]["instagram"]["version"] == r["version"]
    p = C.post(f"/api/toon/{v2c}/publish", json={"posted": False}).json()
    assert p["state"] == "made" and "instagram" not in p["platforms"]
    z = C.get(f"/api/toon/{v2c}/export")
    names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert names == [f"{i:02}.png" for i in range(1, 8)] + ["caption.txt"]


def _material(tv, photo=True, title="[테스트] 담양 죽녹원 산책"):
    att = []
    if photo:
        p = tv["tmp"] / "죽녹원.jpg"
        Image.new("RGB", (1200, 900), "#5a8a4a").save(p, quality=90)
        att = [{"kind": "photo", "path": str(p)}]
    r = C.post("/api/materials", json={"title": title, "body": "대나무숲 바람이 시원했어요.", "targets": ["instatoon"], "attachments": att})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_codex_create_with_photo_then_patch_candidate(tv):
    mid = _material(tv)
    cid = C.post("/api/toon", json={"material_id": mid}).json()["id"]
    r = C.post(f"/api/toon/{cid}/create", json={})
    assert r.status_code == 200, r.text
    t = _wait(cid)
    assert t["state"] == "done", (t["message"], t.get("problems"), t.get("trace"))
    assert t["request"]["effort"] == "high"
    g = _get(cid)
    assert g["version"] == 1 and [p["page_id"] for p in g["doc"]["pages"]] == ["p01", "p02", "p03"]
    assert g["manifest"]["state"] == "review" and all(p["file"] for p in g["manifest"]["pages"])
    ph = g["doc"]["assets"]["photo_ph1"]
    assert ph["source"] == "work" and ph["kind"] == "photo"
    assert C.get(f"/api/materials/{mid}").json()["plat_state"]["instatoon"] == "review"
    assert g["doc"]["mbti"] is False and "MBTI" not in g["doc"]["caption"]
    # 자연어 수정 → 후보만(판본 그대로), 범위 밖 출력은 버림
    tv["mp"].setenv("MOCK_STUDIO", "outscope")
    r = C.post(f"/api/toon/{cid}/patch", json={"instruction": "두 번째 장 대사를 더 밝게", "pages": ["p02"], "caption": True})
    assert r.status_code == 200, r.text
    assert _wait(cid)["state"] == "done"
    tv["mp"].setenv("MOCK_STUDIO", "ok")
    g = _get(cid)
    cand = g["candidate"]
    assert g["version"] == 1 and cand and cand["base"] == 1
    assert set(cand["changed"]) == {"p02", "caption", "hashtags"}
    assert any("범위 밖" in n for n in cand["notes"]) and any("다른 페이지 영향" in n for n in cand["notes"])
    assert C.get(f"/api/toon/{cid}/candidate/02_p02.png").status_code == 200
    a = C.post(f"/api/toon/{cid}/candidate/accept").json()
    assert a["version"] == 2 and a["manifest"]["rendered"] == 1 and a["manifest"]["reused"] == 2
    g = _get(cid)
    assert g["candidate"] is None and g["doc"]["caption"] == "고친 캡션" and g["doc"]["pages"][0]["background"] == "#fbf5e8"
    # 범위 없이 → 400(전면 재생성 금지)
    assert C.post(f"/api/toon/{cid}/patch", json={"instruction": "전부 다시"}).status_code == 400


def test_codex_bad_output_keeps_nothing(tv):
    cid = C.post("/api/toon", json={"material_id": _material(tv, photo=False, title="[테스트] 실패 소재")}).json()["id"]
    tv["mp"].setenv("MOCK_STUDIO", "bad")
    C.post(f"/api/toon/{cid}/create", json={})
    t = _wait(cid)
    tv["mp"].setenv("MOCK_STUDIO", "ok")
    assert t["state"] == "failed" and t["problems"]
    g = _get(cid)
    assert g["version"] is None and g["content"]["error"]
    tv["mp"].setenv("MOCK_STUDIO", "noout")
    C.post(f"/api/toon/{cid}/create", json={})
    t = _wait(cid)
    tv["mp"].setenv("MOCK_STUDIO", "ok")
    assert t["state"] == "failed" and "만들지 않았" in t["message"] and _get(cid)["version"] is None


def _png_bytes(alpha=True):
    im = Image.new("RGBA" if alpha else "RGB", (600, 700), (0, 0, 0, 0) if alpha else "white")
    from PIL import ImageDraw
    ImageDraw.Draw(im).ellipse((100, 100, 500, 650), fill=(240, 200, 120, 255))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def test_new_asset_request_pending_approve_and_unknown_key(tv):
    cid = C.post("/api/toon", json={"material_id": _material(tv, photo=False, title="[테스트] 비 오는 날")}).json()["id"]
    tv["mp"].setenv("MOCK_STUDIO", "needasset")
    C.post(f"/api/toon/{cid}/create", json={})
    assert _wait(cid)["state"] == "done"
    tv["mp"].setenv("MOCK_STUDIO", "ok")
    g = _get(cid)
    man = g["manifest"]
    assert man["state"] == "needs_asset"
    p4 = next(p for p in man["pages"] if p["page_id"] == "p04")
    assert p4["file"] == "" and p4["state"] == "needs_asset"  # 자리표시 그림을 완성으로 치지 않음
    req = g["doc"]["asset_requests"][0]
    assert req["status"] == "open" and req["candidates"]  # 중복 후보(기존 인덱스)도 함께
    assert C.post(f"/api/toon/{cid}/complete", json={}).status_code == 409
    # 사용자가 직접 만든 PNG를 후보로 → 작품 사용 승인 → 그 페이지만 그림
    up = C.post(f"/api/toon/{cid}/requests/{req['id']}/upload", files={"file": ("umbrella.png", _png_bytes(), "image/png")})
    assert up.status_code == 200, up.text
    pend = up.json()
    assert pend["state"] == "pending" and not pend["checks"]
    assert len(_get(cid)["versions"]) == 1  # 올리기만으로는 판본 그대로
    ap = C.post(f"/api/toon/pending/{pend['id']}/approve", json={}).json()
    assert ap["manifest"]["state"] == "review" and ap["manifest"]["rendered"] == 1
    d = _get(cid)["doc"]
    assert d["assets"][req["key"]]["source"] == "work" and d["asset_requests"][0]["status"] == "approved"
    # 투명하지 않은 후보 → 확인 문구
    up2 = C.post(f"/api/toon/{cid}/requests/{req['id']}/upload", files={"file": ("flat.png", _png_bytes(False), "image/png")}).json()
    assert any("투명" in c for c in up2["checks"])
    # 인덱스에 없는 키 → 새 에셋 요청으로 바뀜 → 기존 에셋으로 대신(생성 0회)
    cid2 = C.post("/api/toon", json={"material_id": _material(tv, photo=False, title="[테스트] 모르는 키")}).json()["id"]
    tv["mp"].setenv("MOCK_STUDIO", "unknown")
    C.post(f"/api/toon/{cid2}/create", json={})
    assert _wait(cid2)["state"] == "done"
    tv["mp"].setenv("MOCK_STUDIO", "ok")
    g = _get(cid2)
    rq = g["doc"]["asset_requests"][0]
    assert rq["key"].startswith("new_arae_flying_dragon") and g["manifest"]["state"] == "needs_asset"
    use = C.post(f"/api/toon/{cid2}/requests/{rq['id']}/use", json={"key": rq["candidates"][0]}).json()
    assert use["manifest"]["state"] == "review"


def test_official_registration_on_temp_araetoon_copy(tv):
    """공식 등록은 임시 ARAETOON 사본에서만 시험(원본에는 쓰지 않음) — 백업·잠금·중복 거부·등록 후 검색."""
    fake = tv["tmp"] / "ARAETOON_copy"
    (fake / "03_캐릭터_검색시스템").mkdir(parents=True)
    shutil.copy2(ARAE / "03_캐릭터_검색시스템" / "asset_catalog.json", fake / "03_캐릭터_검색시스템" / "asset_catalog.json")
    shutil.copytree(ARAE / "02_공용_제작_자산" / "Fonts", fake / "02_공용_제작_자산" / "Fonts")
    cid = next(c["id"] for c in C.get("/api/toon").json()["items"] if c["title"].startswith("[테스트] 비 오는"))
    pend = next(p for p in _get(cid)["pending"] if p["state"] == "approved_work")
    assert C.post(f"/api/toon/pending/{pend['id']}/register", json={"key": "arae_umbrella_test"}).status_code == 400  # confirm 없음
    assert C.put("/api/settings", json={"araetoon_dir": str(fake)}).status_code == 200
    try:
        r = C.post(f"/api/toon/pending/{pend['id']}/register",
                   json={"confirm": True, "key": "arae_umbrella_test", "character": "아래", "emotion": "기쁨", "action": "우산 들기", "keywords": "우산 비"})
        assert r.status_code == 200, r.text
        reg = r.json()["registered"]
        assert (fake / reg["path"]).is_file() and Path(reg["backup"]).is_file()
        rows = json.loads((fake / "03_캐릭터_검색시스템" / "asset_catalog.json").read_text(encoding="utf-8"))
        assert rows[-1]["asset_id"] == "BL/arae_umbrella_test" and rows[-1]["asset_type"] == "정적 PNG"
        assert not (fake / "03_캐릭터_검색시스템" / "asset_catalog.json.bloglab.lock").exists()
        hits = C.get("/api/toon/assets/search", params={"q": "우산", "character": "아래"}).json()["items"]
        assert any(h["key"] == "arae_umbrella_test" for h in hits)  # 등록 즉시 재사용
        # 같은 후보 다시 / 같은 키 → 거부
        assert C.post(f"/api/toon/pending/{pend['id']}/register", json={"confirm": True, "key": "arae_umbrella_x"}).status_code == 400
    finally:
        C.put("/api/settings", json={"araetoon_dir": str(ARAE)})
    assert not (ARAE / "01_캐릭터_자산" / "BLOGLAB_registered").exists()


def test_mbti_caption_check(tv):
    cid = C.post("/api/toon", json={"material_id": _material(tv, photo=False, title="[테스트] ISFJ MBTI 여행")}).json()["id"]
    C.post(f"/api/toon/{cid}/create", json={})
    assert _wait(cid)["state"] == "done"
    g = _get(cid)
    assert g["doc"]["mbti"] and g["manifest"]["checks"] == []
    doc = g["doc"]
    doc["caption"] = "안내 없는 캡션"
    r = C.put(f"/api/toon/{cid}/doc", json={"doc": doc, "base": g["version"]}).json()
    assert r["manifest"]["checks"] and r["manifest"]["rendered"] == 0
