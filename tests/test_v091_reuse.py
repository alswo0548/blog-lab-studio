"""v0.9.1 FIX-03 재사용 콘텐츠 후보 추천·선택·동적 질문.

게시물 선택 → 원본 분석 → 장소·항목 추출 → 중복 병합 → 후보·근거 미리보기 → 사용자 선택·수정 → 부족한 정보만 질문 → 원고 제작.
- 한 게시물에서 여러 장소, 같은 장소는 여러 게시물에서 합침(출처 보존), 다른 지점은 따로, 같은 이름·다른 주소는 나눠서 ‘충돌’.
- 후보마다 고유 ID·이름·사진·원본 게시물·실제 경험·추천 이유. 다시 분석해도 ID 가 같다(저장된 분석 재사용).
- 확인된 정보는 다시 묻지 않고 필수 필드 중 unknown·conflict 만 묻는다(known/unknown/conflict/user_confirmed).
- 확정 후보 ID 를 제작 자료에 넣고, 원고는 items[].id 를 정확히 비교한다(문자열 포함 아님).
- 원본 게시물·게시 상태·사진은 바뀌지 않는다. XLSX 를 만들지 않는다. 맛집 TOP5 는 순위를 받지 않는다.
"""
from __future__ import annotations

import pytest

from test_backend import C, color_plate, codex  # noqa: F401
from test_v090_phase5 import PLACES, _fingerprint, _pick, _posted, _start
from app import db
from app.production import reuse_candidates as rc
from app.production import reuse_flow
from app.production.kit import SpecError


def _post(title, sections, cid="restaurant", tag="r", answers=None, url=None):
    """sections: [(소제목, [줄...], 사진수)] — 줄에 ‘[지도]’를 넣으면 그 소제목 이름의 지도 삽입 줄."""
    n = sum(s[2] for s in sections) + 1
    j = C.post("/api/jobs", json={"category_id": cid, "title": title, "is_test": True}).json()
    names = [f"{tag}{j['id']}_{i}.jpg" for i in range(n)]
    files = [("files", color_plate(x, (20 + 30 * i, 80, 120))) for i, x in enumerate(names)]
    assert C.post(f"/api/jobs/{j['id']}/media", files=files).status_code == 200
    body, k = [title, ""], 0
    for head, lines, photos in sections:
        body.append(f"## {head}")
        for _ in range(photos):
            body.append(f"[사진: {names[k]}]")
            k += 1
        for ln in lines:
            body.append(f"[네이버 지도 삽입: {head}]" if ln == "[지도]" else ln)
        body.append("")
    with db.tx() as c:
        ex = db.jload(c.execute("SELECT extra FROM jobs WHERE id=?", (j["id"],)).fetchone()[0])
        if url:
            ex["post_url"] = url
        c.execute("UPDATE jobs SET publish_status='게시완료', extra=?, answers=? WHERE id=?",
                  (db.jdump(ex), db.jdump(answers or {}), j["id"]))
        c.execute("INSERT INTO drafts(job_id, part, version, source, manuscript, created_at) VALUES(?,?,?,?,?,?)",
                  (j["id"], 1, 1, "work", "\n".join(body), db.now()))
    return j["id"]


def _analyze(jid, force=False):
    r = C.post(f"/api/jobs/{jid}/reuse/candidates/analyze", json={"force": force})
    assert r.status_code == 200, r.text
    return r.json()


def _by_name(st):
    return {c["name"]: c for c in st["analysis"]["candidates"]}


def _job(jid):
    return dict(db.q1("SELECT * FROM jobs WHERE id=?", (jid,)))


GOOD = "국물이 진하고 든든해서 또 가고 싶었어요."


def test_extract_multi_place_merge_and_branches():
    a = _post("[테스트] 부산 맛집 모음 A", [("해운대 국밥집", [GOOD, "[지도]"], 1), ("OO국밥 해운대점", ["[지도]", "깔끔했어요"], 1),
                                       ("광안리 횟집", ["[지도]"], 1), ("아래의 한줄평", ["다음에 또"], 0)], tag="ma")
    b = _post("[테스트] 부산 맛집 모음 B", [("해운대  국밥집", ["[지도]", "두 번째 방문도 만족"], 2), ("OO국밥 서면점", ["[지도]"], 1),
                                       ("OO국밥", ["[지도]"], 1)], tag="mb")
    jid = _start(type="01_food_top5", source_ids=[a, b]).json()["job_id"]
    st = _analyze(jid)["status"]
    by = _by_name(st)
    # 한 게시물에서 여러 장소 · 일반 소제목(한줄평)은 후보가 아님
    assert {"해운대 국밥집", "OO국밥 해운대점", "광안리 횟집", "OO국밥 서면점", "OO국밥"} <= set(by)
    assert "아래의 한줄평" not in by
    # 같은 장소(공백만 다름)는 합치고 출처를 모두 남김
    hb = by["해운대 국밥집"]
    assert [s["source_id"] for s in hb["sources"]] == [f"S{a}", f"S{b}"] and len(hb["photos"]) == 3
    assert "해운대  국밥집" in hb["aliases"] or hb["aliases"] == []
    assert hb["id"].startswith("P-") and len({c["id"] for c in st["analysis"]["candidates"]}) == len(st["analysis"]["candidates"])
    assert any("진하고" in e["text"] for e in hb["experience"]) and "원본 2개" in hb["reason"]
    assert hb["fields"]["reason"]["state"] == "known" and hb["fields"]["reason"]["evidence"]
    # 다른 지점은 따로, 비슷한 이름은 합치지 않고 알려 줌
    assert by["OO국밥 해운대점"]["id"] != by["OO국밥 서면점"]["id"]
    assert by["OO국밥 해운대점"]["id"] in by["OO국밥"]["similar"] and by["OO국밥 서면점"]["id"] in by["OO국밥"]["similar"]
    # 사진 근거: 각 장소 소제목의 사진만
    assert [p["source_id"] for p in by["광안리 횟집"]["photos"]] == [f"S{a}"] and len(by["광안리 횟집"]["photos"]) == 1


def test_same_name_different_address_split_as_conflict():
    a = _post("[테스트] 같은 이름 A", [("바다식당", ["[지도]", "주소: 부산 해운대구 1", GOOD], 1)], tag="aa")
    b = _post("[테스트] 같은 이름 B", [("바다식당", ["[지도]", "주소: 부산 수영구 2", GOOD], 1)], tag="ab")
    jid = _start(type="01_food_top5", source_ids=[a, b], target_count=2, count_change_approved=True).json()["job_id"]
    st = _analyze(jid)["status"]
    cs = [c for c in st["analysis"]["candidates"] if c["name"] == "바다식당"]
    assert len(cs) == 2 and cs[0]["id"] != cs[1]["id"]
    assert all(c["fields"]["address"]["state"] == "conflict" and c["notes"] for c in cs)
    st = C.post(f"/api/jobs/{jid}/reuse/candidates/select", json={"ids": [c["id"] for c in cs]})
    assert st.status_code == 400 and "이름이 같은" in st.json()["detail"]  # 이름이 같으면 구분해야 함
    st = C.post(f"/api/jobs/{jid}/reuse/candidates/select",
                json={"ids": [c["id"] for c in cs], "edits": {cs[1]["id"]: {"name": "바다식당 수영점"}}}).json()
    qs = [q for q in st["pending"] if q["field"] == "address"]
    assert len(qs) == 2 and all(q["state"] == "conflict" for q in qs)  # 같은 이름·다른 주소 — 어느 곳인지 확인
    bad = C.post(f"/api/jobs/{jid}/reuse/candidates/answers", json={"answers": {cs[0]["id"]: {"address": "지어낸 주소"}}})
    assert bad.status_code == 400
    st = C.post(f"/api/jobs/{jid}/reuse/candidates/answers", json={
        "answers": {c["id"]: {"address": c["fields"]["address"]["value"] or next(iter(c["fields"]["address"]["values"]))} for c in cs},
        "job": {"region": "부산"}}).json()
    assert st["ready"] and not st["pending"]
    names = [c["name"] for c in st["confirmed"]]
    assert names == ["바다식당", "바다식당 수영점"]


def test_analysis_reused_ids_stable_and_restart():
    a = _post("[테스트] 재분석 원본", [(p, [GOOD, "[지도]"], 1) for p in PLACES], tag="rs")
    jid = _start(type="01_food_top5", source_ids=[a]).json()["job_id"]
    first = _analyze(jid)
    assert first["reused_analysis"] is False
    again = _analyze(jid)
    assert again["reused_analysis"] is True  # 같은 스냅샷 — 전체 분석을 다시 하지 않음
    ids = [c["id"] for c in first["status"]["analysis"]["candidates"]]
    forced = _analyze(jid, force=True)
    assert [c["id"] for c in forced["status"]["analysis"]["candidates"]] == ids  # 다시 분석해도 같은 ID
    sel = _pick(jid, PLACES)
    # ‘재시작’: 메모리 없이 DB 만으로 같은 상태(확정·답변) — 다시 묻지 않음
    st = C.get(f"/api/jobs/{jid}/reuse/candidates").json()
    assert st["ready"] and [c["id"] for c in st["confirmed"]] == [c["id"] for c in sel] and not st["pending"]
    # 분석기 버전이 바뀐 것처럼(서명 불일치) — 확정을 다시 해야 하고 제작이 막힌다
    with db.tx() as c:
        ex = db.jload(c.execute("SELECT extra FROM jobs WHERE id=?", (jid,)).fetchone()[0])
        ex["reuse_candidates"]["sig"] = "old"
        c.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(ex), jid))
    st = C.get(f"/api/jobs/{jid}/reuse/candidates").json()
    assert st["stale"] and not st["ready"]
    with pytest.raises(rc.SelectionMissing):
        rc.gate(_job(jid))


def test_select_validation_and_boundaries():
    a = _post("[테스트] 선택 검사", [(p, [GOOD, "[지도]"], 1) for p in PLACES + ["여섯째 식당"]], tag="sv")
    jid = _start(type="01_food_top5", source_ids=[a]).json()["job_id"]
    assert C.post(f"/api/jobs/{jid}/reuse/candidates/select", json={"ids": []}).status_code == 409  # 분석 전
    by = _by_name(_analyze(jid)["status"])
    ids = [by[p]["id"] for p in PLACES]
    url = f"/api/jobs/{jid}/reuse/candidates/select"
    r = C.post(url, json={"ids": ids[:4]})
    assert r.status_code == 400 and "정확히 5개" in r.json()["detail"] and "지어내지" in r.json()["detail"]
    assert C.post(url, json={"ids": ids + [by["여섯째 식당"]["id"]]}).status_code == 400  # 많아도 안 됨
    assert C.post(url, json={"ids": ids[:4] + [ids[0]]}).status_code == 400  # 같은 후보 두 번
    assert C.post(url, json={"ids": ids[:4] + ["P-ffffffffff"]}).status_code == 409  # 분석에 없는 ID
    r = C.post(url, json={"ids": ids, "edits": {ids[0]: {"name": "1위 해운대 국밥집"}}})
    assert r.status_code == 400 and "순위" in r.json()["detail"]  # TOP5 는 순위가 아님
    assert C.post(url, json={"ids": ids, "ranks": {ids[0]: 1}}).status_code == 400
    r = C.post(url, json={"ids": ids, "edits": {ids[1]: {"name": PLACES[0]}}})
    assert r.status_code == 400 and "이름이 같은" in r.json()["detail"]
    r = C.post(url, json={"ids": ids, "edits": {ids[0]: {"name": "가" * 61}}})
    assert r.status_code == 400
    ok = C.post(url, json={"ids": ids, "excluded": [by["여섯째 식당"]["id"]], "edits": {ids[0]: {"name": "해운대 국밥집 본점"}}})
    assert ok.status_code == 200, ok.text
    st = ok.json()
    assert st["selection"]["excluded"] == [by["여섯째 식당"]["id"]]
    assert st["confirmed"][0]["name"] == "해운대 국밥집 본점" and st["confirmed"][0]["fields"]["name"]["state"] == "user_confirmed"
    # 같은 확정을 다시 보내도 결과는 같고 기록만 쌓임(중복 실행 안전)
    again = C.post(url, json={"ids": ids, "excluded": [by["여섯째 식당"]["id"]], "edits": {ids[0]: {"name": "해운대 국밥집 본점"}}}).json()
    assert [c["id"] for c in again["confirmed"]] == [c["id"] for c in st["confirmed"]]
    assert len(db.jload(_job(jid)["extra"])["reuse_selection_log"]) == 2


def test_dynamic_questions_only_missing_and_states():
    region_ans = {}
    from app.categories import get_category
    q = get_category("domestic_travel")["questions"]
    cells = reuse_flow._region_cells("domestic_travel", {})
    assert cells
    region_ans[cells[0]] = "강릉"
    a = _post("[테스트] 비 오는 날 강릉", [("강릉 아르떼뮤지엄", ["[지도]", "비가 오는 날 갔는데 실내라서 좋았어요. 입구가 미끄러우니 주의하세요."], 1),
                                        ("경포 해변", ["[지도]", "바다가 예뻤어요"], 1),
                                        ("오죽헌", ["[지도]"], 1)], cid="domestic_travel", answers=region_ans, tag="dq")
    assert q
    jid = _start(type="03_rain", source_ids=[a]).json()["job_id"]
    by = _by_name(_analyze(jid)["status"])
    art = by["강릉 아르떼뮤지엄"]
    assert {k: art["fields"][k]["state"] for k in ("reason", "rain_visit", "indoor", "caution")} == {
        "reason": "known", "rain_visit": "known", "indoor": "known", "caution": "known"}
    assert art["fields"]["rain_visit"]["value"] == "예" and art["fields"]["indoor"]["value"] == "실내"
    assert art["fields"]["region"] == {**art["fields"]["region"], "state": "known", "value": "강릉"}
    ids = [by[n]["id"] for n in ("강릉 아르떼뮤지엄", "경포 해변", "오죽헌")]
    st = C.post(f"/api/jobs/{jid}/reuse/candidates/select", json={"ids": ids}).json()
    asked = {(q["candidate_id"], q["field"]) for q in st["pending"]}
    assert not [x for x in asked if x[0] == ids[0]]  # 원본에서 모두 확인된 곳은 묻지 않음
    assert (ids[2], "reason") in asked and (ids[2], "rain_visit") in asked and (ids[2], "indoor") in asked
    assert (ids[1], "reason") not in asked  # ‘예뻤어요’ — 원본에 이유가 있음
    assert not [x for x in asked if x[0] is None]  # 지역은 원본 질문지에서 확인(강릉) — 다시 묻지 않음
    q_rain = next(q for q in st["pending"] if q["candidate_id"] == ids[2] and q["field"] == "rain_visit")
    assert q_rain["options"] == ["예", "아니오", "모름"] and q_rain["state"] == "unknown"
    bad = C.post(f"/api/jobs/{jid}/reuse/candidates/answers", json={"answers": {ids[2]: {"rain_visit": "가끔"}}})
    assert bad.status_code == 400
    assert C.post(f"/api/jobs/{jid}/reuse/candidates/answers", json={"answers": {ids[2]: {"photo": "x"}}}).status_code == 400
    n_before = len(st["pending"])
    st = C.post(f"/api/jobs/{jid}/reuse/candidates/answers", json={"answers": {ids[2]: {"rain_visit": "아니오", "indoor": "실외"}}}).json()
    assert len(st["pending"]) == n_before - 2
    f = next(c for c in st["confirmed"] if c["id"] == ids[2])["fields"]
    assert f["rain_visit"] == {"label": f["rain_visit"]["label"], "state": "user_confirmed", "value": "아니오"}
    # 빈 값을 보내면 사용자 답을 지워 원래 상태(unknown)로 — 다시 물음
    st = C.post(f"/api/jobs/{jid}/reuse/candidates/answers", json={"answers": {ids[2]: {"indoor": ""}}}).json()
    assert (ids[2], "indoor") in {(q["candidate_id"], q["field"]) for q in st["pending"]}
    # 질문지에는 후보별 질문이 없고(칸 번호는 그대로), 지역은 ‘정해짐’으로만 안내
    qs = C.get(f"/api/jobs/{jid}/category").json()["questions"]["sheets"][0]["blocks"]
    keys = [b.get("key") for b in qs if b.get("type") == "question"]
    assert "places" not in keys and "rain_visit" not in keys and "indoor" not in keys
    region_b = next(b for b in qs if b.get("key") == "region")
    assert "강릉" in region_b["help"] and region_b["kind"] == "선택"
    legacy_cells = {b["key"]: b["cell"] for b in reuse_flow.questions({"extra": db.jdump({"reuse": {"type": "03_rain", "source_ids": [a]}})})
                    ["sheets"][0]["blocks"] if b.get("type") == "question"}
    assert all(legacy_cells[b["key"]] == b["cell"] for b in qs if b.get("type") == "question")  # 기존 답변 칸이 밀리지 않음


def test_gate_blocks_until_ready():
    a = _post("[테스트] 게이트 원본", [(p, ["[지도]", GOOD], 1) for p in PLACES], tag="gt")
    jid = _start(type="01_food_top5", source_ids=[a]).json()["job_id"]
    r = C.post(f"/api/jobs/{jid}/package", json={"mode": "codex"})
    assert r.status_code == 409 and r.json()["code"] == "reuse_selection_missing"
    by = _by_name(_analyze(jid)["status"])
    r = C.post(f"/api/jobs/{jid}/package", json={"mode": "codex"})
    assert r.status_code == 409 and "확정" in r.json()["detail"]
    st = C.post(f"/api/jobs/{jid}/reuse/candidates/select", json={"ids": [by[p]["id"] for p in PLACES]}).json()
    assert [q["field"] for q in st["pending"]] == ["region"]  # 지역만 비어 있음(원본 질문지에 없음)
    r = C.post(f"/api/jobs/{jid}/package", json={"mode": "codex"})
    assert r.status_code == 409 and r.json()["pending"][0]["field"] == "region"
    C.post(f"/api/jobs/{jid}/reuse/candidates/answers", json={"job": {"region": "부산"}})
    r = C.post(f"/api/jobs/{jid}/package", json={"mode": "codex"})
    assert r.status_code == 200, r.text


def test_check_items_exact_id_not_substring():
    a = _post("[테스트] 정확 비교", [(p, ["[지도]", GOOD], 1) for p in PLACES], tag="ex")
    jid = _start(type="01_food_top5", source_ids=[a]).json()["job_id"]
    cands = _pick(jid, PLACES)
    job = _job(jid)
    items = [{"id": c["id"], "name": c["name"], "source_ids": c["source_ids"],
              "media": [{"kind": "real", "filename": c["photos"][0]["filename"], "source_id": c["photos"][0]["source_id"]}]} for c in cands]
    rc.check_items(job, items)
    for mutate, msg in [
        (lambda its: its[0].update(name=its[0]["name"][:3]), "확정 이름"),  # 이름 일부만(문자열 포함이면 통과했을 것)
        (lambda its: its[0].update(id="P-" + "0" * 10), "확정 후보에 없는"),
        (lambda its: its.pop(), "원고에 없습니다"),
        (lambda its: its.append(dict(its[0])), "확정 후보에 없는|두 번"),
        (lambda its: its[0].update(source_ids=["S999"]), "근거가 아닌 원본"),
        (lambda its: its[0]["media"][0].update(source_id="S999"), "원본이 아닌 사진"),
    ]:
        import copy
        import re
        its = copy.deepcopy(items)
        mutate(its)
        with pytest.raises(SpecError) as e:
            rc.check_items(job, its)
        assert re.search(msg, str(e.value)), (msg, str(e.value))


def test_legacy_job_exact_line_match():
    """v0.9.0 방식(후보 선택 이전) 작업: 질문지 ‘후보 확인’ 줄과 정확히 같은 이름만 — 부분 문자열은 막음."""
    a = _post("[테스트] 이전 방식", [(p, ["[지도]", GOOD], 1) for p in PLACES], tag="lg")
    jid = _start(type="01_food_top5", source_ids=[a]).json()["job_id"]
    with db.tx() as c:
        ex = db.jload(c.execute("SELECT extra FROM jobs WHERE id=?", (jid,)).fetchone()[0])
        ex["reuse"].pop("candidate_mode")
        c.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(ex), jid))
    job = _job(jid)
    blocks = reuse_flow.questions(job)["sheets"][0]["blocks"]
    cell = next(b["cell"] for b in blocks if b.get("key") == "places")  # 이전 작업은 질문지 방식 그대로
    with db.tx() as c:
        c.execute("UPDATE jobs SET answers=? WHERE id=?", (db.jdump({f"{reuse_flow.SHEET}!{cell}": "\n".join(PLACES)}), jid))
    job = _job(jid)
    rc.gate(job)  # 후보 선택 방식이 아니면 게이트 없음
    snap = reuse_flow.load_snapshot(job)
    base = {"type": "01_food_top5", "period": None, "target_count": 5, "count_change_approved": False,
            "source_posts": [{"id": p["id"], "url": p["url"], "media_files": []} for p in snap["posts"]]}
    reuse_flow.job_checks(job, {**base, "items": [{"name": p} for p in PLACES]})
    with pytest.raises(SpecError, match="후보 확인 답변에 없는 항목"):
        reuse_flow.job_checks(job, {**base, "items": [{"name": "해운대"}] + [{"name": p} for p in PLACES[1:]]})


def test_item_types_extract_sections_04():
    a = _post("[테스트] 파리 여행 주의", [
        ("아래의 한눈에 보기", ["DAY 01 · 파리", "에펠탑"], 0),
        ("지하철 소매치기 조심", ["지하철에서 누가 가방을 열려고 해서 당황했어요.", "가방은 앞으로 메고 다니세요."], 1),
        ("에펠탑 야경", ["정말 멋졌어요"], 1),
        ("서명 요구 사기", ["광장에서 서명을 요구하며 돈을 달라는 사기가 많아요.", "무시하고 지나가면 됩니다."], 1),
    ], cid="overseas_travel", tag="ct")
    jid = _start(type="04_caution", source_ids=[a], target_count=2).json()["job_id"]
    by = _by_name(_analyze(jid)["status"])
    assert set(by) == {"지하철 소매치기 조심", "서명 요구 사기"}  # 주의사항 소제목만(풍경·일정 소제목 제외)
    sp = by["지하철 소매치기 조심"]
    assert sp["fields"]["event"]["state"] == "known" and sp["fields"]["event"]["value"] == "직접 겪은 일"
    assert sp["fields"]["prevention"]["state"] == "known" and len(sp["photos"]) == 1
    st = C.post(f"/api/jobs/{jid}/reuse/candidates/select", json={"ids": [sp["id"], by["서명 요구 사기"]["id"]]}).json()
    fields = {(q["candidate_id"], q["field"]) for q in st["pending"]}
    assert (sp["id"], "response") in fields  # 직접 겪은 일 — 대처를 원본에서 못 찾았으니 물음
    assert (by["서명 요구 사기"]["id"], "response") not in fields  # 일반 주의사항이면 대처는 선택


def test_sources_unchanged_no_xlsx_and_running_lock():
    a = _post("[테스트] 원본 불변", [(p, ["[지도]", GOOD], 1) for p in PLACES], tag="un", url="https://blog.naver.com/x/7")
    before = _fingerprint(a)
    jid = _start(type="01_food_top5", source_ids=[a]).json()["job_id"]
    _pick(jid, PLACES)
    assert _fingerprint(a) == before  # 원본 작업·원고·사진·게시 상태 그대로
    from app.package import job_dir
    assert not list(job_dir(jid).rglob("*.xlsx"))
    with db.tx() as c:
        c.execute("UPDATE jobs SET gen_state=? WHERE id=?", (db.jdump({"state": "running"}), jid))
    by = _by_name(C.get(f"/api/jobs/{jid}/reuse/candidates").json())
    r = C.post(f"/api/jobs/{jid}/reuse/candidates/select", json={"ids": [by[p]["id"] for p in PLACES]})
    assert r.status_code == 409 and "제작 중" in r.json()["detail"]
    r = C.post(f"/api/jobs/{jid}/reuse/candidates/answers", json={"job": {"region": "서울"}})
    assert r.status_code == 409
    with db.tx() as c:
        c.execute("UPDATE jobs SET gen_state='{}' WHERE id=?", (jid,))


def test_candidate_api_only_for_candidate_jobs():
    j = C.post("/api/jobs", json={"category_id": "restaurant", "title": "[테스트] 일반", "is_test": True}).json()
    assert C.get(f"/api/jobs/{j['id']}/reuse/candidates").status_code == 404
    assert C.post(f"/api/jobs/{j['id']}/reuse/candidates/analyze", json={}).status_code == 404
