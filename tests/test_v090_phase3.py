"""v0.9.0 Phase 3 — 숙소 리뷰·제품 리뷰·일상 활성화(제작 기준 스펙 전용 카테고리).

- 카테고리 목록: 기존 4개 뒤에 새 3개, 준비 중 목록에서 빠짐. 새 카테고리 작업은 기존 방식 설정과 관계없이 항상 스펙 고정
  (기존 방식 원고 기준이 없음 — engine: legacy 요청은 거절)
- 질문지: 숙소 27문항·제품 공통 6+제품별 20×3·일상 자유 입력 10항목, Excel 왕복(일상은 원본 양식 없이 같은 셀 위치)
- 카테고리마다 모의 Codex 구조화 원고 → 원고 검수 오류 0 → 승인 디자인 HTML(일상은 TXT 백업까지)
- 일상 썸네일 앱 합성: 지정 폰트(해시)·numpy 가 없으면 만들지 않고 이유를 알림(대체 글꼴 금지)
"""
from __future__ import annotations

import copy
import io
import json

import pytest

from test_backend import C, CATS, SPEC_CATS, color_plate, codex  # noqa: F401
from test_v090_production import _no_music_auto, run_codex_json  # noqa: F401
from app.production import manuscript, registry
from app.production.kit import SpecError

NEW = {"stay_review": "stay_review@1.0", "product_review": "product_review@1.0", "daily": "daily@1.0"}


def _walk_str(o, f):
    if isinstance(o, dict):
        return {k: _walk_str(v, f) for k, v in o.items()}
    if isinstance(o, list):
        return [_walk_str(v, f) for v in o]
    return f(o) if isinstance(o, str) else o


def _real(spec) -> dict:
    d = json.loads((spec.dir / "03_data" / "example_demo.json").read_text(encoding="utf-8"))
    d["demo"] = False
    d = _walk_str(d, lambda s: s.replace(" (가상)", "").replace("(가상)", ""))
    if spec.category == "product_review":
        for p in d["products"]:
            p["disclosure"] = "직접 구매"
    if spec.category == "daily":
        n = 0
        for s in d["stories"]:
            if s["kind"] == "placeholder":
                n += 1
                s["kind"], s["file"] = "photo", f"일상_{n:02d}.jpg"
                d["media_files"].append(s["file"])
    d["song"] = "모의가수 – 모의 곡"
    return d


def _media(d) -> list[str]:
    thumb = d.get("thumbnail")
    return [n for n in dict.fromkeys(d.get("media_files") or []) if n != thumb]


def test_new_categories_active_and_spec_only():
    ids = [c["id"] for c in C.get("/api/categories").json()]
    assert ids[:4] == CATS and ids[4:] == SPEC_CATS
    assert not {c["id"] for c in C.get("/api/categories-planned").json()} & set(NEW)
    for cid, sid in NEW.items():
        j = C.post("/api/jobs", json={"category_id": cid, "title": "[테스트] 새 카테고리", "is_test": True}).json()
        assert j["extra"]["production"]["spec_id"] == sid  # BLOGLAB_PRODUCTION_SPEC=0(기존 방식 테스트 설정)이어도 스펙 고정
        r = C.post("/api/jobs", json={"category_id": cid, "title": "[테스트] 기존 방식", "is_test": True, "engine": "legacy"})
        assert r.status_code == 400 and "제작 기준 방식" in r.json()["detail"]
        c = C.get(f"/api/jobs/{j['id']}/category").json()
        assert c["spec"]["id"] == sid and c["questions"]["spec_id"] == sid


@pytest.mark.parametrize("cid,n", [("stay_review", 27), ("product_review", 66), ("daily", 10)])
def test_new_questionnaires_and_excel_roundtrip(cid, n):
    j = C.post("/api/jobs", json={"category_id": cid, "title": "[테스트] 질문지", "is_test": True}).json()
    q = C.get(f"/api/jobs/{j['id']}/category").json()["questions"]
    keys = [f"{s['name']}!{b['cell']}" for s in q["sheets"] for b in s["blocks"] if b["type"] == "question"]
    assert len(keys) == len(set(keys)) == n
    ans = {k: f"답변 {i}" for i, k in enumerate(keys)}
    assert C.put(f"/api/jobs/{j['id']}/answers", json={"answers": ans}).status_code == 200
    x = C.get(f"/api/jobs/{j['id']}/excel/export")
    assert x.status_code == 200
    j2 = C.post("/api/jobs", json={"category_id": cid, "title": "[테스트] 질문지 2", "is_test": True}).json()
    assert C.post(f"/api/jobs/{j2['id']}/excel/import", files={"file": ("a.xlsx", io.BytesIO(x.content))}).status_code == 200
    assert C.get(f"/api/jobs/{j2['id']}").json()["answers"] == ans
    if cid == "daily":  # 자유 입력: 추천곡 질문은 기존 음악 관리가 인식(‘PICK’)
        from app import db, music
        assert music.questionnaire_songs(db.q1("SELECT * FROM jobs WHERE id=?", (j["id"],)))


@pytest.mark.parametrize("cid", list(NEW))
def test_new_category_flow_json_to_approved_html(cid, codex, tmp_path):
    spec = registry.get(NEW[cid])
    d = _real(spec)
    spec.validate(copy.deepcopy(d))
    j = C.post("/api/jobs", json={"category_id": cid, "title": "[테스트] 흐름", "is_test": True}).json()
    files = [("files", color_plate(n, (60 + 9 * i % 180, 100, 150))) for i, n in enumerate(_media(d))]
    assert C.post(f"/api/jobs/{j['id']}/media", files=files).status_code == 200
    run = run_codex_json(j["id"], d, codex, tmp_path, music_key="song")
    assert run["state"] in ("done", "review"), run
    job = C.get(f"/api/jobs/{j['id']}").json()
    ms = next(x for x in job["drafts"] if x["part"] == 1)["manuscript"]
    assert ms.strip() == manuscript.to_manuscript(spec.family, d).strip()
    items = C.get(f"/api/jobs/{j['id']}/review-status").json()["parts"][0]["review"]["items"]
    assert not [i for i in items if i["level"] == "error"], items
    info = C.get(f"/api/jobs/{j['id']}/production").json()
    assert info["parts"][0]["state"] == "ok"
    r = spec.render(d)
    h = C.get(f"/api/jobs/{j['id']}/production/html?part=1")
    assert h.status_code == 200 and h.text == r.html
    t = C.get(f"/api/jobs/{j['id']}/production/html?part=1&format=txt")
    if r.text:  # 일상(07)은 참조 renderer 가 TXT 백업을 함께 냄
        assert info["parts"][0]["text"] is True and t.status_code == 200 and t.text == r.text
    else:
        assert t.status_code == 404


def test_spec_package_for_new_category_uses_spec_not_legacy_files(codex):
    j = C.post("/api/jobs", json={"category_id": "stay_review", "title": "[테스트] 자료", "is_test": True}).json()
    assert C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"}).status_code == 200
    from app import db, package
    job = db.q1("SELECT * FROM jobs WHERE id=?", (j["id"],))
    mat = package.run_dir(j["id"], db.jload(job["gen_state"])["run"]) / "자료"
    p01 = (mat / "01_제작기준_프롬프트.txt").read_text(encoding="utf-8")
    assert "숙소" in p01 and "쓰지 않습니다" not in p01  # 안내용 prompt.txt 가 아니라 스펙 제작 프롬프트
    assert json.loads((mat / "04_예시_구조화원고.json").read_text(encoding="utf-8"))["demo"] is True


def test_daily_thumbnail_needs_pinned_fonts(tmp_path, monkeypatch):
    from app.production import fonts, thumb_daily
    monkeypatch.setattr(fonts, "FONTS", tmp_path / "fonts")
    monkeypatch.setattr(fonts, "APPROVALS", tmp_path / "fonts" / "approved.json")
    st = fonts.status("daily")
    assert not st["ok"] and {f["state"] for f in st["files"]} == {"missing"} and "ctan.org" in st["message"]
    photo = tmp_path / "p.jpg"
    photo.write_bytes(color_plate("p.jpg", (90, 120, 150))[1])
    with pytest.raises(SpecError, match="폰트가 필요|numpy"):
        thumb_daily.render(photo, tmp_path / "out.png", date="2026. 11. 27.", title="t")
    assert not (tmp_path / "out.png").exists()
    # 해시가 다른 파일은 ‘확인 필요’(대체 글꼴로 만들지 않음)
    (tmp_path / "fonts" / "daily").mkdir(parents=True)
    for n in ("UnPen.ttf", "UnPenheulim.ttf"):
        (tmp_path / "fonts" / "daily" / n).write_bytes(b"not the pinned font")
    st = fonts.status("daily")
    assert not st["ok"] and {f["state"] for f in st["files"]} == {"mismatch"}
    assert thumb_daily.date_label("2026-11-27") == "2026. 11. 27."
