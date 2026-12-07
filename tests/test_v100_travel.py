"""v1.0.0 — 여행 쇼츠(국내·해외 공용): 분석 → 단위 확정 → 기본 구성 → 직접 수정 → 렌더·검수 → 부분 렌더 → 되돌리기 → AI(모의) → 복구.

실제 Codex 호출 없음(모의 Codex) · 실제 렌더(ffmpeg) · 아래툰 자산·담양 v5 사진은 읽기만(테스트 폴더에 복사해서 사용, 원본 해시 비교).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time as _time
from pathlib import Path

import pytest

from test_backend import C, FAKE_MODELS, MOCK, new_job, tree_hash  # noqa: F401
from app import codex_runner, db
from app.config import ffmpeg_path

ARAE = Path(os.environ.get("BLOGLAB_TEST_ARAETOON", r"C:\Projects\ARAETOON"))
V5 = ARAE / "Travel_Damyang_v5"
pytestmark = pytest.mark.skipif(not (V5 / "production" / "media").is_dir() or not ffmpeg_path(),
                                reason="담양 v5 자료 또는 ffmpeg 없음(여행 렌더 테스트 생략)")
ROUTE = ("1일차: 담양 산토리니펜션 > 메타프로방스 > 담양갈비창고 > 밤 산책 > 바베큐파티\n"
         "2일차: 메타세쿼이아 가로수길 > 옛날진미국수 > 낼름 수제 젤라또 > 죽녹원 > 미각당 > 딜라이트")


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _video(path: Path, seconds=6):
    subprocess.run([ffmpeg_path(), "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"testsrc2=s=720x1280:r=30:d={seconds}", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)


def _wait(jid, timeout=400):
    end = _time.time() + timeout
    while _time.time() < end:
        t = C.get(f"/api/jobs/{jid}/travel").json().get("task")
        if t and t["state"] != "running":
            return t
        _time.sleep(0.4)
    raise AssertionError("여행 작업이 끝나지 않음")


@pytest.fixture(scope="module")
def tv(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("travel")
    home = tmp / "codex_home"
    home.mkdir()
    (home / "models_cache.json").write_text(json.dumps(FAKE_MODELS), encoding="utf-8")
    (home / "config.toml").write_text('[windows]\nsandbox = "elevated"\n', encoding="utf-8")
    media = tmp / "담양 사진"
    media.mkdir()
    for f in (V5 / "production" / "media").iterdir():
        shutil.copy2(f, media / f.name)
    _video(media / "메타프로방스 산책 영상.mp4")
    mp = pytest.MonkeyPatch()
    for k, v in {"CODEX_HOME": str(home), "MOCK_CODEX_MODE": "ok", "MOCK_CODEX_AUTH": "chatgpt", "MOCK_STUDIO": "ok",
                 "BLOGLAB_SF_PRESET": "veryfast"}.items():
        mp.setenv(k, v)
    codex_runner._status_cache.clear()
    before = {"v5": tree_hash(V5), "index": tree_hash(ARAE / "03_캐릭터_검색시스템")}
    assert C.put("/api/settings", json={"codex_path": str(MOCK), "codex_model": "", "codex_effort": "", "araetoon_dir": str(ARAE)}).status_code == 200
    j = new_job("domestic_travel")
    jid = j["id"]
    C.patch(f"/api/jobs/{jid}", json={"title": "[테스트] 가을 담양 1박 2일"})
    assert C.put(f"/api/jobs/{jid}/answers", json={"answers": {"국내여행!D10": "담양", "국내여행!D13": ROUTE}}).status_code == 200
    assert C.post(f"/api/jobs/{jid}/travel/media-dir", json={"path": str(media)}).status_code == 200
    yield {"mp": mp, "tmp": tmp, "jid": jid, "media": media}
    for _ in range(100):
        if not codex_runner.is_running():
            break
        _time.sleep(0.2)
    C.put("/api/settings", json={"codex_path": "", "araetoon_dir": ""})
    codex_runner._status_cache.clear()
    mp.undo()
    assert tree_hash(V5) == before["v5"], "담양 v5 원본이 바뀌었습니다!"
    assert tree_hash(ARAE / "03_캐릭터_검색시스템") == before["index"], "아래툰 캐릭터 인덱스가 바뀌었습니다!"


def test_travel_only_for_travel_categories(tv):
    j = new_job("restaurant")
    r = C.get(f"/api/jobs/{j['id']}/travel")
    assert r.status_code == 400 and "여행" in r.json()["detail"]


def test_analyze_days_places_media(tv):
    a = C.get(f"/api/jobs/{tv['jid']}/travel/analyze").json()
    assert a["source"] == "질문지 동선" and [d["day"] for d in a["days"]] == [1, 2]
    assert [p["name"] for p in a["days"][0]["places"]][:3] == ["담양 산토리니펜션", "메타프로방스", "담양갈비창고"]
    by = {m["name"]: m for m in a["media"]}
    assert by["담양갈비창고_썸네일후보.jpg"]["day"] == 1 and by["죽녹원에서.jpg"]["day"] == 2
    assert by["메타프로방스 산책 영상.mp4"]["kind"] == "video" and by["메타프로방스 산책 영상.mp4"]["day"] == 1
    assert [u["unit_key"] for u in a["units"]] == ["D01", "D02"]


def test_units_confirm_and_overlap_rejected(tv):
    jid = tv["jid"]
    r = C.post(f"/api/jobs/{jid}/travel/units", json={"groups": [[1], [2]]})
    assert r.status_code == 200 and r.json()["created"] == ["D01", "D02"]
    assert C.post(f"/api/jobs/{jid}/travel/units", json={"groups": [[1, 2]]}).status_code == 409  # 겹치는 합치기 거절(기존 보존)
    assert C.post(f"/api/jobs/{jid}/travel/units", json={"groups": [[1, 3]]}).status_code == 400  # 인접하지 않은 일차
    assert C.post(f"/api/jobs/{jid}/travel/units", json={"groups": [[1], [2]]}).json()["created"] == []  # 다시 눌러도 그대로


def test_auto_draft_video_first_and_people(tv):
    jid = tv["jid"]
    d = C.post(f"/api/jobs/{jid}/travel/D01/auto", json={}).json()
    assert d["plan"]["day_label"] == "DAY 01" and d["plan"]["source"].startswith("auto")
    kinds = {m["id"]: m["kind"] for m in d["media"]}
    meta = next(s for s in d["plan"]["scenes"] if s["place"] == "D1P2")  # 메타프로방스: 실제 영상이 먼저
    assert kinds[meta["media"]] == "video"
    assert all(p["usable"] for p in d["people"].values()), d["people"]  # 자동 구성은 쓸 수 있는 자료만
    assert d["plan"]["ending"]["next_days"] == [2]  # 다음 날 예고
    assert 14 <= d["seconds"] <= 40
    d2 = C.post(f"/api/jobs/{jid}/travel/D02/auto", json={}).json()
    used = {s["media"] for s in d2["plan"]["scenes"]}
    names = {m["id"]: m["name"] for m in d2["media"]}
    # 자동 검출이 얼굴로 본 사진(실제로는 오검출 — 사용자 확인 필요)은 자동 구성에 쓰지 않는다
    assert "옛날진미국수 음식_썸네일후보.jpg" not in {names[u] for u in used}
    assert d2["plan"]["ending"]["next_days"] == [] and "블로그" in "".join(d2["plan"]["ending"]["lines"])


def test_direct_edits_zero_ai(tv):
    jid = tv["jid"]
    calls_before = len(db.q("SELECT id FROM shortform_log WHERE kind LIKE 'travel_ai%'"))
    d = C.get(f"/api/jobs/{jid}/travel/D01/draft").json()
    sid = d["plan"]["scenes"][0]["id"]
    r = C.post(f"/api/jobs/{jid}/travel/D01/edit", json={"edits": [{"op": "scene", "id": sid, "lines": ["숙소 테라스에서", "마을이 보였어요."]},
                                                               {"op": "title", "title": "가을 담양 1박 2일", "hook": "첫날은 어디까지 걸어갈까?"}]})
    assert r.status_code == 200, r.text
    x = r.json()
    assert x["plan"]["scenes"][0]["lines"] == ["숙소 테라스에서", "마을이 보였어요."] and x["plan"]["title"] == "가을 담양 1박 2일"
    # 장소 제외 → 코스·장면 다시 계산, 다시 포함 → 복원
    n_before = len(x["plan"]["scenes"])
    ex = C.post(f"/api/jobs/{jid}/travel/D01/edit", json={"edits": [{"op": "exclude", "id": "D1P4"}]}).json()
    assert all(s["place"] != "D1P4" for s in ex["plan"]["scenes"]) and len(ex["plan"]["scenes"]) < n_before
    back = C.post(f"/api/jobs/{jid}/travel/D01/edit", json={"edits": [{"op": "exclude", "id": "D1P4", "value": False}]}).json()
    assert any(s["place"] == "D1P4" for s in back["plan"]["scenes"])
    bad = C.post(f"/api/jobs/{jid}/travel/D01/edit", json={"edits": [{"op": "order", "ids": ["D1P1"]}]})
    assert bad.status_code == 400
    assert len(db.q("SELECT id FROM shortform_log WHERE kind LIKE 'travel_ai%'")) == calls_before  # AI 호출 없음


def test_render_verify_partial_restore(tv):
    jid = tv["jid"]
    r = C.post(f"/api/jobs/{jid}/travel/D01/render", json={})
    assert r.status_code == 200, r.text
    t = _wait(jid)
    assert t["state"] == "done", t
    st = C.get(f"/api/jobs/{jid}/travel").json()
    u1 = next(u for u in st["units"] if u["unit_key"] == "D01")
    v = u1["version"]
    assert u1["current_version"] == 1 and v["verification"]["pass"] and v["covers"] == ["B", "C", "recommended"]
    vd = Path(db.q1("SELECT dir FROM travel_versions WHERE version=1 AND unit_id=(SELECT id FROM travel_units WHERE job_id=? AND unit_key='D01')", (jid,))["dir"])
    assert vd.parts[-3:] == ("여행", "D01", "v001")
    man = json.loads((vd / "manifest.json").read_text(encoding="utf-8"))
    assert man["usage"]["sound"] == {"sfx": man["usage"]["sound"]["sfx"], "bgm": False, "tts": False, "narration": False, "source_audio": False}
    assert man["usage"]["video_frames"] > 0 and man["usage"]["photo_frames"] > 0  # 실제 영상 + 사진 혼합
    v1_hash = tree_hash(vd)
    # 한 장면만 고치면 그 조각만 새로 그린다
    d = C.get(f"/api/jobs/{jid}/travel/D01/draft").json()
    sid = d["plan"]["scenes"][1]["id"]
    C.post(f"/api/jobs/{jid}/travel/D01/edit", json={"edits": [{"op": "scene", "id": sid, "lines": ["숙소에서 메타프로방스까지", "걸어서 갔어요."]}]})
    C.post(f"/api/jobs/{jid}/travel/D01/render", json={})
    t = _wait(jid)
    assert t["state"] == "done", t
    v2 = db.q1("SELECT * FROM travel_versions WHERE version=2 AND unit_id=(SELECT id FROM travel_units WHERE job_id=? AND unit_key='D01')", (jid,))
    seg = db.jload(v2["verification"])["segments"]
    assert seg["rendered"] == [sid] and len(seg["reused"]) >= 3, seg
    assert v2["parent"] == 1 and any(c["target"] == f"scene:{sid}" for c in db.jload(v2["changes"]))
    assert tree_hash(vd) == v1_hash  # 이전 버전 폴더 그대로
    # 다른 일차(D02)는 결과도 초안도 그대로
    assert next(u for u in C.get(f"/api/jobs/{jid}/travel").json()["units"] if u["unit_key"] == "D02")["current_version"] is None
    # 되돌리기: 표시만 바꾸고 파일은 그대로
    r = C.post(f"/api/jobs/{jid}/travel/D01/restore/1")
    assert r.status_code == 200
    u1 = next(u for u in r.json()["units"] if u["unit_key"] == "D01")
    assert u1["current_version"] == 1 and Path(v2["dir"]).is_dir() and tree_hash(vd) == v1_hash
    cur = json.loads((vd.parent / "current.json").read_text(encoding="utf-8"))
    assert cur["version"] == 1
    # 썸네일 고르기·내려받기
    assert C.post(f"/api/jobs/{jid}/travel/D01/cover", json={"key": "B"}).status_code == 200
    assert C.post(f"/api/jobs/{jid}/travel/D01/cover", json={"key": "Z"}).status_code == 400
    z = C.get(f"/api/jobs/{jid}/travel/download", params={"unit": "D01", "what": "all"})
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    f = C.get(f"/api/jobs/{jid}/travel/D01/file", params={"path": "video.mp4"})
    assert f.status_code == 200 and len(f.content) > 10000
    assert C.get(f"/api/jobs/{jid}/travel/D01/file", params={"path": "../../x"}).status_code == 404


def test_render_blocked_by_people(tv):
    jid = tv["jid"]
    d = C.get(f"/api/jobs/{jid}/travel/D02/draft").json()
    names = {m["name"]: m["id"] for m in d["media"]}
    face = names["옛날진미국수 음식_썸네일후보.jpg"]
    sid = d["plan"]["scenes"][0]["id"]
    x = C.post(f"/api/jobs/{jid}/travel/D02/edit", json={"edits": [{"op": "scene", "id": sid, "media": face}]}).json()
    assert any("얼굴" in p for p in x["problems"])
    r = C.post(f"/api/jobs/{jid}/travel/D02/render", json={})
    assert r.status_code == 400 and r.json()["detail"]["problems"]
    # 사용자가 직접 보고 ‘얼굴 안 보임’ 확인 → 사용 가능(사용자 확인으로 기록)
    key = next(k for k, p in x["people"].items() if p["media"] == face)
    y = C.post(f"/api/jobs/{jid}/travel/D02/edit", json={"edits": [{"op": "people", "key": face, "value": "user_ok"}]}).json()
    assert not any("얼굴" in p for p in y["problems"]) and y["people"][key]["effective"] == "user_ok"


def test_ai_compose_and_revise_mock(tv):
    jid = tv["jid"]
    r = C.post(f"/api/jobs/{jid}/travel/D02/ai", json={})
    assert r.status_code == 200, r.text
    t = _wait(jid)
    assert t["state"] == "done", t
    d = C.get(f"/api/jobs/{jid}/travel/D02/draft").json()
    assert d["plan"]["source"].startswith("AI 자동 구성") and "들렀어요" in d["plan"]["scenes"][1]["lines"][0]
    assert next(u for u in C.get(f"/api/jobs/{jid}/travel").json()["units"] if u["unit_key"] == "D02")["current_version"] is None  # 렌더 전엔 버전 없음
    tv["mp"].setenv("MOCK_STUDIO", "bad")
    try:
        C.post(f"/api/jobs/{jid}/travel/D02/ai", json={"request": "첫 장면 대사만 더 짧게"})
        t = _wait(jid)
    finally:
        tv["mp"].setenv("MOCK_STUDIO", "ok")
    assert t["state"] == "done", t
    d2 = C.get(f"/api/jobs/{jid}/travel/D02/draft").json()
    assert d2["plan"]["scenes"][0]["lines"] == ["요청대로 바꾼 대사예요."]
    assert len(d2["plan"]["scenes"]) == len(d["plan"]["scenes"])  # 허용하지 않은 op(장면 삭제)는 버림
    assert any("허용하지 않는" in n for n in d2["plan"]["ai_notes"])
    rec = codex_runner._runs.get(-jid)
    assert rec and "API" not in json.dumps(rec.get("env_flags", {}))


def test_startup_marks_interrupted(tv):
    from app.shortform.travel import flow as F
    jid = tv["jid"]
    u = F.unit(jid, "D02")
    F._save_unit(u["id"], state="running", last_task={"id": "x", "state": "running"})
    assert f"{jid}:D02" in F.startup()
    u = F.unit(jid, "D02")
    assert u["state"] == "failed" and "중단" in u["last_task"]["message"] and u["plan"]  # 초안 보존


def test_route_layouts_1_to_9_and_long_names():
    from app.shortform.travel import route
    from app.shortform import assets
    if not assets.root(required=False):
        pytest.skip("아래툰 경로 없음")
    rows = {n: route.rows_for(n) for n in range(1, 10)}
    assert rows == {1: 1, 2: 1, 3: 1, 4: 2, 5: 2, 6: 2, 7: 3, 8: 3, 9: 3}
    for n in range(1, 10):
        nodes, segs = route.geometry(n)
        assert len(nodes) == n and len(segs) == n - 1
        if n >= 4:  # U자: 둘째 줄은 오른쪽에서 왼쪽으로
            assert nodes[3][0] >= nodes[-1][0] or n == 4
    with pytest.raises(route.RouteError):
        route.rows_for(10)
    assert route.label_problems(["아주아주아주아주긴장소이름입니다정말로깁니다", "죽녹원"])


def test_people_override_import_is_user_review():
    """담양 v5 사용자 확인 목록은 SHA-256이 같을 때만 ‘사용자 확인’으로 들어오고, 자동 검출 결과로 기록하지 않는다."""
    from app.shortform.travel import plan as P
    d = json.loads((V5 / "production" / "day2.json").read_text(encoding="utf-8"))
    pl = P.from_v5(d, str(V5 / "production" / "media"))
    assert pl["people_override"] and set(pl["people_override"].values()) == {"user_ok"}
    assert all("자동 검출 결과 아님" in n for n in pl["people_note"].values())


def test_overseas_day_route_parse_and_match():
    """해외여행 일차 시트 동선(‘숙소 → A → 택시이동 → B’)과 국내 질문지 동선이 같은 규칙으로 정리된다."""
    from app.shortform.travel import plan as tp
    assert tp.parse_day_route("숙소 → 라이엑룰누들 → 택시이동 → 보트운하투어 → 보트운하투어 → 숙소복귀") == ["라이엑룰누들", "보트운하투어"]
    assert tp.parse_day_route("서쪽숙소 > 간단한아침 > 짜뚜짝 / > 저녁 > 아이콘시암 > 취침") == ["짜뚜짝", "아이콘시암"]
    # 파일 이름과 장소 맞추기: 포함(토큰) 우선, 아니면 두 글자 겹침
    assert tp.match_score({"name": "보트운하투어", "short": tp.short_name("보트운하투어")}, tp.norm("보트투어중_썸네일후보"))[0] > 0
    assert tp.match_score({"name": "왕궁관람", "short": tp.short_name("왕궁관람")}, tp.norm("왕궁 안쪽 3"))[0] > 0
    assert tp.match_score({"name": "룸피니공원", "short": tp.short_name("룸피니공원")}, tp.norm("송왓 거리 뷰"))[0] == 0


def test_place_lines_no_leading_particle_and_no_memo():
    from app.shortform.travel.plan import place_lines
    assert place_lines("라이엑룰누들") == ["라이엑룰누들에 다녀왔어요."]
    assert place_lines("앤트러사이트 제주한림점(현재폐업)") == ["앤트러사이트 제주한림점에", "다녀왔어요."]
    assert place_lines("The Sixth 6th") == ["The Sixth 6th에", "다녀왔어요."]
    for n in ("아주아주긴장소이름이라서한줄에안들어가는곳", "더제이드호텔(북쪽숙소)"):
        ls = place_lines(n)
        assert all(not x.startswith(("에 ", "에")) or x.startswith("에이") for x in ls[1:])
        assert "(" not in "".join(ls)


def test_unassigned_media_pool_only_and_warned(tv):
    """일차를 알 수 없는 자료는 자동 구성에 쓰지 않고 교체 후보로만 — 직접 넣으면 ‘일차 확인’(일차 혼합 금지).
    v1.0.1(검수 BUG-02): 경고만 하던 것을 렌더를 막는 문제로 강화 — 일차·장소를 사용자가 확인하기 전에는 쓰지 않는다."""
    media = tv["tmp"] / "미배정 시험"
    media.mkdir()
    for n in ("담양갈비창고_썸네일후보.jpg", "죽녹원에서.jpg"):
        shutil.copy2(tv["media"] / n, media / n)
    _video(media / "어디서찍었는지모름.mp4", seconds=5)
    j = new_job("domestic_travel")
    jid = j["id"]
    assert C.put(f"/api/jobs/{jid}/answers", json={"answers": {"국내여행!D10": "담양", "국내여행!D13": ROUTE}}).status_code == 200
    assert C.post(f"/api/jobs/{jid}/travel/media-dir", json={"path": str(media)}).status_code == 200
    a = C.get(f"/api/jobs/{jid}/travel/analyze").json()
    unk = next(m for m in a["media"] if m["name"] == "어디서찍었는지모름.mp4")
    assert unk["day"] is None
    assert C.post(f"/api/jobs/{jid}/travel/units", json={"groups": [[1], [2]]}).status_code == 200
    d = C.post(f"/api/jobs/{jid}/travel/D01/auto", json={}).json()
    pool = [m for m in d["media"] if m.get("unassigned")]
    assert [m["name"] for m in pool] == ["어디서찍었는지모름.mp4"]
    assert pool[0]["id"] not in {s["media"] for s in d["plan"]["scenes"]} and d["plan"]["highlight"]["media"] != pool[0]["id"]
    sid = d["plan"]["scenes"][0]["id"]
    e = C.post(f"/api/jobs/{jid}/travel/D01/edit", json={"edits": [{"op": "scene", "id": sid, "media": pool[0]["id"], "start": 0.5}]}).json()
    assert any("어느 일차 자료인지" in w for w in e["problems"]), e["problems"]  # v1.0.1: 경고 → 막는 문제(BUG-02)
    assert any("확인되지 않았습니다" in w and sid in w for w in e["problems"]), e["problems"]  # 장소 연결도 미확인


def test_people_name_hint_needs_user_review(tmp_path):
    """자동 검출이 놓친 실루엣 사례 대응: 파일 이름에 인물 단서가 있으면 ‘clear’여도 사용자 확인 필요(자동 구성 제외)."""
    from PIL import Image
    from app.shortform.travel import people
    if not people.available():
        pytest.skip("OpenCV 없음")
    p = tmp_path / "아르떼뮤지엄 제주에서의 나 3.jpg"
    Image.new("RGB", (400, 700), (30, 40, 60)).save(p)
    q = tmp_path / "바나나 우유.jpg"
    Image.new("RGB", (400, 700), (30, 40, 60)).save(q)
    r = people.check_image(str(p))
    assert r["status"] == "name_review" and not people.usable(r["status"])
    assert people.usable(people.effective(r["status"], "user_ok"))  # 사용자가 보고 확인하면 사용 가능
    assert people.check_image(str(q))["status"] == "clear"


def test_region_word_is_not_place_evidence():
    """실자료 검증 사례: ‘제주도 가는 비행기.jpg’가 지역 단어 ‘제주’만으로 ‘아르떼뮤지엄 제주’에 붙지 않는다."""
    from app.shortform.travel import plan as tp
    sk = tp.region_words("제주도 북서쪽")
    assert {"제주도", "제주"} <= sk
    place = {"name": "아르떼뮤지엄 제주", "short": tp.short_name("아르떼뮤지엄 제주", "제주도 북서쪽")}
    assert tp.match_score(place, tp.norm("제주도 가는 비행기"), sk)[0] == 0
    assert tp.match_score(place, tp.norm("아르떼뮤지엄 제주에서의 나 3"), sk)[0] > 0
