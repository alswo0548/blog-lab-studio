"""v0.9.5 보완 — 해외여행 앱 합성 썸네일의 파란 ‘N일차’ 표시(승인 해외여행 예시와 같은 테이프·자리·색·기울기).

- 일차 = 그 게시물의 실제 여행 일차(스펙: 1일차 = 독립 게시물 1개 + 썸네일 1개). 게시물 편 번호를 일차로 쓰지 않는다.
  근거 순서: 보관 구조화 원고 days[].day → 이번 회차 content(_N편).json → 질문지(작성 일차가 1일차부터 이어질 때만 n번째 편 = n일차)
- 일차를 정할 수 없으면 표시를 빼고 만들지 않고 멈춘다(편 번호로 대신 채우지 않음)
- 국내 ‘N편’(v0.9.5 승인)·재사용 여행 썸네일은 그대로
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from test_backend import C
from app import db, media, package
from app.media import results_dir
from app.production import compose, flow, fonts, thumb_layout
from app.production.kit import SpecError

need_fonts = pytest.mark.skipif(not (fonts.status("pretendard")["ok"] and fonts.status("nanum_pen")["ok"]),
                                reason="Pretendard·나눔손글씨 펜 글꼴이 설치되지 않은 환경(fonts/ 는 Git 제외)")
A = thumb_layout.TRAVEL_DIR


def _job(cat="overseas_travel", title="[테스트] 해외 일차 표시", extra=None, answers=None):
    jid = C.post("/api/jobs", json={"category_id": cat, "title": title, "is_test": True}).json()["id"]
    if extra is not None or answers is not None:
        with db.tx() as c:
            if extra is not None:
                c.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(extra), jid))
            if answers is not None:
                c.execute("UPDATE jobs SET answers=? WHERE id=?", (db.jdump(answers), jid))
    return jid


def _row(jid):
    return dict(db.q1("SELECT * FROM jobs WHERE id=?", (jid,)))


def _draft(jid, part, text):
    with db.tx() as c:
        c.execute("INSERT INTO drafts(job_id, part, version, source, manuscript, created_at) VALUES(?,?,?,?,?,?)",
                  (jid, part, 1, "codex", text, db.now()))


def _store(jid, part, text, days):
    d = results_dir(jid) / flow.STORE_SUB
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{part}편_{flow.manuscript_key(text)}.json").write_text(
        json.dumps({"spec_id": "overseas_travel@1.1", "part": part, "run": "r", "data": {"days": [{"day": x} for x in days]}},
                   ensure_ascii=False), encoding="utf-8")


def _run_content(jid, part, days, run="r_v095_day"):
    with db.tx() as c:
        c.execute("UPDATE jobs SET gen_state=? WHERE id=?", (db.jdump({"run": run, "mode": "codex", "state": "done"}), jid))
    res = package.run_dir(jid, run) / "결과"
    res.mkdir(parents=True, exist_ok=True)
    (res / f"content_{part}편.json").write_text(json.dumps({"days": [{"day": x, "label": "도쿄 여행"} for x in days]}, ensure_ascii=False),
                                                encoding="utf-8")


def test_day_comes_from_structured_content_not_post_number():
    jid = _job()
    _draft(jid, 1, "1편 원고")
    _store(jid, 1, "1편 원고", [2])          # 1편이 실제로는 2일차(1일차는 쓰지 않은 여행)
    assert compose.overseas_day(_row(jid), 1) == (2, "보관 구조화 원고")
    assert compose.travel_day_label(_row(jid), 1) == "2일차"
    assert compose.travel_part_label(_row(jid), 1) is None  # 해외여행은 편수 표시가 아님


def test_day_from_edited_draft_uses_kept_structured_content():
    jid = _job()
    _store(jid, 1, "처음 원고", [3])
    _draft(jid, 1, "사용자가 고친 원고")          # 직접 고쳐 원고 해시 연결이 끊김 → 이 편 보관본(모두 같은 일차)
    assert compose.overseas_day(_row(jid), 1)[0] == 3


def test_day_from_current_run_content_then_questionnaire():
    jid = _job(extra={"active_days": 3})
    _run_content(jid, 2, [4])
    assert compose.overseas_day(_row(jid), 2) == (4, "이번 회차 content_2편.json")
    j2 = _job(extra={"active_days": 3})
    assert compose.overseas_day(_row(j2), 2)[0] == 2           # 작성 일차 1~3 이 이어짐 → 2번째 편 = 2일차
    assert compose.overseas_day(_row(j2), 4)[0] is None         # 일차 시트보다 큰 편 번호는 근거 없음
    j3 = _job(extra={"active_days": 3}, answers={"1일차!C5": "도쿄", "3일차!C5": "닛코"})
    day, why = compose.overseas_day(_row(j3), 2)
    assert day is None and "이어지지" in why                    # 1·3일차만 작성 — 2번째 편을 2일차로 추측하지 않음


def test_day_refused_when_ambiguous_and_never_falls_back_to_post_number():
    jid = _job(answers={"1일차!C5": "도쿄", "3일차!C5": "닛코"})
    _draft(jid, 1, "두 일차 원고")
    _store(jid, 1, "두 일차 원고", [1, 2])
    day, why = compose.overseas_day(_row(jid), 1)
    assert day is None and "여러 개" in why
    with pytest.raises(SpecError, match="일차 표시"):
        compose.travel_day_label(_row(jid), 1)
    assert compose.travel_day_label(_row(_job("domestic_travel", "[테스트] 국내")), 1) is None
    reuse = {"id": 0, "category_id": "reuse", "extra": json.dumps({"reuse": {"type": "02_time"}})}  # 재사용 여행(레터링 적용 대상)
    assert compose.travel_part_label(reuse, 1) is None and compose.travel_day_label(reuse, 1) is None  # 재사용은 그대로


def _photos(jid):
    files = []
    for i in range(3):
        b = io.BytesIO()
        Image.new("RGB", (640, 480), (60 + 40 * i, 110, 190 - 50 * i)).save(b, "JPEG")
        files.append(("files", (f"해외{i + 1}.jpg", b.getvalue(), "image/jpeg")))
    assert C.post(f"/api/jobs/{jid}/media", files=files).status_code == 200
    return [m["id"] for m in C.get(f"/api/jobs/{jid}").json()["media"]]


@need_fonts
def test_compose_overseas_adds_day_badge_only_in_badge_area():
    jid = _job(extra={"active_days": 5})
    ids = _photos(jid)
    _run_content(jid, 1, [3])
    body = {"part": 1, "photos": ids, "region_en": "TOKYO", "region_lettering": "asset:lettering/지역명_목포.png",
            "subtitle_lettering": "asset:lettering/부제_1박 2일.png"}
    r = C.post(f"/api/jobs/{jid}/compose", json={**body, "preview": True})
    assert r.status_code == 200, r.text
    with_badge = np.asarray(Image.open(io.BytesIO(r.content)).convert("RGB")).astype(int)
    r = C.post(f"/api/jobs/{jid}/compose", json=body)
    assert r.status_code == 200, r.text
    pb = db.jload(db.q1("SELECT params FROM thumbnails WHERE id=?", (r.json()["thumbnail"]["id"],))["params"])["compose"]["part_badge"]
    assert pb["text"] == "3일차" and pb["kind"] == "day" and pb["font"] == "NanumPenScript-Regular"
    # 같은 입력·표시 없음(기존 해외 결과)과 비교 — 바뀐 곳은 파란 표시 자리뿐
    paths = [media.media_path(db.q1("SELECT * FROM media WHERE id=?", (i,))) for i in ids]
    out = results_dir(jid) / "_no_badge.png"
    thumb_layout.render_travel(paths, out, region_en="TOKYO", region_lettering=A / "lettering/지역명_목포.png",
                               subtitle_lettering=A / "lettering/부제_1박 2일.png")
    base = np.asarray(Image.open(out).convert("RGB")).astype(int)
    ys, xs = np.nonzero(np.abs(base - with_badge).max(2) > 0)
    x, y = pb["pos"]
    w, h = pb["size"]
    assert ys.min() >= y - 2 and ys.max() <= y + h + 2 and xs.min() >= x - 2 and xs.max() <= x + w + 2
    # 일차를 정할 수 없으면 저장하지 않고 이유를 알림(편 번호로 채우지 않음)
    r = C.post(f"/api/jobs/{jid}/compose", json={**body, "part": 9})
    assert r.status_code == 400 and "일차 표시" in r.json()["detail"]


@need_fonts
def test_day_label_fits_approved_text_box_and_keeps_stroke():
    # v1.0.1: 기본은 제주편 배지(travel-v2 — 같은 확인을 test_v101_travel_thumb 이 v2 수치로). 여기서는 v1(도쿄 테이프) 동작이 그대로인지 확인
    meta = thumb_layout.travel_part_badge("travel-v1")
    tx, ty, tw, th = meta["text_box"]
    for label in ("1일차", "7일차", "10일차"):
        im = Image.new("RGBA", (1536, 1536), (0, 0, 0, 255))
        info = thumb_layout._place_part_badge(im, label, 894, A, "travel-v1")
        assert info["text"] == label and info["stroke"] > 0       # 상자에 맞춰 줄인 만큼 획 두께 보충
        tape = np.asarray(im.convert("RGB").crop((info["pos"][0], info["pos"][1], info["pos"][0] + 146, info["pos"][1] + 50))).astype(int)
        ys, xs = np.nonzero(tape.min(2) > 200)
        assert xs.min() >= tx - 2 and xs.max() <= tx + tw + 2 and ys.min() >= ty - 2 and ys.max() <= ty + th + 3  # 승인 글자 상자 안
    one = thumb_layout._place_part_badge(Image.new("RGBA", (1536, 1536)), "1편", 894, A, "travel-v1")
    assert one["font_size"] == 66.8 and one["stroke"] == 0          # 국내 ‘N편’은 v0.9.5 승인 값 그대로


@pytest.mark.skipif(not fonts.status("nanum_pen")["ok"], reason="나눔손글씨 펜 글꼴이 설치되지 않은 환경(fonts/ 는 Git 제외)")
def test_font_check_requires_font_and_license_docs(tmp_path):
    """운영 적용 확인(tools/font_check.py --require): 글꼴 해시 + 라이선스·출처 문서가 모두 있어야 끝 코드 0."""
    import importlib.util
    import shutil
    spec = importlib.util.spec_from_file_location("font_check", Path(__file__).resolve().parents[1] / "tools" / "font_check.py")
    fc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fc)
    src = Path(fonts.status("nanum_pen")["dir"])
    assert fonts.FONT_SETS["nanum_pen"]["license_files"] == ["LICENSE_OFL-1.1.txt", "SOURCE.txt"]
    shutil.copytree(src, tmp_path / "fonts" / "nanum_pen")
    code, lines = fc.check(tmp_path / "fonts", ["nanum_pen"])
    assert code == 0 and "필수 글꼴·라이선스 모두 있음" in lines[-1]
    (tmp_path / "fonts" / "nanum_pen" / "SOURCE.txt").unlink()
    code, lines = fc.check(tmp_path / "fonts", ["nanum_pen"])
    assert code == 1 and "SOURCE.txt" in lines[-1]
    shutil.rmtree(tmp_path / "fonts" / "nanum_pen")
    code, lines = fc.check(tmp_path / "fonts", ["nanum_pen"])
    assert code == 1 and "NanumPenScript-Regular.ttf(missing)" in lines[-1]
    assert fc.check(tmp_path / "fonts")[0] == 0  # --require 없으면 보기만(끝 코드 0)
