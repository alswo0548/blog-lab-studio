"""v0.9.2 독립 재검수 결함 수정 — REUSE-01(실제 경험 판단) · REUSE-02(후보별 실제 사진 연결).

REUSE-01: 단어가 들어 있다는 이유만으로 사실을 확정하지 않는다. 부정·가정·추측·전해 들은 말·일반 안내를 실제 경험과 구분하고,
          확실할 때만 known, 애매하면 unknown(사용자 확인), 원본끼리 다르면 conflict. 비추천 경험은 추천 이유가 되지 않는다.
REUSE-02: 실제 사진은 후보별 (원본 ID, 파일 이름) 조합으로 검증한다. 같은 게시물의 다른 장소 사진은 자동 허용하지 않고,
          사진이 없거나 모자라면 사용자가 그 후보 원본 사진에서 직접 고른다(최신 확정 기록 사용, 원본은 그대로).
"""
from __future__ import annotations

import copy
import re

import pytest

from test_backend import C, codex  # noqa: F401
from test_v090_phase5 import PLACES, _fingerprint, _pick, _start
from test_v091_reuse import GOOD, _analyze, _by_name, _job, _post
from app import db
from app.production import reuse_candidates as rc
from app.production import reuse_flow
from app.production.kit import SpecError

_F = {t: {f[0]: f for f in v} for t, v in rc.FIELDS.items()}


def _judge(rtype, fid, *lines):
    f = _F[rtype][fid]
    ls = [(f"S{i}", x) for i, x in enumerate(lines, 1)]
    visited = any(rc._actual(x) and not rc._HYP.search(x) for x in lines)
    return rc._judge_field(rtype, fid, f[4], f[3], ls, visited)


def _rain_job():
    cells = reuse_flow._region_cells("domestic_travel", {})
    a = _post("[테스트] 우천 판정", [
        ("우산 없이 간 카페", ["[지도]", "비가 오지 않아서 우산 없이 방문했어요."], 1),
        ("야외 정원", ["[지도]", "실내는 아니고 야외였어요."], 1),
        ("실내 미술관", ["[지도]", "비가 오는 날 갔는데 실내라서 좋았어요. 입구가 미끄러우니 주의하세요."], 1),
        ("가 볼 박물관", ["[지도]", "실내라면 비 오는 날 가면 좋을 것 같아요."], 1),
    ], cid="domestic_travel", answers={cells[0]: "강릉"}, tag="v2r")
    jid = _start(type="03_rain", source_ids=[a], target_count=4, count_change_approved=True).json()["job_id"]
    return a, jid, _by_name(_analyze(jid)["status"])


# ───────────────────────── REUSE-01: 독립 재현 4건(분석 전체 흐름)

def test_reviewer_case_rain_negation_and_indoor_negation():
    _, jid, by = _rain_job()
    rv = by["우산 없이 간 카페"]["fields"]["rain_visit"]
    assert rv["state"] == "unknown" and rv["value"] == ""  # 이전: known ‘예’
    assert rv["doubt"] and "비가 오지 않아서" in rv["doubt"][0]["line"]  # 근거 문장·원본 추적은 남김
    ind = by["야외 정원"]["fields"]["indoor"]
    assert ind["state"] == "known" and ind["value"] == "실외"  # 이전: known ‘혼합’
    ok = by["실내 미술관"]["fields"]  # 분명한 실제 경험은 그대로 확인
    assert (ok["rain_visit"]["state"], ok["rain_visit"]["value"]) == ("known", "예")
    assert (ok["indoor"]["state"], ok["indoor"]["value"]) == ("known", "실내")
    assert ok["rain_visit"]["evidence"][0]["source_id"].startswith("S")
    hyp = by["가 볼 박물관"]["fields"]  # 가정·추측만 있는 곳은 아무것도 확정하지 않음
    assert hyp["indoor"]["state"] == "unknown" and hyp["rain_visit"]["state"] == "unknown" and hyp["reason"]["state"] == "unknown"
    # 확정하지 않은 항목은 사용자에게 묻고, 왜 묻는지(원본 문장) 알려 준다
    st = C.post(f"/api/jobs/{jid}/reuse/candidates/select", json={"ids": [c["id"] for c in by.values()]}).json()
    q = next(q for q in st["pending"] if q["candidate_id"] == by["우산 없이 간 카페"]["id"] and q["field"] == "rain_visit")
    assert q["options"] == ["예", "아니오", "모름"] and "확실하지 않아" in q["reason"] and "비가 오지 않아서" in q["reason"]
    asked = {(q["candidate_id"], q["field"]) for q in st["pending"]}
    assert (by["실내 미술관"]["id"], "rain_visit") not in asked and (by["야외 정원"]["id"], "indoor") not in asked


def test_reviewer_case_general_caution_not_direct_experience():
    a = _post("[테스트] 주의 판정", [
        ("소매치기 주의", ["제가 직접 겪은 일은 아니고 일반 주의사항이에요.", "가방은 앞으로 메세요."], 1),
        ("지하철 가방 조심", ["지하철에서 누가 가방을 열려고 해서 당황했어요.", "가방은 앞으로 메고 다니세요."], 1),
        ("환전 사기 주의", ["환전소에서 사기를 당할 뻔하지는 않았어요."], 1),
    ], cid="overseas_travel", tag="v2c")
    jid = _start(type="04_caution", source_ids=[a], target_count=3).json()["job_id"]
    by = _by_name(_analyze(jid)["status"])
    ev = by["소매치기 주의"]["fields"]["event"]
    assert ev["value"] != "직접 겪은 일" and (ev["state"], ev["value"]) == ("known", "일반 주의사항")  # 원문이 분명히 일반 주의라고 함
    assert (by["지하철 가방 조심"]["fields"]["event"]["state"], by["지하철 가방 조심"]["fields"]["event"]["value"]) == ("known", "직접 겪은 일")
    assert by["환전 사기 주의"]["fields"]["event"]["state"] == "unknown"  # 부정된 경험 — 확정 안 함
    st = C.post(f"/api/jobs/{jid}/reuse/candidates/select", json={"ids": [c["id"] for c in by.values()]}).json()
    asked = {(q["candidate_id"], q["field"]) for q in st["pending"]}
    assert (by["소매치기 주의"]["id"], "response") not in asked  # 일반 주의사항 — 대처는 선택
    assert (by["환전 사기 주의"]["id"], "event") in asked


def test_reviewer_case_negative_review_is_not_recommendation_reason():
    a = _post("[테스트] 비추천 판정", [(p, ["[지도]", "맛있지 않았고 재방문할 생각은 없어요."], 1) for p in PLACES], tag="v2n")
    jid = _start(type="01_food_top5", source_ids=[a]).json()["job_id"]
    by = _by_name(_analyze(jid)["status"])
    c = by[PLACES[0]]
    assert c["fields"]["reason"]["state"] == "unknown" and c["fields"]["reason"]["value"] == ""  # 이전: 추천 이유로 등록
    assert any("부정적인 평가" in n for n in c["notes"])
    assert not any("실제 방문 문장을 찾지 못했습니다" in n for n in c["notes"])  # ‘않았고’도 실제로 다녀온 말(과거 표현)
    assert rc._actual("맛있지 않았고 재방문할 생각은 없어요.") and rc._clauses("맛있지 않았고 재방문할 생각은 없어요.")[0] == "맛있지 않았고"
    assert any(d["why"] == "부정적인 평가" for d in c["fields"]["reason"]["doubt"])
    st = C.post(f"/api/jobs/{jid}/reuse/candidates/select", json={"ids": [by[p]["id"] for p in PLACES]}).json()
    assert {(q["candidate_id"], q["field"]) for q in st["pending"]} >= {(by[p]["id"], "reason") for p in PLACES}
    # 제작 자료에도 이 문장이 확인된 추천 이유로 들어가지 않음
    lines = rc.package_lines(_job(jid))
    assert lines and not [ln for ln in lines if "추천하는 이유" in ln and ("[known]" in ln or "맛있지 않았고" in ln)]
    # 실제로 다녀온 부정적 경험은 남기되 ‘추천 이유·장점으로 쓰지 않음’으로 표시해 넘김
    assert c["experience"] and c["experience"][0]["negative"] is True
    exp = [ln for ln in lines if "원본 경험" in ln and "맛있지 않았고" in ln]
    assert exp and all("추천 이유·장점으로 쓰지 않음" in ln for ln in exp)


def test_conflict_between_sources_positive_and_negative():
    a = _post("[테스트] 충돌 A", [("바다식당", ["[지도]", "국물이 진하고 맛있었어요."], 1)], tag="v2a")
    b = _post("[테스트] 충돌 B", [("바다식당", ["[지도]", "두 번째 갔을 때는 맛없었어요."], 1)], tag="v2b")
    jid = _start(type="01_food_top5", source_ids=[a, b], target_count=1, count_change_approved=True).json()["job_id"]
    c = _by_name(_analyze(jid)["status"])["바다식당"]
    r = c["fields"]["reason"]
    assert r["state"] == "conflict" and {e["source_id"] for e in r["evidence"]} == {f"S{a}", f"S{b}"}
    st = C.post(f"/api/jobs/{jid}/reuse/candidates/select", json={"ids": [c["id"]]}).json()
    q = next(q for q in st["pending"] if q["field"] == "reason")
    assert q["state"] == "conflict" and q["options"] is None and "원본끼리 다릅니다" in q["reason"]  # 자유 입력으로 사용자가 정함
    st = C.post(f"/api/jobs/{jid}/reuse/candidates/answers", json={"answers": {c["id"]: {"reason": "첫 방문 때 국물이 진했어요"}}, "job": {"region": "부산"}}).json()
    assert st["ready"] and st["confirmed"][0]["fields"]["reason"]["state"] == "user_confirmed"


def test_conflict_rain_visit_between_sources():
    cells = reuse_flow._region_cells("domestic_travel", {})
    a = _post("[테스트] 비 충돌 A", [("해변 카페", ["[지도]", "비 오는 날 갔어요."], 1)], cid="domestic_travel", answers={cells[0]: "강릉"}, tag="v2x")
    b = _post("[테스트] 비 충돌 B", [("해변 카페", ["[지도]", "맑은 날 갔는데 비는 안 왔어요."], 1)], cid="domestic_travel", answers={cells[0]: "강릉"}, tag="v2y")
    jid = _start(type="03_rain", source_ids=[a, b], target_count=1, count_change_approved=True).json()["job_id"]
    rv = _by_name(_analyze(jid)["status"])["해변 카페"]["fields"]["rain_visit"]
    assert rv["state"] == "conflict" and set(rv["values"]) == {"예", "아니오"}


@pytest.mark.parametrize("rtype,fid,lines,state,value", [
    # 부정
    ("03_rain", "rain_visit", ["비가 오지 않아서 우산 없이 방문했어요."], "unknown", ""),
    ("03_rain", "indoor", ["실내는 아니고 야외였어요."], "known", "실외"),
    ("04_caution", "event", ["제가 직접 겪은 일은 아니고 일반 주의사항이에요."], "known", "일반 주의사항"),
    ("01_food_top5", "reason", ["맛있지 않았고 재방문할 생각은 없어요."], "unknown", ""),
    ("01_food_top5", "reason", ["안 맛있었어요."], "unknown", ""),
    ("03_rain", "caution", ["주의할 건 없어요."], "unknown", ""),
    ("04_caution", "event", ["소매치기를 당할 뻔하지는 않았어요."], "unknown", ""),
    # 가정·추측·전해 들음·방문 전
    ("03_rain", "rain_visit", ["비 오는 날 가면 좋아요."], "unknown", ""),
    ("03_rain", "rain_visit", ["비가 와도 실내라 괜찮아요."], "unknown", ""),
    ("03_rain", "indoor", ["실내라면 좋았을 텐데요."], "unknown", ""),
    ("01_food_top5", "reason", ["맛있을 것 같아요."], "unknown", ""),
    ("01_food_top5", "reason", ["친구가 맛있다고 하더라고요."], "unknown", ""),
    ("01_food_top5", "reason", ["다음에 가보고 싶은 맛집이에요."], "unknown", ""),
    ("05_tips", "method", ["교통카드를 사용하면 편해요."], "unknown", ""),
    # 혼합(좋은 점과 나쁜 점이 한 줄에) — 추천 이유로 확정하지 않음
    ("01_food_top5", "reason", ["맛은 별로였지만 분위기가 좋았어요."], "unknown", ""),
    ("03_rain", "indoor", ["실내와 야외가 섞여 있어요."], "known", "혼합"),
    # 충돌
    ("01_food_top5", "reason", ["국물이 진하고 맛있었어요.", "두 번째는 맛없었어요."], "conflict", ""),
    ("03_rain", "indoor", ["실내였어요.", "야외 공간이었어요."], "conflict", ""),
    ("03_rain", "rain_visit", ["비 오는 날 갔어요.", "맑은 날 갔는데 비는 안 왔어요."], "conflict", ""),
    # 분명한 실제 경험은 그대로 확인(과잉 차단 방지)
    ("01_food_top5", "reason", ["국물이 진하고 든든해서 또 가고 싶었어요."], "known", "국물이 진하고 든든해서 또 가고 싶었어요."),
    ("01_food_top5", "reason", ["웨이팅 없이 바로 들어가서 좋았어요."], "known", "웨이팅 없이 바로 들어가서 좋았어요."),
    ("03_rain", "rain_visit", ["비가 와서 우산 쓰고 갔어요."], "known", "예"),
    ("04_caution", "event", ["지하철에서 누가 가방을 열려고 해서 당황했어요."], "known", "직접 겪은 일"),
    ("05_tips", "method", ["교통카드를 사용했더니 편했어요."], "known", "교통카드를 사용했더니 편했어요."),
    ("04_caution", "prevention", ["가방은 앞으로 메고 다니세요."], "known", "가방은 앞으로 메고 다니세요."),
    ("02_time", "reason", ["바다가 예뻤어요"], "known", "바다가 예뻤어요"),
])
def test_judgment_table(rtype, fid, lines, state, value):
    r = _judge(rtype, fid, *lines)
    assert r["state"] == state, r
    if state != "conflict":
        assert r["value"] == value, r


def test_rain_cue_ignores_cost_words():
    # ‘택시비는’·‘경비가’의 ‘비’는 비가 아니다 — 비 오는 날 방문으로 확정하지 않음
    assert _judge("03_rain", "rain_visit", "택시비는 만원이었어요.", "경비가 많이 들었어요.")["state"] == "unknown"


def test_actual_visit_vs_general_recommendation():
    # 실제 방문 문장이 없으면(현재형 일반 추천만) 추천 이유를 확정하지 않고, 방문 못 했다는 말은 따로 알린다
    a = _post("[테스트] 방문 여부", [("가 볼 식당", ["[지도]", "여기 맛집이라고 추천받았어요. 아직 못 가 봤어요."], 1),
                                    ("다녀온 식당", ["[지도]", "직접 가서 먹어 봤는데 고소하고 맛있었어요."], 1)], tag="v2v")
    jid = _start(type="01_food_top5", source_ids=[a], target_count=2, count_change_approved=True).json()["job_id"]
    by = _by_name(_analyze(jid)["status"])
    g, v = by["가 볼 식당"], by["다녀온 식당"]
    assert g["fields"]["reason"]["state"] == "unknown" and not g["experience"]
    assert any("가 보지 못했다" in n for n in g["notes"])
    assert v["fields"]["reason"]["state"] == "known" and v["experience"] and "실제 경험 1줄" in v["reason"]


# ───────────────────────── REUSE-02: 후보별 실제 사진

def _multi(tag, photo_counts=(1, 1, 1, 1, 1)):
    a = _post("[테스트] 한 글 여러 곳", [(p, ["[지도]", GOOD], n) for p, n in zip(PLACES, photo_counts)], tag=tag)
    return a


def _items(cands):
    return [{"id": c["id"], "name": c["name"], "source_ids": c["source_ids"],
             "media": [{"kind": "real", "filename": c["photos"][0]["filename"], "source_id": c["photos"][0]["source_id"]}]} for c in cands]


def test_reviewer_case_same_post_other_place_photo_blocked():
    a = _multi("v2p")
    jid = _start(type="01_food_top5", source_ids=[a]).json()["job_id"]
    cands = _pick(jid, PLACES)
    job = _job(jid)
    rc.check_items(job, _items(cands))  # 각 후보 자기 사진 — 통과
    its = _items(cands)
    its[0]["media"][0]["filename"] = cands[1]["photos"][0]["filename"]  # A 식당에 같은 글의 B 식당 사진
    with pytest.raises(SpecError, match="확정된 사진이 아닙니다"):
        rc.check_items(job, its)
    its = _items(cands)
    its[0]["media"][0]["filename"] = "원본에_없는_사진.jpg"
    with pytest.raises(SpecError, match="확정된 사진이 아닙니다"):
        rc.check_items(job, its)
    # 제작 자료에도 후보별 (원본 ID/파일 이름)만 적힘
    lines = "\n".join(rc.package_lines(job))
    assert f"{cands[0]['photos'][0]['source_id']}/{cands[0]['photos'][0]['filename']}" in lines
    assert lines.count(cands[1]["photos"][0]["filename"]) == 1


def test_user_adds_photo_then_latest_record_is_used():
    a = _multi("v2u")
    before = _fingerprint(a)
    jid = _start(type="01_food_top5", source_ids=[a]).json()["job_id"]
    cands = _pick(jid, PLACES)
    A, B = cands[0], cands[1]
    url = f"/api/jobs/{jid}/reuse/candidates/photos"
    own, other = A["photos"][0], B["photos"][0]
    # 사용자가 같은 글의 다른 사진을 A 사진으로 직접 추가 — 그때만 허용
    st = C.post(url, json={"candidate_id": A["id"], "photos": [own, other]})
    assert st.status_code == 200, st.text
    st = st.json()
    a2 = next(c for c in st["confirmed"] if c["id"] == A["id"])
    assert a2["photos"] == [own, other] and a2["fields"]["photo"]["state"] == "user_confirmed"
    its = _items(st["confirmed"])
    its[0]["media"] = [{"kind": "real", **other}]
    rc.check_items(_job(jid), its)  # 사용자 추가 사진은 통과
    pj = rc.package_json(_job(jid))
    assert next(c for c in pj["candidates"] if c["id"] == A["id"])["photos"] == [own, other]
    # 다시 수정: 최신 기록만 사용 — 빠진 사진은 더 이상 허용되지 않음
    st = C.post(url, json={"candidate_id": A["id"], "photos": [other]}).json()
    its = _items(st["confirmed"])
    its[0]["media"] = [{"kind": "real", **own}]
    with pytest.raises(SpecError, match="확정된 사진이 아닙니다"):
        rc.check_items(_job(jid), its)
    # 후보를 다시 확정해도 사진 선택 기록은 유지
    st = C.post(f"/api/jobs/{jid}/reuse/candidates/select", json={"ids": [c["id"] for c in cands]}).json()
    assert next(c for c in st["confirmed"] if c["id"] == A["id"])["photos"] == [other]
    # 되돌리기(빈 목록) — 원고에서 연결된 사진으로
    st = C.post(url, json={"candidate_id": A["id"], "photos": []}).json()
    assert next(c for c in st["confirmed"] if c["id"] == A["id"])["photos"] == [own]
    log = db.jload(_job(jid)["extra"])["reuse_selection_log"]
    assert sum(1 for x in log if "photos" in x) == 3  # 사진 변경 기록이 쌓임
    assert _fingerprint(a) == before  # 원본 게시물·사진 그대로


def test_photo_choice_validation_and_lock():
    a = _multi("v2w")
    b = _post("[테스트] 다른 글", [("남의 식당", ["[지도]", GOOD], 1)], tag="v2z")
    jid = _start(type="01_food_top5", source_ids=[a, b]).json()["job_id"]
    cands = _pick(jid, PLACES)
    A = cands[0]
    url = f"/api/jobs/{jid}/reuse/candidates/photos"
    other_post = _by_name(C.get(f"/api/jobs/{jid}/reuse/candidates").json())["남의 식당"]["photos"][0]
    r = C.post(url, json={"candidate_id": A["id"], "photos": [other_post]})
    assert r.status_code == 400 and "원본 게시물이 아닌" in r.json()["detail"]  # 이 후보 원본이 아닌 글의 사진
    r = C.post(url, json={"candidate_id": A["id"], "photos": [{"source_id": A["photos"][0]["source_id"], "filename": "없는.jpg"}]})
    assert r.status_code == 400 and "원본 게시물에 없는" in r.json()["detail"]
    r = C.post(url, json={"candidate_id": A["id"], "photos": [A["photos"][0], A["photos"][0]]})
    assert r.status_code == 400 and "두 번" in r.json()["detail"]
    not_sel = _by_name(C.get(f"/api/jobs/{jid}/reuse/candidates").json())["남의 식당"]["id"]
    assert C.post(url, json={"candidate_id": not_sel, "photos": []}).status_code == 400
    with db.tx() as c:
        c.execute("UPDATE jobs SET gen_state=? WHERE id=?", (db.jdump({"state": "running"}), jid))
    r = C.post(url, json={"candidate_id": A["id"], "photos": [A["photos"][0]]})
    assert r.status_code == 409 and "제작 중" in r.json()["detail"]
    with db.tx() as c:
        c.execute("UPDATE jobs SET gen_state='{}' WHERE id=?", (jid,))


def test_candidate_without_linked_photo_must_choose_before_production():
    # 한 글에 여러 곳 — 둘째 곳 소제목에는 사진이 없음: 다른 곳 사진을 자동으로 쓰지 않고 사용자가 고를 때까지 제작을 막음
    a = _post("[테스트] 사진 없는 곳", [("첫째 식당", ["[지도]", GOOD], 2), ("둘째 식당", ["[지도]", GOOD], 0)], tag="v2q")
    jid = _start(type="01_food_top5", source_ids=[a], target_count=2, count_change_approved=True).json()["job_id"]
    by = _by_name(_analyze(jid)["status"])
    second = by["둘째 식당"]
    assert second["photos"] == [] and not second["blocked"] and any("직접 골라" in n for n in second["notes"])
    st = C.post(f"/api/jobs/{jid}/reuse/candidates/select", json={"ids": [by["첫째 식당"]["id"], second["id"]]}).json()
    C.post(f"/api/jobs/{jid}/reuse/candidates/answers", json={"job": {"region": "부산"}})
    st = C.get(f"/api/jobs/{jid}/reuse/candidates").json()
    q = [q for q in st["pending"] if q["field"] == "photo"]
    assert len(q) == 1 and q[0]["candidate_id"] == second["id"] and q[0]["kind"] == "photo" and not st["ready"]
    r = C.post(f"/api/jobs/{jid}/package", json={"mode": "codex"})
    assert r.status_code == 409 and r.json()["code"] == "reuse_selection_missing"
    assert C.post(f"/api/jobs/{jid}/reuse/candidates/answers", json={"answers": {second["id"]: {"photo": "x"}}}).status_code == 400
    pool = next(p for p in st["analysis"]["posts"] if p["source_id"] == f"S{a}")["media_files"]
    pick = {"source_id": f"S{a}", "filename": pool[-1]}  # 글 끝 사진(첫째 식당 사진이 아닌 것)
    st = C.post(f"/api/jobs/{jid}/reuse/candidates/photos", json={"candidate_id": second["id"], "photos": [pick]}).json()
    assert st["ready"] and not st["pending"]
    assert next(c for c in st["confirmed"] if c["id"] == second["id"])["photos"] == [pick]


def test_ai_explanation_image_distinguished_from_real_photo():
    a = _multi("v2i")
    jid = _start(type="01_food_top5", source_ids=[a]).json()["job_id"]
    cands = _pick(jid, PLACES)
    job = _job(jid)
    its = _items(cands)
    its[0]["media"].append({"kind": "ai_explanation", "filename": "AI_설명_1.png", "source_id": None})
    rc.check_items(job, its)  # AI 설명 이미지는 실제 사진 검사 대상이 아니지만 원본 ID 없이만
    for bad, msg in [({"kind": "ai_explanation", "filename": "AI_설명_2.png", "source_id": cands[0]["source_ids"][0]}, "AI 설명 이미지"),
                     ({"kind": "photo", "filename": cands[0]["photos"][0]["filename"], "source_id": cands[0]["source_ids"][0]}, "미디어 종류")]:
        x = copy.deepcopy(_items(cands))
        x[0]["media"].append(bad)
        with pytest.raises(SpecError) as e:
            rc.check_items(job, x)
        assert re.search(msg, str(e.value))


def test_old_analysis_becomes_stale_with_new_analyzer():
    # 분석 방식이 바뀌어(v1 → v2, v0.9.3에서 v3) 저장된 이전 분석·확정은 다시 확인해야 한다(이전 판정으로 제작하지 않음)
    a = _multi("v2s")
    jid = _start(type="01_food_top5", source_ids=[a]).json()["job_id"]
    _pick(jid, PLACES)
    with db.tx() as c:
        ex = db.jload(c.execute("SELECT extra FROM jobs WHERE id=?", (jid,)).fetchone()[0])
        ex["reuse_candidates"]["analyzer"] = "reuse-candidates-v1"
        ex["reuse_candidates"]["sig"] = "v1-sig"
        c.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(ex), jid))
    st = C.get(f"/api/jobs/{jid}/reuse/candidates").json()
    assert st["stale"] and not st["ready"]
    again = _analyze(jid)
    assert again["reused_analysis"] is False and again["status"]["analysis"]["analyzer"] == rc.ANALYZER == "reuse-candidates-v3"
