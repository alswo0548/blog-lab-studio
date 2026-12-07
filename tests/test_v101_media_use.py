"""v1.0.1 보완 — 사용자 결정(2026-12-06) 반영 확인.

1. 파일 이름 용도: 쇼츠·숏츠+사용금지 → 블로그 사용 금지·쇼츠 전용 / 사용금지만 → 제작 제외 / 용도 불명확 → 사용자 확인.
   쇼츠 전용이어도 장소 연결·인물 기준은 그대로.
2. 개발 검증용 대리 확인 장소는 기록에 남기되 확정된 실제 여행 정보로 쓰지 않는다(`by`가 user인 확인만 확정).
실제 Codex 호출 없음 · 담양 v5 사진은 테스트 폴더 사본만(원본 해시 비교).
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from test_backend import C, color_plate, new_job, tree_hash  # noqa: F401
from test_v101_travel_fix import ARAE, V5M, _video
from app import media_use as U
from app.config import ffmpeg_path


# ───────────────────────── 1. 파일 이름 규칙(실자료 이름 포함)
@pytest.mark.parametrize("name,want", [
    ("사용금지 쇼츠용.mp4", "shorts_only"), ("쇼츠 사용용 사용금지.mp4", "shorts_only"), ("사용 금지 쇼츠에서 사용 2.mp4", "shorts_only"),
    ("사용금지 숏츠 사용.mp4", "shorts_only"), ("쇼츠사용용 사용금지 3.mp4", "shorts_only"),
    ("사용금지.mp4", "banned"), ("사용 금지 원본.jpg", "banned"),
    ("쇼츠 사용.mp4", "unclear"), ("GIF 변환용, 쇼츠용 2.mp4", "unclear"), ("사용 X 추후 쇼츠용 (2).mp4", "unclear"),
    ("주차금지 표지판.jpg", "unclear"), ("보류_사진.jpg", "unclear"), ("My Shorts.mp4", "unclear"),
    ("내사랑 도마뱀.mp4", ""), ("shortcake 디저트.jpg", ""), ("죽녹원_썸네일후보.jpg", ""),
    # 앱 GIF 변환기 결과는 원본 이름 기준
    ("사용금지 쇼츠용_0.0-3.0s_480px_12fps.gif", "shorts_only"), ("쇼츠 사용_0.0-3.0s_480px_12fps.gif", "unclear"),
])
def test_filename_rule(name, want):
    assert U.rule(name) == want


def test_blocked_sets_and_user_decision_overrides():
    assert U.blog_blocked("shorts_only") and U.blog_blocked("banned") and U.blog_blocked("unclear") and not U.blog_blocked("")
    assert not U.shorts_blocked("shorts_only") and U.shorts_blocked("banned") and U.shorts_blocked("unclear")
    dec = {U.key("쇼츠 사용.mp4", 10): {"use": "shorts_only"}, U.key("사용금지.mp4", 5): {"use": "all"}}
    assert U.effective("쇼츠 사용.mp4", 10, dec) == "shorts_only"
    assert U.effective("쇼츠 사용.mp4", 11, dec) == "unclear"          # 크기가 다르면 다른 파일(확인 안 됨)
    assert U.effective("사용금지.mp4", 5, dec) == ""                    # 사용자가 ‘모두 사용’으로 정함
    d = U.describe("쇼츠 사용.mp4", 11, dec)
    assert d["needs_user"] and d["rule"] == "unclear" and "확인" in d["label"]


# ───────────────────────── 블로그: 제작 자료·사진 목록·원고 검수
def test_blog_package_skips_marked_files_until_user_decides():
    j = new_job("restaurant")
    jid = j["id"]
    files = [color_plate(n, c) for n, c in (("가게 외관.jpg", (200, 80, 80)), ("사용금지 쇼츠용 메뉴.jpg", (80, 160, 90)),
                                             ("사용금지 주방.jpg", (70, 90, 200)), ("쇼츠 사용 메뉴판.jpg", (120, 120, 40)))]
    assert C.post(f"/api/jobs/{jid}/media", files=[("files", f) for f in files]).status_code == 200
    ms = {m["original_name"]: m for m in C.get(f"/api/jobs/{jid}").json()["media"]}
    assert ms["사용금지 쇼츠용 메뉴.jpg"]["use"]["effective"] == "shorts_only"
    assert ms["사용금지 주방.jpg"]["use"]["effective"] == "banned"
    assert ms["쇼츠 사용 메뉴판.jpg"]["use"]["needs_user"] and ms["가게 외관.jpg"]["use"]["effective"] == ""
    p = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"}).json()
    run = Path(p["run_dir"])
    photos = {f.name for f in (run / "사진").iterdir()}
    assert photos == {"가게 외관.jpg"}  # 쇼츠 전용·사용금지·용도 확인 전 파일은 블로그 제작 자료에 넣지 않는다
    listing = (run / "자료" / "03_사진목록.md").read_text(encoding="utf-8")
    assert "블로그 사용 금지 — 쇼츠 전용" in listing and "블로그 사용 금지 — 사용 금지" in listing and "용도 확인 필요" in listing
    # 원고에 넣으면 ‘제외 파일 사용’으로 검수(기존 전체 제외와 같은 규칙)
    from app import main as M
    names, excl = M._media_names(jid)
    assert {"사용금지 쇼츠용 메뉴.jpg", "사용금지 주방.jpg", "쇼츠 사용 메뉴판.jpg"} <= excl and "가게 외관.jpg" not in excl
    # 사용자가 ‘모두 사용’으로 정하면 블로그 자료에 들어간다(원본 파일·이름은 그대로)
    r = C.post(f"/api/media/{ms['쇼츠 사용 메뉴판.jpg']['id']}/use", json={"use": "all"}).json()
    assert r["use"]["effective"] == "" and r["use"]["decided"] == "all"
    assert C.post(f"/api/media/{ms['쇼츠 사용 메뉴판.jpg']['id']}/use", json={"use": "이상한값"}).status_code == 400
    p2 = C.post(f"/api/jobs/{jid}/package", json={"mode": "work"}).json()
    assert {f.name for f in (Path(p2["run_dir"]) / "사진").iterdir()} == {"가게 외관.jpg", "쇼츠 사용 메뉴판.jpg"}
    rec = json.loads(U._file(jid).read_text(encoding="utf-8"))
    assert list(rec.values())[0]["by"] == "user"
    # 되돌리기(파일 이름 기준)
    r = C.post(f"/api/media/{ms['쇼츠 사용 메뉴판.jpg']['id']}/use", json={"use": ""}).json()
    assert r["use"]["effective"] == "unclear"


# ───────────────────────── 여행 쇼츠: 용도 + 장소·인물 기준
@pytest.fixture(scope="module")
def use_job(tmp_path_factory):
    if not V5M.is_dir() or not ffmpeg_path():
        pytest.skip("담양 v5 자료 또는 ffmpeg 없음")
    before = tree_hash(V5M)
    media = tmp_path_factory.mktemp("v101use") / "사진"
    (media / "1일차").mkdir(parents=True)
    for n in ("담양갈비창고_썸네일후보.jpg", "낼름 수제 젤라또.jpg", "메타세쿼이아 가로수길_썸네일후보.jpg", "미각당 내부_썸네일후보.jpg"):
        shutil.copy2(V5M / n, media / "1일차" / n)
    _video(media / "1일차" / "쇼츠 사용 메타세쿼이아 가로수길.mp4", 6)      # 장소 이름은 있지만 용도 불명확
    _video(media / "1일차" / "사용금지 쇼츠 낼름 수제 젤라또.mp4", 6)        # 쇼츠 전용 + 장소 이름
    _video(media / "1일차" / "사용금지 쇼츠 산책.mp4", 6)                   # 쇼츠 전용이지만 장소 미확인
    _video(media / "1일차" / "대리확인 영상.mp4", 6)                        # 개발 검증용 대리 확인만 있는 영상
    assert C.put("/api/settings", json={"araetoon_dir": str(ARAE)}).status_code == 200
    j = new_job("domestic_travel")
    jid = j["id"]
    ans = {"국내여행!D10": "담양", "국내여행!D13": "1일차: 담양갈비창고 > 메타세쿼이아 가로수길 > 낼름 수제 젤라또 > 미각당"}
    assert C.put(f"/api/jobs/{jid}/answers", json={"answers": ans}).status_code == 200
    assert C.post(f"/api/jobs/{jid}/travel/media-dir", json={"path": str(media)}).status_code == 200
    assert C.post(f"/api/jobs/{jid}/travel/units", json={"groups": [[1]]}).status_code == 200
    yield {"jid": jid, "media": media}
    C.put("/api/settings", json={"araetoon_dir": ""})
    assert tree_hash(V5M) == before


def _by_name(items):
    return {m["name"]: m for m in items}


def test_travel_unclear_not_used_until_user_decides_and_shorts_only_needs_place(use_job):
    jid = use_job["jid"]
    a = _by_name(C.get(f"/api/jobs/{jid}/travel/analyze").json()["media"])
    assert a["쇼츠 사용 메타세쿼이아 가로수길.mp4"]["use_rule"] == "unclear" and a["쇼츠 사용 메타세쿼이아 가로수길.mp4"]["place"]
    assert a["사용금지 쇼츠 낼름 수제 젤라또.mp4"]["use_rule"] == "shorts_only" and a["사용금지 쇼츠 낼름 수제 젤라또.mp4"]["place"]
    d = C.post(f"/api/jobs/{jid}/travel/D01/auto", json={}).json()
    ids = _by_name(d["media"])
    scene_media = {s["media"] for s in d["plan"]["scenes"]} | {(d["plan"].get("highlight") or {}).get("media")}
    assert "쇼츠 사용 메타세쿼이아 가로수길.mp4" not in ids              # 용도 확인 전에는 계획 자료에도 넣지 않는다
    assert ids["사용금지 쇼츠 낼름 수제 젤라또.mp4"]["id"] in scene_media  # 쇼츠 전용은 쇼츠에 쓸 수 있다(장소 연결·인물 clear)
    assert ids["사용금지 쇼츠 산책.mp4"]["id"] not in scene_media          # 쇼츠 전용이어도 장소 미확인이면 쓰지 않는다
    sc = next(s for s in d["plan"]["scenes"] if s["place"] == "D1P3")
    e = C.post(f"/api/jobs/{jid}/travel/D01/edit", json={"edits": [{"op": "scene", "id": sc["id"], "media": ids["사용금지 쇼츠 산책.mp4"]["id"]}]}).json()
    assert any("확인되지 않았습니다" in p for p in e["problems"])          # 직접 넣어도 장소 기준으로 막힘
    C.post(f"/api/jobs/{jid}/travel/D01/auto", json={})
    # 사용자가 용도를 ‘모두 사용’으로 정하면 그 장소 영상으로 쓰인다(실제 영상 우선)
    mp = _by_name(C.get(f"/api/jobs/{jid}/travel/media-places").json()["items"])
    row = mp["쇼츠 사용 메타세쿼이아 가로수길.mp4"]
    assert row["file_rule"] == "unclear" and row["use_rule"] == "unclear" and not row["use_decided"]
    assert C.post(f"/api/jobs/{jid}/travel/media-use", json={"media": row["id"], "use": "모름"}).status_code == 400
    r = C.post(f"/api/jobs/{jid}/travel/media-use", json={"media": row["id"], "use": "all"}).json()
    assert r["effective"] == "" and _by_name(r["items"])["쇼츠 사용 메타세쿼이아 가로수길.mp4"]["use_decided"] == "all"
    d2 = C.post(f"/api/jobs/{jid}/travel/D01/auto", json={}).json()
    vid = _by_name(d2["media"])["쇼츠 사용 메타세쿼이아 가로수길.mp4"]["id"]
    assert next(s for s in d2["plan"]["scenes"] if s["place"] == "D1P2")["media"] == vid
    # 같은 결정이 블로그 쪽 기록과 같은 파일에 남는다(용도만 — 장소·인물 기준은 별도)
    assert any(v["use"] == "all" for v in json.loads(U._file(jid).read_text(encoding="utf-8")).values())


def test_proxy_place_confirmation_is_kept_but_not_treated_as_confirmed(use_job):
    from app import db
    from app.shortform.travel import plan as tp
    jid = use_job["jid"]
    job = db.q1("SELECT * FROM jobs WHERE id=?", (jid,))
    f = tp.confirms_file(job)
    an = C.get(f"/api/jobs/{jid}/travel/analyze").json()
    m = _by_name(an["media"])["대리확인 영상.mp4"]
    size = (use_job["media"] / "1일차" / "대리확인 영상.mp4").stat().st_size
    d = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    d[f"대리확인 영상.mp4|{size}"] = {"name": "대리확인 영상.mp4", "day": 1, "place": "미각당", "exclude": False, "by": "dev_proxy",
                                    "note": "개발 검증용 대리 확인(사용자 확인 아님)"}
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    a = _by_name(C.get(f"/api/jobs/{jid}/travel/analyze").json()["media"])["대리확인 영상.mp4"]
    assert a["place"] is None and a["place_basis"] == ""          # 확정 장소로 쓰지 않는다
    row = _by_name(C.get(f"/api/jobs/{jid}/travel/media-places").json()["items"])["대리확인 영상.mp4"]
    assert row["needs_confirm"] and row["proxy_note"]["place"] == "미각당" and "사용자 확인 아님" in row["proxy_note"]["note"]
    assert json.loads(f.read_text(encoding="utf-8"))[f"대리확인 영상.mp4|{size}"]["by"] == "dev_proxy"  # 기록은 그대로 유지
    d2 = C.post(f"/api/jobs/{jid}/travel/D01/auto", json={}).json()
    assert m["id"] not in {s["media"] for s in d2["plan"]["scenes"]}
    # 사용자가 직접 확인하면 그때 확정(기록이 사용자 확인으로 바뀜)
    ok = C.post(f"/api/jobs/{jid}/travel/media-place", json={"media": m["id"], "day": 1, "place": "미각당"}).json()
    assert ok["record"]["by"] == "user"
    assert _by_name(C.get(f"/api/jobs/{jid}/travel/analyze").json()["media"])["대리확인 영상.mp4"]["place_basis"] == "user"
