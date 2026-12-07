"""v0.9.4 — 실제 제작 실패(남해 2박 3일 1·2편) 긴급 수정 회귀 테스트.

실패 내용: Codex 는 끝났지만(종료 코드 0) `content_N편.json: 제목·대표사진·썸네일·일차(days)가 필요합니다.` 로 원고까지 가져오지 못함.
원인: 제작 지시는 ‘완성 썸네일을 못 만들면 후보만 남겨도 됨’인데, 검수는 thumbnail_filename 이 비어 있으면 원고 전체를 거부했고
오류 문구가 네 칸을 한꺼번에 말해 어느 칸이 문제인지 알 수 없었음. 검수 결과는 같은 JSON 이면 그대로 재사용돼 복구도 불가.

확인하는 것(검수 조건을 지우지 않음 — 칸이 없거나 문자열이 아니면 여전히 실패):
- 썸네일 칸이 빈 문자열("")이면 원고는 검수·가져오기 되고 HTML 에는 ‘썸네일 미확정’ 삽입 표시, 완료는 썸네일 확정 전까지 막힘
- 필수 항목 오류는 비어 있는 칸만 정확히 말함
- JSON 형식 복구는 내용 손실이 없는 경우(코드 블록 표시·남는 쉼표)만, 복구 내역 기록
- 편마다 따로 판단(통과한 편만 가져오기), 검수 규칙 버전이 바뀌면 이전 실패 결과를 재사용하지 않음
- ‘결과 다시 검수해 가져오기’: Codex 재실행 없음·결과 폴더 불변·새 결과 없으면 409(상태 불변)·음악/주간/숏폼 부작용 없음
- 여행 썸네일: AI 는 레터링만, 사진 3장 선택은 JSON thumbnail_selection → 앱 합성 창 기본값
"""
from __future__ import annotations

import copy
import hashlib
import io
import json

import pytest
from PIL import Image

from test_backend import C, color_plate, codex  # noqa: F401
from test_v090_production import _no_music_auto, run_codex_json  # noqa: F401 — 자동 예약 끄기(autouse)
from test_v090_phase2 import _job, _media_names, _real
from app import db, package
from app.production import flow, registry
from app.production.kit import THUMB_PENDING, SpecError

THUMB_FIELD_SPECS = ["restaurant@1.3", "domestic_travel@1.1", "overseas_travel@1.1", "climbing@1.0"]
REUSE_EXAMPLES = ["01_food_top5", "02_time", "03_rain", "04_caution", "05_tips"]


def _example(sid: str, name: str | None = None) -> dict:
    s = registry.get(sid)
    p = s.dir / "03_data" / (f"{name}_검수예시.json" if name else "example_demo.json")
    return json.loads(p.read_text(encoding="utf-8"))


def _cases():
    for sid in THUMB_FIELD_SPECS:
        yield sid, None
    for n in REUSE_EXAMPLES:
        yield "reuse@1.0", n


# ───────────────────────── 검수: 썸네일 칸 ‘미확정("")’ 허용, 칸 없음·형식 오류는 그대로 실패

@pytest.mark.parametrize("sid,name", list(_cases()))
def test_empty_thumbnail_keeps_manuscript_but_missing_field_still_fails(sid, name):
    s = registry.get(sid)
    d = _example(sid, name)
    s.validate(copy.deepcopy(d))
    e = copy.deepcopy(d)
    e["thumbnail_filename"] = ""
    s.validate(copy.deepcopy(e))  # 원고는 썸네일과 따로 — 미확정이어도 검수 통과
    html = s.render(e).html
    assert THUMB_PENDING in html  # 승인 HTML 의 썸네일 자리는 ‘미확정’으로 표시(가짜 파일 이름을 넣지 않음)
    assert flow.thumb_state(e) == "pending" and flow.thumb_state(d) == "named"
    for bad in ("__del__", None, 123, ["a.png"]):
        b = copy.deepcopy(d)
        if bad == "__del__":
            del b["thumbnail_filename"]
        else:
            b["thumbnail_filename"] = bad
        with pytest.raises(SpecError, match="thumbnail_filename"):  # 칸 자체가 없거나 문자열이 아니면 여전히 실패(검수 완화 아님)
            s.validate(b)


def test_required_field_error_names_only_the_empty_fields():
    from app.production.kit import require
    with pytest.raises(SpecError) as ei:
        require({"title": "", "hero_filename": "a.jpg", "days": []}, [("title", "제목"), ("hero_filename", "대표사진"), ("days", "일차")])
    assert str(ei.value) == "필수 항목이 비어 있습니다: 제목(title), 일차(days)."  # 비어 있는 칸만, 칸 이름까지
    s = registry.get("domestic_travel@1.1")
    d = _example("domestic_travel@1.1")
    d["hero_filename"] = ""
    d["thumbnail_filename"] = ""  # 썸네일 미확정은 오류에 섞이지 않음(남해 실패 문구는 네 칸을 한꺼번에 말했음)
    with pytest.raises(SpecError) as ei:
        s.validate(d)
    assert str(ei.value) == "필수 항목이 비어 있습니다: 대표사진(hero_filename)."
    f = _example("restaurant@1.3")
    f["hero_filename"] = ""
    f["thumbnail_filename"] = ""
    with pytest.raises(SpecError, match=r"^필수 항목이 비어 있습니다: 대표사진\(hero_filename\)\.$"):
        registry.get("restaurant@1.3").validate(f)


# ───────────────────────── JSON 형식 복구(내용 손실 없는 경우만)

def test_load_content_repairs_only_lossless_errors():
    ok = json.dumps({"a": 1, "b": "x"}, ensure_ascii=False).encode()
    assert flow.load_content(ok) == ({"a": 1, "b": "x"}, [])
    assert flow.load_content("﻿{\"a\": 1}".encode("utf-8")) == ({"a": 1}, [])  # BOM 은 원래도 읽음(복구 아님)
    d, rep = flow.load_content('```json\n{"a": [1, 2], "b": "가"}\n```'.encode())
    assert d == {"a": [1, 2], "b": "가"} and len(rep) == 1 and "코드 블록" in rep[0]
    # 남는 쉼표만 지움 — 문자열 안의 ‘,}’·이스케이프된 따옴표는 그대로
    raw = '{"a": [1, 2,], "s": "끝,}", "q": "say \\"hi\\", ]", "n": {"x": 1,},\n}'
    d, rep = flow.load_content(raw.encode())
    assert d == {"a": [1, 2], "s": "끝,}", "q": 'say "hi", ]', "n": {"x": 1}}
    assert rep == ["객체·목록 끝의 남는 쉼표 3개를 뺌"]
    d, rep = flow.load_content('```\n{"a": [1,],}\n```'.encode())
    assert d == {"a": [1]} and len(rep) == 2
    # 내용을 추측해야 하는 오류는 고치지 않음
    for bad in ('{"a": 1 "b": 2}', '{"a": [1,', "{'a': 1}", '{"a": 1}\n{"b": 2}', '```json\n{"a": 1 "b": 2}\n```', '{"a": 1, , "b": 2}'):
        with pytest.raises(SpecError, match="JSON 형식이 올바르지 않습니다"):
            flow.load_content(bad.encode())


# ───────────────────────── 실제 흐름: 여행 2편, 완성 썸네일 없이 후보만(남해 실패와 같은 상황)

def _travel_doc(spec) -> dict:
    d = _real(spec)
    names = _media_names(d)
    d["thumbnail_filename"] = ""  # 완성 썸네일을 저장하지 못함
    d["thumbnail_selection"] = {"top_left": names[0], "top_right": names[1], "bottom": names[2], "region_en": "mokpo",
                                "region_lettering": "레터링/지역명_목포.png", "subtitle_lettering": "레터링/부제_1박 2일.png"}
    return d


def _upload(jid, names):
    files = [("files", color_plate(n, (30 + 7 * i % 200, 90, 140))) for i, n in enumerate(names)]
    assert C.post(f"/api/jobs/{jid}/media", files=files).status_code == 200


def _png(size=(300, 120)) -> bytes:
    b = io.BytesIO()
    Image.new("RGBA", size, (250, 250, 250, 255)).save(b, "PNG")
    return b.getvalue()


def _tree(d):
    return {str(p.relative_to(d)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.rglob("*")) if p.is_file()}


def test_travel_two_parts_without_thumbnail_import_manuscripts(codex, tmp_path):
    spec = registry.get("domestic_travel@1.1")
    d = _travel_doc(spec)
    spec.validate(copy.deepcopy(d))
    j = _job("domestic_travel")
    jid = j["id"]
    _upload(jid, _media_names(d))
    codex.setenv("MOCK_CODEX_POSTS", "1,2")
    codex.setenv("MOCK_CODEX_MODE", "candsave")  # 최종 썸네일 없이 검토용 후보만 저장
    codex.setenv("MOCK_CODEX_THUMBS", "1,2")
    run = run_codex_json(jid, d, codex, tmp_path)
    assert run["state"] == "partial", run  # 썸네일이 없으니 완료가 아니라 부분 완료(원고만)
    job = C.get(f"/api/jobs/{jid}").json()
    assert sorted(x["part"] for x in job["drafts"]) == [1, 2]  # 원고는 두 편 다 가져옴
    gs = job["gen_state"]
    rd = package.run_dir(jid, gs["run"])
    st = json.loads((rd / flow.STATE_FILE).read_text(encoding="utf-8"))
    assert st["state"] == "ok" and st["thumbs"] == {"1": "pending", "2": "pending"} and st["checker"] == flow.CHECKER_REV
    assert "썸네일 미확정" in st["message"]
    hist = db.jload(db.q1("SELECT extra FROM jobs WHERE id=?", (jid,))["extra"])["codex_runs"][-1]
    assert any("앱 합성 대기" in m for m in hist["missing"])  # 여행: 후보 이미지가 아니라 앱 합성으로 확정하라고 안내
    # 후보는 그대로(가져오기 목록에서 ‘후보’, 자동 가져오기 안 됨)
    cands = sorted(p.name for p in (rd / "결과" / "후보").glob("*.png"))
    assert cands == ["썸네일후보_1편_1.png", "썸네일후보_2편_1.png"]
    assert not job.get("thumbnails")  # 후보는 썸네일 기록으로 자동 등록하지 않음
    # 승인 HTML: 두 편 모두 만들어지고 썸네일 자리는 ‘미확정’
    for part in (1, 2):
        h = C.get(f"/api/jobs/{jid}/production/html?part={part}")
        assert h.status_code == 200 and THUMB_PENDING in h.text and "navigator.clipboard" in h.text
    # 완료는 썸네일 확정 전까지 막힘(상태를 정확히)
    rv = C.get(f"/api/jobs/{jid}/review-status").json()
    assert rv["state"] == "blocked" and all(f"{p['part']}편 썸네일이 없습니다" in " ".join(p["blocks"]) for p in rv["parts"]), rv
    assert all(p["review"]["errors"] == 0 for p in rv["parts"])  # 원고 자체는 검수 오류 없음 — 막는 것은 썸네일뿐
    # 앱 합성 창: AI 가 고른 사진 3장·영문 지역명·레터링이 기본값(레터링 파일이 실제로 있을 때만)
    (rd / "결과" / "레터링").mkdir(exist_ok=True)
    (rd / "결과" / "레터링" / "지역명_목포.png").write_bytes(_png())
    opt = C.get(f"/api/jobs/{jid}/compose").json()
    ids = {p["name"]: p["id"] for p in opt["photos"]}
    sel = d["thumbnail_selection"]
    sug = opt["suggest"]["1"]
    assert sug["source"] == "ai_selection" and sug["photos"] == [ids[sel["top_left"]], ids[sel["top_right"]], ids[sel["bottom"]]]
    assert sug["region_en"] == "MOKPO" and sug["region_lettering"] == "result:레터링/지역명_목포.png"
    assert sug["subtitle_lettering"] == ""  # 없는 파일은 채우지 않음
    # 썸네일을 확정하면 HTML 썸네일 자리에 그 파일 이름(원고 JSON 은 그대로)
    before = _tree(rd / "결과")
    r = C.post(f"/api/jobs/{jid}/results/upload", data={"action": "thumbnail", "part": "1"},
               files={"file": ("썸네일_1편.png", _png((400, 400)), "image/png")})
    assert r.status_code == 200, r.text
    name1 = r.json()["thumbnails"][0]["file"].replace("\\", "/").rsplit("/", 1)[-1]
    h1 = C.get(f"/api/jobs/{jid}/production/html?part=1").text
    assert THUMB_PENDING not in h1 and name1 in h1
    assert THUMB_PENDING in C.get(f"/api/jobs/{jid}/production/html?part=2").text  # 다른 편은 그대로
    after = _tree(rd / "결과")
    assert all(after.get(k) == v for k, v in before.items())  # 결과 폴더(원고 JSON·후보·레터링) 불변


# ───────────────────────── 편마다 따로 판단 + 이전 실패 결과 재사용 안 함 + 결과 다시 검수

def _prepare_run(jid, docs: dict[int, str], run: str = "r_v094"):
    with db.tx() as c:
        c.execute("UPDATE jobs SET gen_state=? WHERE id=?", (db.jdump(
            {"run": run, "mode": "codex", "kind": "initial", "state": "codex_review", "codex": {"state": "review"}}), jid))
    res = package.run_dir(jid, run) / "결과"
    res.mkdir(parents=True, exist_ok=True)
    for part, text in docs.items():
        (res / f"content_{part}편.json").write_text(text, encoding="utf-8")
    return run, res


def test_partial_parts_stale_state_and_recheck(monkeypatch):
    spec = registry.get("domestic_travel@1.1")
    good = _real(spec)
    good["thumbnail_filename"] = ""
    bad = copy.deepcopy(good)
    bad["hero_filename"] = ""
    j = _job("domestic_travel")
    jid = j["id"]
    _upload(jid, _media_names(good))
    # 1편은 남는 쉼표가 있는 JSON(내용 손실 없이 복구 가능), 2편은 대표사진이 비어 실패
    text1 = json.dumps(good, ensure_ascii=False, indent=1)
    text1 = text1[:text1.rindex("}")].rstrip() + ",\n}"
    run, res = _prepare_run(jid, {1: text1, 2: json.dumps(bad, ensure_ascii=False)})
    rd = res.parent
    # v0.9.3 이 남긴 실패 기록(검수 규칙 버전 없음)과 같은 상태 — 같은 JSON 이어도 지금 규칙으로 다시 검사해야 함
    sig = {p.name: flow._sha(p.read_bytes()) for p in sorted(res.glob("content*.json"))}
    (rd / flow.STATE_FILE).write_text(json.dumps({"spec_id": spec.spec_id, "sig": sig, "state": "error", "errors": ["old"],
                                                  "message": "구조화 원고 자동 검수에 실패해 원고를 만들지 않았습니다: old"}), encoding="utf-8")
    job = db.q1("SELECT * FROM jobs WHERE id=?", (jid,))
    st = flow.materialize(job)
    assert st["state"] == "partial" and st["parts"] == [1] and st["failed_parts"] == [2] and st["checker"] == flow.CHECKER_REV
    assert "대표사진(hero_filename)" in st["message"] and "1편 원고만" in st["message"] and "(2편)은 가져오지 않습니다" in st["message"]
    assert st["repairs"] == {"content_1편.json": ["객체·목록 끝의 남는 쉼표 1개를 뺌"]}
    md = (res / package.RESULT_FILE).read_text(encoding="utf-8")
    assert "<<<POST 1>>>" in md and "<<<POST 2>>>" not in md and "JSON 형식 자동 복구" in md and "썸네일 미확정" in md
    assert (res / "본문_1편.html").is_file() and not (res / "본문_2편.html").exists()
    assert (res / "content_1편.json").read_text(encoding="utf-8") == text1  # 원본 JSON 은 고치지 않음(읽을 때만 복구)
    assert flow.materialize(job) == st  # 같은 규칙·같은 파일이면 다시 계산하지 않음
    before = _tree(res)

    # 결과 다시 검수: Codex 실행 없이 가져오기, 부작용 없음
    calls = []
    from app import music
    from app.production import weekly
    from app.shortform import flow as sf_flow
    monkeypatch.setattr(music, "release", lambda *a, **k: calls.append("music"))
    monkeypatch.setattr(weekly, "on_codex_finished", lambda *a, **k: calls.append("weekly"))
    monkeypatch.setattr(sf_flow, "after_blog", lambda *a, **k: calls.append("shortform"))
    r = C.post(f"/api/jobs/{jid}/codex/recheck")
    assert r.status_code == 200, r.text
    assert calls == []
    jj = C.get(f"/api/jobs/{jid}").json()
    assert [x["part"] for x in jj["drafts"]] == [1]  # 통과한 편만
    assert jj["gen_state"]["state"] == "imported"
    hist = db.jload(db.q1("SELECT extra FROM jobs WHERE id=?", (jid,))["extra"])["codex_runs"][-1]
    assert hist["recheck"] is True and hist["usage"] is None
    after = _tree(res)
    assert all(after.get(k) == v for k, v in before.items())  # 결과 폴더 불변(추가만 없음)
    # 새 결과가 없으면 409, 상태 그대로
    gs0 = db.q1("SELECT gen_state, extra FROM jobs WHERE id=?", (jid,))
    r2 = C.post(f"/api/jobs/{jid}/codex/recheck")
    assert r2.status_code == 409 and "새 결과가 없습니다" in r2.json()["detail"]
    assert dict(db.q1("SELECT gen_state, extra FROM jobs WHERE id=?", (jid,))) == dict(gs0)


def test_recheck_refuses_without_finished_codex_run():
    j = _job("domestic_travel")
    assert C.post(f"/api/jobs/{j['id']}/codex/recheck").status_code == 400  # Codex 회차 없음
    with db.tx() as c:
        c.execute("UPDATE jobs SET gen_state=? WHERE id=?", (db.jdump({"run": "r_x", "mode": "codex", "kind": "initial", "state": "running"}), j["id"]))
    assert C.post(f"/api/jobs/{j['id']}/codex/recheck").status_code == 409  # 아직 끝나지 않음


# ───────────────────────── 여행 썸네일 지시: AI 는 레터링만(완성 썸네일·후보 생성 없음)

def test_travel_start_uses_lettering_only_rules(codex):
    j = _job("domestic_travel")
    assert C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"}).status_code == 200
    gs = C.get(f"/api/jobs/{j['id']}").json()["gen_state"]
    rd = package.run_dir(j["id"], gs["run"])
    start = (rd / package.START_FILE).read_text(encoding="utf-8")
    rules = (rd / "자료" / "05_결과형식.md").read_text(encoding="utf-8")
    both = start + rules
    assert "thumbnail_selection" in rules and "레터링만" in both and "1536×1536" in rules
    assert "썸네일_1편.png`(편마다 번호)" not in start  # 여행은 완성 썸네일 저장 지시 없음
    # 완성 썸네일 제작·저장 지시는 없고, 공통 기준(원본 글꼴 없음·코드로 그린 대체물 금지·내장 이미지 생성)은 레터링에 그대로
    assert "썸네일은 Codex 내장 이미지 생성 기능으로만 만듭니다" not in rules and "완성 썸네일을 결과 폴더에 `썸네일_1편.png`" not in rules
    assert "원본 글꼴 파일은 제공되지 않습니다" in rules and "코드로 그린 대체 썸네일은 만들지 않습니다" in rules
    assert "레터링은 Codex 내장 이미지 생성 기능으로만 만듭니다" in rules
    assert "외부AI_전체프롬프트.txt` 는 다른 AI 대화창" in start  # 같은 자료를 두 번 읽지 않게
    f = _job("restaurant")
    assert C.post(f"/api/jobs/{f['id']}/package", json={"mode": "codex"}).status_code == 200
    gs = C.get(f"/api/jobs/{f['id']}").json()["gen_state"]
    frules = (package.run_dir(f["id"], gs["run"]) / "자료" / "05_결과형식.md").read_text(encoding="utf-8")
    assert package.THUMB_RULES["codex"].strip()[:40] in frules and "thumbnail_selection" not in frules  # 다른 카테고리는 그대로
    assert '빈 문자열 `""`' in frules  # 모든 카테고리: 썸네일을 못 만들면 칸을 지우지 말고 ""


# ───────────────────────── v0.9.4 보완: 2편만 복구할 때 사용자가 고친 1편 보호 · 이미 있는 썸네일·원고를 ‘없음’으로 표시하지 않음

def _drafts(jid) -> dict[int, list[tuple[int, str]]]:
    out: dict[int, list[tuple[int, str]]] = {}
    for r in db.q("SELECT part, version, manuscript FROM drafts WHERE job_id=? ORDER BY part, version", (jid,)):
        out.setdefault(r["part"], []).append((r["version"], r["manuscript"]))
    return out


def _thumb(jid, part, color):
    b = io.BytesIO()
    Image.new("RGB", (400, 400), color).save(b, "PNG")
    r = C.post(f"/api/jobs/{jid}/results/upload", data={"action": "thumbnail", "part": str(part)},
               files={"file": (f"썸네일_{part}편.png", b.getvalue(), "image/png")})
    assert r.status_code == 200, r.text


def _one_ok_one_failed():
    """1편 통과·2편 실패(대표사진 빈 칸) → 다시 검수로 1편만 가져온 상태."""
    spec = registry.get("domestic_travel@1.1")
    good = _real(spec)
    good["thumbnail_filename"] = ""
    bad = copy.deepcopy(good)
    bad["hero_filename"] = ""
    jid = _job("domestic_travel")["id"]
    _upload(jid, _media_names(good))
    run, res = _prepare_run(jid, {1: json.dumps(good, ensure_ascii=False), 2: json.dumps(bad, ensure_ascii=False)})
    r = C.post(f"/api/jobs/{jid}/codex/recheck")
    assert r.status_code == 200, r.text
    assert sorted(_drafts(jid)) == [1]
    return jid, run, res, good


def _rewrite_part1(res, good) -> None:
    """같은 회차에서 1편 구조화 원고가 다시 써진 경우(예: 규칙 변경·부분 재작성) — 원고 내용이 달라짐."""
    d1 = copy.deepcopy(good)
    d1["tags"] = list(d1["tags"]) + ["#다시쓴1편"]
    (res / "content_1편.json").write_text(json.dumps(d1, ensure_ascii=False), encoding="utf-8")


@pytest.mark.parametrize("changed1", [False, True], ids=["part1_same", "part1_rewritten"])
def test_recover_part2_keeps_user_edited_part1_and_existing_thumbnails(changed1):
    jid, run, res, good = _one_ok_one_failed()
    ai1 = _drafts(jid)[1][-1][1]
    rec = db.jload(db.q1("SELECT extra FROM jobs WHERE id=?", (jid,))["extra"])["imported_posts"][run]
    assert rec["1"]["version"] == 1 and "2" not in rec  # 편별 가져오기 기록(해시·버전)
    # 사용자가 1편을 직접 고침(v2) + 1·2편 썸네일을 등록
    edited = ai1.replace("\n", "\n(직접 고친 문장)\n", 1)
    r = C.post(f"/api/jobs/{jid}/drafts", json={"part": 1, "manuscript": edited})
    assert r.status_code == 200, r.text
    assert _drafts(jid)[1][-1] == (2, edited)
    _thumb(jid, 1, (200, 40, 40))
    _thumb(jid, 2, (40, 200, 40))
    html1 = C.get(f"/api/jobs/{jid}/production/html?part=1").text
    # 2편 복구(실패했던 편의 JSON 만 고쳐짐) — result.md 가 1·2편으로 다시 만들어져 파일 해시가 바뀜
    (res / "content_2편.json").write_text(json.dumps(good, ensure_ascii=False), encoding="utf-8")
    if changed1:
        _rewrite_part1(res, good)
    scan = C.get(f"/api/jobs/{jid}/results/scan").json()
    assert scan["production"]["state"] == "ok" and scan["production"]["parts"] == [1, 2]
    md = next(f for f in scan["files"] if f["name"] == "result.md")
    assert md["imported"] is False and md["changed_after_import"] is True and md["posts"] == [1, 2]
    before_res = _tree(res)
    if changed1:  # 수동 가져오기: 이미 가져온 1편(내용이 달라짐)을 다시 넣으려 하면 확인 요청(409), 아무것도 바뀌지 않음
        r = C.post(f"/api/jobs/{jid}/results/import", json={"items": [{"name": "result.md", "action": "manuscript"}]})
        assert r.status_code == 409 and "1편: 이 회차에서 이미 가져온 편입니다(이후 직접 고친 v2 보존)" in r.json()["detail"]
        assert _drafts(jid)[1][-1] == (2, edited) and 2 not in _drafts(jid)
    # 다시 검수: 2편만 새로 가져오고 1편은 사용자 수정본(v2)이 최신 그대로
    r = C.post(f"/api/jobs/{jid}/codex/recheck")
    assert r.status_code == 200, r.text
    imp = r.json()["import"]
    d = _drafts(jid)
    assert [v for v, _ in d[1]] == [1, 2] and d[1][-1] == (2, edited)  # 1편 새 버전 없음
    assert [v for v, _ in d[2]] == [1]
    why = "1편: 이 회차에서 이미 가져온 편입니다(이후 직접 고친 v2 보존)" if changed1 else "1편: 같은 원고가 이미 있습니다(v1)"
    assert any(why in x for x in imp["skipped"]), imp
    # 이미 등록된 정상 썸네일·원고는 ‘없음’이 아님 → 없는 결과물 없음·완료
    assert imp["missing"] == [] and r.json()["state"] == "done", imp
    rec = db.jload(db.q1("SELECT extra FROM jobs WHERE id=?", (jid,))["extra"])["imported_posts"][run]
    assert rec["1"]["version"] == 1 and rec["2"]["version"] == 1
    assert C.get(f"/api/jobs/{jid}/production/html?part=1").text == html1  # 1편 승인 HTML(보관한 구조화 원고) 그대로
    assert THUMB_PENDING not in C.get(f"/api/jobs/{jid}/production/html?part=2").text  # 2편은 등록한 썸네일 이름
    rv = C.get(f"/api/jobs/{jid}/review-status").json()
    assert not any("썸네일이 없습니다" in b for p in rv["parts"] for b in p["blocks"]), rv
    assert _tree(res) == before_res  # 결과 폴더(원고 JSON·result.md·레터링) 그대로
    # 더 가져올 편이 없으면 409(상태 불변)
    gs0 = db.q1("SELECT gen_state, extra FROM jobs WHERE id=?", (jid,))
    r = C.post(f"/api/jobs/{jid}/codex/recheck")
    assert r.status_code == 409 and dict(db.q1("SELECT gen_state, extra FROM jobs WHERE id=?", (jid,))) == dict(gs0)


def test_recover_part2_protects_part1_imported_before_per_part_record():
    """편별 기록이 생기기 전(v0.9.4 처음 판)에 가져온 1편도 다시 가져오지 않음 — 회차에 원고 파일을 가져온 기록이 있으면 덮어쓰지 않는 쪽."""
    jid, run, res, good = _one_ok_one_failed()
    j = db.q1("SELECT extra FROM jobs WHERE id=?", (jid,))
    ex = db.jload(j["extra"])
    ex.pop("imported_posts")
    with db.tx() as c:
        c.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(ex), jid))
    ai1 = _drafts(jid)[1][-1][1]
    edited = ai1 + "\n직접 덧붙인 문장"
    assert C.post(f"/api/jobs/{jid}/drafts", json={"part": 1, "manuscript": edited}).status_code == 200
    (res / "content_2편.json").write_text(json.dumps(good, ensure_ascii=False), encoding="utf-8")
    _rewrite_part1(res, good)  # 1편 내용도 달라짐 — 같은 원고 판단이 아니라 ‘이미 가져온 회차’ 판단으로 보호돼야 함
    r = C.post(f"/api/jobs/{jid}/codex/recheck")
    assert r.status_code == 200, r.text
    d = _drafts(jid)
    assert d[1][-1] == (2, edited) and len(d[1]) == 2 and [v for v, _ in d[2]] == [1]
    assert any("1편: 이 회차에서 이미 가져온 편입니다 — 다시 가져오지 않음" in x for x in r.json()["import"]["skipped"])
    # 썸네일이 등록되지 않은 편은 정확히 ‘없음’(원고는 있으므로 원고 누락 아님)
    miss = r.json()["import"]["missing"]
    assert miss and all(m.startswith("썸네일 1편, 2편") for m in miss), miss


def test_same_manuscript_is_not_imported_twice_even_in_new_run():
    """같은 원고(해시 같음)는 어느 회차에서 가져와도 새 버전을 만들지 않는다(사용자 최신 버전 유지)."""
    jid, run, res, good = _one_ok_one_failed()
    ai1 = _drafts(jid)[1][-1][1]
    edited = ai1 + "\n직접 덧붙인 문장"
    assert C.post(f"/api/jobs/{jid}/drafts", json={"part": 1, "manuscript": edited}).status_code == 200
    run2, res2 = _prepare_run(jid, {1: (res / "content_1편.json").read_text(encoding="utf-8")}, run="r_v094_b")
    r = C.post(f"/api/jobs/{jid}/codex/recheck")
    assert r.status_code == 409, r.text  # 새 회차라도 같은 원고뿐 → 새 결과 없음
    r = C.post(f"/api/jobs/{jid}/results/import", json={"items": [{"name": "result.md", "action": "manuscript"}]})
    assert r.status_code == 200, r.text
    assert r.json()["manuscripts"]["created"] == [] and "1편: 같은 원고가 이미 있습니다(v1)" in r.json()["skipped_posts"][0]
    assert _drafts(jid)[1][-1] == (2, edited) and len(_drafts(jid)[1]) == 2


# ───────────────────────── 사용량 측정 기록(다음 실제 제작에서 비교) · Codex 출력 절약 지시

def test_codex_usage_report_reads_events_only(tmp_path):
    import importlib.util
    from app.config import ROOT
    spec = importlib.util.spec_from_file_location("cur", ROOT / "tools" / "codex_usage_report.py")
    cur = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cur)
    ev = [{"type": "item.completed", "item": {"type": "command_execution", "command": "Get-Content '자료/외부AI_전체프롬프트.txt'", "aggregated_output": "x"}},
          {"type": "item.completed", "item": {"type": "command_execution", "command": "[IO.File]::WriteAllText('결과/content_1편.json', '{}')", "aggregated_output": ""}},
          {"type": "item.completed", "item": {"type": "command_execution", "command": "[Convert]::ToBase64String($m)", "aggregated_output": "A" * 12000}},
          {"type": "item.completed", "item": {"type": "command_execution", "command": "Copy-Item 'C:/h/generated_images/t/a.png' -Destination '결과/레터링/지역명_목포.png'", "aggregated_output": ""}},
          {"type": "turn.completed", "usage": {"input_tokens": 1000, "cached_input_tokens": 900, "output_tokens": 50, "reasoning_output_tokens": 5}}]
    run = tmp_path / "회차" / "r1"
    (run / "_codex").mkdir(parents=True)
    f = run / "_codex" / "events.jsonl"
    f.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in ev) + "\nnot json\n", encoding="utf-8")
    before = f.read_bytes()
    r = cur.summarize(cur.find_events(str(run)))
    assert (r["input"], r["cached"], r["uncached"], r["output"], r["reasoning"]) == (1000, 900, 100, 50, 5)
    assert r["commands"] == 4 and r["big_outputs"] == [12000] and r["base64_like_outputs"] == 1
    assert r["content_json_writes"] == 1 and r["generated_image_copies"] == 1 and r["bundle_reads"] == 1
    assert f.read_bytes() == before  # 읽기만


def test_codex_start_tells_short_outputs_no_base64(codex):
    j = _job("domestic_travel")
    assert C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"}).status_code == 200
    gs = C.get(f"/api/jobs/{j['id']}").json()["gen_state"]
    start = (package.run_dir(j["id"], gs["run"]) / package.START_FILE).read_text(encoding="utf-8")
    assert package.CODEX_OUTPUT_LINE in start and "base64" in start
    w = _job("restaurant")
    assert C.post(f"/api/jobs/{w['id']}/package", json={"mode": "work"}).status_code == 200
    gs = C.get(f"/api/jobs/{w['id']}").json()["gen_state"]
    assert package.CODEX_OUTPUT_LINE not in (package.run_dir(w["id"], gs["run"]) / package.START_FILE).read_text(encoding="utf-8")  # Work 는 그대로
