"""v1.0.1 — 독립 검수 BUG-01~03 수정 확인(여행 쇼츠).

BUG-01 인물 노출: 고해상도 조각 검사(작은 얼굴)·사람 형태 두 배율·혼잡 장소 단서 → 자동 사용은 clear·user_ok만.
BUG-02 장소-미디어 불일치: 장소가 확인되지 않은 자료는 자동 배정하지 않고, 직접 넣어도 렌더를 막는다(사용자 확인 후에만).
BUG-03 실제 영상 우선: 장소를 사용자가 확인한 영상은 자동 구성에서 사진보다 먼저 쓴다.
실제 Codex 호출 없음 · 담양 v5 사진은 테스트 폴더에 복사해서만 사용(원본 해시 비교) · 사용자 실자료는 있으면 읽기만.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from test_backend import C, new_job, tree_hash  # noqa: F401
from app.config import ffmpeg_path
from app.shortform.travel import people
from app.shortform.travel import plan as tp

ARAE = Path(os.environ.get("BLOGLAB_TEST_ARAETOON", r"C:\Projects\ARAETOON"))
V5M = ARAE / "Travel_Damyang_v5" / "production" / "media"
BKK = Path(r"C:\BLOGLAB_PRIVATE_SAMPLES\overseas_travel\bangkok")  # 공개용: 작성자 PC의 실사용 사진 폴더 경로를 중립 경로로 바꿈(없으면 해당 테스트 건너뜀)
need_cv = pytest.mark.skipif(not people.available(), reason="OpenCV 없음")
need_media = pytest.mark.skipif(not V5M.is_dir() or not ffmpeg_path(), reason="담양 v5 자료 또는 ffmpeg 없음")


def _video(path: Path, seconds=6):
    subprocess.run([ffmpeg_path(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc2=s=720x1280:r=30:d={seconds}",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)


# ───────────────────────── BUG-01 인물 검사 단계
@need_cv
def test_status_order_and_labels():
    assert people._status(1, 3, 2, True) == "face"
    assert people._status(0, 3, 1, True) == "small_face"
    assert people._status(0, 2, 0, True) == "back_review"
    assert people._status(0, 0, 0, True) == "crowd"
    assert people._status(0, 0, 0, False) == "clear"
    for st in ("small_face", "crowd", "back_review", "face", "uncertain", "name_review"):
        assert not people.usable(st) and st in people.LABEL
    assert people.usable("clear") and people.usable(people.effective("small_face", "user_ok"))
    assert people.crowd_hint("쩟페어 랏차다 야시장.jpg") and people.crowd_hint("송왓 거리 뷰.jpg") and not people.crowd_hint("룸피니 공원.jpg")
    assert people.name_hint("도마뱀과 나.jpg") and people.name_hint("9.81파크 제주에서의 우리.jpg") and not people.name_hint("도마뱀.jpg")


@need_cv
def test_skin_filter_and_small_face_status(tmp_path, monkeypatch):
    skin = np.full((60, 60, 3), (224, 172, 140), np.uint8)
    blue = np.full((60, 60, 3), (30, 60, 200), np.uint8)
    assert people._skin_ratio(skin) >= people.SKIN_MIN > people._skin_ratio(blue)
    p = tmp_path / "가게 내부.jpg"
    Image.new("RGB", (1200, 1600), (90, 90, 90)).save(p)
    monkeypatch.setattr(people, "_small_faces", lambda rgb: [{"box": [10, 10, 40, 40], "skin": 0.8}])
    r = people.check_image(str(p))
    assert r["status"] == "small_face" and not people.usable(r["status"]) and r["small_faces"]
    assert people.DETECTOR in people._key(str(p), "img")  # 검출기가 바뀌면 예전 ‘clear’ 캐시를 쓰지 않는다


@need_cv
def test_crowd_place_without_detection_needs_review(tmp_path, monkeypatch):
    p = tmp_path / "야시장 풍경.jpg"
    Image.new("RGB", (800, 1000), (90, 90, 90)).save(p)
    real = people._detect_gray
    monkeypatch.setattr(people, "_detect_gray", lambda g: dict(real(g), weak_person=True))
    assert people.check_image(str(p))["status"] == "crowd"


@need_cv
@pytest.mark.skipif(not (BKK / "3일차" / "아이콘시암 쑥시암 야시장 2.jpg").is_file(), reason="사용자 실자료 없음(이 PC에서만)")
def test_real_bangkok_crowd_photo_not_clear():
    """검수 지적 사진: 기존 검출(960px)로는 clear였던 인파 속 정면 얼굴 — 이제 자동 사용 불가."""
    for n in ("아이콘시암 쑥시암 야시장 2.jpg", "아이콘시암 쑥시암 야시장.jpg"):
        r = people.check_image(str(BKK / "3일차" / n))
        assert not people.usable(r["status"]), (n, r)


@need_cv
def test_dense_tiny_people_need_review_without_place_name(tmp_path, monkeypatch):
    """(실자료 재검증) 작은 인물이 많은 쇼핑몰 실내 — 얼굴·960px 사람 검출 0이어도 1600px 사람 신호가 여럿이면 ‘혼잡’(사용자 확인)."""
    p = tmp_path / "전망 3.jpg"  # 혼잡 장소 단어 없음
    Image.new("RGB", (1600, 1200), (90, 90, 90)).save(p)
    monkeypatch.setattr(people, "_hog_wide", lambda rgb: (3, people.CROWD_DENSE))
    r = people.check_image(str(p))
    assert r["status"] == "crowd" and r["wide_person_signals"] == people.CROWD_DENSE and not people.usable(r["status"])
    q = tmp_path / "백화점 실내.jpg"  # 실내 장소 이름 + 약한 신호 1개
    Image.new("RGB", (1600, 1200), (90, 90, 90)).save(q)
    monkeypatch.setattr(people, "_hog_wide", lambda rgb: (1, 0))
    assert people.crowd_hint(str(q)) and people.check_image(str(q))["status"] == "crowd"
    monkeypatch.setattr(people, "_hog_wide", lambda rgb: (0, 0))
    s = tmp_path / "음식 한상.jpg"
    Image.new("RGB", (1600, 1200), (90, 90, 90)).save(s)
    assert people.check_image(str(s))["status"] == "clear"


@need_cv
@pytest.mark.skipif(not (BKK / "3일차" / "아이콘시암 7층 실내 뷰 2_썸네일후보.jpg").is_file(), reason="사용자 실자료 없음(이 PC에서만)")
def test_real_bangkok_mall_crowd_not_clear():
    """v1.0.1 재렌더 확인 중 발견: 방콕 D03 아이콘시암 장면(약 13~15초)의 쇼핑몰 실내 사진 — 작은 인물이 많은데 이전 판정 clear."""
    r = people.check_image(str(BKK / "3일차" / "아이콘시암 7층 실내 뷰 2_썸네일후보.jpg"))
    assert not people.usable(r["status"]), r


@need_cv
@need_media
def test_video_segment_checked_with_hires(tmp_path, monkeypatch):
    v = tmp_path / "산책 영상.mp4"
    _video(v, 3)
    calls = []
    real = people._small_faces
    monkeypatch.setattr(people, "_small_faces", lambda rgb: calls.append(rgb.shape) or real(rgb))
    r = people.check_video(str(v), 0.5, 2.0)
    assert r["samples"] >= 9 and r["hires_samples"] >= 5 and max(calls)[0] == 1280  # 원본 해상도(1280)로 조각 검사
    assert r["status"] == "clear"


# ───────────────────────── BUG-02·03 장소 연결·영상 우선
@pytest.fixture(scope="module")
def place_job(tmp_path_factory):
    if not V5M.is_dir() or not ffmpeg_path():
        pytest.skip("담양 v5 자료 또는 ffmpeg 없음")
    before = tree_hash(V5M)
    tmp = tmp_path_factory.mktemp("v101")
    media = tmp / "사진"
    (media / "1일차").mkdir(parents=True)
    for n in ("담양갈비창고_썸네일후보.jpg", "낼름 수제 젤라또.jpg", "메타세쿼이아 가로수길_썸네일후보.jpg", "미각당 내부_썸네일후보.jpg"):
        shutil.copy2(V5M / n, media / "1일차" / n)
    _video(media / "1일차" / "내사랑 도마뱀.mp4", 6)           # 일차는 폴더로 확인, 장소는 파일 이름에 없음
    _video(media / "1일차" / "쇼츠사용용 사용금지.mp4", 6)       # 블로그 금지·쇼츠 사용 표시
    _video(media / "1일차" / "사용금지 원본.mp4", 6)            # 쇼츠 표시 없는 사용 금지 → 어디에도 자동 사용 안 함
    _video(media / "어디서찍었는지.mp4", 5)                      # 일차 미확인
    assert C.put("/api/settings", json={"araetoon_dir": str(ARAE)}).status_code == 200
    j = new_job("domestic_travel")
    jid = j["id"]
    ans = {"국내여행!D10": "담양", "국내여행!D13": "1일차: 담양갈비창고 > 메타세쿼이아 가로수길 > 낼름 수제 젤라또 > 미각당\n2일차: 죽녹원",
           "국내여행!D14": "메타세쿼이아 가로수길에서 도마뱀을 봤다. 낼름 수제 젤라또는 진짜 맛있었다! 미각당 분위기가 좋았어요."}
    assert C.put(f"/api/jobs/{jid}/answers", json={"answers": ans}).status_code == 200
    assert C.post(f"/api/jobs/{jid}/travel/media-dir", json={"path": str(media)}).status_code == 200
    assert C.post(f"/api/jobs/{jid}/travel/units", json={"groups": [[1]]}).status_code == 200
    yield {"jid": jid, "media": media}
    C.put("/api/settings", json={"araetoon_dir": ""})
    assert tree_hash(V5M) == before


def _by_name(items):
    return {m["name"]: m for m in items}


def test_use_rule_from_filename():
    assert tp.use_rule("쇼츠사용용 사용금지 3.mp4") == "shorts_only"
    assert tp.use_rule("사용 금지 쇼츠에서 사용.mp4") == "shorts_only" and tp.use_rule("사용금지 숏츠 사용.mp4") == "shorts_only"
    assert tp.use_rule("사용금지 원본.mp4") == "banned" and tp.use_rule("내사랑 도마뱀.mp4") == ""


def test_unplaced_video_never_auto_assigned_and_hints_only(place_job):
    jid = place_job["jid"]
    a = _by_name(C.get(f"/api/jobs/{jid}/travel/analyze").json()["media"])
    assert a["내사랑 도마뱀.mp4"]["day"] == 1 and a["내사랑 도마뱀.mp4"]["place"] is None
    assert a["쇼츠사용용 사용금지.mp4"]["use_rule"] == "shorts_only" and a["사용금지 원본.mp4"]["use_rule"] == "banned"
    assert a["담양갈비창고_썸네일후보.jpg"]["place_basis"] == "filename"
    d = C.post(f"/api/jobs/{jid}/travel/D01/auto", json={}).json()
    ids = _by_name(d["media"])
    scene_media = {s["media"] for s in d["plan"]["scenes"]}
    for n in ("내사랑 도마뱀.mp4", "쇼츠사용용 사용금지.mp4"):
        assert ids[n]["id"] not in scene_media  # 장소 미확인 영상은 장면에 자동 배정하지 않는다
    assert "사용금지 원본.mp4" not in ids  # 사용 금지(쇼츠 표시 없음)는 계획 자료에도 넣지 않는다
    mp = C.get(f"/api/jobs/{jid}/travel/media-places").json()
    row = _by_name(mp["items"])["내사랑 도마뱀.mp4"]
    assert row["needs_confirm"] and len(row["frames"]) == 4
    assert row["hints"] and row["hints"][0]["place"] == "메타세쿼이아 가로수길" and "도마뱀" in row["hints"][0]["evidence"][0]
    a2 = _by_name(C.get(f"/api/jobs/{jid}/travel/analyze").json()["media"])
    assert a2["내사랑 도마뱀.mp4"]["place"] is None  # 후보를 보여 줘도 배정은 그대로 없음
    assert C.get(f"/api/jobs/{jid}/travel/media-frame/{row['id']}?t={row['frames'][1]}").headers["content-type"] == "image/jpeg"


def test_manual_swap_blocked_until_user_confirms_then_video_first(place_job):
    jid = place_job["jid"]
    d = C.get(f"/api/jobs/{jid}/travel/D01/draft").json()
    ids = _by_name(d["media"])
    vid = ids["내사랑 도마뱀.mp4"]["id"]
    sc = next(s for s in d["plan"]["scenes"] if s["place"] == "D1P2")  # 메타세쿼이아 가로수길(사진)
    e = C.post(f"/api/jobs/{jid}/travel/D01/edit", json={"edits": [{"op": "scene", "id": sc["id"], "media": vid, "start": 0.5}]}).json()
    assert any(sc["id"] in p and "확인되지 않았습니다" in p for p in e["problems"]), e["problems"]
    r = C.post(f"/api/jobs/{jid}/travel/D01/render", json={})
    assert r.status_code in (400, 409, 422)  # 막는 문제가 있으면 렌더하지 않는다
    # 일차에 없는 장소·잘못된 일차는 거절
    assert C.post(f"/api/jobs/{jid}/travel/media-place", json={"media": vid, "day": 1, "place": "없는 장소"}).status_code == 400
    ok = C.post(f"/api/jobs/{jid}/travel/media-place", json={"media": vid, "day": 1, "place": "메타세쿼이아 가로수길"}).json()
    assert ok["record"]["by"] == "user" and "D01" in ok["drafts_updated"]
    d2 = C.get(f"/api/jobs/{jid}/travel/D01/draft").json()
    assert not any("확인되지 않았습니다" in p for p in d2["problems"]), d2["problems"]
    assert _by_name(d2["media"])["내사랑 도마뱀.mp4"]["place_basis"] == "user"
    # 다시 기본 구성: 사용자가 장소를 확인한 영상이 그 장소의 사진보다 먼저(실제 영상 우선)
    d3 = C.post(f"/api/jobs/{jid}/travel/D01/auto", json={}).json()
    sc3 = next(s for s in d3["plan"]["scenes"] if s["place"] == "D1P2")
    assert sc3["media"] == vid and d3["plan"]["usage_summary"]["video_sec"] > 0


def test_unknown_day_blocked_and_user_exclude(place_job):
    jid = place_job["jid"]
    d = C.get(f"/api/jobs/{jid}/travel/D01/draft").json()
    ids = _by_name(d["media"])
    unk = ids["어디서찍었는지.mp4"]
    assert unk["unassigned"]
    e = C.post(f"/api/jobs/{jid}/travel/D01/edit", json={"edits": [{"op": "highlight", "media": unk["id"], "start": 0}]}).json()
    assert any("어느 일차 자료인지" in p for p in e["problems"])
    ex = C.post(f"/api/jobs/{jid}/travel/media-place", json={"media": ids["쇼츠사용용 사용금지.mp4"]["id"], "exclude": True}).json()
    assert ex["record"]["exclude"]
    d2 = C.post(f"/api/jobs/{jid}/travel/D01/auto", json={}).json()
    assert "쇼츠사용용 사용금지.mp4" not in _by_name(d2["media"])  # 사용자가 ‘쓰지 않음’으로 확인한 자료는 다시 쓰지 않는다


def test_ai_edits_drop_unlinked_media_and_place_notes(place_job):
    from app.shortform.travel import flow as F
    from app import db
    jid = place_job["jid"]
    u = F.unit(jid, "D01")
    pl = u["plan"]
    sc = pl["scenes"][0]
    other = next(k for k, m in pl["media"].items() if m.get("unassigned"))
    edits, notes = F.ai_to_edits(pl, {"scenes": [{"id": sc["id"], "media": other, "lines": ["맛있었어요"]}]})
    assert all("media" not in e for e in edits if e.get("op") == "scene") and any("확인되지 않아" in n for n in notes)
    job = db.q1("SELECT * FROM jobs WHERE id=?", (jid,))
    req = F._ai_request(job, pl, "create")
    assert other not in req["media"]  # 일차 미확인 자료는 AI에게 보내지 않는다
    notes_by = req["place_notes"]
    gelato = next(p["id"] for p in pl["places"] if p["name"] == "낼름 수제 젤라또")
    assert notes_by[gelato] and "맛있었다" in notes_by[gelato][0]["text"] and len(notes_by[gelato]) <= 3
    assert all(len(x["text"]) <= 160 for v in notes_by.values() for x in v)


def test_travel_prompt_lets_codex_read_request_file():
    """실제 Codex 확인(2026-12-06): 지시문이 ‘명령 실행 금지’만 말해, 파일을 명령으로만 읽을 수 있는 Codex가 요청서를 못 읽고
    결과 없이 끝났다(no_output). 요청서 읽기·결과 저장은 허용하고, 그 밖의 명령·이미지 생성·인터넷만 금지해야 한다."""
    from app.shortform.travel import flow as F
    t = F.PROMPT_FILE.read_text(encoding="utf-8")
    assert "명령 실행을 하지 마세요" not in t
    assert "파일 읽기" in t and "채팅으로 자료를 달라고 하지 마세요" in t
    assert "그 밖의 명령 실행·이미지 생성" in t and "인터넷" in t


def test_ai_cannot_swap_video_scene_to_photo(monkeypatch):
    """실제 Codex 확인(2026-12-06): AI가 룸피니공원 도마뱀 영상 장면을 사진으로 바꿔 제안 → 실제 영상 우선(BUG-03)으로 받지 않음."""
    from app.shortform.travel import flow as F
    monkeypatch.setattr(F.P, "place_linked", lambda pl, mid, place: True)
    pl = {"hook": "", "scenes": [{"id": "S01", "media": "V1", "place": "A", "frames": 66}],
          "media": {"V1": {"kind": "video", "duration": 12.0, "name": "도마뱀.mp4"}, "P1": {"kind": "image", "name": "공원.jpg"},
                    "V2": {"kind": "video", "duration": 9.0, "name": "도마뱀2.mp4"}}}
    edits, notes = F.ai_to_edits(pl, {"scenes": [{"id": "S01", "media": "P1", "start": 8.4, "lines": ["도마뱀 친구들"]}]})
    sc = next(e for e in edits if e["op"] == "scene")
    assert "media" not in sc and sc["start"] == 8.4 and any("실제 영상 우선" in n for n in notes)
    edits, _ = F.ai_to_edits(pl, {"scenes": [{"id": "S01", "media": "V2", "start": 1.0}]})
    assert next(e for e in edits if e["op"] == "scene")["media"] == "V2"  # 같은 장소 다른 영상으로는 바꿀 수 있음
    assert "사진으로 바꾸지 않습니다" in F.PROMPT_FILE.read_text(encoding="utf-8")
