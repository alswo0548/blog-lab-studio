"""v0.8.1 회귀 테스트 — v0.8.0 독립 검수 결과 수정(SF-01~07·AI-01/02·DT-01).

모의 Codex만 사용(실제 AI 호출 0회). 숏폼 렌더가 필요한 테스트는 test_v080의 고정 자료(sf)를 그대로 쓴다.
"""
from __future__ import annotations

import json
import threading
import time as _time

import pytest

from test_backend import C, new_job  # noqa: F401
from test_v080 import _cur, _restaurant_job, sf  # noqa: F401
from app import db


# ───────────────────────── SF-05: 블로그 실패·취소·일부 완성 때 숏폼 자동 이어 제작 차단 ─────────────────────────

def _chain_job(sf, title, run="R-1", photos=3):
    """‘함께 제작’을 켠 맛집 작업 + 현재 제작(run)을 gen_state에 기록(블로그 Codex가 막 끝난 상태를 흉내)."""
    jid = _restaurant_job(sf["tmp"], title=title, photos=photos, video=False)
    assert C.post(f"/api/jobs/{jid}/shortform/with-blog", json={"on": True}).json()["with_blog"]
    j = db.q1("SELECT gen_state FROM jobs WHERE id=?", (jid,))
    gs = db.jload(j["gen_state"])
    gs["run"] = run
    with db.tx() as c:
        c.execute("UPDATE jobs SET gen_state=? WHERE id=?", (db.jdump(gs), jid))
    return jid


@pytest.fixture()
def spy(monkeypatch):
    """start_create 호출만 기록(실제 숏폼 제작은 하지 않음)."""
    from app.shortform import flow
    calls = []
    monkeypatch.setattr(flow, "start_create", lambda job, body: calls.append((job["id"], body)) or {"ok": True})
    return calls


def _wait_calls(calls, n, timeout=5.0):
    end = _time.time() + timeout
    while _time.time() < end and len(calls) < n:
        _time.sleep(0.05)
    return calls


def _chain(jid):
    j = db.q1("SELECT extra FROM jobs WHERE id=?", (jid,))
    return db.jload(j["extra"]).get("shortform_chain") or {}


def _skip_logs(jid):
    return db.q("SELECT * FROM shortform_log WHERE job_id=? AND kind='chain' ORDER BY id", (jid,))


DONE_OK = {"state": "done", "run": "R-1", "import": {"imported": ["result.md"], "manuscript_imported": True}}


@pytest.mark.parametrize("rec,code", [
    ({"state": "cancelled", "run": "R-1"}, "blog_cancelled"),
    ({"state": "failed", "run": "R-1", "reason": "no_output"}, "blog_failed"),
    ({"state": "failed", "run": "R-1", "reason": "limit"}, "blog_failed"),
    ({"state": "failed", "run": "R-1", "reason": "auth"}, "blog_failed"),
    ({"state": "failed", "run": "R-1", "reason": "network"}, "blog_failed"),
    ({"state": "failed", "run": "R-1", "reason": "guard"}, "blog_failed"),
    ({"state": "failed", "run": "R-1", "reason": "json"}, "blog_failed"),
    ({"state": "failed", "run": "R-1"}, "blog_failed"),
    ({"state": "partial", "run": "R-1", "import": {"imported": ["result.md"], "manuscript_imported": True}}, "blog_partial"),
    ({"state": "review", "run": "R-1", "import": {"imported": ["result.md"], "manuscript_imported": True}}, "blog_review"),
    ({"state": "weird", "run": "R-1"}, "blog_state_unknown"),
    ({"state": "done", "run": "R-1", "import": {"imported": ["thumb.png"], "manuscript_imported": False}}, "no_manuscript"),
    ({"state": "done", "run": "R-OLD", "import": {"imported": ["result.md"], "manuscript_imported": True}}, "stale_run"),
    ({"state": "done", "import": {"imported": ["result.md"], "manuscript_imported": True}}, "stale_run"),
])
def test_chain_blocked_for_each_reason(sf, spy, rec, code):
    """실패(no_output 포함)·취소·일부 완성·검수 필요·이번 원고 없음(이전 원고만 있음)·지난 제작 → 시작하지 않고 이유를 남김."""
    from app.shortform import flow
    jid = _chain_job(sf, f"[테스트] 체인 차단 {code} {rec.get('reason', '')}")
    assert C.get(f"/api/jobs/{jid}").json()["drafts"], "이전 원고가 있어도 이번 제작 실패를 성공으로 보지 않아야 함"
    flow.after_blog(jid, "initial", rec)
    _time.sleep(0.3)
    assert spy == []                                                  # 숏폼 시작 안 함
    ch = _chain(jid)
    assert ch["code"] == code and ch["started"] is False and ch["pending"] is False and ch["message"]
    assert "직접 시작" in ch["message"]                                 # 수동 제작 안내
    s = _cur(jid)
    assert not s["with_blog"] and not s.get("task")
    logs = _skip_logs(jid)
    assert logs and logs[-1]["state"] == "skip" and json.loads(logs[-1]["detail"])["code"] == code
    assert s["state"] == "none"                                       # 숏폼은 ‘미제작’ 그대로 — 수동 제작 가능


def test_chain_blocked_when_no_media(sf, spy):
    from app.shortform import flow
    jid = _chain_job(sf, "[테스트] 체인 자료 없음", photos=1)
    with db.tx() as c:
        c.execute("UPDATE media SET excluded=1 WHERE job_id=?", (jid,))
    flow.after_blog(jid, "initial", DONE_OK)
    _time.sleep(0.3)
    assert spy == [] and _chain(jid)["code"] == "no_media"


def test_chain_starts_once_on_normal_completion_and_ignores_duplicates(sf, spy, monkeypatch):
    """정상 완료 + 이번 원고 + 자료 → 한 번만 시작. 같은 run 알림이 동시에·다시 와도(재시작·중복 콜백) 두 번 시작하지 않음."""
    from app import codex_runner
    from app.shortform import flow
    monkeypatch.setattr(codex_runner, "is_running", lambda: False)
    jid = _chain_job(sf, "[테스트] 체인 정상")
    ts = [threading.Thread(target=flow.after_blog, args=(jid, "initial", dict(DONE_OK))) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    _wait_calls(spy, 1)
    _time.sleep(0.5)
    assert len(spy) == 1 and spy[0][0] == jid and spy[0][1]["trigger"] == "with_blog"
    ch = _chain(jid)
    assert ch["started"] is True and ch["code"] == "started" and ch["run"] == "R-1"
    # 사용자가 다시 ‘함께 제작’을 켜도 같은 run의 완료 알림이 또 오면 무시(새 블로그 제작 run에서만 동작)
    C.post(f"/api/jobs/{jid}/shortform/with-blog", json={"on": True})
    flow.after_blog(jid, "initial", dict(DONE_OK))
    _time.sleep(0.3)
    assert len(spy) == 1


def test_chain_revision_kind_and_non_restaurant_ignored(sf, spy):
    from app.shortform import flow
    jid = _chain_job(sf, "[테스트] 체인 수정 무시")
    flow.after_blog(jid, "revise", dict(DONE_OK))
    flow.after_blog(jid, "revision", dict(DONE_OK))
    _time.sleep(0.3)
    assert spy == [] and not _chain(jid) and _cur(jid)["with_blog"]   # 부분 수정은 반응하지 않고 설정도 그대로


def test_chain_pending_at_shutdown_is_not_restarted(sf, spy):
    """이어 시작을 기다리던 중 프로그램이 꺼짐 → 다음 시작 때 자동으로 다시 시작하지 않고 ‘중단’으로만 남김."""
    from app.shortform import flow
    jid = _chain_job(sf, "[테스트] 체인 중단")
    j = db.q1("SELECT extra FROM jobs WHERE id=?", (jid,))
    ex = db.jload(j["extra"])
    ex["shortform_with"] = False
    ex["shortform_chain"] = {"run": "R-1", "pending": True, "started": False, "code": "ok", "message": "준비"}
    with db.tx() as c:
        c.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(ex), jid))
    flow.startup()
    ch = _chain(jid)
    assert ch["pending"] is False and ch["code"] == "interrupted" and "직접 시작" in ch["message"]
    assert spy == []


def test_blog_finish_records_manuscript_imported_flag():
    """codex_flow가 ‘이번 제작에서 원고를 가져왔는지’를 결과 요약에 남긴다(숏폼 판단 근거)."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "app" / "codex_flow.py").read_text(encoding="utf-8")
    assert 'summary["manuscript_imported"] = got_ms' in src
    assert src.index('summary["manuscript_imported"]') < src.index("sf_flow.after_blog(job_id, kind, rec)")


# ───────────────────────── SF-06: 직접 고친 업로드 정보에도 같은 규칙 · 근거 실제 확인 ─────────────────────────

def _good(p):
    """규칙을 지킨 게시용 글(플랫폼별) — 위반을 하나씩 넣어 본다."""
    from app.shortform import captions as cap
    pc = cap.config()["platforms"][p]
    body = "\n\n".join(["다녀왔어요.", "직접 먹어 본 메뉴예요.", "📍테스트 식당", pc["cta"], " ".join(pc["fixed_hashtags"] + ["#테스트맛집"])])
    r = {"body": body}
    if p == "youtube":
        r.update(title="테스트 식당 방문 기록", studio_tags="테스트 맛집, 방문 기록")
    return r


@pytest.mark.parametrize("p", ["naver_clip", "youtube", "instagram"])
def test_rule_check_passes_clean_text(p):
    from app.shortform import captions as cap
    assert cap.rule_check(p, _good(p), "테스트 식당", {"url": ""}) == []


@pytest.mark.parametrize("p,mut,needle", [
    ("naver_clip", lambda r: r.update(body=r["body"].replace("#테스트맛집", "")), "해시태그가 없습니다"),  # v0.9.0: 고정 태그 없음
    ("instagram", lambda r: r.update(body=r["body"].replace("#ARAETOON", "")), "고정 해시태그 #ARAETOON"),
    ("youtube", lambda r: r.update(body=r["body"].replace("#아래로그", "")), "고정 해시태그 #아래로그"),
    ("naver_clip", lambda r: r.update(body=r["body"].replace("📍", "")), "📍는 장소명 앞에 한 번만"),
    ("naver_clip", lambda r: r.update(body=r["body"] + "\n📍또"), "📍는 장소명 앞에 한 번만"),
    ("naver_clip", lambda r: r.update(body=r["body"].replace("📍테스트 식당", "📍 다른곳")), "바로 뒤에 장소명"),
    ("instagram", lambda r: r.update(body=r["body"].replace("다녀왔어요.", "다녀왔어요 😋")), "이모티콘"),
    ("naver_clip", lambda r: r.update(body=r["body"].replace("다녀왔어요.", "아래툰이 다녀왔어요.")), "브랜드명(‘아래툰’)"),
    ("youtube", lambda r: r.update(title="ARAETOON 아래툰 먹방"), "브랜드명(‘아래툰’)"),
    ("naver_clip", lambda r: r.update(body=r["body"].replace("자세한 방문 후기는 아래 BLOG에서 만나보세요.", "")), "블로그 유도 문구"),
    ("instagram", lambda r: r.update(body="**굵게** " + r["body"]), "마크다운"),
    ("youtube", lambda r: r.update(title=""), "쇼츠 제목이 비었습니다"),
    ("youtube", lambda r: r.update(title="가" * 101), "쇼츠 제목이 101자"),
    ("youtube", lambda r: r.update(studio_tags=""), "스튜디오 태그가 비었습니다"),
    ("youtube", lambda r: r.update(studio_tags="#맛집, #테스트"), "#을 붙이지 않습니다"),
    ("youtube", lambda r: r.update(studio_tags="가" * 501), "스튜디오 태그가 501자"),
    ("instagram", lambda r: r.update(body=r["body"] + "\n" + "가" * 2200), "최대 2200자"),
    ("instagram", lambda r: r.update(body=r["body"] + " #a1 #a2 #a3 #a4"), "해시태그가 7개"),
    ("youtube", lambda r: r.update(body=r["body"] + "\nhttps://blog.naver.com/imin_96/999999999999"), "확인되지 않은 주소"),
    ("naver_clip", lambda r: r.update(body=r["body"] + "\nhttps://blog.naver.com/imin_96"), "콘텐츠 링크"),
])
def test_rule_check_catches_each_violation(p, mut, needle):
    from app.shortform import captions as cap
    r = _good(p)
    mut(r)
    v = cap.rule_check(p, r, "테스트 식당", {"url": ""})
    assert any(needle in x for x in v), v


def test_rule_check_allows_real_post_url_outside_clip():
    from app.shortform import captions as cap
    r = _good("youtube")
    r["body"] += "\nhttps://blog.naver.com/imin_96/224497351181"
    assert cap.rule_check("youtube", r, "테스트 식당", {"url": "https://blog.naver.com/imin_96/224497351181"}) == []


def test_check_assembled_blocks_auto_text_and_only_warns_confirmed_edits():
    from app.shortform import captions as cap
    good = {p: _good(p) | {"hashtags": [], "label": p} for p in cap.PLATFORMS}
    for p in cap.PLATFORMS:
        good[p]["rule_violations"] = cap.rule_check(p, good[p], "테스트 식당", {})
    a = {"blog": {"url": ""}, "platforms": good}
    assert cap.check_assembled(a) == []
    bad = dict(good["naver_clip"], body=good["naver_clip"]["body"].replace("📍", ""))
    bad["rule_violations"] = cap.rule_check("naver_clip", bad, "테스트 식당", {})
    a["platforms"]["naver_clip"] = bad
    assert cap.check_assembled(a)                                       # 자동 작성본 위반 → 등록 차단
    bad["edited"], bad["rules_confirmed"] = True, True
    assert cap.check_assembled(a) == []                                 # 사용자가 확인한 직접 수정 → 막지 않음(글 그대로)
    assert any("확인함" in w for w in cap.edited_warnings(a))
    bad["rules_confirmed"] = False
    assert any("확인 필요" in w for w in cap.edited_warnings(a))


@pytest.mark.parametrize("value,source,ok", [
    ("따뜻한 국물", "원고 1편", True),
    ("반찬이 깔끔하게", "원고 1편 문장", True),
    ("테스트시 테스트로 1", "질문지(모의)", False),        # 근거 표기는 있지만 실제 자료에 없는 값
    ("따뜻한 국물", "", False),                         # 근거 없음
    ("따뜻한 국물", "그냥 내가 앎", False),              # 확인할 수 없는 근거 표기
])
def test_source_must_exist_in_questionnaire_or_manuscript(sf, value, source, ok):
    from app.shortform import captions as cap
    jid = _restaurant_job(sf["tmp"], title="[테스트] 근거 확인 식당", photos=1, video=False)
    job = db.q1("SELECT * FROM jobs WHERE id=?", (jid,))
    got, why = cap.verify_value(value, source, cap.source_corpus(job))
    assert got is ok, why


def test_unverified_info_is_kept_out_of_post_text(sf):
    from app.shortform import captions as cap
    from mock_shortform import captions as mock_caps
    jid = _restaurant_job(sf["tmp"], title="[테스트] 근거 조립 식당", photos=1, video=False)
    job = db.q1("SELECT * FROM jobs WHERE id=?", (jid,))
    raw = mock_caps("근거 조립 식당")
    raw["place"]["info"].append({"label": "예약·방문 참고", "value": "따뜻한 국물", "source": "원고 1편", "needs_check": False})
    c = cap.validate(raw)
    a = cap.assemble(c, job, {})
    body = a["platforms"]["naver_clip"]["body"]
    assert "테스트시 테스트로 1" not in body and "11:00~21:00" not in body   # 원고·질문지에 없는 값은 게시용 글에서 뺌
    assert "예약·방문 참고: 따뜻한 국물" in body                              # 확인된 값은 그대로
    assert any("테스트시 테스트로 1" in x and "근거 확인 안 됨" in x for x in a["check_needed"])
    assert {u["value"] for u in a["unverified"]} == {"테스트시 테스트로 1", "11:00~21:00"}
    assert c["place"]["info"][0].get("verified") is None                       # 재료 원본은 바꾸지 않음


@pytest.fixture(scope="module")
def made81(sf):
    """빠른 인코딩(veryfast)으로 숏폼 v001 하나(업로드 정보 수정 흐름용)."""
    from test_v080 import _wait_sf
    jid = _restaurant_job(sf["tmp"], title="[테스트] 업로드 규칙 식당", photos=4, video=False)
    r = C.post(f"/api/jobs/{jid}/shortform/create", json={})
    assert r.status_code == 200, r.text
    s = _wait_sf(jid, 600)
    assert s["task"]["state"] == "done", s["task"]
    return {"jid": jid}


def test_edit_violating_rules_needs_confirmation_and_is_saved_verbatim(sf, made81):
    from test_v080 import _wait_sf, _video_sha
    jid = made81["jid"]
    s0 = _cur(jid)
    sha0 = _video_sha(s0)
    v0 = s0["current_version"]
    body = s0["current"]["captions"]["platforms"]["naver_clip"]["body"].replace("📍", "") + "\n아래툰 😋 #a1 #a2 #a3 #a4 #a5 #a6"
    r = C.post(f"/api/jobs/{jid}/shortform/captions", json={"mode": "edit", "overrides": {"naver_clip": {"body": body}}})
    assert r.status_code == 409, r.text
    d = r.json()["detail"]
    assert d["code"] == "caption_rules"
    v = " ".join(d["violations"]["naver_clip"])
    for needle in ("해시태그가", "📍", "이모티콘", "아래툰"):
        assert needle in v, v
    assert _cur(jid)["current_version"] == v0                                 # 확인 전에는 저장 안 함
    r = C.post(f"/api/jobs/{jid}/shortform/captions", json={"mode": "edit", "overrides": {"naver_clip": {"body": body}}, "confirm_rules": True})
    assert r.status_code == 200, r.text
    s = _wait_sf(jid)
    assert s["task"]["state"] == "done", s["task"]
    nv = s["current"]["captions"]["platforms"]["naver_clip"]
    assert nv["body"] == body and nv["edited"] and nv["rules_confirmed"]      # 사용자의 글을 고치지 않음
    assert any("기본 규칙과 다릅니다" in w for w in nv["warnings"])
    assert _video_sha(s) == sha0                                               # 영상은 다시 만들지 않음
    tl = json.loads((__import__("pathlib").Path(s["current"]["dir"]) / "timeline.json").read_text(encoding="utf-8"))
    conf = tl["captions"]["overrides"]["naver_clip"]["confirmed"]
    assert conf["hash"] and conf["violations"]
    # 규칙을 지킨 수정은 확인 없이 바로 저장
    ok_body = s["current"]["captions"]["platforms"]["instagram"]["body"].replace("다녀온", "들른")
    r = C.post(f"/api/jobs/{jid}/shortform/captions", json={"mode": "edit", "overrides": {"instagram": {"body": ok_body}}})
    assert r.status_code == 200, r.text
    assert _wait_sf(jid)["task"]["state"] == "done"


def test_ai_regenerate_keeps_user_edits_by_default(sf, made81):
    from test_v080 import _wait_sf, _video_sha
    jid = made81["jid"]
    s0 = _cur(jid)
    sha0 = _video_sha(s0)
    edited = {p: r["body"] for p, r in s0["current"]["captions"]["platforms"].items() if r.get("edited")}
    assert edited, "앞 테스트에서 직접 고친 글이 있어야 함"
    r = C.post(f"/api/jobs/{jid}/shortform/captions", json={"mode": "ai", "request": "더 담백하게"})
    assert r.status_code == 200, r.text
    s = _wait_sf(jid)
    assert s["task"]["state"] == "done", s["task"]
    for p, b in edited.items():
        assert s["current"]["captions"]["platforms"][p]["body"] == b and s["current"]["captions"]["platforms"][p]["edited"]
    assert _video_sha(s) == sha0


# ───────────────────────── SF-01·SF-02: 새 제작 기준 food-tempo-20s-cta-v2(모범 영상 ARAETOON_001_REFERENCE) ─────────────────────────

def _tl(s):
    from pathlib import Path
    return json.loads((Path(s["current"]["dir"]) / "timeline.json").read_text(encoding="utf-8"))


def test_v2_is_default_for_new_creation_and_v1_kept_unchanged():
    from app.shortform import assets
    assert assets.STANDARD_ID == "food-tempo-20s-cta-v2" and assets.LEGACY_STANDARD_ID == "food-tempo-18s-v1"
    v1 = assets.standard("food-tempo-18s-v1")
    v2 = assets.standard("food-tempo-20s-cta-v2")
    # v0.8.0 커밋(60a8e2f)의 이전 기준 파일과 같은 내용 — 덮어쓰지 않고 새 기준 파일을 따로 둠
    import hashlib
    raw = (assets.STANDARD_DIR / "food-tempo-18s-v1.json").read_bytes().replace(b"\r\n", b"\n")   # 줄바꿈 방식 차이는 무시
    assert hashlib.sha256(raw).hexdigest() == "914b3c9cefd584a28bdc21d4e43ff88ebdfdce6aa1e3ee25399ae52d11793c6c"
    # 이전 기준 파일은 그대로(좌표 239·엔딩 최대 1.5초) — 과거 완성본 검수 기준을 바꾸지 않음
    assert v1["layout"]["intro_overlay"]["brand_xy"][1] == 239 and v1["tempo"]["scene_frames"]["ENDING"][1] == 45
    io = v2["layout"]["intro_overlay"]
    assert (io["brand_xy"], io["title_xy"], io["label_xy"]) == ([88, 464], [88, 541], [88, 665])   # 모범 영상 좌표, 추가 오프셋 없음
    assert v2["ending"]["lines"] == ["자세한 후기는", "아래 본문에서 봐요!"]
    assert v2["tempo"]["reference_seconds"] == {"hook": 1.5, "intro": 2.0, "food_and_visit": 13.5, "ending": 3.0}
    assert v2["tempo"]["allowed_frames"] == [450, 600] and v2["tempo"]["scene_frames"]["ENDING"][0] >= 75
    d = v2["layout"]["dialogue"]
    assert (d["px"], d["tracking_px"], d["line_step"], d["padding_x"], d["padding_y"]) == (43, 2, 50, 58, 36)
    # 자동 제작·부분 수정이 같은 기준(프롬프트 포함)을 읽음
    assert v2["prompts"]["auto"] == "prompt_auto_v2.txt" and v2["prompts"]["revise"] == "prompt_revise_v2.txt"
    assert v2["video"]["crf"] == 16 and v2["video"]["preset"] == "slow"                               # SF-04 고화질 그대로


def test_v2_new_creation_follows_reference_layout_and_ending(sf, made81):
    s = _cur(made81["jid"])
    assert s["current"]["standard"]["id"] == "food-tempo-20s-cta-v2" and s["current"]["standard"]["is_current"]
    tl = _tl(s)
    assert tl["standard_id"] == "food-tempo-20s-cta-v2"
    assert 450 <= tl["total_frames"] <= 600
    end = tl["scenes"][-1]
    assert end["type"] == "ENDING" and end["lines"] == ["자세한 후기는", "아래 본문에서 봐요!"]
    assert end["actor"]["asset_key"].startswith("arae_") and end["actor"]["position"] == "ending_cta" and end["frames"] >= 75
    food_only = [x for x in tl["scenes"] if x["type"] == "FOOD" and not x.get("actor") and not x["lines"]]
    assert food_only and all(x["frames"] <= 45 for x in food_only)
    from pathlib import Path
    ver = json.loads((Path(s["current"]["dir"]) / "verification.json").read_text(encoding="utf-8"))
    checks = ver["video"]["checks"]
    def chk(prefix):
        k = next(k for k in checks if k.startswith(prefix))
        return checks[k]
    assert chk("도입 두 컷 공통 타이틀")["pass"], chk("도입 두 컷 공통 타이틀")
    assert chk("업로드 카드 비율 미리보기")["pass"], chk("업로드 카드 비율 미리보기")
    assert chk("마지막 대사 유지 시간")["pass"] and chk("본문 안내 엔딩")["pass"]
    v = next(x for x in s["versions"] if x["version"] == s["current_version"])
    assert v["standard_id"] == "food-tempo-20s-cta-v2" and "v2" in (v["prompt_version"] or "")


def test_v2_intro_title_and_crop_checks_detect_old_coordinates(sf):
    from app.shortform import assets, verify
    rows = [{"id": "S01", "overlay": {"title": "숯불장어 한 점", "label": "뭘 얹어 먹을까?"}},
            {"id": "S02", "overlay": {"title": "의당 임꺽정장어", "label": "남양주 퇴계원역 앞"}}]
    tok = assets._ACTIVE.set("food-tempo-20s-cta-v2")
    try:
        assert verify.intro_title_check(rows)["same"]
        assert verify.preview_crop_check(rows)["pass"]
        boxes = verify.intro_title_check(rows)["boxes"]["S01"]
        assert 460 <= boxes["logo"]["bbox"][1] <= 470 and 535 <= boxes["title"]["bbox"][1] <= 560
    finally:
        assets._ACTIVE.reset(tok)
    # 이전 좌표(v1, y239)는 1:1 카드 미리보기에서 로고·제목이 잘림 → SF-01 문제를 검사가 잡아냄
    tok = assets._ACTIVE.set("food-tempo-18s-v1")
    try:
        v1 = assets.standard()
        v1 = json.loads(json.dumps(v1))
        v1["layout"]["preview_crops"] = assets.standard("food-tempo-20s-cta-v2")["layout"]["preview_crops"]
        import unittest.mock as um
        with um.patch.object(assets, "standard", lambda sid=None: v1):
            r = verify.preview_crop_check(rows)
        assert not r["pass"] and "1:1" in r["detail"] and "logo" in r["detail"]
    finally:
        assets._ACTIVE.reset(tok)


def test_v2_ending_lines_cannot_be_changed_by_revision(sf, made81):
    s = _cur(made81["jid"])
    end = _tl(s)["scenes"][-1]
    r = C.post(f"/api/jobs/{made81['jid']}/shortform/revise",
               json={"mode": "direct", "kinds": ["lines"], "targets": [end["id"]],
                     "changes": [{"target": end["id"], "field": "lines", "new": ["다른 문구로", "바꿔 볼까?"]}]})
    from test_v080 import _wait_sf
    if r.status_code == 200:
        t = _wait_sf(made81["jid"])["task"]
        assert t["state"] != "done" and "엔딩 대사는 제작 기준 문구" in json.dumps(t, ensure_ascii=False)
    else:
        assert "엔딩 대사는 제작 기준 문구" in r.text
    assert _cur(made81["jid"])["current_version"] == s["current_version"]      # 이전 결과 그대로


def test_v1_result_revision_keeps_v1_standard(sf, monkeypatch):
    """v0.8.0(기준 v1)으로 만든 결과를 고치면 v1 기준 그대로(좌표·엔딩 길이) — 과거 완성본 기준을 바꾸지 않음."""
    from app.shortform import assets
    from test_v080 import _wait_sf, _video_sha
    monkeypatch.setattr(assets, "STANDARD_ID", assets.LEGACY_STANDARD_ID)
    jid = _restaurant_job(sf["tmp"], title="[테스트] 이전 기준 식당", photos=4, video=False)
    r = C.post(f"/api/jobs/{jid}/shortform/create", json={})
    assert r.status_code == 200, r.text
    s = _wait_sf(jid, 600)
    assert s["task"]["state"] == "done", s["task"]
    monkeypatch.undo()                                       # 이제 새 기본은 v2
    assert assets.STANDARD_ID == "food-tempo-20s-cta-v2"
    tl0 = _tl(s)
    assert tl0["standard_id"] == "food-tempo-18s-v1" and tl0["scenes"][-1]["frames"] <= 30
    s2 = _cur(jid)
    assert s2["current"]["standard"]["id"] == "food-tempo-18s-v1" and not s2["current"]["standard"]["is_current"]
    sha0 = _video_sha(s2)
    th = tl0["thumbnails"][0]["key"]
    r = C.post(f"/api/jobs/{jid}/shortform/revise", json={"mode": "direct", "kinds": ["thumbnail"], "targets": [f"thumb:{th}"],
                                                            "changes": [{"target": f"thumb:{th}", "field": "line1", "new": "이전 기준 유지"}]})
    assert r.status_code == 200, r.text
    s3 = _wait_sf(jid)
    assert s3["task"]["state"] == "done", s3["task"]
    tl1 = _tl(s3)
    assert tl1["standard_id"] == "food-tempo-18s-v1" and tl1["scenes"][-1]["frames"] == tl0["scenes"][-1]["frames"]
    assert _video_sha(s3) == sha0


# ───────────────────────── SF-03: 썸네일·표지(커버) ─────────────────────────

def test_cover_guide_and_crop_check(sf, made81):
    jid = made81["jid"]
    info = C.get(f"/api/jobs/{jid}/shortform/cover").json()
    g = info["guide"]
    assert g["version"] == "cover-guide-v1" and g["verified"] is False                 # 실제 플랫폼 화면 확인 전 — 확인 필요로 표시
    assert set(g["platforms"]) == {"naver_clip", "youtube", "instagram"}
    assert g["platforms"]["instagram"]["external_image"] == "supported"
    assert {g["platforms"][p]["external_image"] for p in ("youtube", "naver_clip")} == {"check_needed"}
    chk = info["check"]
    assert sorted(chk["thumbs"]) == list("ABCDEF") and all(len(t["crops"]) == len(g["preview_crops"]) for t in chk["thumbs"].values())
    assert chk["first_frame"]["safe"] is True                                            # v2 도입 타이틀은 모든 카드 비율에서 보임
    sq = next(r for r in chk["thumbs"]["A"]["crops"] if r["ratio"] == [1, 1])
    assert "logo" in sq["cut"]                                                           # 썸네일 로고(y229)는 1:1 미리보기에서 잘림 — 안내만(디자인 그대로)
    assert info["recommended"] and info["cover"] is None


def test_selected_thumbnail_single_download_without_rerender(sf, made81):
    from test_v080 import _video_sha
    jid = made81["jid"]
    s0 = _cur(jid)
    v0, sha0, n0 = s0["current_version"], _video_sha(s0), len(s0["versions"])
    assert C.post(f"/api/jobs/{jid}/shortform/select", json={"key": ""}).status_code == 200
    r = C.get(f"/api/jobs/{jid}/shortform/download", params={"what": "thumb"})
    assert r.status_code == 409 and "고른 썸네일이 없습니다" in r.text
    rec = s0["current"]["recommended"]
    pick = next(k for k in "ABCDEF" if k != rec)                                         # 추천과 다른 후보를 고름
    assert C.post(f"/api/jobs/{jid}/shortform/select", json={"key": pick}).status_code == 200
    r = C.get(f"/api/jobs/{jid}/shortform/download", params={"what": "thumb"})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    from urllib.parse import unquote
    assert f"썸네일{pick}_선택.jpg" in unquote(r.headers["content-disposition"])
    from pathlib import Path
    assert r.content == (Path(s0["current"]["dir"]) / "thumbnails" / f"{pick}.jpg").read_bytes()
    r2 = C.get(f"/api/jobs/{jid}/shortform/download", params={"what": "thumb", "key": rec})
    assert r2.status_code == 200 and f"썸네일{rec}_후보.jpg" in unquote(r2.headers["content-disposition"])
    assert C.get(f"/api/jobs/{jid}/shortform/download", params={"what": "thumb", "key": "Z"}).status_code == 400
    s1 = _cur(jid)
    assert s1["current_version"] == v0 and len(s1["versions"]) == n0 and _video_sha(s1) == sha0   # 고르기·받기만으로 다시 렌더 안 함
    assert s1["current"]["selected"] == pick and s1["current"]["recommended"] == rec            # 추천·선택 따로


def test_cover_is_not_an_ai_revise_kind(sf, made81):
    r = C.post(f"/api/jobs/{made81['jid']}/shortform/revise", json={"mode": "ai", "kinds": ["cover"], "request": "표지 바꿔"})
    assert r.status_code == 400 and "직접 고르세요" in r.text


def test_cover_first_frame_new_version_only_on_request(sf, made81):
    from pathlib import Path
    from test_v080 import _wait_sf, _video_sha, _direct
    jid = made81["jid"]
    s0 = _cur(jid)
    v0, sha0, dir0 = s0["current_version"], _video_sha(s0), Path(s0["current"]["dir"])
    pick = s0["current"]["selected"] or "A"
    s = _direct(jid, ["cover"], [{"target": "cover", "field": "thumb", "new": pick}])
    assert s["current_version"] == v0 + 1 and s["current"]["cover"] == pick
    tl = _tl(s)
    assert tl["cover"] == {"thumb": pick, "frames": 1} and tl["total_frames"] == _tl(s0)["total_frames"]
    ver = json.loads((Path(s["current"]["dir"]) / "verification.json").read_text(encoding="utf-8"))
    ck = next(v for k, v in ver["video"]["checks"].items() if k.startswith("첫 프레임 표지"))
    assert ck["pass"], ck
    assert _video_sha(s) != sha0 and ver["video"]["frames"] == tl["total_frames"]
    assert _video_sha(s0) == sha0 and dir0.is_dir()                                     # 이전 버전 그대로
    f0 = C.get(f"/api/jobs/{jid}/shortform/frame0")
    assert f0.status_code == 200 and f0.content[:2] == b"\xff\xd8"
    # 표지로 쓴 썸네일 글자만 바꿔도 첫 프레임이 달라지므로 영상을 다시 만든다
    sha1 = _video_sha(s)
    s2 = _direct(jid, ["thumbnail"], [{"target": f"thumb:{pick}", "field": "line1", "new": "표지 글자 수정"}], [f"thumb:{pick}"])
    ver2 = json.loads((Path(s2["current"]["dir"]) / "verification.json").read_text(encoding="utf-8"))
    assert ver2["scope"] == "video" and _video_sha(s2) != sha1
    assert next(v for k, v in ver2["video"]["checks"].items() if k.startswith("첫 프레임 표지"))["pass"]
    # 표지 해제도 새 버전으로만
    s3 = _direct(jid, ["cover"], [{"target": "cover", "field": "thumb", "new": ""}])
    assert s3["current"]["cover"] is None and "cover" not in _tl(s3)
    d = C.get(f"/api/jobs/{jid}/shortform/compare", params={"v": s3["current_version"]}).json()
    assert any(x["target"] == "cover" for x in (d.get("changes") or d.get("diff") or []))


# ───────────────────────── SF-07: 숏폼 프롬프트 관리 ─────────────────────────

@pytest.fixture()
def pstore():
    from app.shortform import prompt_store
    p = prompt_store.path()
    if p.exists():
        p.unlink()
    yield prompt_store
    for f in p.parent.glob("shortform_prompts*"):
        f.unlink()


def test_prompt_overview_builtin_and_slot_validation(pstore):
    from app.shortform import assets
    r = C.get("/api/shortform/prompts").json()
    assert r["standard"] == "food-tempo-20s-cta-v2" and [x["name"] for x in r["items"]] == ["auto", "revise", "captions"]
    auto = r["items"][0]
    assert auto["builtin"]["version"].startswith("shortform-auto v2") and not auto["active"] and "<<QA>>" in auto["slots"]
    # 채움 자리가 빠진 글은 저장하지 않음(파일도 만들지 않음 — 마지막 정상 = 기본 프롬프트 그대로)
    bad = auto["builtin"]["text"].replace("<<QA>>", "")
    x = C.put("/api/shortform/prompts/auto", json={"text": bad})
    assert x.status_code == 400 and "<<QA>>" in x.text and not pstore.path().exists()
    x = C.put("/api/shortform/prompts/auto", json={"text": auto["builtin"]["text"] + "\n<<NEW_SLOT>>"})
    assert x.status_code == 400 and "모르는 채움 자리" in x.text
    assert C.put("/api/shortform/prompts/auto", json={"text": "   "}).status_code == 400
    assert assets.prompt_text("auto")[1] == auto["builtin"]["version"]


def test_prompt_save_versions_use_and_restore(pstore):
    from app.shortform import assets
    base = C.get("/api/shortform/prompts").json()["items"][0]["builtin"]["text"]
    t1 = base + "\n[사용자 추가 지시 1] 음식 컷을 조금 더 길게 고려하세요.\n"
    r = C.put("/api/shortform/prompts/auto", json={"text": t1, "note": "첫 수정"})
    assert r.status_code == 200, r.text
    it = r.json()["items"][0]
    assert it["active"] and [v["v"] for v in it["versions"]] == [1] and it["effective_version"].endswith("사용자 v1")
    body, ver = assets.prompt_text("auto")
    assert "[사용자 추가 지시 1]" in body and "사용자 v1" in ver and pstore.sha(t1)[:12] in ver
    # 같은 글을 다시 저장하면 새 버전을 만들지 않음, 다른 글이면 새 버전
    C.put("/api/shortform/prompts/auto", json={"text": t1})
    t2 = t1.replace("지시 1", "지시 2")
    it = C.put("/api/shortform/prompts/auto", json={"text": t2}).json()["items"][0]
    assert [v["v"] for v in it["versions"]] == [1, 2]
    # 이전 버전 다시 사용 → 그 내용으로 새 버전 3(기록은 그대로)
    it = C.post("/api/shortform/prompts/auto/use", json={"v": 1}).json()["items"][0]
    assert [v["v"] for v in it["versions"]] == [1, 2, 3] and it["versions"][-1]["text"] == t1
    # 다른 프롬프트(부분 수정·업로드 정보)는 그대로
    assert "사용자" not in assets.prompt_text("revise")[1] and "사용자" not in assets.prompt_text("captions")[1]
    # 이전 기준(v1) 결과를 고칠 때는 사용자 글을 쓰지 않음(그 기준의 내장 프롬프트)
    tok = assets._ACTIVE.set("food-tempo-18s-v1")
    try:
        assert assets.prompt_text("auto")[1].startswith("shortform-auto v1")
    finally:
        assets._ACTIVE.reset(tok)
    # 기본값으로 복원 — 기록은 남기고 내장 프롬프트 사용
    it = C.post("/api/shortform/prompts/auto/default").json()["items"][0]
    assert not it["active"] and len(it["versions"]) == 3
    assert "[사용자 추가 지시" not in assets.prompt_text("auto")[0]


def test_prompt_versions_keep_30_and_numbering_continues(pstore):
    base = C.get("/api/shortform/prompts").json()["items"][2]["builtin"]["text"]
    for i in range(33):
        assert C.put("/api/shortform/prompts/captions", json={"text": base + f"\n추가 {i}\n"}).status_code == 200
    it = C.get("/api/shortform/prompts").json()["items"][2]
    assert len(it["versions"]) == 30 and it["versions"][0]["v"] == 4 and it["versions"][-1]["v"] == 33


def test_prompt_damaged_file_blocks_and_is_not_overwritten(pstore, sf):
    from app.shortform import flow
    p = pstore.path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{ 손상된 내용", encoding="utf-8")
    raw = p.read_bytes()
    r = C.get("/api/shortform/prompts").json()
    assert r["error"] and "덮어쓰지 않았습니다" in r["error"]
    with pytest.raises(Exception) as ei:
        flow._prompt_ok("auto")
    assert getattr(ei.value, "status_code", None) == 409
    base = r["items"][0]["builtin"]["text"]
    x = C.put("/api/shortform/prompts/auto", json={"text": base + "\n추가\n"})
    assert x.status_code == 409 and p.read_bytes() == raw                                  # 손상 파일을 덮어쓰지 않음
    jid = _restaurant_job(sf["tmp"], title="[테스트] 프롬프트 손상 식당", photos=3, video=False)
    s = C.post(f"/api/jobs/{jid}/shortform/create", json={})
    assert s.status_code == 409 and "숏폼 프롬프트 파일" in s.text                           # Codex를 부르기 전에 멈춤
    # 기본값으로 복원 → 손상 파일은 보관용 이름으로 바꿔 두고 새로 시작
    assert C.post("/api/shortform/prompts/auto/default").status_code == 200
    kept = list(p.parent.glob("shortform_prompts.damaged-*"))
    assert kept and kept[0].read_bytes() == raw and C.get("/api/shortform/prompts").json()["error"] is None


def test_prompt_version_recorded_per_episode(pstore, sf):
    from test_v080 import _wait_sf
    base = C.get("/api/shortform/prompts").json()["items"][0]["builtin"]["text"]
    assert C.put("/api/shortform/prompts/auto", json={"text": base + "\n[회차 기록 확인용 사용자 지시]\n"}).status_code == 200
    jid = _restaurant_job(sf["tmp"], title="[테스트] 프롬프트 기록 식당", photos=4, video=False)
    r = C.post(f"/api/jobs/{jid}/shortform/create", json={})
    assert r.status_code == 200, r.text
    s = _wait_sf(jid, 600)
    assert s["task"]["state"] == "done", s["task"]
    v = next(x for x in s["versions"] if x["version"] == s["current_version"])
    assert "shortform-auto v2" in v["prompt_version"] and "사용자 v1" in v["prompt_version"]


# ───────────────────────── AI-01/02: 작업별 모델·추론 강도 추천 ─────────────────────────

def _vreq(jid, kind=None):
    rows = db.q("SELECT kind, request FROM shortform_versions WHERE job_id=? ORDER BY version", (jid,))
    rows = [r for r in rows if kind is None or r["kind"] == kind]
    return db.jload(rows[-1]["request"])


def test_policy_table_maps_to_cli_model_ids(sf):
    r = C.get("/api/ai/policy").json()
    t = {x["task"]: x for x in r["tasks"]}
    assert t["sf_create_new"]["level"] == "high" and t["sf_create_new"]["model"] == "model-top" and t["sf_create_new"]["effort"] == "high"
    assert t["sf_create_new"]["model_name"] == "Model Top"                                  # 화면 이름 ≠ 모델 ID — 실행은 ID
    assert t["blog_general"]["effort"] == "medium" and t["sf_create_repeat"]["effort"] == "medium"
    assert t["sf_revise_simple"]["effort"] == "low" and t["sf_revise_complex"]["effort"] == "high"
    assert t["blog_ai_dev"]["effort"] == "high" and t["dev_log"]["effort"] == "high" and t["instatoon_story"]["effort"] == "high"
    assert t["sf_captions"]["effort"] in ("low", "medium")
    assert t["direct_edit"]["no_ai"] and t["direct_edit"]["model"] is None
    assert {m["slug"] for m in r["models"]} == {"model-top", "model-small"}                  # 숨김 모델은 목록에 없음


def test_policy_nearest_supported_effort():
    from app import model_policy
    ms = {"models": [{"slug": "m1", "name": "M1", "efforts": ["low", "medium"], "default_effort": "low", "retiring": None, "priority": 1}],
          "recommended": {"model": "m1", "effort": "medium"}}
    r = model_policy.recommend("sf_create_new", ms)
    assert r["model"] == "m1" and r["effort"] == "medium" and "high를 지원하지 않아" in r["note"]
    assert model_policy.recommend("sf_revise_simple", ms)["effort"] == "low"
    assert model_policy.recommend("sf_create_new", {"models": [], "recommended": None})["model"] is None


def test_policy_revise_task_and_choice_endpoint(sf, made81):
    from app import model_policy
    assert model_policy.revise_task(["lines"], ["S03"]) == "sf_revise_simple"
    assert model_policy.revise_task(["lines"], ["S03", "S04"]) == "sf_revise_complex"
    assert model_policy.revise_task(["scene", "media"], []) == "sf_revise_complex"
    jid = made81["jid"]
    r = C.get(f"/api/jobs/{jid}/ai-choice", params={"task": "sf_revise", "kinds": "lines", "targets": "S03"}).json()
    assert r["task"] == "sf_revise_simple" and r["recommend"]["effort"] == "low"
    r = C.get(f"/api/jobs/{jid}/ai-choice", params={"task": "sf_revise", "kinds": "intro,media"}).json()
    assert r["task"] == "sf_revise_complex" and r["recommend"]["effort"] == "high"


def test_create_records_requested_model_and_saves_per_job(sf, made81):
    jid = made81["jid"]
    rq = _vreq(jid, "create")
    assert rq["model"] == "model-top" and rq["effort"] == "high"                             # 새 숏폼 기획 → High(실제 요청 값 기록)
    assert rq["ai"]["task"] == "sf_create_new" and rq["ai"]["source"] == "recommended"
    assert rq["ai"]["recommended"] == {"model": "model-top", "effort": "high", "level": "high"}
    j = db.q1("SELECT extra FROM jobs WHERE id=?", (jid,))
    saved = db.jload(j["extra"])["ai_choice"]["sf_create_new"]
    assert saved["model"] == "model-top" and saved["effort"] == "high"
    ch = C.get(f"/api/jobs/{jid}/ai-choice", params={"task": "sf_create_new"}).json()
    assert ch["saved"]["effort"] == "high"
    # 업로드 정보 다시 쓰기(AI)는 업로드 정보 정책으로 따로
    rq = _vreq(jid, "captions")
    if rq.get("mode") == "captions_ai":
        assert rq["ai"]["task"] == "sf_captions" and rq["effort"] == rq["ai"]["recommended"]["effort"]


def test_user_choice_saved_and_unsupported_rejected_with_guidance(sf, made81):
    from app import model_policy
    jid = made81["jid"]
    job = db.q1("SELECT * FROM jobs WHERE id=?", (jid,))
    c = model_policy.resolve(job, "sf_captions", {"model": "model-small", "effort": "low"})
    assert c == {"task": "sf_captions", "model": "model-small", "effort": "low", "source": "user",
                 "recommended": {"model": "model-top", "effort": "medium", "level": "medium"}}
    model_policy.remember(jid, c)
    job = db.q1("SELECT * FROM jobs WHERE id=?", (jid,))
    c2 = model_policy.resolve(job, "sf_captions", {})                                        # 값을 안 보내면 이 작업의 저장값
    assert (c2["model"], c2["effort"], c2["source"]) == ("model-small", "low", "saved")
    with pytest.raises(ValueError) as ei:
        model_policy.resolve(job, "sf_captions", {"model": "Model Top", "effort": "high"})    # 화면 이름은 모델 ID가 아님
    assert "확인되지 않은 모델" in str(ei.value) and "추천값으로 복원" in str(ei.value)
    with pytest.raises(ValueError) as ei:
        model_policy.resolve(job, "sf_captions", {"model": "model-small", "effort": "high"})
    assert "지원하지 않는 추론 강도" in str(ei.value)
    r = C.post(f"/api/jobs/{jid}/shortform/captions", json={"mode": "ai", "model": "model-hidden", "effort": "low"})
    assert r.status_code == 400 and "확인되지 않은 모델" in r.text                           # 실행하지 않음


def test_chain_uses_shortform_policy_not_blog_model(sf, spy, monkeypatch):
    from app import codex_runner
    from app.shortform import flow
    monkeypatch.setattr(codex_runner, "is_running", lambda: False)
    jid = _chain_job(sf, "[테스트] 체인 모델 정책")
    rec = dict(DONE_OK, model="model-small", effort="low")                                 # 블로그는 다른 모델로 실행됨
    flow.after_blog(jid, "initial", rec)
    _wait_calls(spy, 1)
    assert len(spy) == 1 and "model" not in spy[0][1] and "effort" not in spy[0][1]          # 블로그 모델을 넘기지 않음 → 숏폼 정책
