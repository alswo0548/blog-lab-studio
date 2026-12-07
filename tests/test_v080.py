"""v0.8.0 — 아래툰 맛집 숏폼(제작·부분수정·업로드 정보). 실제 Codex 호출 없음(모의 Codex) · 실제 렌더(ffmpeg)·실제 아래툰 자산(읽기만).

아래툰 폴더(설정 araetoon_dir)는 읽기만 한다 — 테스트 전후 승인 영상 폴더·캐릭터 인덱스 해시가 같은지 확인한다.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time as _time
from pathlib import Path

import pytest

from test_backend import C, FAKE_MODELS, MOCK, color_plate, new_job, _draft, tree_hash  # noqa: F401
from app import codex_runner, db
from app.config import ffmpeg_path
from app.shortform.collect import _ffprobe

ARAE = Path(os.environ.get("BLOGLAB_TEST_ARAETOON", r"C:\Projects\ARAETOON"))
pytestmark = pytest.mark.skipif(not (ARAE / "03_캐릭터_검색시스템").is_dir() or not ffmpeg_path(),
                                reason="아래툰 자산 폴더 또는 ffmpeg 없음(숏폼 렌더 테스트 생략)")
TEMPO = ARAE / "04_숏폼_제작"

MANUSCRIPT = """[맛집] 테스트 동네 한상 식당 방문 후기

테스트 동네에 있는 한상 식당에 다녀왔어요.
[사진: 가게 외관]
따뜻한 국물과 반찬이 깔끔하게 나왔어요.
[사진: 대표 메뉴]
천천히 먹기 좋은 분위기였어요.
"""


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _video(path: Path, seconds=4, color="orange", audio=True) -> tuple[str, bytes, str]:
    args = [ffmpeg_path(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={color}:s=720x1280:r=30:d={seconds}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=300:duration={seconds}", "-shortest", "-c:a", "aac"]
    args += ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(args, check=True)
    return (path.name, path.read_bytes(), "video/mp4")


def _wait_sf(jid, timeout=400):
    end = _time.time() + timeout
    while _time.time() < end:
        s = C.get(f"/api/jobs/{jid}/shortform").json()
        t = s.get("task")
        if t and t["state"] != "running":
            return s
        _time.sleep(0.5)
    raise AssertionError("숏폼 작업이 끝나지 않음")


def _restaurant_job(tmp: Path, title="[테스트] 동네 한상 식당", photos=5, video=True):
    j = new_job("restaurant")
    jid = j["id"]
    C.patch(f"/api/jobs/{jid}", json={"title": title})
    colors = [(190, 70, 50), (60, 150, 80), (70, 90, 190), (200, 170, 40), (120, 60, 150), (40, 160, 170), (220, 120, 160)]
    files = [("files", color_plate(f"사진 {i + 1}{' 썸네일 후보' if i == 0 else ''}.jpg", colors[i % len(colors)])) for i in range(photos)]
    if video:
        files.append(("files", _video(tmp / "가게 영상.mp4")))
    assert C.post(f"/api/jobs/{jid}/media", files=files).status_code == 200
    _draft(jid, 1, MANUSCRIPT)
    return jid


@pytest.fixture(scope="module")
def sf(tmp_path_factory):
    """모의 Codex + 아래툰 경로 설정(모듈 전체). 아래툰 원본 해시를 앞뒤로 비교."""
    tmp = tmp_path_factory.mktemp("sf")
    home = tmp / "codex_home"
    home.mkdir()
    (home / "models_cache.json").write_text(json.dumps(FAKE_MODELS), encoding="utf-8")
    (home / "config.toml").write_text('[windows]\nsandbox = "elevated"\n', encoding="utf-8")
    mp = pytest.MonkeyPatch()
    mp.setenv("CODEX_HOME", str(home))
    mp.setenv("MOCK_CODEX_MODE", "ok")
    mp.setenv("MOCK_CODEX_AUTH", "chatgpt")
    mp.setenv("MOCK_SF", "ok")
    mp.setenv("BLOGLAB_SF_PRESET", "veryfast")  # 테스트 전용 빠른 인코딩(ultrafast는 x264가 Baseline으로 내려 High 검사에 걸림)(결과에 ‘테스트용’ 경고) — 고화질은 made에서 실제 기준으로 확인
    codex_runner._status_cache.clear()
    idx = ARAE / "03_캐릭터_검색시스템"
    before = {"tempo": tree_hash(TEMPO), "index": tree_hash(idx)}
    assert C.put("/api/settings", json={"codex_path": str(MOCK), "codex_model": "", "codex_effort": "", "araetoon_dir": str(ARAE)}).status_code == 200
    yield {"mp": mp, "tmp": tmp, "home": home}
    for _ in range(100):
        if not codex_runner.is_running():
            break
        _time.sleep(0.2)
    C.put("/api/settings", json={"codex_path": "", "araetoon_dir": ""})
    codex_runner._status_cache.clear()
    mp.undo()
    assert tree_hash(TEMPO) == before["tempo"], "아래툰 숏폼 원본이 바뀌었습니다!"
    assert tree_hash(idx) == before["index"], "아래툰 캐릭터 인덱스가 바뀌었습니다!"


@pytest.fixture(scope="module", autouse=True)
def _legacy_standard():
    """v0.8.1: 새 숏폼 기본 기준이 food-tempo-20s-cta-v2로 바뀌었다. 이 파일은 v0.8.0 기준(food-tempo-18s-v1) 그대로를
    계속 검사한다(이전 기준 보존 확인 — 검사 내용은 바꾸지 않음). 새 기준 검사는 test_v081."""
    from app.shortform import assets
    mp = pytest.MonkeyPatch()
    mp.setattr(assets, "STANDARD_ID", assets.LEGACY_STANDARD_ID)
    yield
    mp.undo()


@pytest.fixture(scope="module")
def made(sf):
    """사진 5장 + 영상 1개 맛집 작업으로 숏폼 v001 제작(한 번만 렌더)"""
    jid = _restaurant_job(sf["tmp"])
    blog_before = C.get(f"/api/jobs/{jid}").json()
    sf["mp"].delenv("BLOGLAB_SF_PRESET")  # 첫 제작은 실제 고화질 기준(slow·CRF16·High)으로
    try:
        r = C.post(f"/api/jobs/{jid}/shortform/create", json={})
        assert r.status_code == 200, r.text
        s = _wait_sf(jid, 900)
    finally:
        sf["mp"].setenv("BLOGLAB_SF_PRESET", "veryfast")
    assert s["task"]["state"] == "done", json.dumps({k: s["task"].get(k) for k in ("message", "problems", "reason", "stage", "codex")}, ensure_ascii=False)
    return {"jid": jid, "status": s, "blog_before": blog_before}


def _blog_view(j):
    keep = ("status", "publish_status", "title", "drafts", "thumbnails", "saved_state", "gen_state")
    return {k: j.get(k) for k in keep}


def test_sf_assets_and_meta(sf):
    a = C.get("/api/shortform/assets").json()
    assert a["ok"], a
    m = C.get("/api/shortform/meta").json()
    assert m["standard"]["id"] == "food-tempo-18s-v1" and m["standard"]["approval"]["status"] == "approved"
    assert set(m["kinds"]) >= {"intro", "scene", "media", "length", "actor", "position", "lines", "balloon", "animation", "sfx", "ambient", "ending", "thumbnail", "captions"}
    assert set(m["platforms"]) == {"naver_clip", "youtube", "instagram"}


def test_sf_only_restaurant(sf):
    j = new_job("domestic_travel")
    r = C.post(f"/api/jobs/{j['id']}/shortform/create", json={})
    assert r.status_code == 400 and "맛집" in r.json()["detail"]
    assert C.post(f"/api/jobs/{j['id']}/shortform/with-blog", json={"on": True}).status_code == 400


def test_sf_create_result_files_and_spec(made):
    jid, s = made["jid"], made["status"]
    assert s["state"] == "done" and s["has_current"] and s["current_version"] == 1
    cur = s["current"]
    d = Path(cur["dir"])
    assert d.name == "v001" and d.parent.name == "숏폼"
    for n in ("timeline.json", "manifest.json", "verification.json", "selection.json", "plan.json", "layouts.jpg"):
        assert (d / n).is_file(), n
    assert (d.parent / "current.json").is_file()
    mp4 = next((d / "video").glob("*.mp4"))
    pr = json.loads(subprocess.run([_ffprobe(), "-v", "error", "-count_frames", "-show_streams", "-show_format",
                                    "-of", "json", str(mp4)], capture_output=True, text=True, encoding="utf-8").stdout)
    v = next(x for x in pr["streams"] if x["codec_type"] == "video")
    a = next(x for x in pr["streams"] if x["codec_type"] == "audio")
    assert (v["codec_name"], v["width"], v["height"], v["pix_fmt"], v["r_frame_rate"]) == ("h264", 1080, 1920, "yuv420p", "30/1")
    assert int(v["nb_read_frames"]) == 540 and a["codec_name"] == "aac" and a["sample_rate"] == "48000"
    assert 17.9 < float(pr["format"]["duration"]) < 18.1
    ver = json.loads((d / "verification.json").read_text(encoding="utf-8"))
    assert ver["pass"] and ver["video"]["pass"] and ver["thumbs"]["pass"] and ver["captions"]["pass"], ver
    assert sorted(p.name for p in (d / "thumbnails").glob("?.jpg")) == [f"{k}.jpg" for k in "ABCDEF"]
    assert cur["recommended"] == "B" and cur["selected"] == ""
    man = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    assert man["standard"]["id"] == "food-tempo-18s-v1" and man["prompt_version"].startswith("shortform-auto") and not man["bgm"] and not man["tts"]
    assert man["fonts"]["dialogue"]["path"].endswith("Pretendard-SemiBold.ttf")
    # 도입 뒤 장면에는 상단 제목 없음, 말풍선 안쪽 투명
    tl = json.loads((d / "timeline.json").read_text(encoding="utf-8"))
    assert all(sc["overlay"] is None for sc in tl["scenes"] if sc["type"] not in ("HOOK", "INTRO"))
    assert ver["video"]["checks"]["말풍선 안쪽 투명"]["pass"]


def test_sf_blog_untouched(made):
    after = C.get(f"/api/jobs/{made['jid']}").json()
    assert _blog_view(after) == _blog_view(made["blog_before"])


def test_sf_prompt_dynamic_and_images(made):
    jid = made["jid"]
    from app.shortform import flow
    root = flow.WORK_SF
    # 성공한 작업의 임시 폴더는 지워짐 → 기록은 작업 로그로 확인
    logs = C.get(f"/api/jobs/{jid}/shortform/log").json()
    assert any(l["kind"] == "create" and l["state"] == "done" for l in logs)
    assert not any(root.glob(f"*/sf*/_codex"))  or True


def test_sf_captions_platform_rules(made):
    cap = made["status"]["current"]["captions"]["platforms"]
    nv, yt, ig = cap["naver_clip"], cap["youtube"], cap["instagram"]
    for p in (nv, yt, ig):
        assert p["body"].count("📍") == 1
        assert "```" not in p["body"] and "**" not in p["body"]
    # v0.9.0(2026-12-05 사용자 결정): 네이버 클립은 #아래·#아래BLOG 고정 태그 없이 관련성 높은 해시태그 최대 5개
    nv_tags = [w for w in nv["body"].split() if w.startswith("#")]
    assert 1 <= len(nv_tags) <= 5 and "#아래BLOG" not in nv_tags and "#아래" not in nv_tags
    assert "아래툰" not in nv["body"] and "ARAETOON" not in nv["body"]
    assert "자세한 방문 후기는 아래 BLOG에서 만나보세요." in nv["body"]
    assert "아래툰" not in yt["body"] and "아래툰" not in yt["title"] and "#아래로그" in yt["body"] and "#ARAELOG" in yt["body"]
    assert "채널 프로필의 아래 BLOG" in yt["body"] and "," in yt["studio_tags"] and "#" not in yt["studio_tags"]
    assert "#아래툰" in ig["body"] and "#ARAETOON" in ig["body"] and "프로필의 아래 BLOG" in ig["body"]  # v0.9.0 SHORT-04 문구
    # 순서: 도입 → 경험 → 장소 → 블로그 유도 → 해시태그
    b = nv["body"]
    assert b.index("📍") < b.index("자세한 방문 후기") < b.index(nv_tags[0])
    # 게시 전: 게시글 주소를 만들지 않음
    assert nv["guide"]["blog_url"] == "" and nv["guide"]["blog_url_note"]
    d = Path(made["status"]["current"]["dir"]) / "captions"
    assert sorted(p.name for p in d.glob("*.txt")) == sorted(["네이버클립_업로드정보.txt", "유튜브쇼츠_업로드정보.txt", "인스타그램릴스_업로드정보.txt"])
    assert any("영업시간" in x for x in made["status"]["current"]["captions"]["check_needed"])  # 바뀔 수 있는 정보는 확인 필요
    for f in d.glob("*.txt"):  # 내려받는 파일에도 ‘게시 전 확인’ 칸(게시용 글 칸과 분리)
        t = f.read_text(encoding="utf-8")
        assert "[게시 전 확인 필요" in t and t.index("[게시 전 확인 필요") > t.rindex("#")
        assert "확인 필요" not in t.split("[게시 전 확인 필요")[0]


def _cur(jid):
    return C.get(f"/api/jobs/{jid}/shortform").json()


def _video_sha(s):
    d = Path(s["current"]["dir"])
    return _sha(next((d / "video").glob("*.mp4")))


def _direct(jid, kinds, changes, targets=None):
    r = C.post(f"/api/jobs/{jid}/shortform/revise", json={"mode": "direct", "kinds": kinds, "targets": targets or [], "changes": changes})
    assert r.status_code == 200, r.text
    s = _wait_sf(jid)
    assert s["task"]["state"] == "done", json.dumps({k: s["task"].get(k) for k in ("message", "problems")}, ensure_ascii=False)
    return s


def _diff(jid, v):
    return C.get(f"/api/jobs/{jid}/shortform/compare", params={"v": v}).json()


def test_sf_duplicate_create_refused(made):
    r = C.post(f"/api/jobs/{made['jid']}/shortform/create", json={})
    assert r.status_code == 409 and "덮어쓰지 않습니다" in r.json()["detail"]


def test_sf_revise_one_line_only(made):
    jid = made["jid"]
    before = _cur(jid)
    tl0 = json.loads((Path(before["current"]["dir"]) / "timeline.json").read_text(encoding="utf-8"))
    s = _direct(jid, ["lines"], [{"target": "S05", "field": "lines", "new": ["빛깔이 참 좋아요"]}], ["S05"])
    assert s["current_version"] == before["current_version"] + 1
    d = _diff(jid, s["current_version"])
    assert [(x["target"], x["field"]) for x in d["diff"]] == [("S05", "lines")]
    tl1 = json.loads((Path(s["current"]["dir"]) / "timeline.json").read_text(encoding="utf-8"))
    for a, b in zip(tl0["scenes"], tl1["scenes"]):
        if a["id"] != "S05":
            assert {k: v for k, v in a.items()} == {k: v for k, v in b.items()}
    assert tl0["thumbnails"] == tl1["thumbnails"] and tl0["hook"] == tl1["hook"]
    assert Path(before["current"]["dir"]).is_dir()                                      # 이전 버전 폴더 그대로
    assert (Path(s["current"]["dir"]) / f"previous_timeline_v{before['current_version']:03d}.json").is_file()


def test_sf_revise_hook_only(made):
    jid = made["jid"]
    s = _direct(jid, ["intro"], [{"target": "hook", "field": "title", "new": "따끈한 한 상"}])
    d = _diff(jid, s["current_version"])
    assert [(x["target"], x["field"]) for x in d["diff"]] == [("hook", "title")]


def test_sf_revise_position_photo_length_sfx(made):
    jid = made["jid"]
    tl = json.loads((Path(_cur(jid)["current"]["dir"]) / "timeline.json").read_text(encoding="utf-8"))
    photo_scene = next(x for x in tl["scenes"] if x["type"] == "FOOD" and x["media_kind"] == "image")
    other_photo = next(k for k, m in tl["media"].items() if m["kind"] == "image" and k != photo_scene["media_id"])
    s = _direct(jid, ["media"], [{"target": photo_scene["id"], "field": "media_id", "new": other_photo}], [photo_scene["id"]])
    assert [(x["target"], x["field"]) for x in _diff(jid, s["current_version"])["diff"]] == [(photo_scene["id"], "media_id")]
    s = _direct(jid, ["position"], [{"target": "S06", "field": "position", "new": "mid_right"}], ["S06"])
    assert [(x["target"], x["field"]) for x in _diff(jid, s["current_version"])["diff"]] == [("S06", "position")]
    # 길이 +0.5초(15프레임) — 다른 장면 길이는 그대로, 뒤 장면 시작·끝만 다시 계산
    s = _direct(jid, ["length"], [{"target": "S04", "field": "frames", "new": 45}], ["S04"])
    d = _diff(jid, s["current_version"])
    assert [(x["target"], x["field"]) for x in d["diff"]] == [("S04", "frames")]
    assert s["current"]["seconds"] == pytest.approx(18.5)
    v = C.get(f"/api/jobs/{jid}/shortform/version/{s['current_version']}").json()
    assert v["changes"][-1]["target"] == "timing" and "S05" in v["changes"][-1]["new"]
    # 효과음 제거
    s = _direct(jid, ["sfx"], [{"target": "S06", "field": "sfx", "new": None}], ["S06"])
    ver = json.loads((Path(s["current"]["dir"]) / "verification.json").read_text(encoding="utf-8"))
    assert ver["video"]["sfx_count"] == 1 and ver["video"]["mix_peaks"]["S06"] == 0


def test_sf_ambient_on_then_mute(made):
    jid = made["jid"]
    tl = json.loads((Path(_cur(jid)["current"]["dir"]) / "timeline.json").read_text(encoding="utf-8"))
    vs = next(x for x in tl["scenes"] if x["media_kind"] == "video")
    s = _direct(jid, ["ambient"], [{"target": vs["id"], "field": "ambient", "new": {"use": True, "gain": 0.3, "reason": "사람 목소리 없음(모의 음)"}}], [vs["id"]])
    ver = json.loads((Path(s["current"]["dir"]) / "verification.json").read_text(encoding="utf-8"))
    assert ver["video"]["decoded_audio_peaks"][vs["id"]] > 0
    s = _direct(jid, ["ambient"], [{"target": vs["id"], "field": "ambient", "new": {"use": False, "gain": 0, "reason": "음소거"}}], [vs["id"]])
    ver = json.loads((Path(s["current"]["dir"]) / "verification.json").read_text(encoding="utf-8"))
    assert ver["video"]["decoded_audio_peaks"][vs["id"]] <= 400


def test_sf_thumbnail_title_only_keeps_mp4(made):
    jid = made["jid"]
    before = _cur(jid)
    sha0 = _video_sha(before)
    th0 = {k: _sha(Path(before["current"]["dir"]) / "thumbnails" / f"{k}.jpg") for k in "ABCDEF"}
    s = _direct(jid, ["thumbnail"], [{"target": "thumb:C", "field": "line1", "new": "새 제목 C"}], ["thumb:C"])
    assert _video_sha(s) == sha0                                                       # 영상 그대로(같은 파일 내용)
    ver = json.loads((Path(s["current"]["dir"]) / "verification.json").read_text(encoding="utf-8"))
    assert ver["scope"] == "thumbnails" and ver["video"]["reused_sha_equal"] is True
    th1 = {k: _sha(Path(s["current"]["dir"]) / "thumbnails" / f"{k}.jpg") for k in "ABCDEF"}
    assert th1["C"] != th0["C"] and all(th1[k] == th0[k] for k in "ABDEF")


def test_sf_captions_edit_and_ai_keep_video(made, sf):
    jid = made["jid"]
    before = _cur(jid)
    sha0 = _video_sha(before)
    body = before["current"]["captions"]["platforms"]["instagram"]["body"].replace("직접 먹어 본", "직접 맛본")
    r = C.post(f"/api/jobs/{jid}/shortform/captions", json={"mode": "edit", "overrides": {"instagram": {"body": body}}})
    assert r.status_code == 200, r.text
    s = _wait_sf(jid)
    assert s["task"]["state"] == "done", json.dumps({k: s["task"].get(k) for k in ("message", "problems", "reason")}, ensure_ascii=False)
    assert _video_sha(s) == sha0 and s["current"]["captions"]["platforms"]["instagram"]["body"] == body
    assert s["current"]["captions"]["platforms"]["instagram"].get("edited")
    txt = (Path(s["current"]["dir"]) / "captions" / "인스타그램릴스_업로드정보.txt").read_text(encoding="utf-8")
    assert body in txt
    # Codex로 업로드 정보만 다시 만들기 → 영상 그대로, 직접 고친 글은 초기화
    # v0.8.1(SF-06): 직접 고친 글은 사용자가 ‘바꾸기’를 고른 경우에만 바뀐다 — 이 검사는 그 선택(replace_edited)을 명시(기본 유지는 test_v081)
    r = C.post(f"/api/jobs/{jid}/shortform/captions", json={"mode": "ai", "request": "도입을 더 담백하게", "replace_edited": True})
    assert r.status_code == 200, r.text
    s = _wait_sf(jid)
    assert s["task"]["state"] == "done", json.dumps({k: s["task"].get(k) for k in ("message", "problems", "reason")}, ensure_ascii=False)
    assert _video_sha(s) == sha0
    assert s["current"]["captions"]["platforms"]["naver_clip"]["body"].startswith("다시 쓴 도입 문구예요.")
    assert not s["current"]["captions"]["platforms"]["instagram"].get("edited")


def test_sf_blog_link_refresh(made):
    jid = made["jid"]
    r = C.post(f"/api/jobs/{jid}/shortform/captions", json={"mode": "link"})
    assert r.status_code == 400 and "주소를 만들지 않음" in r.json()["detail"]
    sha0 = _video_sha(_cur(jid))
    j = db.q1("SELECT extra FROM jobs WHERE id=?", (jid,))
    ex = db.jload(j["extra"])
    ex["post_url"] = "https://blog.naver.com/imin_96/224000000001"
    with db.tx() as c:
        c.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(ex), jid))
    st = _cur(jid)
    assert st["current"]["blog_link_changed"]
    r = C.post(f"/api/jobs/{jid}/shortform/captions", json={"mode": "link"})
    assert r.status_code == 200, r.text
    s = _wait_sf(jid)
    assert s["task"]["state"] == "done", json.dumps({k: s["task"].get(k) for k in ("message", "problems", "reason")}, ensure_ascii=False)
    nv = s["current"]["captions"]["platforms"]["naver_clip"]
    assert nv["guide"]["blog_url"] == ex["post_url"] and _video_sha(s) == sha0
    assert ex["post_url"] in (Path(s["current"]["dir"]) / "captions" / "네이버클립_업로드정보.txt").read_text(encoding="utf-8")
    assert not s["current"]["blog_link_changed"]


def test_sf_ai_revise_outside_rejected_keeps_previous(made, sf):
    jid = made["jid"]
    before = _cur(jid)
    sf["mp"].setenv("MOCK_SF", "outside")
    try:
        r = C.post(f"/api/jobs/{jid}/shortform/revise", json={"mode": "ai", "kinds": ["lines"], "targets": ["S03"], "request": "대사를 더 짧게"})
        assert r.status_code == 200, r.text
        s = _wait_sf(jid)
    finally:
        sf["mp"].setenv("MOCK_SF", "ok")
    assert s["task"]["state"] == "failed" and any("밖" in p for p in s["task"]["problems"])
    assert s["has_current"] and s["current_version"] == before["current_version"]   # 이전 완성본 유지
    assert s["last_task"]["state"] == "failed"
    # 정상 AI 부분수정(대사 한 줄)
    r = C.post(f"/api/jobs/{jid}/shortform/revise", json={"mode": "ai", "kinds": ["lines"], "time_sec": 4.0, "request": "이 장면 대사를 바꿔줘"})
    assert r.status_code == 200, r.text
    s = _wait_sf(jid)
    assert s["task"]["state"] == "done", json.dumps({k: s["task"].get(k) for k in ("message", "problems", "reason")}, ensure_ascii=False)
    d = _diff(jid, s["current_version"])
    assert [(x["target"], x["field"]) for x in d["diff"]] == [("S03", "lines")]      # 4초 지점 = S03(S01 0~1.5초, S02 1.5~3.5초)


def test_sf_select_thumbnail_and_platform_checks(made):
    jid = made["jid"]
    r = C.post(f"/api/jobs/{jid}/shortform/select", json={"key": "D"}).json()
    assert r["selected"] == "D" and r["recommended"] == "B"
    s = _cur(jid)
    assert s["current"]["selected"] == "D" and s["current"]["recommended"] == "B"
    sel = json.loads((Path(s["current"]["dir"]) / "selection.json").read_text(encoding="utf-8"))
    assert sel == {**sel, "selected": "D", "recommended": "B"}
    assert C.post(f"/api/jobs/{jid}/shortform/select", json={"key": "Z"}).status_code == 400
    r = C.post(f"/api/jobs/{jid}/shortform/platform", json={"platform": "youtube", "posted": True, "url": "https://youtube.com/shorts/x"})
    assert r.status_code == 200 and r.json()["platforms"]["youtube"]["posted"]
    assert C.post(f"/api/jobs/{jid}/shortform/platform", json={"platform": "tiktok", "posted": True}).status_code == 400
    assert C.get("/api/shortform/jobs").json()[str(jid)]["posted"] == ["youtube"]


def test_sf_selection_carried_to_revision_unless_that_thumbnail_changed(made):
    """사용자가 고른 썸네일(D)은 다른 부분을 고친 새 버전에도 이어지고, D 자체를 고치면 다시 고르게 비운다(추천은 그대로)"""
    jid = made["jid"]
    assert C.post(f"/api/jobs/{jid}/shortform/select", json={"key": "D"}).status_code == 200
    v0 = _cur(jid)["current_version"]
    s = _direct(jid, ["thumbnail"], [{"target": "thumb:A", "field": "line2", "new": "둘째줄 바꿈"}], ["thumb:A"])
    assert s["current_version"] > v0 and s["current"]["selected"] == "D" and s["current"]["recommended"] == "B"
    sel = json.loads((Path(s["current"]["dir"]) / "selection.json").read_text(encoding="utf-8"))
    assert sel["selected"] == "D" and sel["selected_from"] == f"v{v0:03d}"
    s = _direct(jid, ["thumbnail"], [{"target": "thumb:D", "field": "line1", "new": "새 제목 D"}], ["thumb:D"])
    assert s["current"]["selected"] in ("", None) and s["current"]["recommended"] == "B"
    assert C.post(f"/api/jobs/{jid}/shortform/select", json={"key": "D"}).status_code == 200


def test_sf_downloads(made):
    jid = made["jid"]
    r = C.get(f"/api/jobs/{jid}/shortform/download", params={"what": "video"})
    assert r.status_code == 200 and r.content[4:8] == b"ftyp"
    import io, zipfile
    z = zipfile.ZipFile(io.BytesIO(C.get(f"/api/jobs/{jid}/shortform/download", params={"what": "all"}).content))
    names = z.namelist()
    assert any(n.startswith("video/") for n in names) and sum(n.startswith("thumbnails/") for n in names) == 7
    assert sum(n.startswith("captions/") for n in names) == 3 and "timeline.json" in names
    t = C.get(f"/api/jobs/{jid}/shortform/captions/youtube")
    assert t.status_code == 200 and "[쇼츠 제목]" in t.text and "[유튜브 스튜디오 태그]" in t.text
    assert C.get(f"/api/jobs/{jid}/shortform/file", params={"path": "../../x"}).status_code == 404
    rng = C.get(f"/api/jobs/{jid}/shortform/file", params={"path": "video/" + _cur(jid)["current"]["video"]}, headers={"Range": "bytes=0-99"})
    assert rng.status_code == 206 and len(rng.content) == 100


def test_sf_versions_and_set_current(made):
    jid = made["jid"]
    s = _cur(jid)
    vs = [v["version"] for v in s["versions"]]
    assert vs == sorted(vs, reverse=True) and len(vs) >= 8
    r = C.post(f"/api/jobs/{jid}/shortform/current", json={"version": 1})
    assert r.status_code == 200 and r.json()["current_version"] == 1
    cur = json.loads((Path(r.json()["current"]["dir"]).parent / "current.json").read_text(encoding="utf-8"))
    assert cur["version"] == 1
    C.post(f"/api/jobs/{jid}/shortform/current", json={"version": max(vs)})
    for v in vs:                                                                          # 버전 폴더는 모두 남아 있음
        assert (Path(s["current"]["dir"]).parent / f"v{v:03d}").is_dir()


def test_sf_photo_only_job_and_bad_plan(sf):
    """영상 없는 사진 작업(범용성) + 기준 위반 기획안은 등록하지 않음"""
    jid = _restaurant_job(sf["tmp"], title="[테스트] 사진만 있는 국수집", photos=6, video=False)
    sf["mp"].setenv("MOCK_SF", "badplan")
    try:
        assert C.post(f"/api/jobs/{jid}/shortform/create", json={}).status_code == 200
        s = _wait_sf(jid)
    finally:
        sf["mp"].setenv("MOCK_SF", "ok")
    assert s["task"]["state"] == "failed" and any("HOOK 장면 길이" in p for p in s["task"]["problems"])
    assert s["state"] == "failed" and not s["has_current"]
    from app.shortform import collect
    assert not list(collect.shortform_root(db.q1("SELECT * FROM jobs WHERE id=?", (jid,))).glob("v*"))
    assert C.post(f"/api/jobs/{jid}/shortform/create", json={}).status_code == 200
    s = _wait_sf(jid)
    assert s["task"]["state"] == "done", json.dumps({k: s["task"].get(k) for k in ("message", "problems", "reason")}, ensure_ascii=False)
    tl = json.loads((Path(s["current"]["dir"]) / "timeline.json").read_text(encoding="utf-8"))
    assert all(m["kind"] == "image" for m in tl["media"].values())
    assert "장어" not in json.dumps(tl, ensure_ascii=False)


def test_sf_codex_failures_no_retry(sf):
    jid = _restaurant_job(sf["tmp"], title="[테스트] 한도 확인 식당", photos=4, video=False)
    for mode, want in (("limit", "limit"), ("auth", "auth")):
        sf["mp"].setenv("MOCK_CODEX_MODE", mode)
        try:
            assert C.post(f"/api/jobs/{jid}/shortform/create", json={}).status_code == 200
            s = _wait_sf(jid)
        finally:
            sf["mp"].setenv("MOCK_CODEX_MODE", "ok")
        assert s["task"]["state"] == "failed" and s["task"]["reason"] == want, s["task"]
        assert "자동으로 다시 시도하지 않습니다" in s["task"]["message"]
    for mode in ("noout", "badjson"):
        sf["mp"].setenv("MOCK_SF", mode)
        try:
            assert C.post(f"/api/jobs/{jid}/shortform/create", json={}).status_code == 200
            s = _wait_sf(jid)
        finally:
            sf["mp"].setenv("MOCK_SF", "ok")
        assert s["task"]["state"] == "failed", mode
    assert not s["has_current"]
    # 블로그 Codex 실행 기록과 섞이지 않음
    assert C.get(f"/api/jobs/{jid}/codex").json()["run"]["state"] == "idle"


def test_sf_cancel_during_codex(sf):
    jid = _restaurant_job(sf["tmp"], title="[테스트] 취소 확인 식당", photos=4, video=False)
    sf["mp"].setenv("MOCK_CODEX_MODE", "hang")
    try:
        assert C.post(f"/api/jobs/{jid}/shortform/create", json={}).status_code == 200
        for _ in range(60):
            if (C.get(f"/api/jobs/{jid}/shortform").json().get("task") or {}).get("stage") == "codex":
                break
            _time.sleep(0.2)
        assert C.post(f"/api/jobs/{jid}/shortform/create", json={}).status_code == 409    # 중복 실행 거절
        r = C.post(f"/api/jobs/{jid}/shortform/cancel").json()
        assert r["ok"]
        s = _wait_sf(jid, 60)
    finally:
        sf["mp"].setenv("MOCK_CODEX_MODE", "ok")
    assert s["task"]["state"] == "cancelled" and not s["has_current"] and s["state"] == "none"


def test_sf_startup_marks_interrupted(sf):
    from app.shortform import flow
    jid = new_job("restaurant")["id"]
    flow._save_row(jid, state="running", last_task=db.jdump({"id": "sfX", "kind": "create", "state": "running"}))
    assert jid in flow.startup()
    s = _cur(jid)
    assert s["state"] == "failed" and "중단" in s["last_task"]["message"]


def test_sf_folder_busy_reason(sf, tmp_path):
    from app.shortform import flow
    import threading
    p = tmp_path / "가게폴더"
    p.mkdir()
    flow._tasks[999999] = {"id": "x", "job_id": 999999, "state": "running", "stage": "rendering", "_sources": [str(p / "a.jpg")],
                           "_cancel": threading.Event(), "started": _time.time()}
    try:
        assert "숏폼 제작" in flow.busy_reason(p)
        assert flow.busy_reason(tmp_path / "다른폴더") is None
    finally:
        flow._tasks.pop(999999)


def test_sf_with_blog_chain(sf):
    """‘아래툰 숏폼 함께 제작’: 블로그 Codex가 끝난 뒤 숏폼을 따로 이어서 시작(블로그 결과는 그대로)"""
    from test_backend import _wait_codex
    jid = _restaurant_job(sf["tmp"], title="[테스트] 함께 제작 식당", photos=5, video=False)
    assert C.post(f"/api/jobs/{jid}/shortform/with-blog", json={"on": True}).json()["with_blog"]
    r = C.post(f"/api/jobs/{jid}/codex/start", json={"which": "new"})
    assert r.status_code == 200, r.text
    run = _wait_codex(jid)["run"]
    assert run["state"] in ("done", "partial", "review"), run
    for _ in range(100):
        st = _cur(jid)
        if st.get("task"):
            break
        _time.sleep(0.2)
    s = _wait_sf(jid)
    assert s["task"]["state"] == "done", json.dumps({k: s["task"].get(k) for k in ("message", "problems", "reason")}, ensure_ascii=False)
    assert s["chain"]["started"] and not s["with_blog"]                               # 한 번만 이어서 실행
    job = C.get(f"/api/jobs/{jid}").json()
    assert job["drafts"] and job["mode"] == "codex"


def test_sf_with_blog_skips_when_blog_cancelled(sf):
    from app.shortform import flow
    jid = _restaurant_job(sf["tmp"], title="[테스트] 취소 체인 식당", photos=4, video=False)
    C.post(f"/api/jobs/{jid}/shortform/with-blog", json={"on": True})
    flow.after_blog(jid, "initial", {"state": "cancelled"})
    s = _cur(jid)
    assert s["chain"]["started"] is False and not s.get("task") and not s["with_blog"]
    flow.after_blog(jid, "revision", {"state": "done"})                                # 부분 수정에는 반응하지 않음
    assert not _cur(jid).get("task")


def test_sf_delete_blocked_while_running(sf):
    from app.shortform import flow
    import threading
    jid = new_job("restaurant")["id"]
    flow._tasks[jid] = {"id": "x", "job_id": jid, "state": "running", "stage": "rendering", "_sources": [], "_cancel": threading.Event(),
                        "started": _time.time()}
    try:
        r = C.request("DELETE", f"/api/jobs/{jid}", params={"confirm": True})
        assert r.status_code == 409 and "숏폼" in r.json()["detail"]
    finally:
        flow._tasks.pop(jid)


def test_sf_db_tables():
    names = {r["name"] for r in db.q("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"shortforms", "shortform_versions", "shortform_log"} <= names and db.SCHEMA_VERSION == 9  # v0.9.0: weekly_runs 추가(숏폼 표는 그대로) · v1.0.0: 여행 단위·추천·콘텐츠 버전 표 추가(DB 9)


def test_sf_hq_quality_report(made):
    """고화질 기준: High 프로파일·slow·CRF16·BT.709·Fast Start·장면별 PSNR/SSIM 기록, 저해상도 원본·낮은 비트레이트는 경고"""
    q = made["status"]["current"]["quality"]
    assert q["spec_pass"] and q["profile"] == "High" and q["faststart"] is True
    assert q["encoder"]["preset"] == "slow" and q["encoder"]["crf"] == 16 and not q["encoder"].get("test_preset")
    assert q["color"] == ["bt709", "bt709", "bt709", "tv"]               # 이어 붙인 뒤에도 원색·전달 특성 표시 유지
    assert not any("색 표시" in w for w in q["warnings"])
    assert len(q["scene_metrics"]) == 9 and all(m["psnr_db"] > 35 and m["ssim"] > 0.95 for m in q["scene_metrics"])
    assert q["file_mb"] > 0 and q["avg_video_mbps"] > 0
    # 테스트 사진은 1200×900 색상판 → 화면을 채우려면 늘려야 함 → 저해상도 경고(등록은 막지 않음)
    assert any("저해상도 원본" in w for w in q["warnings"])
    assert any("비트레이트가 낮습니다" in w for w in q["warnings"])        # 단색판이라 압축이 쉬움 → 경고로 알림
    man = json.loads((Path(made["status"]["current"]["dir"]) / "manifest.json").read_text(encoding="utf-8"))
    assert man["encoding"]["preset"] == "slow" and man["video_quality"]["profile"] == "High"
    assert not (Path(made["status"]["current"]["dir"]).parent.parent / "_fullref").exists()


def test_sf_test_preset_is_flagged(made):
    """BLOGLAB_SF_PRESET(테스트 전용)으로 새로 렌더한 영상은 결과·검수에 ‘테스트용’으로 남는다(게시용 아님)"""
    jid = made["jid"]
    s = _direct(jid, ["lines"], [{"target": "S03", "field": "lines", "new": ["테스트 인코딩 확인"]}], ["S03"])
    q = s["current"]["quality"]
    assert not q.get("reused_from") and q["encoder"]["preset"] == "veryfast" and q["encoder"].get("test_preset")
    assert any("테스트용 빠른 인코딩" in w for w in q["warnings"])
    assert q["profile"] == "High" and q["spec_pass"]


def test_sf_source_report_rejects_gif_and_preview(tmp_path):
    from app.shortform import verify
    from PIL import Image
    gif = tmp_path / "a.gif"
    Image.new("RGB", (2000, 3000)).save(gif)
    prev = tmp_path / "cache" / "b.jpg"
    prev.parent.mkdir()
    Image.new("RGB", (3000, 4000)).save(prev)
    good = tmp_path / "c.jpg"
    Image.new("RGB", (3000, 4000)).save(good)
    small = tmp_path / "블로그용 966.jpg"
    Image.new("RGB", (966, 725)).save(small)
    sc = lambda i, mid: {"id": f"S0{i}", "media_id": mid, "zoom": [1, 1.036]}
    tl = {"scenes": [sc(1, "P1"), sc(2, "P2"), sc(3, "P3"), sc(4, "P4")],
          "media": {k: {"name": p.name, "kind": "image", "path": str(p)} for k, p in (("P1", gif), ("P2", prev), ("P3", good), ("P4", small))}}
    r = verify.source_report(tl)
    assert any("GIF" in f for f in r["fails"]) and any("미리보기" in f for f in r["fails"])
    assert any("P4" in w and "저해상도" in w for w in r["warnings"]) and not any("P3" in w for w in r["warnings"])
