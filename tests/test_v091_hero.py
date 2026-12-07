"""v0.9.1 FIX-02 — 본문 대표사진·대표 GIF 사용자 선택.

검증하는 것(‘대표사진 ≠ 썸네일 파일명’ 검사만으로 완료 처리하지 않는다):
- 썸네일 후보 선택과 별개의 선택 기록(jobs.extra.hero) — 썸네일·썸네일 후보 표시는 그대로
- 제작 기준 작업은 고르기 전에는 제작 자료·Codex 를 시작하지 않는다(409 hero_missing)
- 고른 사진이 제작 자료(03 목록·START·사진/)에 그대로 전달되고, 원고 첫 사진이 정확히 그 파일이어야 원고가 만들어진다
- 가로 비율 변환·자르기 미리보기 — 원본 파일은 바이트 하나 바뀌지 않는다
- 선택을 바꾸면 검수가 ‘대표사진 불일치’(승인 불가)로 막고, ‘원고에 반영’이 새 버전(이전 버전 보존)과 승인 HTML 을 맞춘다
- 클라이밍만 대표 GIF 허용(자르지 않음), 기존 작업은 선택 기록이 없으면 바뀌지 않음
- 실패·경계·재시작(기록 다시 읽기)·중복 선택
"""
from __future__ import annotations

import hashlib
import io
import json

import pytest
from PIL import Image

from test_backend import C, color_plate, _wait_codex, codex  # noqa: F401
from test_v090_production import _no_music_auto, _real_food, _spec_job, _upload_food_media, pick_hero  # noqa: F401
from app import db, hero, media, package
from app.production import flow, manuscript


def _upload(jid, *files):
    r = C.post(f"/api/jobs/{jid}/media", files=[("files", f) for f in files])
    assert r.status_code == 200, r.text
    return {m["original_name"]: m for m in C.get(f"/api/jobs/{jid}").json()["media"]}


def _gif(name):
    b = io.BytesIO()
    frames = [Image.new("RGB", (320, 480), (i * 60, 80, 120)) for i in range(3)]
    frames[0].save(b, "GIF", save_all=True, append_images=frames[1:], duration=200, loop=0)
    return (name, b.getvalue(), "image/gif")


def _sha_file(m):
    return hashlib.sha256(media.media_path(db.q1("SELECT * FROM media WHERE id=?", (m["id"],))).read_bytes()).hexdigest()


def _job_row(jid):
    return db.q1("SELECT * FROM jobs WHERE id=?", (jid,))


def _choose(jid, mid, part=1, ratio="original", **kw):
    return C.post(f"/api/jobs/{jid}/hero", json={"part": part, "media_id": mid, "ratio": ratio, **kw})


def _run_dir(jid):
    return package.run_dir(jid, db.jload(_job_row(jid)["gen_state"])["run"])


# ───────────────────────── 정상 흐름

def test_gate_blocks_until_user_picks_then_package_carries_choice(codex):
    """Codex 시작 요청까지 확인하므로 모의 Codex CLI(fixture `codex`)를 쓴다 — 실제 Codex 설치·호출을 전제로 하지 않음.
    (검사 조건은 그대로: 고르기 전 package·codex/start 모두 409 hero_missing, 고른 뒤 제작 자료에 사용자 선택이 들어감)"""
    j = _spec_job()
    ms = _upload(j["id"], color_plate("가게 외관.jpg", (200, 40, 40)), color_plate("대표 메뉴.jpg", (40, 200, 40)),
                 color_plate("세로 메뉴판.jpg", (40, 40, 200), size=(900, 1200)))
    st = C.get(f"/api/jobs/{j['id']}/hero").json()
    assert st["enabled"] and st["required"] and st["missing"] == {"1": "아직 고르지 않음"}
    assert {c["name"] for c in st["parts"][0]["candidates"]} == set(ms)  # 후보 = 실제 첨부 사진
    assert next(c for c in st["parts"][0]["candidates"] if c["name"] == "세로 메뉴판.jpg")["portrait"] is True
    r = C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"})
    assert r.status_code == 409 and r.json()["code"] == "hero_missing" and r.json()["parts"] == [1]
    r = C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new"})
    assert r.status_code == 409 and r.json()["code"] == "hero_missing"  # Codex 도 시작하지 않음
    assert _choose(j["id"], ms["대표 메뉴.jpg"]["id"]).status_code == 200
    assert C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"}).status_code == 200
    rd = _run_dir(j["id"])
    listing = (rd / "자료" / "03_사진목록.md").read_text(encoding="utf-8")
    assert "## 대표사진 (사용자가 직접 고름" in listing and "1편 대표사진: [사진: 대표 메뉴.jpg] (원본 비율 그대로)" in listing
    assert "대표사진(사용자가 직접 고름)" in (rd / package.START_FILE).read_text(encoding="utf-8")


def test_crop_to_landscape_keeps_original_and_reaches_package():
    j = _spec_job()
    ms = _upload(j["id"], color_plate("세로 사진.jpg", (90, 120, 30), size=(900, 1200)), color_plate("다른 사진.jpg", (1, 2, 3)))
    m = ms["세로 사진.jpg"]
    before = _sha_file(m)
    # 미리보기: 저장하지 않는다
    rdir = media.results_dir(j["id"])
    files_before = sorted(p for p in rdir.rglob("*") if p.is_file())
    pv = C.get(f"/api/jobs/{j['id']}/hero/preview", params={"media_id": m["id"], "ratio": "3:2", "cx": 0.5, "cy": 0.2})
    assert pv.status_code == 200 and pv.headers["content-type"] == "image/jpeg"
    w, h = Image.open(io.BytesIO(pv.content)).size
    assert abs(w / h - 1.5) < 0.01
    assert sorted(p for p in rdir.rglob("*") if p.is_file()) == files_before
    # 선택: 결과 폴더에 새 파일(3:2), 원본은 그대로
    r = _choose(j["id"], m["id"], ratio="3:2", cx=0.5, cy=0.2)
    assert r.status_code == 200, r.text
    pk = r.json()["pick"]
    assert pk["name"].startswith("대표_1편_세로 사진_3x2_") and pk["name"].endswith(".jpg")
    assert pk["derived"]["box"] == [0, 0, 900, 600] and pk["derived"]["size"] == [900, 600]
    out = media.results_dir(j["id"]) / "1편" / "대표사진" / pk["name"]
    assert out.is_file() and Image.open(out).size == (900, 600)
    assert _sha_file(m) == before
    rf = db.q("SELECT * FROM result_files WHERE job_id=? AND kind='hero'", (j["id"],))
    assert [(x["name"], x["source"]) for x in rf] == [(pk["name"], "hero_crop")]
    assert C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"}).status_code == 200
    rd = _run_dir(j["id"])
    assert (rd / "사진" / pk["name"]).is_file()  # AI 가 열어 볼 수 있게 회차 사진/ 에 함께
    assert "가로 3:2로 자른 사본" in (rd / "자료" / "03_사진목록.md").read_text(encoding="utf-8")


def test_codex_flow_uses_exact_pick_and_rejects_other_hero(codex, tmp_path):
    j = _spec_job()
    d = _real_food()
    _upload_food_media(j["id"], d)
    names = [m["original_name"] for m in C.get(f"/api/jobs/{j['id']}").json()["media"]]
    other = next(n for n in names if n != d["hero_filename"])
    # 사용자는 ‘other’를 골랐는데 AI 가 다른 사진(hero_filename)을 대표사진으로 씀 → 원고를 만들지 않음
    mid = next(m["id"] for m in C.get(f"/api/jobs/{j['id']}").json()["media"] if m["original_name"] == other)
    assert _choose(j["id"], mid).status_code == 200
    src = tmp_path / "content.json"
    src.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    codex.setenv("MOCK_CODEX_JSON", str(src))
    assert C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new"}).status_code == 200
    run = _wait_codex(j["id"])["run"]
    assert "대표사진이 사용자가 고른 파일과 다릅니다" in run["message"], run
    assert not C.get(f"/api/jobs/{j['id']}").json()["drafts"]
    # AI 가 고른 사진 그대로 쓰면 원고가 만들어지고 첫 사진 = 선택
    d2 = json.loads(json.dumps(d))
    d2["hero_filename"] = other
    for st in d2["stories"]:  # 본문 사진과 대표사진을 맞바꿈(이야기 블록 구조는 그대로)
        for m in st["media"]:
            if m["filename"] == other:
                m["filename"] = d["hero_filename"]
    src.write_text(json.dumps(d2, ensure_ascii=False), encoding="utf-8")
    assert C.post(f"/api/jobs/{j['id']}/codex/start", json={"which": "new"}).status_code == 200
    run = _wait_codex(j["id"])["run"]
    assert run["state"] in ("done", "review"), run
    ms = next(x for x in C.get(f"/api/jobs/{j['id']}").json()["drafts"] if x["part"] == 1)["manuscript"]
    assert hero.first_media(ms)[1:] == ("사진", other)
    items = C.get(f"/api/jobs/{j['id']}/review-status").json()["parts"][0]["review"]["items"]
    assert not [i for i in items if i["code"] == "hero_mismatch"]


def test_change_pick_blocks_review_until_applied_spec(codex, tmp_path):
    from test_v090_production import run_codex_json
    j = _spec_job()
    d = _real_food()
    _upload_food_media(j["id"], d)
    run = run_codex_json(j["id"], d, codex, tmp_path)  # 첫 선택 = 원고의 대표사진
    assert run["state"] in ("done", "review"), run
    job = C.get(f"/api/jobs/{j['id']}").json()
    v1 = next(x for x in job["drafts"] if x["part"] == 1)
    other = next(m for m in job["media"] if m["original_name"] != d["hero_filename"])
    thumbs_before = db.q("SELECT * FROM thumbnails WHERE job_id=?", (j["id"],))
    cand_before = [(m["id"], m["thumb_candidate"], m["thumb_slot"]) for m in db.q("SELECT * FROM media WHERE job_id=?", (j["id"],))]
    assert _choose(j["id"], other["id"]).status_code == 200
    # 썸네일·썸네일 후보는 그대로
    assert db.q("SELECT * FROM thumbnails WHERE job_id=?", (j["id"],)) == thumbs_before
    assert [(m["id"], m["thumb_candidate"], m["thumb_slot"]) for m in db.q("SELECT * FROM media WHERE job_id=?", (j["id"],))] == cand_before
    items = C.get(f"/api/jobs/{j['id']}/review-status").json()["parts"][0]["review"]["items"]
    hm = [i for i in items if i["code"] == "hero_mismatch"]
    assert hm and hm[0]["approvable"] is False and hm[0]["group"] == "대표사진"
    st = C.get(f"/api/jobs/{j['id']}/hero").json()["parts"][0]
    assert st["applied"] is False and st["manuscript_hero"] == d["hero_filename"]
    r = C.post(f"/api/jobs/{j['id']}/hero/apply", json={"part": 1})
    assert r.status_code == 200, r.text
    assert r.json()["mode"] == "spec" and r.json()["version"] == v1["version"] + 1
    drafts = [x for x in C.get(f"/api/jobs/{j['id']}").json()["drafts"] if x["part"] == 1]
    new = max(drafts, key=lambda x: x["version"])
    assert hero.first_media(new["manuscript"])[2] == other["original_name"]
    old = db.q1("SELECT manuscript FROM drafts WHERE job_id=? AND part=1 AND version=?", (j["id"], v1["version"]))
    assert old["manuscript"] == v1["manuscript"]  # 이전 버전 보존
    assert not [i for i in r.json()["review"]["items"] if i["code"] == "hero_mismatch"]
    # 승인 디자인 HTML 도 새 대표사진(구조화 원고 값을 바꿔 다시 그림)
    info = C.get(f"/api/jobs/{j['id']}/production").json()
    assert info["parts"][0]["state"] == "ok"
    h = C.get(f"/api/jobs/{j['id']}/production/html?part=1").text
    d3 = dict(d, hero_filename=other["original_name"])
    assert h == flow.registry.get("restaurant@1.3").render(d3).html
    # 같은 선택으로 다시 반영 → 새 버전 만들지 않음(중복 방지)
    r2 = C.post(f"/api/jobs/{j['id']}/hero/apply", json={"part": 1})
    assert r2.json()["mode"] == "same"
    assert len([x for x in C.get(f"/api/jobs/{j['id']}").json()["drafts"] if x["part"] == 1]) == len(drafts)


def test_legacy_job_not_gated_and_line_apply(codex):
    j = _spec_job(engine="legacy")
    ms = _upload(j["id"], color_plate("대표 메뉴.jpg", (200, 150, 40)), color_plate("가게 외관.jpg", (20, 50, 40)))
    assert C.get(f"/api/jobs/{j['id']}/hero").json()["required"] is False
    assert C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"}).status_code == 200  # 기존 방식은 막지 않음
    text = "제목\n\n#가 #나 #다\n\n[사진: 대표 메뉴.jpg]\n\n본문\n\n[사진: 가게 외관.jpg]\n"
    assert C.post(f"/api/jobs/{j['id']}/drafts", json={"part": 1, "manuscript": text}).status_code == 200
    # 선택 기록이 없으면 대표사진 검사 없음(기존 작업 그대로)
    assert not [i for i in C.post(f"/api/jobs/{j['id']}/review", json={"part": 1}).json()["items"] if i["code"] == "hero_mismatch"]
    assert _choose(j["id"], ms["가게 외관.jpg"]["id"]).status_code == 200
    assert [i for i in C.post(f"/api/jobs/{j['id']}/review", json={"part": 1}).json()["items"] if i["code"] == "hero_mismatch"]
    r = C.post(f"/api/jobs/{j['id']}/hero/apply", json={"part": 1})
    assert r.status_code == 200 and r.json()["mode"] == "line"
    new = max((x for x in C.get(f"/api/jobs/{j['id']}").json()["drafts"] if x["part"] == 1), key=lambda x: x["version"])
    assert new["manuscript"].split("\n")[4] == "[사진: 가게 외관.jpg]"
    assert new["manuscript"].replace("[사진: 가게 외관.jpg]", "", 1) == text.replace("[사진: 대표 메뉴.jpg]", "", 1)  # 그 줄만 바뀜


def test_climbing_hero_gif_allowed_uncropped():
    j = _spec_job("climbing")
    ms = _upload(j["id"], _gif("등반 장면.gif"), color_plate("암장 입구.jpg", (10, 10, 10)))
    st = C.get(f"/api/jobs/{j['id']}/hero").json()
    assert st["motion"] is True and {c["kind"] for c in st["parts"][0]["candidates"]} == {"gif", "image"}
    g = ms["등반 장면.gif"]
    r = _choose(j["id"], g["id"], ratio="16:9")
    assert r.status_code == 400 and "원본 비율" in r.json()["detail"]  # GIF 는 자르지 않음
    assert C.get(f"/api/jobs/{j['id']}/hero/preview", params={"media_id": g["id"], "ratio": "16:9"}).status_code == 400
    r = _choose(j["id"], g["id"])
    assert r.status_code == 200 and r.json()["pick"]["kind"] == "gif" and r.json()["pick"]["name"] == "등반 장면.gif"
    jr = _job_row(j["id"])
    assert hero.review_items(jr, 1, "t\n\n[사진: 등반 장면.gif]\n")[0]["message"].startswith("대표사진 표기가 [GIF: …]")
    assert hero.review_items(jr, 1, "t\n\n[GIF: 등반 장면.gif]\n") == []
    from app.production.kit import SpecError
    with pytest.raises(SpecError):
        hero.spec_check(jr, 1, {"hero": {"kind": "photo", "filename": "등반 장면.gif"}})
    hero.spec_check(jr, 1, {"hero": {"kind": "gif", "filename": "등반 장면.gif"}})


# ───────────────────────── 실패·경계

def test_invalid_choices_rejected():
    j = _spec_job()
    ms = _upload(j["id"], color_plate("a.jpg", (1, 1, 1)), color_plate("b.jpg", (2, 2, 2)), _gif("움짤.gif"))
    other = _spec_job()
    oms = _upload(other["id"], color_plate("남의 사진.jpg", (3, 3, 3)))
    assert _choose(j["id"], oms["남의 사진.jpg"]["id"]).status_code == 400  # 다른 작업 사진
    r = _choose(j["id"], ms["움짤.gif"]["id"])
    assert r.status_code == 400 and "클라이밍만" in r.json()["detail"]  # 맛집은 GIF 대표 불가
    assert _choose(j["id"], ms["a.jpg"]["id"], ratio="1:1").status_code == 400
    assert _choose(j["id"], ms["a.jpg"]["id"], part=0).status_code == 400
    assert C.post(f"/api/jobs/{j['id']}/hero", json={"part": 1}).status_code == 400  # media_id 없음
    assert C.patch(f"/api/media/{ms['b.jpg']['id']}", json={"excluded": True}).status_code == 200
    r = _choose(j["id"], ms["b.jpg"]["id"])
    assert r.status_code == 400 and "전체 제외" in r.json()["detail"]
    notes = _spec_job("ai_study")
    nms = _upload(notes["id"], color_plate("코드.jpg", (5, 5, 5)))
    assert _choose(notes["id"], nms["코드.jpg"]["id"]).status_code == 400  # 대표사진 없는 카테고리
    assert C.get(f"/api/jobs/{notes['id']}/hero").json()["enabled"] is False
    assert extra_hero(j["id"]) == {}  # 실패한 시도는 아무것도 기록하지 않음


def extra_hero(jid):
    return db.jload(_job_row(jid)["extra"]).get("hero") or {}


def test_cannot_change_while_codex_running(monkeypatch):
    from app import codex_runner
    j = _spec_job()
    ms = _upload(j["id"], color_plate("a.jpg", (1, 1, 1)))
    monkeypatch.setattr(codex_runner, "is_running", lambda jid: jid == j["id"])
    r = _choose(j["id"], ms["a.jpg"]["id"])
    assert r.status_code == 409 and "제작 중" in r.json()["detail"]
    assert extra_hero(j["id"]) == {}


def test_crop_box_boundaries():
    assert hero.crop_box(1200, 900, "original") == (0, 0, 1200, 900)
    assert hero.crop_box(900, 1200, "3:2", 0.5, 0.0) == (0, 0, 900, 600)       # 위 가장자리에서 멈춤
    assert hero.crop_box(900, 1200, "3:2", 0.5, 1.0) == (0, 600, 900, 1200)    # 아래 가장자리
    assert hero.crop_box(900, 1200, "3:2", 9, -9) == (0, 0, 900, 600)          # 범위 밖 값은 가장자리로
    assert hero.crop_box(4000, 1000, "16:9", 0.0, 0.5) == (0, 0, 1778, 1000)  # 더 넓은 원본 → 너비를 자름
    assert hero.crop_box(1600, 900, "16:9") == (0, 0, 1600, 900)              # 이미 같은 비율
    with pytest.raises(hero.HeroError):
        hero.crop_box(10, 10, "3:2", "x", 0.5)
    with pytest.raises(hero.HeroError):
        hero.crop_box(10, 10, "2:1")


def test_exif_rotation_respected_and_original_untouched(tmp_path):
    j = _spec_job()
    b = io.BytesIO()
    im = Image.new("RGB", (1200, 900), (10, 200, 10))
    exif = im.getexif()
    exif[0x0112] = 6  # 90도 회전해서 보라는 표시 → 실제 모습은 세로 900x1200
    im.save(b, "JPEG", exif=exif.tobytes())
    ms = _upload(j["id"], ("회전 사진.jpg", b.getvalue(), "image/jpeg"))
    m = ms["회전 사진.jpg"]
    before = _sha_file(m)
    pk = _choose(j["id"], m["id"], ratio="4:3").json()["pick"]
    assert pk["derived"]["source_size"] == [900, 1200] and pk["derived"]["size"] == [900, 675]
    assert _sha_file(m) == before


# ───────────────────────── 여러 편·재시작·중복

def test_multi_part_each_part_needs_own_pick():
    j = _spec_job("domestic_travel")
    assert C.put(f"/api/jobs/{j['id']}/answers", json={"answers": {"국내여행!D30": "2편"}}).status_code == 200
    ms = _upload(j["id"], color_plate("1편 사진.jpg", (1, 1, 1)), color_plate("2편 사진.jpg", (2, 2, 2)), color_plate("공통.jpg", (3, 3, 3)))
    assert C.patch(f"/api/media/{ms['1편 사진.jpg']['id']}", json={"part": 1}).status_code == 200
    assert C.patch(f"/api/media/{ms['2편 사진.jpg']['id']}", json={"part": 2}).status_code == 200
    st = C.get(f"/api/jobs/{j['id']}/hero").json()
    assert st["missing"] == {"1": "아직 고르지 않음", "2": "아직 고르지 않음"}
    p1 = {c["name"] for c in next(p for p in st["parts"] if p["part"] == 1)["candidates"]}
    assert p1 == {"1편 사진.jpg", "공통.jpg"}  # 2편으로 지정한 사진은 1편 후보 아님
    assert _choose(j["id"], ms["2편 사진.jpg"]["id"], part=1).status_code == 400
    assert _choose(j["id"], ms["1편 사진.jpg"]["id"], part=1).status_code == 200
    r = C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"})
    assert r.status_code == 409 and r.json()["parts"] == [2]
    assert _choose(j["id"], ms["2편 사진.jpg"]["id"], part=2).status_code == 200
    assert C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"}).status_code == 200


def test_record_survives_reload_and_tamper_detected():
    j = _spec_job()
    ms = _upload(j["id"], color_plate("세로.jpg", (9, 9, 9), size=(900, 1200)))
    pk = _choose(j["id"], ms["세로.jpg"]["id"], ratio="3:2").json()["pick"]
    # 재시작: 기록은 DB(jobs.extra)에만 있으므로 새로 읽어도 같은 선택
    assert hero.pick(_job_row(j["id"]), 1)["name"] == pk["name"]
    assert hero.missing(_job_row(j["id"])) == {}
    # 결과 폴더의 변환본이 바뀌면 쓰지 않는다(다시 고르게)
    p = media.results_dir(j["id"]) / "1편" / "대표사진" / pk["name"]
    p.write_bytes(p.read_bytes() + b"x")
    r = C.post(f"/api/jobs/{j['id']}/package", json={"mode": "codex"})
    assert r.status_code == 409 and "바뀌었습니다" in r.json()["reasons"]["1"]
    # 원본 사진을 ‘전체 제외’로 바꿔도 다시 고르게
    j2 = _spec_job()
    ms2 = _upload(j2["id"], color_plate("x.jpg", (9, 9, 9)), color_plate("y.jpg", (8, 8, 8)))
    assert _choose(j2["id"], ms2["x.jpg"]["id"]).status_code == 200
    C.patch(f"/api/media/{ms2['x.jpg']['id']}", json={"excluded": True})
    assert "전체 제외" in hero.missing(_job_row(j2["id"]))[1]


def test_same_choice_twice_no_duplicate_file_and_log_kept():
    j = _spec_job()
    b = io.BytesIO()
    Image.linear_gradient("L").resize((900, 1200)).convert("RGB").save(b, "JPEG")  # 위치마다 내용이 다른 사진
    ms = _upload(j["id"], ("세로.jpg", b.getvalue(), "image/jpeg"), color_plate("가로.jpg", (7, 7, 7)))
    a = _choose(j["id"], ms["세로.jpg"]["id"], ratio="3:2").json()["pick"]
    b = _choose(j["id"], ms["세로.jpg"]["id"], ratio="3:2").json()["pick"]
    assert a["name"] == b["name"]
    assert len(db.q("SELECT * FROM result_files WHERE job_id=? AND kind='hero'", (j["id"],))) == 1
    assert len(list((media.results_dir(j["id"]) / "1편" / "대표사진").iterdir())) == 1
    c = _choose(j["id"], ms["세로.jpg"]["id"], ratio="3:2", cy=1.0).json()["pick"]  # 위치가 다르면 새 파일(이전 파일은 그대로)
    assert c["name"] != a["name"]
    assert len(list((media.results_dir(j["id"]) / "1편" / "대표사진").iterdir())) == 2
    _choose(j["id"], ms["가로.jpg"]["id"])
    log = db.jload(_job_row(j["id"])["extra"])["hero_log"]
    assert [x["after"]["name"] for x in log] == [a["name"], a["name"], c["name"], "가로.jpg"]
    assert log[-1]["before"]["name"] == c["name"]


def test_export_includes_cropped_hero(codex, tmp_path):
    j = _spec_job("climbing")
    ms = _upload(j["id"], color_plate("세로 벽.jpg", (9, 99, 9), size=(900, 1200)))
    pk = _choose(j["id"], ms["세로 벽.jpg"]["id"], ratio="4:3").json()["pick"]
    text = f"제목\n\n#가 #나 #다\n\n[사진: {pk['name']}]\n\n본문\n"
    assert C.post(f"/api/jobs/{j['id']}/drafts", json={"part": 1, "manuscript": text}).status_code == 200
    import zipfile
    z = zipfile.ZipFile(io.BytesIO(C.get(f"/api/jobs/{j['id']}/export").content))
    assert any(n.endswith(f"대표사진/{pk['name']}") for n in z.namelist())
    items = C.post(f"/api/jobs/{j['id']}/review", json={"part": 1}).json()["items"]
    assert not [i for i in items if i["code"] in ("hero_mismatch", "media_unregistered")]
