"""v0.9.0 Phase 1 — 공통 제작 엔진(app/production/).

- 11개 스펙 팩의 렌더러가 전달 ZIP 의 참조 출력(rendered_demo.html/.txt, 재사용 5종 검수 예시 HTML)과 글자 단위로 같은지
- 스펙 검수(키워드 횟수·제목 후보 5·강조 1곳·줄 수·카테고리 규칙)가 위반을 한국어 메시지로 막는지
- JSON → 기존 형식 원고 변환이 결정적이고, 제작 기준 검수 규칙으로 통과하는지
- 작업 흐름: 새 작업 스펙 고정 → 제작 자료(구조화 JSON 지시) → 모의 Codex JSON → 앱이 result.md·본문 HTML 생성 → 가져오기 →
  승인 디자인 HTML(A 복사) 제공, 원고를 고치면 ‘원고 수정됨’, 검수 실패는 가져오지 않음, 기존 방식 작업은 그대로
"""
from __future__ import annotations

import copy
import json
import re

import pytest

from test_backend import C, color_plate, _wait_codex, codex  # noqa: F401
from app.production import flow, manuscript, registry
from app.production.kit import SpecError

FOOD = registry.get("restaurant@1.3")


def _demo(spec, name="example_demo.json"):
    return json.loads((spec.dir / "03_data" / name).read_text(encoding="utf-8"))


def _pairs():
    for s in registry.all_specs():
        dd = s.dir / "03_data"
        if (dd / "example_demo.json").exists():
            yield s, "example_demo.json", "03_data/rendered_demo.html", "03_data/rendered_demo.txt"
        for j in sorted(dd.glob("*_검수예시.json")):
            yield s, j.name, "01_design/" + j.stem + ".html", None


@pytest.mark.parametrize("spec,src,html_ref,txt_ref", list(_pairs()), ids=lambda x: getattr(x, "spec_id", str(x)))
def test_renderers_match_reference_output(spec, src, html_ref, txt_ref):
    out = spec.render(_demo(spec, src))
    assert out.html == (spec.dir / html_ref).read_text(encoding="utf-8")
    if txt_ref and out.text is not None:
        assert out.text == (spec.dir / txt_ref).read_text(encoding="utf-8")


def test_all_categories_have_spec_and_manifest():
    want = {"restaurant": "1.3", "domestic_travel": "1.1", "overseas_travel": "1.1", "climbing": "1.0", "stay_review": "1.0",
            "product_review": "1.0", "daily": "1.0", "ai_study": "1.0", "ai_info": "1.0", "dev_log": "1.0", "reuse": "1.0"}
    assert {c: registry.current(c).version for c in want} == want
    for s in registry.all_specs():
        man = s.manifest()
        assert man["category"] == s.category and man["version"] == s.version and re.fullmatch(r"[0-9a-f]{64}", man["zip_sha256"])
        for f in man["files"]:
            if f["kind"] != "asset":
                import hashlib
                assert hashlib.sha256((s.dir / f["path"]).read_bytes()).hexdigest() == f["sha256"], f["path"]  # 스펙 팩 무결성


def _real_food():
    d = copy.deepcopy(_demo(FOOD))
    d["is_demo"] = False
    d["main_keyword_source"] = "user"
    for v in d["facts"] + d["menu"] + d["faq"]:
        v["basis"] = "visit"
    d["music"] = {"track": "모의가수 – 모의 곡", "reason": "피자 먹고 돌아오는 길에 들은 곡이에요."}
    for s in d["stories"]:
        for m in s["media"]:
            m["filename"] = m["filename"].replace(".gif", ".jpg")
    d["map_name"] = "테스트 피자집"
    d["menu_note"] = ""
    return d


@pytest.mark.parametrize("mutate,msg", [
    (lambda d: d["intro"].append("테스트 피자집 한 번 더"), "도입부에 메인 키워드가 정확히 1회"),
    (lambda d: d["title_candidates"].pop(), "제목 후보는 정확히 5개"),
    (lambda d: d.update(title="[맛집] 후보에 없는 테스트 피자집 제목"), "최종 제목은 제목 후보 중 하나"),
    (lambda d: d["stories"][0].update(highlight="없는 강조"), "강조 문구가 본문에 정확히 한 번"),
    (lambda d: d["stories"][0]["lines"].extend(["a", "b", "c"]), "1~6줄"),
    (lambda d: d["stories"][1]["lines"].append("테스트 피자집 테스트 피자집"), "이야기의 메인 키워드는 1~2회"),
    (lambda d: d["greeting"].pop(), "인사는 2줄"),
    (lambda d: d["facts"][0].update(basis="verified"), "출처와 확인일"),
    (lambda d: d["music"].update(track=""), "추천곡"),
    (lambda d: d.update(tags=["맛집"]), "태그는 #"),
])
def test_food_validation_blocks_violations(mutate, msg):
    d = _real_food()
    FOOD.validate(d)
    mutate(d)
    with pytest.raises(SpecError) as e:
        FOOD.validate(d)
    assert msg in str(e.value)


def test_category_specific_rules():
    ov = registry.get("overseas_travel@1.1")
    d = _demo(ov)
    d["days"].append(copy.deepcopy(d["days"][0]) | {"day": 2})
    with pytest.raises(SpecError, match="1일차만"):
        ov.validate(d)
    cl = registry.get("climbing@1.0")
    d = _demo(cl)
    d["faq"] = [{"question": "q", "answer": "a"}]
    with pytest.raises(SpecError, match="독립 Q&A"):
        cl.validate(d)
    st = registry.get("stay_review@1.0")
    d = _demo(st)
    d["one_line"] = "별점 4.5/5 숙소"
    with pytest.raises(SpecError, match="별점"):
        st.validate(d)
    ru = registry.get("reuse@1.0")
    d = _demo(ru, "01_food_top5_검수예시.json")
    d["items"][0]["summary"] = "이 동네 1위 맛집"
    with pytest.raises(SpecError, match="순위"):
        ru.validate(d)
    d = _demo(ru, "05_tips_검수예시.json")
    ai = next(m for b in d["items"] for m in b["media"] if m["kind"] == "ai_explanation")
    ai["caption"] = "AI 이미지"
    with pytest.raises(SpecError, match="AI로 제작되었습니다"):
        ru.validate(d)
    d = _demo(ru, "02_time_검수예시.json")
    d["thumbnail_subtitle"] = d["thumbnail_subtitle"] + " 오전 오후"
    with pytest.raises(SpecError, match="만 있어야"):
        ru.validate(d)


def test_manuscript_is_deterministic_and_passes_spec_review():
    from app import review
    for s in registry.all_specs():
        dd = s.dir / "03_data"
        src = "example_demo.json" if (dd / "example_demo.json").exists() else sorted(p.name for p in dd.glob("*_검수예시.json"))[1]
        d = _demo(s, src)
        a, b = manuscript.to_manuscript(s.family, d), manuscript.to_manuscript(s.family, copy.deepcopy(d))
        assert a == b and a.endswith("\n")
        names = set(re.findall(r"^\[(?:사진|GIF|영상): (.+)\]$", a, re.M))
        r = review.review(a, registry.review_overrides(s), names, set())
        assert not r["items"], (s.spec_id, r["items"])
        assert "**" in a  # 강조 한 곳이 굵게


def test_legacy_review_rules_unchanged_without_flags():
    """제작 기준 규칙을 켜지 않으면 기존 검수 결과가 그대로(기존 카테고리 회귀)"""
    from app import review
    ms = manuscript.to_manuscript("experience", _real_food())
    codes = {i["code"] for i in review.review(ms, {"greeting_lines": 2, "pick_heading": "🎧 오늘의 아래 PICK",
                                                      "oneliner_heading": "🍽️ 아래의 한줄평"}, set(), set())["items"]}
    assert {"greeting_lines", "corner_order", "thumb_slot"} <= codes


# ───────────────────────── 작업 흐름(모의 Codex)

def _spec_job(cid="restaurant", engine="spec"):
    r = C.post("/api/jobs", json={"category_id": cid, "title": "[테스트] 제작 기준", "is_test": True, "engine": engine})
    assert r.status_code == 200, r.text
    return r.json()


def _upload_food_media(jid, d):
    names = [d["hero_filename"]] + [m["filename"] for s in d["stories"] for m in s["media"]]
    files = [("files", color_plate(n, (40 + 20 * i, 90, 120))) for i, n in enumerate(dict.fromkeys(names))]
    r = C.post(f"/api/jobs/{jid}/media", files=files)
    assert r.status_code == 200, r.text


@pytest.fixture(autouse=True)
def _no_music_auto():
    """음악 목록 자동 예약은 기존 테스트(test_backend·test_v071)가 검증한다. 여기서는 다른 테스트가 남긴 음악 목록
    상태(곡 수·사용 이력)에 결과가 좌우되지 않게 끄고, 끝나면 원래 값으로 돌린다."""
    before = C.get("/api/settings").json().get("music_auto", True)
    C.put("/api/settings", json={"music_auto": False})
    yield
    C.put("/api/settings", json={"music_auto": before})


def pick_hero(jid, d):
    """v0.9.1 FIX-02: 실제 흐름처럼 사용자가 첨부 사진 중 본문 대표사진을 직접 고른다(원본 비율, 원고 JSON 의 대표사진과 같은 사진).
    대표사진이 없는 카테고리(08~10)·후보가 없는 작업은 아무것도 하지 않는다."""
    from app import hero
    st = C.get(f"/api/jobs/{jid}/hero").json()
    if not st["enabled"]:
        return None
    name, _ = hero.spec_hero_value(d)
    cands = {c["name"]: c for p in st["parts"] for c in p["candidates"]}
    if not name or name not in cands:
        return None
    r = C.post(f"/api/jobs/{jid}/hero", json={"part": 1, "media_id": cands[name]["media_id"], "ratio": "original"})
    assert r.status_code == 200, r.text
    pk = r.json()["pick"]
    if isinstance(d.get("hero"), dict):  # 클라이밍 예시는 .jpg 를 GIF 로 표기 — AI 는 사용자가 고른 실제 종류(03 목록)를 쓴다
        d["hero"]["kind"] = {"image": "photo"}.get(pk["kind"], pk["kind"])
    return pk


def pick_topic(jid, d):
    """v0.9.1 FIX-01: 공부일지는 실제 흐름처럼 사용자가 이번 글 주제를 확정한다(여기서는 원고 키워드를 직접 입력한 주제로)."""
    if C.get(f"/api/jobs/{jid}/topic").json().get("enabled") and not C.get(f"/api/jobs/{jid}/topic").json().get("selected"):
        r = C.post(f"/api/jobs/{jid}/topic/select", json={"title": d.get("keyword") or "테스트 주제"})
        assert r.status_code == 200, r.text


def run_codex_json(jid, d, codex, tmp_path, music_key="music"):
    """실제 흐름처럼: 대표사진·주제 선택(v0.9.1) → 제작 자료(추천곡 예약 포함) → 예약된 곡을 원고에 → 모의 Codex 가 구조화 원고 작성 → 결과"""
    pick_hero(jid, d)
    pick_topic(jid, d)
    assert C.post(f"/api/jobs/{jid}/package", json={"mode": "codex"}).status_code == 200
    row = next((p for p in C.get(f"/api/jobs/{jid}/music").json()["parts"] if p["part"] == 1 and p.get("music")), None)
    if row:  # 앞선 테스트가 음악 목록에 곡을 넣었으면 앱이 그 곡을 예약한다 → AI 는 예약 곡을 쓴다
        d[music_key]["track"] = f"{row['music']['artist']} – {row['music']['title']}"
    src = tmp_path / "content.json"
    src.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    codex.setenv("MOCK_CODEX_JSON", str(src))
    r = C.post(f"/api/jobs/{jid}/codex/start", json={"which": "current"})
    assert r.status_code == 200, r.text
    return _wait_codex(jid)["run"]


def test_new_job_pins_spec_and_legacy_job_unchanged():
    j = _spec_job()
    assert j["extra"]["production"]["spec_id"] == "restaurant@1.3"
    leg = _spec_job(engine="legacy")
    assert "production" not in leg["extra"]
    assert C.get(f"/api/jobs/{leg['id']}/production").json() == {"spec": None, "parts": []}
    info = C.get(f"/api/jobs/{j['id']}/production").json()
    assert info["spec"]["id"] == "restaurant@1.3" and info["parts"] == []


def test_pinned_spec_survives_new_version(monkeypatch):
    j = _spec_job()
    newer = registry.Spec("restaurant", "9.9", "맛집 v9.9(가상)", FOOD.kit_cls, FOOD._render, FOOD._validate, FOOD.family)
    monkeypatch.setitem(registry.SPECS, "restaurant", [newer, FOOD])
    assert registry.current("restaurant").version == "9.9"
    from app import db
    job = db.q1("SELECT * FROM jobs WHERE id=?", (j["id"],))
    assert flow.job_spec(job).spec_id == "restaurant@1.3"  # 기존 작업은 고정된 버전 그대로


def test_spec_package_materials(codex):
    j = _spec_job()
    r = C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"})
    assert r.status_code == 200, r.text
    from app import db, package
    job = db.q1("SELECT * FROM jobs WHERE id=?", (j["id"],))
    rd = package.run_dir(j["id"], db.jload(job["gen_state"])["run"])
    mat = rd / "자료"
    assert "맛집 v1.3" in (mat / "01_제작기준_프롬프트.txt").read_text(encoding="utf-8")
    assert json.loads((mat / "04_예시_구조화원고.json").read_text(encoding="utf-8"))["is_demo"] is True
    assert not (mat / "04_예시원고_문체참고.txt").exists()
    rules = (mat / "05_결과형식.md").read_text(encoding="utf-8")
    assert "content_1편.json" in rules and '"is_demo": false' in rules and "Codex 내장 이미지 생성" in rules
    start = (rd / package.START_FILE).read_text(encoding="utf-8")
    assert "content_1편.json" in start and "04_예시_구조화원고.json" in start


def test_codex_json_to_draft_and_approved_html(codex, tmp_path):
    j = _spec_job()
    d = _real_food()
    _upload_food_media(j["id"], d)
    run = run_codex_json(j["id"], d, codex, tmp_path)
    assert run["state"] in ("done", "review"), run
    job = C.get(f"/api/jobs/{j['id']}").json()
    ms = next(x for x in job["drafts"] if x["part"] == 1)["manuscript"]
    assert ms.strip() == manuscript.to_manuscript("experience", d).strip()
    # 원고 검수: 제작 기준 규칙으로 오류 없음
    items = C.get(f"/api/jobs/{j['id']}/review-status").json()["parts"][0]["review"]["items"]
    assert not [i for i in items if i["level"] == "error"], items
    # 결과 폴더: 앱이 만든 result.md·본문 HTML
    scan = C.get(f"/api/jobs/{j['id']}/results/scan").json()
    assert scan["production"]["state"] == "ok"
    names = {f["name"] for f in scan["files"]}
    assert {"result.md", "content_1편.json", "본문_1편.html"} <= names
    # 승인 디자인 HTML = 스펙 렌더 결과
    h = C.get(f"/api/jobs/{j['id']}/production/html?part=1")
    assert h.status_code == 200 and h.text == FOOD.render(d).html
    assert "— ARAE" in h.text and "navigator.clipboard" in h.text
    # 원고를 직접 고치면 승인 디자인 HTML 은 ‘원고 수정됨’(임의로 다시 그리지 않음)
    r = C.post(f"/api/jobs/{j['id']}/drafts", json={"part": 1, "manuscript": ms.replace("오랜만에", "정말 오랜만에")})
    assert r.status_code == 200, r.text
    info = C.get(f"/api/jobs/{j['id']}/production").json()
    assert info["parts"][0]["state"] == "edited"
    assert C.get(f"/api/jobs/{j['id']}/production/html?part=1").status_code == 409


def test_codex_invalid_json_is_not_imported(codex, tmp_path):
    j = _spec_job()
    d = _real_food()
    d["intro"].append("테스트 피자집 또 한 번")  # 도입부 키워드 2회
    _upload_food_media(j["id"], d)
    pick_hero(j["id"], d)  # v0.9.1: 제작 전 대표사진 선택
    src = tmp_path / "content.json"
    src.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    codex.setenv("MOCK_CODEX_JSON", str(src))
    assert C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new"}).status_code == 200
    run = _wait_codex(j["id"])["run"]
    assert run["state"] in ("failed", "review", "partial") and "도입부에 메인 키워드" in run["message"], run
    assert not C.get(f"/api/jobs/{j['id']}").json()["drafts"]


def test_ai_written_result_md_is_not_overwritten(codex, tmp_path):
    j = _spec_job()
    d = _real_food()
    _upload_food_media(j["id"], d)
    pick_hero(j["id"], d)  # v0.9.1: 제작 전 대표사진 선택
    src = tmp_path / "content.json"
    src.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    codex.setenv("MOCK_CODEX_JSON", str(src))
    codex.setenv("MOCK_CODEX_ALSO_MD", "1")
    assert C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new"}).status_code == 200
    run = _wait_codex(j["id"])["run"]
    assert "덮어쓰지 않았습니다" in run["message"], run
    from app import db, package
    job = db.q1("SELECT * FROM jobs WHERE id=?", (j["id"],))
    rmd = package.run_dir(j["id"], db.jload(job["gen_state"])["run"]) / "결과" / "result.md"
    assert "모의 Codex 원고" in rmd.read_text(encoding="utf-8")  # AI 가 쓴 그대로


def test_legacy_job_flow_unchanged(codex):
    j = _spec_job(engine="legacy")
    C.post(f"/api/jobs/{j['id']}/media", files=[("files", color_plate("대표 메뉴.jpg", (200, 150, 40)))])
    assert C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new"}).status_code == 200
    run = _wait_codex(j["id"])["run"]
    assert run["state"] in ("done", "review", "partial"), run
    scan = C.get(f"/api/jobs/{j['id']}/results/scan").json()
    assert scan["production"] == {"state": "none"}
    assert any(x["part"] == 1 for x in C.get(f"/api/jobs/{j['id']}").json()["drafts"])
