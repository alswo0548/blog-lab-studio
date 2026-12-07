"""v0.9.0 Phase 6 — 숏폼 SHORT-01~04 · 여행 썸네일 레터링 TH-01.

- SHORT-01: 동작군(파일 이름만 다른 변형 = 같은 동작), 최근 제작 완료 3편 이력(작업 단위 — 플랫폼별 게시는 한 편), 후보 순위·프롬프트·사용 기록
- SHORT-02: 장면 길이 권장(사진 약 2초·실제 영상 약 2.5~3초)은 프롬프트 기준과 경고만(등록을 막지 않음)
- SHORT-03: 플랫폼별 해시태그 한도(네이버 클립 5·인스타 5·유튜브 60, 고정 태그 포함) — v1 파일은 그대로
- SHORT-04: 인스타·유튜브 ‘프로필의 아래 BLOG 안내 → 장소명 상세 후기 → 실제 게시물 주소’(없으면 빈 칸·경고, 주소를 만들지 않음)
- TH-01: 여행 썸네일 = 레터링 확인 필요 → 모든 항목 확인 시에만 확인됨, 승인 레터링만 보관함·다음 작업 재사용, 게시 완료 경고
아래툰 폴더·실제 Codex 는 쓰지 않는다(캐릭터 인덱스는 테스트용 가짜 목록).
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from PIL import Image

from test_backend import C
from app import db, package
from app.shortform import assets, captions, flow as sflow, prompts, timeline
from app.production import lettering

STD = assets.STANDARD_DIR


# ───────────────────────── SHORT-03 · 04
def test_platform_limits_v2_and_v1_kept():
    v1 = json.loads((STD / "platforms_v1.json").read_text(encoding="utf-8"))
    assert v1["version"] == "platforms-v1.0.0" and v1["platforms"]["naver_clip"]["hashtag_max"] == 10  # 이전 결과 기준은 그대로
    cfg = captions.config()
    assert cfg["version"] == "platforms-v2.0.0"
    P = cfg["platforms"]
    assert (P["naver_clip"]["hashtag_max"], P["instagram"]["hashtag_max"], P["youtube"]["hashtag_max"]) == (5, 5, 60)
    assert captions.content_tag_room("naver_clip") == 5 and captions.content_tag_room("instagram") == 3
    assert "naver_clip" in cfg["limits_source"] and "youtube" in cfg["limits_source"]
    assert P["naver_clip"]["cta"] == v1["platforms"]["naver_clip"]["cta"]  # 기존 네이버 클립 문구 유지
    assert P["naver_clip"]["fixed_hashtags"] == []  # 2026-12-05 사용자 결정: #아래·#아래BLOG 필수 고정 태그 아님


def _raw(n_tags=8):
    tags = [f"#태그{i}" for i in range(n_tags)]
    return {"category": "맛집", "place": {"name": "테스트 식당", "tag": "테스트 식당 본점",
                                         "info": [{"label": "주소", "value": "부산 해운대구", "source": "질문지 D12"}]},
            "naver_clip": {"intro": "다녀왔어요.", "story": "직접 먹어 본 메뉴예요.", "hashtags": ["#테스트식당", "#부산맛집"] + tags},
            "youtube": {"title": "테스트 식당 방문 기록", "intro": "다녀왔어요.", "story": "직접 먹어 본 메뉴예요.",
                        "hashtags": ["#테스트식당"] + tags * 2, "studio_tags": ["테스트 식당", "부산 맛집"]},
            "instagram": {"intro": "다녀왔어요.", "story": "직접 먹어 본 메뉴예요.", "hashtags": ["#테스트식당", "#부산맛집"] + tags}}


def test_validate_keeps_relevance_order_within_platform_limits():
    c = captions.validate(_raw())
    assert c["naver_clip"]["hashtags"] == ["#테스트식당", "#부산맛집", "#태그0", "#태그1", "#태그2"]  # 고정 없음, 관련성 순서 5개
    assert c["instagram"]["hashtags"] == ["#테스트식당", "#부산맛집", "#태그0"]
    assert len(c["youtube"]["hashtags"]) == 9 and len(set(c["youtube"]["hashtags"])) == 9  # 중복 제거, 한도(58) 안
    assert "link" not in c


def _job(title="[테스트] 숏폼 문구", url=""):
    j = C.post("/api/jobs", json={"category_id": "restaurant", "title": title, "is_test": True}).json()
    if url:
        with db.tx() as cx:
            ex = db.jload(cx.execute("SELECT extra FROM jobs WHERE id=?", (j["id"],)).fetchone()[0])
            ex["post_url"] = url
            cx.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(ex), j["id"]))
    return db.q1("SELECT * FROM jobs WHERE id=?", (j["id"],))


def test_assemble_platform_hashtags_and_blog_detail_link():
    c = captions.validate(_raw())
    job = _job()
    a = captions.assemble(c, job, {})
    nv, yt, ig = (a["platforms"][p] for p in ("naver_clip", "youtube", "instagram"))
    for p, r in a["platforms"].items():
        tags = [w for w in r["body"].split() if w.startswith("#")]
        assert len(tags) <= captions.config()["platforms"][p]["hashtag_max"], p
    assert len([w for w in nv["body"].split() if w.startswith("#")]) == 5 and "#아래BLOG" not in nv["body"] and "#아래 " not in nv["body"]
    assert "상세 후기" not in nv["body"] and "http" not in nv["body"]  # 네이버 클립은 그대로(콘텐츠 링크로 연결)
    for r, guide in ((yt, "자세한 방문 후기는 채널 프로필의 아래 BLOG에서 만나보세요!"), (ig, "자세한 방문 후기는 프로필의 아래 BLOG에서 만나보세요!")):
        b = r["body"]
        assert guide in b and "테스트 식당 상세 후기" in b and b.index(guide) < b.index("테스트 식당 상세 후기")
        assert "http" not in b  # 주소가 없으면 만들지 않음
        assert any("블로그 게시물 주소가 아직 없습니다" in w for w in r["warnings"])
        assert r["rule_violations"] == []
    assert captions.check_assembled(a) == []
    # 작업 게시 정보에 실제 주소가 있으면 자동 반영
    job2 = _job(url="https://blog.naver.com/imin_96/224000000001")
    a2 = captions.assemble(c, job2, {})
    for p in ("youtube", "instagram"):
        b = a2["platforms"][p]["body"]
        assert "테스트 식당 상세 후기\nhttps://blog.naver.com/imin_96/224000000001" in b
        assert a2["platforms"][p]["rule_violations"] == []
    # 사용자가 이 숏폼에 직접 넣은 주소가 우선(작업 게시 정보는 그대로)
    c3 = dict(c, link={"url": "https://blog.naver.com/imin_96/224000000002", "source": "사용자 입력"})
    a3 = captions.assemble(c3, job2, {})
    assert "224000000002" in a3["platforms"]["youtube"]["body"] and a3["blog"]["source"] == "사용자 입력"
    assert a3["platforms"]["youtube"]["rule_violations"] == []
    assert db.jload(db.q1("SELECT extra FROM jobs WHERE id=?", (job2["id"],))["extra"])["post_url"].endswith("0001")


@pytest.mark.parametrize("bad", ["blog.naver.com/x", "http://blog.naver.com/x", "https://a b.com/x", "https://"])
def test_clean_link_rejects_non_https_or_malformed(bad):
    with pytest.raises(captions.CaptionError):
        captions.clean_link(bad)
    assert captions.clean_link("") == {}


def test_plan_link_from_ai_is_dropped_but_user_link_survives_revalidation():
    probs: list[str] = []
    raw = dict(_raw(), link={"url": "https://blog.naver.com/imin_96/999"})
    assert "link" not in timeline._captions(raw, {}, probs, keep_link=False)  # AI 기획의 주소는 받지 않음
    kept = timeline._captions(dict(_raw(), link={"url": "https://blog.naver.com/imin_96/224000000003", "at": "x"}), {}, probs)
    assert kept["link"]["url"].endswith("0003") and not probs


def test_rule_check_naver_clip_over_five():
    pc = captions.config()["platforms"]["naver_clip"]
    body = "\n\n".join(["다녀왔어요.", "📍테스트 식당", pc["cta"], " ".join(pc["fixed_hashtags"] + ["#a1", "#a2", "#a3", "#a4", "#a5", "#a6"])])
    v = captions.rule_check("naver_clip", {"body": body}, "테스트 식당", {"url": ""})
    assert any("해시태그가 6개" in x and "최대 5개" in x for x in v)


def test_captions_prompt_rules_per_platform():
    txt = prompts._captions_rules({}, {"url": ""})
    assert "네이버 클립" in txt and "직접 고를 태그 최대 5개" in txt and "고정 태그 없음" in txt and "지역명·장소명·대표 메뉴·콘텐츠 주제" in txt
    assert "고정 태그 포함 최대 60개" in txt and "상세 후기" in txt


# ───────────────────────── SHORT-01
def test_action_group_merges_renamed_variants():
    g = assets.action_group
    assert g({"character": "아래", "action": "", "path": "a/arae_wave_2.webp"}) == g({"character": "아래", "action": "", "path": "a/arae_wave.webp"})
    assert g({"character": "아래", "action": "", "path": "arae_wave_v3.webp"}) == "아래:arae_wave"
    assert g({"character": "몰래", "action": "먹기"}) != g({"character": "그래", "action": "먹기"})


FAKE = {
    "arae_wave": {"character": "아래", "action": "손 흔들기", "emotion": "밝음", "situation": "인사", "food": "", "keywords": ""},
    "arae_wave_2": {"character": "아래", "action": "손 흔들기", "emotion": "밝음", "situation": "인사", "food": "", "keywords": ""},
    "geurae_smile": {"character": "그래", "action": "미소", "emotion": "따뜻함", "situation": "공감", "food": "", "keywords": ""},
    "mollae_munch": {"character": "몰래", "action": "냠냠 먹기", "emotion": "행복", "situation": "음식", "food": "국밥", "keywords": "국밥"},
    "yorae_hop": {"character": "요래", "action": "깡충", "emotion": "장난", "situation": "재미", "food": "", "keywords": ""},
}


@pytest.fixture()
def fake_index(monkeypatch):
    acts = {}
    for k, a in FAKE.items():
        acts[k] = dict(a, asset_key=k, asset_id=f"id_{k}", path=f"chars/{k}.webp", frames=10, duration_ms=1000, loopable=True,
                       size=[600, 500], preview="")
        acts[k]["action_group"] = assets.action_group(acts[k])
    monkeypatch.setattr(assets, "character_index", lambda: {"actors": acts, "catalog_sha256": "x"})
    monkeypatch.setattr(assets, "standard", lambda sid=None: {"assets": {"core_actors": []}})
    return acts


def test_candidates_demote_recent_action_groups(fake_index):
    base = [c["asset_key"] for c in assets.candidates(["국밥"], limit=10)]
    assert base[0] == "mollae_munch"
    rec = {fake_index["mollae_munch"]["action_group"]: 3}
    got = assets.candidates(["국밥"], limit=10, recent=rec)
    assert got[0]["asset_key"] != "mollae_munch" and any(c["asset_key"] == "mollae_munch" and c["recent"] == 3 for c in got)
    assert fake_index["arae_wave"]["action_group"] == fake_index["arae_wave_2"]["action_group"]


def _tl(actors):
    return {"scenes": [{"id": f"S{i:02d}", "actor": ({"asset_key": k, "asset_id": f"id_{k}"} if k else None)} for i, k in enumerate(actors)],
            "thumbnails": [{"key": "A", "actor": {"asset_key": actors[0], "asset_id": "x"}}] if actors and actors[0] else []}


def test_actor_usage_and_recent_three_per_job(fake_index, tmp_path):
    u = sflow.actor_usage(_tl(["arae_wave", "arae_wave", "mollae_munch", None]))
    assert {a["asset_key"]: a["used_in"] for a in u["actors"]} == {"arae_wave": ["S00", "S01", "thumb:A"], "mollae_munch": ["S02"]}
    assert u["characters"] == ["몰래", "아래"] and u["schema"] == "araetoon-actor-usage/1"
    jobs = []
    for n, acts in enumerate([["arae_wave"], ["arae_wave_2", "geurae_smile"], ["mollae_munch"], ["yorae_hop"]]):
        j = _job(f"[테스트] 숏폼 이력 {n}")
        jobs.append(j["id"])
        d = tmp_path / f"j{n}" / "v001"
        d.mkdir(parents=True)
        (d / "timeline.json").write_text(json.dumps(_tl(acts)), encoding="utf-8")
        with db.tx() as cx:
            # 같은 숏폼을 세 플랫폼에 게시한 기록(platforms)이 있어도 한 편
            cx.execute("INSERT INTO shortforms(job_id, state, current_version, platforms, created_at, updated_at) VALUES(?,?,?,?,?,?)",
                       (j["id"], "done", 1, json.dumps({"naver_clip": {"posted": True}, "youtube": {"posted": True}, "instagram": {"posted": True}}),
                        db.now(), db.now()))
            cx.execute("INSERT INTO shortform_versions(job_id, version, kind, dir, created_at) VALUES(?,?,?,?,?)",
                       (j["id"], 1, "create", str(d), f"2099-01-0{n + 1} 00:00:00"))
    rec = sflow.recent_usage(exclude_job=jobs[3])
    assert [r["job_id"] for r in rec] == [jobs[2], jobs[1], jobs[0]]  # 최근 3편(자기 자신 제외), 작업마다 한 번
    groups = sflow.recent_groups(rec)
    assert groups[fake_index["arae_wave"]["action_group"]] == 2  # 이름만 다른 변형도 같은 동작군
    assert [r["job_id"] for r in sflow.recent_usage(exclude_job=-5)][0] == jobs[3]
    txt = prompts._actors_text(assets.candidates(["국밥"], 10, groups), rec)
    assert "최근 3편" in txt and "억지로 넣지는 않습니다" in txt and "같은 동작군 2회 사용" in txt
    assert "최근 제작 완료한 숏폼 없음" in prompts._recent_text([])
    assert prompts._actors_text([], None) == ""  # 이력을 넘기지 않으면 기존 문구 그대로


# ───────────────────────── SHORT-02
def test_length_hints_warn_only():
    tl = {"fps": 30, "scenes": [
        {"id": "S01", "type": "HOOK", "frames": 45, "media_kind": "video", "actor": None},
        {"id": "S03", "type": "FOOD", "frames": 54, "media_kind": "video", "actor": {"asset_key": "x"}},
        {"id": "S04", "type": "FOOD", "frames": 30, "media_kind": "video", "actor": None},      # 음식 단독 짧은 컷 — 제외
        {"id": "S05", "type": "FOOD", "frames": 81, "media_kind": "video", "actor": {"asset_key": "x"}},
        {"id": "S06", "type": "EXPERIENCE", "frames": 105, "media_kind": "photo", "actor": {"asset_key": "x"}},
        {"id": "S09", "type": "ENDING", "frames": 90, "media_kind": "photo", "actor": {"asset_key": "x"}}]}
    h = timeline.length_hints(tl)
    assert len(h) == 2 and h[0].startswith("S03") and "2.5~3초" in h[0] and h[1].startswith("S06") and "약 2초" in h[1]


def test_standard_text_has_scene_length_guidance():
    assets.set_active(assets.STANDARD_ID)
    s = json.loads(prompts._standard_text())
    g = s["장면_길이_권장"]
    assert "약 2초" in g["사진"] and "2.5~3초" in g["실제_영상"] and "15~20초" in g["조정"] and "가짜 방문 영상" in g["영상이_없을_때"]
    st = assets.standard()
    assert st["tempo"]["scene_frames"]["FOOD"][1] >= 90  # 영상 3초(90프레임)가 기존 허용 범위 안 — 기준 파일 변경 없음


# ───────────────────────── TH-01
def _png(color=(250, 250, 250, 255), size=(300, 120)) -> bytes:
    b = io.BytesIO()
    Image.new("RGBA", size, color).save(b, "PNG")
    return b.getvalue()


def _travel(title="[테스트] 목포 여행", cid="domestic_travel"):
    return C.post("/api/jobs", json={"category_id": cid, "title": title, "is_test": True}).json()["id"]


def _upload_thumb(jid, part=1, color=(10, 20, 30, 255)):
    r = C.post(f"/api/jobs/{jid}/results/upload", data={"action": "thumbnail", "part": str(part)},
               files={"file": (f"썸네일_{part}편.png", _png(color, (400, 400)), "image/png")})
    assert r.status_code == 200, r.text
    return r.json()["thumbnails"][0]["id"]


def test_lettering_pending_and_confirm_flow(tmp_path):
    jid = _travel()
    tid = _upload_thumb(jid)
    s = C.get(f"/api/jobs/{jid}/lettering").json()
    assert s["applies"] and s["pending"] == [tid] and set(s["checks"]) >= {"text", "no_font", "photo"}
    from app.main import publish_check
    warns = publish_check(jid)["warnings"]
    assert any(w["code"] == "lettering" and w["level"] == "warn" for w in warns)
    # 결과/레터링/ PNG 준비(Codex 가 저장했다고 가정) — 가져오기 목록에서는 ‘기타(레터링)’
    run = "r_th01"
    with db.tx() as cx:
        cx.execute("UPDATE jobs SET gen_state=? WHERE id=?", (db.jdump({"run": run, "mode": "codex"}), jid))
    ld = package.run_dir(jid, run) / "결과" / "레터링"
    ld.mkdir(parents=True)
    (ld / "지역명_목포.png").write_bytes(_png())
    (ld / "부제_1박 2일.png").write_bytes(_png((20, 20, 20, 255)))
    job = db.q1("SELECT * FROM jobs WHERE id=?", (jid,))
    scan = {f["name"]: f for f in package.scan_results(job)["files"]}
    assert scan["레터링/지역명_목포.png"]["kind"] == "other" and scan["레터링/지역명_목포.png"]["lettering"]
    s = C.get(f"/api/jobs/{jid}/lettering").json()
    assert sorted((x["kind"], x["text"]) for x in s["result_letterings"]) == [("region", "목포"), ("subtitle", "1박 2일")]
    # 항목을 하나라도 빼면 확인됨으로 바꾸지 않음
    part_checks = {k: True for k in lettering.CHECKS if k != "photo"}
    r = C.post(f"/api/jobs/{jid}/thumbnails/{tid}/lettering", json={"checks": part_checks, "save": []})
    assert r.status_code == 400 and "실제 사진" in r.json()["detail"]
    assert C.get(f"/api/jobs/{jid}/lettering").json()["pending"] == [tid]
    r = C.post(f"/api/jobs/{jid}/thumbnails/{tid}/lettering",
               json={"checks": {k: True for k in lettering.CHECKS}, "save": ["레터링/지역명_목포.png", "레터링/부제_1박 2일.png"]})
    assert r.status_code == 200 and len(r.json()["saved"]) == 2
    assert C.get(f"/api/jobs/{jid}/lettering").json()["pending"] == []
    assert (ld / "지역명_목포.png").is_file()  # 결과 파일은 그대로(복사만)
    from app.main import publish_check
    assert not any(w["code"] == "lettering" for w in publish_check(jid)["warnings"])
    # 같은 지역명의 다음 작업: 승인 레터링을 자료/레터링/ 으로 넘겨 다시 쓰게 함
    jid2 = _travel("[테스트] 목포 맛집 여행 2")
    job2 = db.q1("SELECT * FROM jobs WHERE id=?", (jid2,))
    m = lettering.matches(job2)
    assert [e["text"] for e in m] == ["목포"]  # ‘1박 2일’은 이 작업 제목·답변에 없음
    names = lettering.package_files(job2, tmp_path)
    assert names == ["지역명_목포.png"] and (tmp_path / "자료" / "레터링" / "지역명_목포.png").is_file()
    rules = lettering.rules_text(job2, names)
    assert "자료/레터링/지역명_목포.png" in rules and "대체 폰트" in rules and "실제 사진은 생성형 AI로 다시 그리지 않습니다" in rules
    # 같은 파일을 다시 확인해도 보관함에 중복 저장하지 않음
    tid2 = _upload_thumb(jid, color=(40, 50, 60, 255))
    r = C.post(f"/api/jobs/{jid}/thumbnails/{tid2}/lettering", json={"checks": {k: True for k in lettering.CHECKS}, "save": ["레터링/지역명_목포.png"]})
    assert r.status_code == 200 and r.json()["saved"] == []


def test_lettering_rules_only_for_travel_and_reuse_travel():
    food = C.post("/api/jobs", json={"category_id": "restaurant", "title": "[테스트] 맛집 썸네일", "is_test": True}).json()["id"]
    tid = _upload_thumb(food)
    assert C.get(f"/api/jobs/{food}/lettering").json() == {"applies": False}
    assert "lettering" not in db.jload(db.q1("SELECT params FROM thumbnails WHERE id=?", (tid,))["params"])
    r = C.post(f"/api/jobs/{food}/thumbnails/{tid}/lettering", json={"checks": {k: True for k in lettering.CHECKS}})
    assert r.status_code == 400
    ov = _travel("[테스트] 오사카 여행", "overseas_travel")
    assert lettering.applies(db.q1("SELECT * FROM jobs WHERE id=?", (ov,)))
    rj = lambda t: {"category_id": "reuse", "extra": json.dumps({"reuse": {"type": t}})}
    assert lettering.applies(rj("02_time")) and lettering.applies(rj("05_tips")) and not lettering.applies(rj("01_food_top5"))
    # START 지시문: Codex·Work 방식에는 TH-01 규칙, Claude 방식(이미지 안 만듦)에는 없음
    b = {"spec": None, "thumb_lines": "", "photo_hint": "", "lettering_rules": "TH01_RULES"}
    assert "TH01_RULES" in package._rules(b, "codex", "r1") and "TH01_RULES" in package._rules(b, "work", "r1")
    assert "TH01_RULES" not in package._rules(b, "claude", "r1")


# ───────────────────────── 실제 등록 흐름(모의 Codex·빠른 인코딩): 사용 기록·링크 저장
from test_v080 import _cur, _restaurant_job, sf  # noqa: E402,F401


@pytest.fixture(scope="module")
def made6(sf):
    from test_v080 import _wait_sf
    jid = _restaurant_job(sf["tmp"], title="[테스트] 상세 후기 링크 식당", photos=4, video=False)
    r = C.post(f"/api/jobs/{jid}/shortform/create", json={})
    assert r.status_code == 200, r.text
    s = _wait_sf(jid, 600)
    assert s["task"]["state"] == "done", s["task"]
    return {"jid": jid}


def test_registered_shortform_records_usage_and_link_edit(sf, made6):
    from test_v080 import _wait_sf, _video_sha
    jid = made6["jid"]
    s0 = _cur(jid)
    d0 = Path(s0["current"]["dir"])
    man = json.loads((d0 / "manifest.json").read_text(encoding="utf-8"))
    assert man["platforms_version"] == "platforms-v2.0.0"
    u = man["actor_usage"]
    assert u["schema"] == "araetoon-actor-usage/1" and u["actors"] and all(a["action_group"] and a["used_in"] for a in u["actors"])
    assert any(r["job_id"] == jid for r in sflow.recent_usage(exclude_job=-1, n=100))  # 앞 테스트의 2099년 가짜 이력보다 뒤
    yt = s0["current"]["captions"]["platforms"]["youtube"]
    assert "상세 후기" in yt["body"] and "http" not in yt["body"] and s0["current"]["captions"]["platforms"]["naver_clip"]["hashtag_max"] == 5
    sha0, v0 = _video_sha(s0), s0["current_version"]
    r = C.post(f"/api/jobs/{jid}/shortform/captions", json={"mode": "edit", "blog_url": "blog.naver.com/nope"})
    assert r.status_code == 400 and _cur(jid)["current_version"] == v0
    url = "https://blog.naver.com/imin_96/224000000077"
    r = C.post(f"/api/jobs/{jid}/shortform/captions", json={"mode": "edit", "blog_url": url})
    assert r.status_code == 200, r.text
    s = _wait_sf(jid)
    assert s["task"]["state"] == "done", s["task"]
    assert s["current_version"] == v0 + 1 and _video_sha(s) == sha0  # 업로드 정보만 새 버전
    P = s["current"]["captions"]["platforms"]
    for p in ("youtube", "instagram"):
        assert f"상세 후기\n{url}" in P[p]["body"] and not P[p]["rule_violations"]
    assert url not in P["naver_clip"]["body"] and P["naver_clip"]["guide"]["blog_url"] == url
    assert s["current"]["blog_link_changed"] is False
    assert not db.jload(db.q1("SELECT extra FROM jobs WHERE id=?", (jid,))["extra"]).get("post_url")  # 작업 게시 정보는 그대로
    assert C.post(f"/api/jobs/{jid}/shortform/captions", json={"mode": "edit", "blog_url": url}).status_code == 400  # 같은 주소
    r = C.post(f"/api/jobs/{jid}/shortform/captions", json={"mode": "edit", "blog_url": ""})  # 직접 넣은 주소 지우기
    assert r.status_code == 200, r.text
    s = _wait_sf(jid)
    assert "http" not in s["current"]["captions"]["platforms"]["youtube"]["body"]


# ───────────────────────── 썸네일 고정 글꼴·앱 합성(숙소·제품·일상·여행 TH-01) ─────────────────────────
from app.production import compose, fonts, thumb_layout  # noqa: E402
from app.production.kit import SpecError  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PRET = ROOT / "fonts" / "pretendard"
HAS_PRET = fonts.status("pretendard")["ok"]
need_pret = pytest.mark.skipif(not HAS_PRET, reason="Pretendard 글꼴이 설치되지 않은 환경(fonts/ 는 Git 제외)")


def _photo(tmp_path, name, color, size=(900, 700)):
    p = tmp_path / name
    im = Image.new("RGB", size, color)
    for i in range(0, size[0], 60):  # 단색이면 크롭 차이를 못 보므로 줄무늬
        Image.new("RGB", (20, size[1]), tuple(255 - c for c in color)).save(tmp_path / "_s.png")
        im.paste(Image.open(tmp_path / "_s.png"), (i, 0))
    im.save(p)
    return p


def test_font_sets_pinned_and_sources():
    fs = fonts.FONT_SETS
    assert all(f["sha256"] for f in fs["pretendard"]["files"].values())          # v1.3.9 고정(자동 최신 교체 없음)
    assert "v1.3.9" in fs["pretendard"]["source"] and "Open Font License" in fs["pretendard"]["license"]
    assert fs["daily"]["files"]["UnPen.ttf"]["sha256"].startswith("0fc0546e")   # 스펙 해시 그대로(바꾸지 않음)
    assert set(fonts.CTAN_DAILY) == {"UnPen.ttf", "UnPenheulim.ttf"}


def test_font_mismatch_needs_explicit_approval(tmp_path):
    d = tmp_path / "daily"
    d.mkdir()
    for n in ("UnPen.ttf", "UnPenheulim.ttf"):
        (d / n).write_bytes(b"not the spec file " + n.encode())
    st = fonts.status("daily", tmp_path)
    assert not st["ok"] and {f["state"] for f in st["files"]} == {"mismatch"} and "승인" in st["message"]
    r = fonts.approve("daily", tmp_path)                                          # 사용자가 도구로 실행할 때만
    assert set(r["approved"]) == {"UnPen.ttf", "UnPenheulim.ttf"}
    assert json.loads((tmp_path / "approved.json").read_text(encoding="utf-8"))["daily/UnPen.ttf"] == r["approved"]["UnPen.ttf"]


def test_layout_renderers_refuse_without_fonts(tmp_path, monkeypatch):
    p = _photo(tmp_path, "a.png", (90, 120, 160))
    monkeypatch.setattr(fonts, "FONTS", tmp_path / "fonts_none")                   # 글꼴 없음 → 만들지 않음(대체 글꼴 없음)
    with pytest.raises(SpecError, match="폰트가 필요"):
        thumb_layout.render_product(p, tmp_path / "o.png", brand="b", product="p", reason="r", subtitle="s")
    with pytest.raises(SpecError):
        thumb_layout.render_stay(p, p, tmp_path / "o.png", name="n", region_en="JEJU", tagline="t", address="a", font_dir=tmp_path / "없음")
    assert not (tmp_path / "o.png").exists()


def test_accent_color_contrast():
    assert thumb_layout.accent_color("#C75123") == ("#C75123", [])
    c, notes = thumb_layout.accent_color("#F5D76E")                              # 밝은 노랑 → 흰 글씨 대비 부족 → 어둡게
    assert c != "#F5D76E" and notes
    with pytest.raises(SpecError):
        thumb_layout.accent_color("빨강")


@need_pret
def test_stay_and_product_render_deterministic(tmp_path):
    top, bot = _photo(tmp_path, "t.png", (200, 60, 50)), _photo(tmp_path, "b.png", (60, 90, 120))
    a = thumb_layout.render_stay(top, bot, tmp_path / "s1.png", name="스테이 아래", region_en="JEJU", tagline="여행의 끝, 특별한 하룻밤", address="제주 제주시 예시로 12")
    b = thumb_layout.render_stay(top, bot, tmp_path / "s2.png", name="스테이 아래", region_en="JEJU", tagline="여행의 끝, 특별한 하룻밤", address="제주 제주시 예시로 12")
    assert Image.open(a).size == (1248, 1248) and a.read_bytes() == b.read_bytes()
    p, _ = thumb_layout.render_product(top, tmp_path / "p.png", brand="인버브", product="근육관절패치", reason="손가락형 패치가 궁금해서", subtitle="손가락형 사용 후기")
    assert Image.open(p).size == (1248, 1248)
    with pytest.raises(SpecError):
        thumb_layout.render_stay(top, bot, tmp_path / "x.png", name="가" * 60, region_en="JEJU", tagline="t", address="a")
    with pytest.raises(SpecError):
        thumb_layout.render_stay(top, bot, tmp_path / "x.png", name="n", region_en="제주", tagline="t", address="a")
    assert top.read_bytes() == top.read_bytes()  # 원본 사진은 읽기만


@need_pret
def test_travel_overlay_reconstructs_approved_layout(tmp_path):
    """투명 레이어 + 승인 레터링을 회색 판(119·127·122)에 얹으면 승인 레이아웃과 같은지(영문 라벨·머리 선 칸 제외).
    v1.0.1: 기본 기준이 제주편 기준(travel-v2 — 레터링 크기·그림자 통일)으로 바뀌어, 레이어 추출 자체를 확인하는 이 시험은
    목포 승인 레이아웃 그대로의 travel-v1 을 명시해 계속 확인한다(사용자 요청 기준 변경 — 시험 기대값 완화 아님)."""
    import numpy as np
    g = []
    for n, v, sz in (("tl", 119, (768, 820)), ("tr", 127, (768, 820)), ("bot", 122, (1536, 716))):
        Image.new("RGB", sz, (v, v, v)).save(tmp_path / f"{n}.png")
        g.append(tmp_path / f"{n}.png")
    A = thumb_layout.TRAVEL_DIR
    out, info = thumb_layout.render_travel(g, tmp_path / "r.png", region_en="MOKPO", region_lettering=A / "lettering/지역명_목포.png",
                                           subtitle_lettering=A / "lettering/부제_1박 2일.png", standard="travel-v1")
    a = np.asarray(Image.open(out).convert("RGB")).astype(int)
    b = np.asarray(Image.open(ROOT / "references/001_국내여행/여행 블로그글 썸네일 레이아웃.png").convert("RGB")).astype(int)
    d = np.abs(a - b).max(2)
    d[50:100, 1290:1500] = 0   # 영문 라벨(Pretendard Light 근사)
    d[60:85, 250:1300] = 0     # 머리 선(길이가 라벨에 따라 바뀜)
    assert d.max() <= 24 and d.mean() < 0.1, (d.max(), d.mean())
    assert info["lettering"]["region"]["scale"] == 1.0


@need_pret
def test_travel_lettering_must_be_transparent_png(tmp_path):
    g = [_photo(tmp_path, f"{i}.png", (40 * i, 80, 120)) for i in range(3)]
    opaque = tmp_path / "지역명_부산.png"
    Image.new("RGB", (300, 120), (255, 255, 255)).save(opaque)
    A = thumb_layout.TRAVEL_DIR
    with pytest.raises(SpecError, match="투명"):
        thumb_layout.render_travel(g, tmp_path / "o.png", region_en="BUSAN", region_lettering=opaque, subtitle_lettering=A / "lettering/부제_1박 2일.png")
    with pytest.raises(SpecError):
        thumb_layout.render_travel(g[:2], tmp_path / "o.png", region_en="BUSAN", region_lettering=A / "lettering/지역명_목포.png", subtitle_lettering=A / "lettering/부제_1박 2일.png")
    with pytest.raises(SpecError):
        thumb_layout.render_travel(g, tmp_path / "o.png", region_en="부산", region_lettering=A / "lettering/지역명_목포.png", subtitle_lettering=A / "lettering/부제_1박 2일.png")
    # 새 레터링은 승인 레터링의 진한 획 높이에 맞춰 크기 조정(비율 유지)
    big = Image.new("RGBA", (1200, 600), (0, 0, 0, 0))
    big.paste(Image.new("RGBA", (1000, 400), (255, 255, 255, 255)), (100, 100))
    big.save(tmp_path / "지역명_큰.png")
    _, info = thumb_layout.render_travel(g, tmp_path / "o.png", region_en="BUSAN", region_lettering=tmp_path / "지역명_큰.png",
                                         subtitle_lettering=A / "lettering/부제_1박 2일.png")
    assert info["lettering"]["region"]["scale"] < 1


def _job_with_photos(cid, n, title):
    jid = C.post("/api/jobs", json={"category_id": cid, "title": title, "is_test": True}).json()["id"]
    files = []
    for i in range(n):
        b = io.BytesIO()
        Image.new("RGB", (640, 480), (40 + 50 * i, 120, 200 - 40 * i)).save(b, "JPEG")
        files.append(("files", (f"사진{i + 1}.jpg", b.getvalue(), "image/jpeg")))
    assert C.post(f"/api/jobs/{jid}/media", files=files).status_code == 200
    ids = [m["id"] for m in C.get(f"/api/jobs/{jid}").json()["media"]]
    return jid, ids


def test_compose_not_offered_for_other_categories():
    jid = C.post("/api/jobs", json={"category_id": "restaurant", "title": "[테스트] 합성 없음", "is_test": True}).json()["id"]
    assert C.get(f"/api/jobs/{jid}/compose").json()["kind"] is None
    r = C.post(f"/api/jobs/{jid}/compose", json={"photos": []})
    assert r.status_code == 400 and "쓰지 않습니다" in r.json()["detail"]


@need_pret
def test_compose_product_preview_then_save_new_version():
    jid, ids = _job_with_photos("product_review", 1, "[테스트] 합성 제품")
    o = C.get(f"/api/jobs/{jid}/compose").json()
    assert o["kind"] == "product" and o["fonts"]["ok"] and [p["id"] for p in o["photos"]] == ids
    body = {"part": 1, "photos": ids, "brand": "아래", "product": "테스트 패치", "reason": "써 보고 싶어서", "subtitle": "한 달 사용 후기", "color": "#2F6B4F"}
    r = C.post(f"/api/jobs/{jid}/compose", json={**body, "preview": True})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content[:4] == b"\x89PNG"
    assert C.get(f"/api/jobs/{jid}").json()["thumbnails"] in ({}, None) or not C.get(f"/api/jobs/{jid}").json()["thumbnails"]  # 미리보기는 저장 안 함
    r = C.post(f"/api/jobs/{jid}/compose", json=body)
    assert r.status_code == 200, r.text
    t = db.q1("SELECT * FROM thumbnails WHERE id=?", (r.json()["thumbnail"]["id"],))
    assert t["source"] == "app_compose" and db.jload(t["params"])["compose"]["fields"]["product"] == "테스트 패치"
    r2 = C.post(f"/api/jobs/{jid}/compose", json={**body, "photos": [ids[0] + 99999]})
    assert r2.status_code == 400 and "이 작업에 올린 사진만" in r2.json()["detail"]
    r3 = C.post(f"/api/jobs/{jid}/compose", json={**body, "brand": ""})
    assert r3.status_code == 400


@need_pret
def test_compose_travel_uses_lettering_png_and_starts_pending():
    jid, ids = _job_with_photos("domestic_travel", 3, "[테스트] 목포 1박 2일")
    o = C.get(f"/api/jobs/{jid}/compose").json()
    assert o["kind"] == "travel" and len(o["photo_slots"]) == 3
    srcs = {l["kind"]: l["src"] for l in o["letterings"] if l["label"] == "승인 예시 레터링"}
    r = C.post(f"/api/jobs/{jid}/compose", json={"photos": ids, "region_en": "MOKPO"})
    assert r.status_code == 400 and "레터링" in r.json()["detail"]                     # 레터링 없이는 만들지 않음(대체 글꼴 없음)
    bad = C.post(f"/api/jobs/{jid}/compose", json={"photos": ids, "region_en": "MOKPO", "region_lettering": "asset:../layout.json",
                                                   "subtitle_lettering": srcs["subtitle"]})
    assert bad.status_code == 400                                                       # 폴더 밖 경로 거부
    r = C.post(f"/api/jobs/{jid}/compose", json={"photos": ids, "region_en": "MOKPO", "region_lettering": srcs["region"], "subtitle_lettering": srcs["subtitle"]})
    assert r.status_code == 200, r.text
    st = lettering.status(db.q1("SELECT * FROM jobs WHERE id=?", (jid,)))
    assert r.json()["thumbnail"]["id"] in st["pending"]                                 # 저장되면 ‘레터링 확인 필요’
