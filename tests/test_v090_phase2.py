"""v0.9.0 Phase 2 — 맛집 v1.3·국내여행 v1.1·해외여행 v1.1·클라이밍 v1.0 실제 작업 흐름.

- 제작 기준에 고정된 작업은 그 버전의 새 질문지(app/production/questions/<스펙>.json)를 쓰고, 기존 작업은 기존 질문지 그대로
- 새 질문지는 기존 답변 칸(시트!셀)을 하나도 잃지 않는다(기존 답변·Excel 가져오기 호환)
- 작업 기준 카테고리 API·Excel 내보내기/가져오기·제작 자료(질문지 답변)가 새 질문지를 따른다
- 카테고리마다: 모의 Codex 가 구조화 원고(JSON)를 쓰면 → 앱이 검수·변환 → 원고 검수 오류 없음 → 승인 디자인 HTML(A 복사)
"""
from __future__ import annotations

import copy
import io
import json

import pytest

from test_backend import C, color_plate, codex  # noqa: F401
from test_v090_production import _no_music_auto, run_codex_json  # noqa: F401 — 자동 예약 끄기(autouse)
from app.config import CATEGORIES
from app.production import manuscript, registry

CORE = ["restaurant@1.3", "domestic_travel@1.1", "overseas_travel@1.1", "climbing@1.0"]


def _job(cid, engine="spec"):
    r = C.post("/api/jobs", json={"category_id": cid, "title": "[테스트] Phase 2", "is_test": True, "engine": engine})
    assert r.status_code == 200, r.text
    return r.json()


def _walk(o, f):
    if isinstance(o, dict):
        f(o)
        for v in o.values():
            _walk(v, f)
    elif isinstance(o, list):
        for v in o:
            _walk(v, f)


def _real(spec) -> dict:
    """예시(가상) 구조화 원고 → 실제 원고처럼(가상 표시·근거·추천곡·움짤 파일명만 바꿈)"""
    d = json.loads((spec.dir / "03_data" / "example_demo.json").read_text(encoding="utf-8"))
    d["is_demo"] = False
    d["main_keyword_source"] = "user"

    def fix(x):
        if x.get("basis") == "demo":
            x["basis"] = "visit"
        for k in ("filename", "hero_filename"):
            if isinstance(x.get(k), str):
                # 앱의 사진 이름은 원본 파일명(폴더 없음) — 예시의 ‘1일차/’ 같은 상대 경로는 같은 이름이 겹칠 때만 쓰는 표기
                x[k] = x[k].rsplit("/", 1)[-1].replace(".gif", ".jpg").replace(".mp4", ".jpg")
    _walk(d, fix)
    if spec.category == "restaurant":
        for v in d["facts"] + d["menu"] + d["faq"]:
            v["basis"] = "visit"
        d["menu_note"] = ""
    if spec.category == "climbing":  # 실사용은 실제 자산 목록 필수
        d["available_filenames"] = _media_names(d) + [d["thumbnail_filename"]]
    m = d.get("music") or {}
    m.update(track="모의가수 – 모의 곡", reason="돌아오는 길에 들은 곡이에요.")
    d["music"] = m
    return d


def _media_names(d) -> list[str]:
    out = []
    _walk(d, lambda x: [out.append(x[k]) for k in ("filename", "hero_filename") if isinstance(x.get(k), str)])
    hero = d.get("hero")
    if isinstance(hero, dict) and isinstance(hero.get("filename"), str):
        out.append(hero["filename"])
    return list(dict.fromkeys(n for n in out if n))


# ───────────────────────── 질문지

@pytest.mark.parametrize("sid", CORE)
def test_spec_questionnaire_keeps_every_legacy_answer_cell(sid):
    spec = registry.get(sid)
    q = spec.questions()
    assert q and q["spec_id"] == sid and q["source_xlsx"].endswith(".xlsx")
    assert q["compat"]["base"] == f"categories/{spec.category}/questions.json" and q["compat"]["missing"] == []
    cur = json.loads((CATEGORIES / spec.category / "questions.json").read_text(encoding="utf-8"))

    def cells(s):
        return {f"{sh['name']}!{b['cell']}" for sh in s["sheets"] for b in sh["blocks"] if b["type"] == "question"}
    assert cells(cur) <= cells(q)  # 기존 답변 칸 전부 유지


def test_job_category_uses_pinned_spec_questionnaire():
    j = _job("restaurant")
    c = C.get(f"/api/jobs/{j['id']}/category").json()
    assert c["spec"]["id"] == "restaurant@1.3"
    keys = {f"{s['name']}!{b['cell']}" for s in c["questions"]["sheets"] for b in s["blocks"] if b["type"] == "question"}
    assert "맛집질문지!D76" in keys and "맛집질문지!D77" in keys  # v1.3 새 질문
    assert c["review"]["greeting_paragraph"] is True  # 승인 레이아웃 검수 규칙
    leg = _job("restaurant", engine="legacy")
    lc = C.get(f"/api/jobs/{leg['id']}/category").json()
    assert "spec" not in lc and lc["questions"] == C.get("/api/categories/restaurant").json()["questions"]  # 기존 작업은 그대로


def test_broken_pin_is_409_not_silent_fallback():
    j = _job("restaurant")
    from app import db
    job = db.q1("SELECT * FROM jobs WHERE id=?", (j["id"],))
    ex = db.jload(job["extra"])
    ex["production"]["spec_id"] = "restaurant@0.0"
    with db.tx() as c:
        c.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(ex), j["id"]))
    assert C.get(f"/api/jobs/{j['id']}/category").status_code == 409


def test_spec_job_excel_roundtrip_and_package_answers(codex):
    j = _job("restaurant")
    ans = {"맛집질문지!D76": "새 질문 답변 테스트", "맛집질문지!D7": "테스트 피자집"}
    r = C.put(f"/api/jobs/{j['id']}/answers", json={"answers": ans})
    assert r.status_code == 200, r.text
    x = C.get(f"/api/jobs/{j['id']}/excel/export")
    assert x.status_code == 200
    j2 = _job("restaurant")
    r = C.post(f"/api/jobs/{j2['id']}/excel/import", files={"file": ("a.xlsx", io.BytesIO(x.content))})
    assert r.status_code == 200, r.text
    got = C.get(f"/api/jobs/{j2['id']}").json()["answers"]
    assert got.get("맛집질문지!D76") == "새 질문 답변 테스트"  # 새 칸도 Excel 로 오감
    r = C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"})
    assert r.status_code == 200, r.text
    from app import db, package
    job = db.q1("SELECT * FROM jobs WHERE id=?", (j["id"],))
    mat = package.run_dir(j["id"], db.jload(job["gen_state"])["run"]) / "자료"
    assert "새 질문 답변 테스트" in (mat / "02_질문지_답변.md").read_text(encoding="utf-8")
    import openpyxl
    wb = openpyxl.load_workbook(mat / "02_질문지_답변.xlsx")
    assert wb["맛집질문지"]["D76"].value == "새 질문 답변 테스트"  # 새 버전 양식(v1.3 XLSX)에 기록


# ───────────────────────── 카테고리별 실제 흐름(모의 Codex)

@pytest.mark.parametrize("sid", CORE)
def test_category_flow_json_to_approved_html(sid, codex, tmp_path):
    spec = registry.get(sid)
    d = _real(spec)
    spec.validate(copy.deepcopy(d))
    j = _job(spec.category)
    assert j["extra"]["production"]["spec_id"] == sid
    names = _media_names(d)
    files = [("files", color_plate(n, (30 + 7 * i % 200, 90, 140))) for i, n in enumerate(names)]
    if files:
        assert C.post(f"/api/jobs/{j['id']}/media", files=files).status_code == 200
    run = run_codex_json(j["id"], d, codex, tmp_path)
    assert run["state"] in ("done", "review"), run
    job = C.get(f"/api/jobs/{j['id']}").json()
    ms = next(x for x in job["drafts"] if x["part"] == 1)["manuscript"]
    assert ms.strip() == manuscript.to_manuscript(spec.family, d).strip()
    items = C.get(f"/api/jobs/{j['id']}/review-status").json()["parts"][0]["review"]["items"]
    assert not [i for i in items if i["level"] == "error"], items
    info = C.get(f"/api/jobs/{j['id']}/production").json()
    assert info["spec"]["id"] == sid and info["parts"][0]["state"] == "ok" and info["parts"][0]["text"] is False
    h = C.get(f"/api/jobs/{j['id']}/production/html?part=1")
    assert h.status_code == 200 and h.text == spec.render(d).html and "navigator.clipboard" in h.text
    assert C.get(f"/api/jobs/{j['id']}/production/html?part=1&format=txt").status_code == 404  # TXT 는 07~10 만


def test_hero_and_thumbnail_must_be_different_files():
    from app.production import flow
    from app.production.kit import SpecError
    for s in registry.all_specs():  # 전달 예시는 모두 분리돼 있음
        dd = s.dir / "03_data"
        for p in ([dd / "example_demo.json"] if (dd / "example_demo.json").exists() else sorted(dd.glob("*_검수예시.json"))):
            flow.app_checks(json.loads(p.read_text(encoding="utf-8")))
    with pytest.raises(SpecError, match="같은 파일"):
        flow.app_checks({"hero_filename": "a.jpg", "thumbnail_filename": "a.jpg"})
    with pytest.raises(SpecError, match="같은 파일"):
        flow.app_checks({"hero": {"kind": "photo", "filename": "b.jpg"}, "thumbnail_filename": "b.jpg"})
