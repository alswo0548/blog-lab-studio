"""v0.9.3 REUSE-03 — 경험의 주체·실제 방문 여부.

다른 사람이 겪은 일은 사용자 본인의 직접 경험으로 자동 확정하지 않고, 방문과 상관없는 과거형(‘집에 있었어요’)으로
비 오는 날 방문을 확정하지 않는다. 확실하지 않으면 unknown — 원본 문장과 이유를 보여 주며 사용자에게 묻는다.
기존 부정·가정·추측 처리와 사진 연결 검증은 그대로(test_v092_reuse_fix.py).
"""
from __future__ import annotations

import pytest

from test_backend import C, codex  # noqa: F401
from test_v090_phase5 import _start
from test_v091_reuse import _analyze, _by_name, _post
from test_v092_reuse_fix import _judge
from app.production import reuse_candidates as rc


def test_reviewer_cases_other_people_and_staying_home():
    a = _post("[테스트] 경험 주체", [
        ("태국 소매치기", ["친구가 태국에서 소매치기를 당했어요.", "가방은 앞으로 메세요."], 1),
        ("환전 사기", ["다른 여행객이 환전 사기를 당했어요.", "공식 환전소를 이용하세요."], 1),
        ("내가 당한 소매치기", ["제가 야시장에서 소매치기를 당했어요.", "지갑은 앞주머니에 두세요."], 1),
    ], cid="overseas_travel", tag="v3s")
    jid = _start(type="04_caution", source_ids=[a], target_count=3).json()["job_id"]
    by = _by_name(_analyze(jid)["status"])
    for name, line in (("태국 소매치기", "친구가 태국에서"), ("환전 사기", "다른 여행객이")):
        ev = by[name]["fields"]["event"]
        assert ev["state"] == "unknown" and ev["value"] == "", (name, ev)  # 이전: 직접 겪은 일로 확정
        assert ev["doubt"] and line in ev["doubt"][0]["line"] and "다른 사람의 경험" in ev["doubt"][0]["why"]
        assert not any(line in e["text"] for e in by[name]["experience"])  # ‘실제 경험’ 목록에도 넣지 않음
    mine = by["내가 당한 소매치기"]["fields"]["event"]
    assert (mine["state"], mine["value"]) == ("known", "직접 겪은 일")  # 본인이 겪었다고 분명히 말하면 그대로 확정
    st = C.post(f"/api/jobs/{jid}/reuse/candidates/select", json={"ids": [c["id"] for c in by.values()]}).json()
    q = next(q for q in st["pending"] if q["candidate_id"] == by["태국 소매치기"]["id"] and q["field"] == "event")
    assert q["options"] == ["직접 겪은 일", "일반 주의사항"] and "친구가 태국에서 소매치기를 당했어요" in q["reason"]  # 원본 문장을 보여 주며 확인
    assert (by["내가 당한 소매치기"]["id"], "event") not in {(x["candidate_id"], x["field"]) for x in st["pending"]}


def test_reviewer_case_rain_but_stayed_home():
    rv = _judge("03_rain", "rain_visit", "비가 왔고 저는 집에 있었어요.")
    assert rv["state"] == "unknown" and rv["value"] == ""  # 이전: 비 오는 날 방문 = 예
    assert rv["doubt"] and "집에 있었어요" in rv["doubt"][0]["line"] and "방문" in rv["doubt"][0]["why"]
    assert not rc._actual("비가 왔고 저는 집에 있었어요.")  # 방문 경험으로도 세지 않음


@pytest.mark.parametrize("rtype,fid,lines,state,value", [
    # 다른 사람이 주어 — 확정하지 않음
    ("04_caution", "event", ["친구가 태국에서 소매치기를 당했어요."], "unknown", ""),
    ("04_caution", "event", ["다른 여행객이 환전 사기를 당했어요."], "unknown", ""),
    ("04_caution", "event", ["남편이 택시에서 바가지를 썼어요."], "unknown", ""),
    ("04_caution", "event", ["현지인은 자주 사기를 당했대요."], "unknown", ""),  # 전해 들음 + 다른 사람
    ("04_caution", "event", ["친구가 가방을 열어 뒀는데 소매치기를 당했어요."], "unknown", ""),  # 주어가 이어지는 뒤 절도 확정 안 함
    # 본인(주어 생략 포함)이 겪음 — 확정
    ("04_caution", "event", ["제가 태국에서 소매치기를 당했어요."], "known", "직접 겪은 일"),
    ("04_caution", "event", ["야시장에서 소매치기를 당했어요."], "known", "직접 겪은 일"),
    ("04_caution", "event", ["친구가 당했고 저도 당했어요."], "known", "직접 겪은 일"),
    ("04_caution", "event", ["친구랑 같이 갔는데 저는 환전 사기를 당했어요."], "known", "직접 겪은 일"),
    # 일반 주의사항은 그대로 구분
    ("04_caution", "event", ["제가 직접 겪은 일은 아니고 일반 주의사항이에요."], "known", "일반 주의사항"),
    # 비 오는 날 방문: 방문 단서가 있어야 확정
    ("03_rain", "rain_visit", ["비가 왔고 저는 집에 있었어요."], "unknown", ""),
    ("03_rain", "rain_visit", ["비가 엄청 왔어요."], "unknown", ""),  # 방문했다는 말이 없음
    ("03_rain", "rain_visit", ["비가 왔는데 친구가 다녀왔어요."], "unknown", ""),  # 다른 사람의 방문
    ("03_rain", "rain_visit", ["비가 와서 일정을 취소했어요."], "unknown", ""),
    ("03_rain", "rain_visit", ["비 오는 날 다녀왔어요."], "known", "예"),
    ("03_rain", "rain_visit", ["비가 와서 우산 쓰고 갔어요."], "known", "예"),
    ("03_rain", "rain_visit", ["비가 오는 날 갔는데 실내라서 좋았어요."], "known", "예"),
    # 기존 부정·가정 처리 유지
    ("03_rain", "rain_visit", ["비가 오지 않아서 우산 없이 방문했어요."], "unknown", ""),
    ("03_rain", "rain_visit", ["비 오는 날 가면 좋아요."], "unknown", ""),
])
def test_subject_and_visit_table(rtype, fid, lines, state, value):
    r = _judge(rtype, fid, *lines)
    assert (r["state"], r["value"]) == (state, value), r


def test_other_person_experience_is_not_actual_visit():
    assert not rc._actual("친구가 맛있게 먹었어요.")  # 친구의 경험 — 본인 방문 근거 아님
    assert rc._actual("친구가 추천해서 갔어요.")  # 주어가 생략된 ‘갔어요’는 본인
    assert rc._actual("저희 가족은 맛있게 먹었어요.")
    # 장소 추천 이유: 다른 사람 경험만 있으면 실제 방문 문장 없음 → 추천 이유 확정 안 함
    r = _judge("01_food_top5", "reason", "친구가 여기 국물이 진하고 맛있었대요.")
    assert r["state"] == "unknown"


def test_analyzer_version_bumped_so_v2_analysis_is_rechecked():
    assert rc.ANALYZER == "reuse-candidates-v3"
