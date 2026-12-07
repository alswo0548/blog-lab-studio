"""v1.0.2 — v1.0.1 보완 독립 검수(조건부 합격) 후 마지막 안정화 FIX-01~04.

FIX-01 여행 쇼츠 인물: 탑승·체험 시설(범퍼카 등) 이름 + 약한 인물 신호 → 사용자 확인. 미리보기에서 ‘사용 안 함’ →
       같은 장소의 인물 없는 자료로 교체, 없으면 장소 제외(썸네일·도입도 함께).
FIX-02 사용금지 규칙 전 경로: 맛집 쇼츠·파생 추천·인스타툰 원본 사진·대표사진·썸네일 합성·재사용·원고 참조 검사.
FIX-03 다른 화면(블로그 사진 카드)에서 바꾼 용도 → 기존 여행 쇼츠 초안 재렌더 차단(기존 완성본은 그대로).
FIX-04 맛집 숏폼 작업 번호가 같은 초에 겹쳐도 작업 폴더가 충돌하지 않는다.
실제 Codex 호출 없음 · 담양 v5 사진은 테스트 사본만(원본 해시 비교) · 사용자 실자료는 있으면 읽기만.
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path

import pytest
from PIL import Image

from test_backend import C, color_plate, new_job, tree_hash  # noqa: F401
from test_v101_travel_fix import ARAE, V5M
from app import db, media_use as U
from app.config import ffmpeg_path
from app.shortform.travel import people
from app.shortform.travel import plan as tp

JEJU = Path(r"C:\BLOGLAB_PRIVATE_SAMPLES\domestic_travel\jeju")  # 공개용: 작성자 PC의 실사용 사진 폴더 경로를 중립 경로로 바꿈(없으면 해당 테스트 건너뜀)
need_cv = pytest.mark.skipif(not people.available(), reason="OpenCV 없음")


# ───────────────────────── FIX-01 인물
@need_cv
def test_activity_place_with_weak_signal_needs_review(tmp_path, monkeypatch):
    real = people._detect_gray
    monkeypatch.setattr(people, "_detect_gray", lambda g: dict(real(g), weak_person=True))
    for n in ("9.81파크 범퍼카.jpg", "고카트 체험.jpg", "워터파크 풍경.jpg"):
        p = tmp_path / n
        Image.new("RGB", (900, 1200), (60, 60, 70)).save(p)
        assert people.check_image(str(p))["status"] == "crowd", n
    p = tmp_path / "카페 디저트.jpg"
    Image.new("RGB", (900, 1200), (60, 60, 70)).save(p)
    assert people.check_image(str(p))["status"] == "clear"  # 이름 단서가 없으면 약한 신호만으로는 그대로
    assert "v4" in people.DETECTOR and people.DETECTOR in people._key(str(p), "img")  # 이전 판정(캐시) 다시 쓰지 않음


@need_cv
@pytest.mark.skipif(not (JEJU / "9.81파크 제주 범퍼카.jpg").is_file(), reason="사용자 실자료 없음(이 PC에서만)")
def test_real_jeju_bumper_car_is_not_clear():
    """독립 검수 발견: 제주 DAY03 약 10초(S02)·썸네일 B — 범퍼카에 앉은 이용객·마스크 옆얼굴. v1.0.1 판정 clear(얼굴 0·사람 0)."""
    r = people.check_image(str(JEJU / "9.81파크 제주 범퍼카.jpg"))
    assert r["status"] != "clear" and not people.usable(r["status"]), r


def _img(d: Path, name: str, color) -> str:
    p = d / name
    Image.new("RGB", (600, 900), color).save(p)
    return str(p)


def _plan(d: Path) -> dict:
    m = {"A1": ("가게A 1.jpg", "PA"), "A2": ("가게A 2.jpg", "PA"), "A3": ("가게A 3.jpg", "PA"), "B1": ("공원B.jpg", "PB")}
    media = {k: {"id": k, "name": n, "kind": "image", "path": _img(d, n, (40 * i + 30, 90, 120)), "day": 1, "place": pl, "size": None}
             for i, (k, (n, pl)) in enumerate(m.items())}
    sc = lambda i, pl, mid: {"id": i, "place": pl, "media": mid, "start": 0, "focus": .5, "frames": 90, "actor": None, "lines": ["좋아요"],  # noqa: E731
                             "side": "left", "position_y": 1000, "dialogue_delay": 0}
    return {"days": [1], "title": "테스트", "hook": "", "places": [{"id": "PA", "name": "가게A", "short": "가게A", "day": 1},
                                                                 {"id": "PB", "name": "공원B", "short": "공원B", "day": 1}],
            "scenes": [sc("S01", "PA", "A1"), sc("S02", "PB", "B1")], "highlight": {"media": "A1", "start": 0, "focus": .5},
            "covers": [{"key": "recommended", "media": "A1", "at": 0}, {"key": "B", "media": "B1", "at": 0}, {"key": "C", "media": "A2", "at": 0}],
            "ending": {"lines": ["끝"], "side": "right"}, "media": media, "people": {}, "people_override": {}, "place_links": {}}


def test_user_exclude_replaces_with_same_place_media_or_drops_place(tmp_path, monkeypatch):
    monkeypatch.setattr(people, "check_image", lambda p: {"status": "clear"})
    pl = _plan(tmp_path)
    new, ch = tp.apply_edits(pl, [{"op": "people", "key": "A1", "value": "user_exclude"}])
    assert pl["scenes"][0]["media"] == "A1"  # 원래 초안은 그대로(새 초안만)
    s1 = next(s for s in new["scenes"] if s["id"] == "S01")
    assert s1["media"] in ("A2", "A3") and s1["place"] == "PA"  # 같은 장소의 인물 없는 자료로 교체
    assert new["highlight"]["media"] != "A1"
    rec = next(c for c in new["covers"] if c["key"] == "recommended")
    assert rec["media"] not in ("A1",) and len({c["media"] for c in new["covers"]}) == 3
    assert any(c["target"] == "people_replace" for c in ch) and new["replace_log"]
    # 같은 장소 대체 자료가 없으면 그 장소를 코스에서 뺀다(썸네일 B도 다른 사진으로)
    new2, ch2 = tp.apply_edits(new, [{"op": "people", "key": "B1", "value": "user_exclude"}])
    pb = next(p for p in new2["places"] if p["id"] == "PB")
    assert pb["excluded"] and "인물 노출" in pb["exclude_reason"]
    assert all(s["media"] != "B1" for s in new2["scenes"])
    # 남은 인물 없는 사진이 없으면 썸네일을 몰래 채우지 않고 ‘직접 바꿔 주세요(렌더는 막힘)’로 알린다
    assert any("썸네일 B" in c["value"] and "렌더는 막힘" in c["value"] for c in ch2 if c["target"] == "people_replace")
    tp.check_people(new2)
    if ARAE.is_dir():
        C.put("/api/settings", json={"araetoon_dir": str(ARAE)})
        try:
            assert any("공원B" in p for p in tp.validate(new2)[0])  # 그 썸네일 때문에 렌더가 막힌다
        finally:
            C.put("/api/settings", json={"araetoon_dir": ""})
    # 사진이 하나 더 있으면 그 사진으로 바꾼다
    new.setdefault("media", {})["C9"] = {"id": "C9", "name": "가게A 외부.jpg", "kind": "image", "path": _img(tmp_path, "가게A 외부.jpg", (5, 5, 5)),
                                       "day": 1, "place": "PA", "size": None}
    new3, _ = tp.apply_edits(new, [{"op": "people", "key": "B1", "value": "user_exclude"}])
    assert all(c["media"] != "B1" for c in new3["covers"]) and next(c for c in new3["covers"] if c["key"] == "B")["media"] == "C9"
    # 인물 검사에서 걸린 자료는 대체 후보가 되지 않는다
    monkeypatch.setattr(people, "check_image", lambda p: {"status": "crowd" if "3" in Path(p).name else "clear"})
    new4, _ = tp.apply_edits(_plan(tmp_path), [{"op": "people", "key": "A1", "value": "user_exclude"}])
    assert next(s for s in new4["scenes"] if s["id"] == "S01")["media"] == "A2"


# ───────────────────────── FIX-02 사용금지 규칙 전 경로
@pytest.fixture(scope="module")
def blog_job():
    j = new_job("restaurant")
    jid = j["id"]
    files = [color_plate(n, c) for n, c in (("가게 외관.jpg", (200, 80, 80)), ("사용금지 쇼츠용 메뉴.jpg", (80, 160, 90)),
                                             ("사용금지 주방.jpg", (70, 90, 200)), ("쇼츠 사용 메뉴판.jpg", (120, 120, 40)),
                                             ("메뉴 사진.jpg", (40, 40, 40)), ("테이블.jpg", (90, 30, 60)))]
    assert C.post(f"/api/jobs/{jid}/media", files=[("files", f) for f in files]).status_code == 200
    ms = {m["original_name"]: m for m in C.get(f"/api/jobs/{jid}").json()["media"]}
    return {"jid": jid, "ms": ms, "job": db.q1("SELECT * FROM jobs WHERE id=?", (jid,))}


OK_BLOG = {"가게 외관.jpg", "메뉴 사진.jpg", "테이블.jpg"}


def test_shortform_inventory_uses_shorts_rule(blog_job):
    from app.shortform import collect, flow as SF
    inv = collect.inventory(blog_job["job"], probe=False, purpose="shorts")
    assert {i["name"] for i in inv["items"]} == OK_BLOG | {"사용금지 쇼츠용 메뉴.jpg"}  # 쇼츠 전용은 쇼츠에서 씀
    assert {s["name"] for s in inv["use_skipped"]} == {"사용금지 주방.jpg", "쇼츠 사용 메뉴판.jpg"}
    assert {i["name"] for i in collect.inventory(blog_job["job"], probe=False, purpose="other")["items"]} == OK_BLOG
    allx = collect.inventory(blog_job["job"], probe=False)  # 목적 없음(여행 분석): 빼지 않고 표시만
    assert len(allx["items"]) == 6 and {i["name"]: i["use_rule"] for i in allx["items"]}["쇼츠 사용 메뉴판.jpg"] == "unclear"
    mc = SF.media_check(blog_job["job"])
    assert "사용금지 주방.jpg" not in {i["name"] for i in mc["items"]} and mc["use_skipped"]


def test_derive_toon_and_source_photos_exclude_blocked(blog_job):
    from app import source_ctx
    jid = blog_job["jid"]
    assert {m["name"] for m in source_ctx.job_media(jid, 40)} == OK_BLOG  # 파생 추천·인스타툰 원본 사진 목록
    assert {Path(a["path"]).name for a in source_ctx.source_media_attachments(jid)} == OK_BLOG  # ‘원본 글 사진 불러오기’


def test_blog_paths_exclude_blocked_until_user_decides(blog_job):
    from app import codex_flow, hero, main as M
    from app.production import compose, reuse_flow
    jid, job = blog_job["jid"], blog_job["job"]
    assert {c["name"] for c in hero.candidates(job)} == OK_BLOG              # 대표사진 후보
    assert {p["name"] for p in compose._photos(job)} == OK_BLOG              # 썸네일 합성 사진
    assert {r["filename"] for r in reuse_flow._media_rows(jid)} == OK_BLOG    # 재사용 콘텐츠 원본
    blocks = M._ref_blocks(jid, ["사용금지 쇼츠용 메뉴.jpg", "가게 외관.jpg"])
    assert len(blocks) == 1 and "블로그에 쓰지 않는 자료" in blocks[0] and "쇼츠 전용" in blocks[0]
    lost, _ = codex_flow._check_refs(jid, [{"part": 1, "manuscript": "[사진: 사용금지 주방.jpg]\n[사진: 가게 외관.jpg]"}], [], [])
    assert lost == ["사용금지 주방.jpg"]
    # 사용자가 ‘모두 사용’으로 정하면 같은 기록으로 모든 경로에 들어온다
    mid = blog_job["ms"]["쇼츠 사용 메뉴판.jpg"]["id"]
    assert C.post(f"/api/media/{mid}/use", json={"use": "all"}).status_code == 200
    try:
        assert "쇼츠 사용 메뉴판.jpg" in {c["name"] for c in hero.candidates(job)}
        assert not M._ref_blocks(jid, ["쇼츠 사용 메뉴판.jpg"])
    finally:
        C.post(f"/api/media/{mid}/use", json={"use": ""})


def test_restaurant_shortform_rerender_blocked_after_ban(blog_job):
    from app.shortform import collect, flow as SF
    job = blog_job["job"]
    inv = collect.inventory(job, probe=False, purpose="shorts")
    by = {i["name"]: i for i in inv["items"]}
    tl = {"media": {i["id"]: dict(i) for i in inv["items"]},
          "scenes": [{"media_id": by["메뉴 사진.jpg"]["id"]}], "thumbnails": [{"media_id": by["테이블.jpg"]["id"], "second_media_id": None}]}
    SF.refresh_media(job, tl, "")  # 그대로면 통과
    mid = blog_job["ms"]["메뉴 사진.jpg"]["id"]
    assert C.post(f"/api/media/{mid}/use", json={"use": "banned"}).status_code == 200
    try:
        with pytest.raises(SF.FlowError) as e:
            SF.refresh_media(job, tl, "")
        assert "메뉴 사진.jpg" in str(e.value)
    finally:
        C.post(f"/api/media/{mid}/use", json={"use": ""})


# ───────────────────────── FIX-03 다른 화면에서 바꾼 용도 → 여행 초안 재렌더 차단
@pytest.fixture(scope="module")
def travel_job(tmp_path_factory):
    if not V5M.is_dir() or not ffmpeg_path():
        pytest.skip("담양 v5 자료 또는 ffmpeg 없음")
    before = tree_hash(V5M)
    names = ("담양갈비창고_썸네일후보.jpg", "낼름 수제 젤라또.jpg", "메타세쿼이아 가로수길_썸네일후보.jpg", "미각당 내부_썸네일후보.jpg")
    files = [(n, (V5M / n).read_bytes(), "image/jpeg") for n in names]
    assert C.put("/api/settings", json={"araetoon_dir": str(ARAE)}).status_code == 200
    j = new_job("domestic_travel")
    jid = j["id"]
    ans = {"국내여행!D10": "담양", "국내여행!D13": "1일차: 담양갈비창고 > 메타세쿼이아 가로수길 > 낼름 수제 젤라또 > 미각당"}
    assert C.put(f"/api/jobs/{jid}/answers", json={"answers": ans}).status_code == 200
    assert C.post(f"/api/jobs/{jid}/media", files=[("files", f) for f in files]).status_code == 200  # 블로그 사진 카드에 등록된 사진
    assert C.post(f"/api/jobs/{jid}/travel/units", json={"groups": [[1]]}).status_code == 200
    yield {"jid": jid}
    C.put("/api/settings", json={"araetoon_dir": ""})
    assert tree_hash(V5M) == before


def _wait(jid):
    for _ in range(300):
        t = C.get(f"/api/jobs/{jid}/travel").json().get("task")
        if t and t["state"] not in ("running", "queued", "preparing"):
            return t
        time.sleep(1)
    raise AssertionError("렌더가 끝나지 않음")


def test_blog_card_ban_blocks_existing_travel_draft_rerender(travel_job):
    jid = travel_job["jid"]
    d = C.post(f"/api/jobs/{jid}/travel/D01/auto", json={}).json()
    assert d["plan"]["scenes"] and not d["problems"], d.get("problems")
    r = C.post(f"/api/jobs/{jid}/travel/D01/render", json={})
    assert r.status_code == 200, r.text
    t = _wait(jid)
    assert t["state"] == "done", t
    st = C.get(f"/api/jobs/{jid}/travel").json()
    v1 = next(u for u in st["units"] if u["unit_key"] == "D01")["version"]
    v1_mp4 = C.get(f"/api/jobs/{jid}/travel/D01/file", params={"path": "video.mp4", "v": 1}).content
    media = {m["id"]: m for m in d["media"]}
    used = media[d["plan"]["scenes"][0]["media"]]["name"]
    # 블로그 ‘사진·영상’ 탭 카드에서 사용 금지로 바꿈(여행 화면이 아님)
    row = next(m for m in C.get(f"/api/jobs/{jid}").json()["media"] if m["original_name"] == used)
    assert C.post(f"/api/media/{row['id']}/use", json={"use": "banned"}).status_code == 200
    d2 = C.get(f"/api/jobs/{jid}/travel/D01/draft").json()
    assert any(used in p and "사용하지 않는 자료" in p for p in d2["problems"]), d2["problems"]
    r2 = C.post(f"/api/jobs/{jid}/travel/D01/render", json={})
    assert r2.status_code == 400 and used in r2.text  # 렌더 직전 최신 용도로 다시 확인 — 시작하지 않음
    st2 = C.get(f"/api/jobs/{jid}/travel").json()
    assert next(u for u in st2["units"] if u["unit_key"] == "D01")["version"]["version"] == v1["version"]  # 새 버전 없음
    assert C.get(f"/api/jobs/{jid}/travel/D01/file", params={"path": "video.mp4", "v": 1}).content == v1_mp4  # 기존 완성본 그대로
    # 다시 ‘모두 사용’으로 되돌리면 같은 초안을 렌더할 수 있다
    assert C.post(f"/api/media/{row['id']}/use", json={"use": "all"}).status_code == 200
    assert not C.get(f"/api/jobs/{jid}/travel/D01/draft").json()["problems"]


# ───────────────────────── FIX-04 작업 번호 충돌
def test_shortform_task_id_unique_within_same_second(tmp_path, monkeypatch):
    from datetime import datetime
    from app.shortform import flow as SF

    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 6, 12, 0, 0)
    monkeypatch.setattr(SF, "datetime", Fixed)
    monkeypatch.setattr(SF, "WORK_SF", tmp_path)
    job = {"uid": "test-uid"}
    a = SF._new_tid(job)
    assert a == "sf20261206_120000"  # 기존 형식 그대로
    SF._task_dir(job, a)
    b = SF._new_tid(job)
    assert b == "sf20261206_120000_2"
    SF._task_dir(job, b)  # 같은 초의 두 번째 작업도 폴더가 겹치지 않는다(이전: FileExistsError)
    assert SF._new_tid(job) == "sf20261206_120000_3"
