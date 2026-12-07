"""v0.9.5 실사용 피드백 — 본문 사진·문단 배치, 여행 코스 선별, 국내여행 분할 썸네일 편수 표시.

- 이어지는 블록(`"continue": true`): 같은 소제목 아래 ‘사진(최대 2개) + 문단’ 반복 — 새 소제목·레이블 없이 렌더·원고 변환,
  칸이 없는 기존 JSON 은 결과가 그대로(승인 참조 출력 바이트 비교는 test_v090_production 이 계속 확인)
- 검수: 미디어 3개 이상 연속은 ‘확인’(warn, 직접 승인 가능) — 원고를 지우거나 다시 만들지 않음
- 제작 지시: 모든 스펙 카테고리 결과 형식 지시에 본문 배치 기준, 여행 코스 기준은 여행만
- 썸네일: 국내여행 여러 편이면 ‘N편’ 파란 표시, 한 편은 표시 없음(기존 그대로). 해외여행은 편수가 아니라 ‘N일차’(test_v095_overseas_day)
- 기존 작업 반영 도구: 운영 데이터 폴더 거부
"""
from __future__ import annotations

import copy
import importlib.util
import json
import re
from pathlib import Path

import pytest
from PIL import Image

from test_backend import C
from app import db, review
from app.production import compose, flow, fonts, lettering, manuscript, registry, thumb_layout
from app.production.kit import SpecError, check_continue, is_cont

ROOT = Path(__file__).resolve().parents[1]
HAS_PRET = fonts.status("pretendard")["ok"]
need_pret = pytest.mark.skipif(not HAS_PRET, reason="Pretendard 글꼴이 설치되지 않은 환경(fonts/ 는 Git 제외)")
HAS_NANUM = fonts.status("nanum_pen")["ok"]
need_nanum = pytest.mark.skipif(not HAS_NANUM, reason="나눔손글씨 펜 글꼴이 설치되지 않은 환경(fonts/ 는 Git 제외)")

# 스펙별 이야기 블록 목록 위치(예시 JSON 기준)
BLOCKS = {
    "restaurant@1.3": lambda d: d["stories"],
    "domestic_travel@1.1": lambda d: d["days"][0]["stories"],
    "overseas_travel@1.1": lambda d: d["days"][0]["stories"],
    "climbing@1.0": lambda d: d["stories"],
    "stay_review@1.0": lambda d: d["stories"],
    "product_review@1.0": lambda d: d["products"][0]["stories"],
    "ai_study@1.0": lambda d: d["sections"],
    "ai_info@1.0": lambda d: d["sections"],
    "dev_log@1.0": lambda d: d["sections"],
}


def _demo(spec):
    return json.loads((spec.dir / "03_data" / "example_demo.json").read_text(encoding="utf-8"))


def _cont_from(b: dict) -> dict:
    """앞 블록(b)을 본뜬 이어지는 블록 — 소제목·레이블·링크·총평 표시 없이, 새 문단 두 줄."""
    c = {k: copy.deepcopy(v) for k, v in b.items() if k not in ("heading", "label", "link", "section", "is_closing", "lines", "highlight")}
    c["continue"] = True
    if "is_closing" in b:
        c["is_closing"] = False
    c["lines"] = ["같은 장소에서 이어서 찍은 장면이에요.", "두 번째 사진 이야기를 이어 씁니다."]
    c["highlight"] = 1 if isinstance(b.get("highlight"), int) else "두 번째 사진 이야기"
    if isinstance(c.get("media"), str):  # 같은 미디어 두 번 금지(노트 규칙) — 새 파일 이름
        c["media"] = "demo/이어지는_사진.png"
    elif isinstance(c.get("media"), list):
        c["media"] = [{**m, "filename": f"이어지는_사진_{i}.jpg"} for i, m in enumerate(c["media"])]
    return c


@pytest.mark.parametrize("sid", sorted(BLOCKS))
def test_continue_block_renders_under_same_heading(sid):
    s = registry.get(sid)
    d = _demo(s)
    blocks = BLOCKS[sid](d)
    heads = [b["heading"] for b in blocks]
    i = next(k for k, b in enumerate(blocks) if b.get("kind", "story") in ("story", "photo"))  # 이어 쓸 이야기 블록(노트: 뉴스·코드 제외)
    blocks.insert(i + 1, _cont_from(blocks[i]))
    s.validate(d)
    html = s.render(d).html
    base_html = s.render(_demo(s)).html
    assert "두 번째 사진 이야기" in html
    for h in heads:  # 소제목이 늘거나 사라지지 않음
        assert html.count(h) == base_html.count(h), h
    md = manuscript.to_manuscript(s.family, d)
    base = manuscript.to_manuscript(s.family, _demo(s))
    assert len(re.findall(r"^## ", md, re.M)) == len(re.findall(r"^## ", base, re.M))  # 새 소제목 없음
    assert "두 번째 사진 이야기" in md


@pytest.mark.parametrize("sid", ["restaurant@1.3", "domestic_travel@1.1"])
def test_story_numbering_counts_only_headings(sid):
    s = registry.get(sid)
    d = _demo(s)
    base = re.findall(r"S\W*T\W*O\W*R\W*Y\W*(\d\d)", s.render(_demo(s)).html)
    BLOCKS[sid](d).insert(1, _cont_from(BLOCKS[sid](d)[0]))
    nums = re.findall(r"S\W*T\W*O\W*R\W*Y\W*(\d\d)", s.render(d).html)
    assert base and nums == base  # 이어지는 블록은 번호를 쓰지 않음(번호 순서 그대로)


def test_legacy_json_unchanged_without_continue():
    for sid in BLOCKS:
        s = registry.get(sid)
        d = _demo(s)
        assert not any(is_cont(b) for b in BLOCKS[sid](d))
        assert s.render(d).html == s.render(copy.deepcopy(d)).html


def test_check_continue_rules():
    ok = {"heading": "a", "media": [1], "lines": ["x"], "highlight": "x"}
    check_continue([ok, {"continue": True, "media": [1], "lines": ["y"]}])
    check_continue([ok, {"continue": False, "heading": "b"}])
    with pytest.raises(SpecError, match="첫 블록"):
        check_continue([{"continue": True}])
    with pytest.raises(SpecError, match="소제목"):
        check_continue([ok, {"continue": True, "heading": "새 소제목"}])
    with pytest.raises(SpecError, match="true 또는 false"):
        check_continue([ok, {"continue": "yes"}])
    s = registry.get("restaurant@1.3")
    d = _demo(s)
    d["stories"].insert(0, _cont_from(d["stories"][0]))
    with pytest.raises(SpecError):
        s.validate(d)


def test_travel_closing_must_stay_on_heading_block():
    s = registry.get("domestic_travel@1.1")
    d = _demo(s)
    st = d["days"][-1]["stories"]
    st.append(_cont_from(st[-1]))  # 마무리 소제목 뒤 이어지는 블록 — 마무리는 소제목 블록 기준
    s.validate(d)


def _media_lines(ms: str) -> list[str]:
    return re.findall(r"^\[(?:사진|GIF|영상): .+\]$", ms, re.M)


def test_review_warns_three_consecutive_media_and_allows_two():
    s = registry.get("domestic_travel@1.1")
    ms = manuscript.to_manuscript(s.family, _demo(s))
    first = _media_lines(ms)[0]
    names = {m[m.index(": ") + 2:-1] for m in _media_lines(ms)}
    rules = registry.review_overrides(s)
    base = {i["code"] for i in review.review(ms, rules, names, set())["items"]}
    assert "media_run" not in base
    two = ms.replace(first, first + "\n[사진: 추가1.jpg]", 1)
    three = ms.replace(first, first + "\n[사진: 추가1.jpg]\n[사진: 추가2.jpg]", 1)
    r2 = review.review(two, rules, names | {"추가1.jpg"}, set())
    r3 = review.review(three, rules, names | {"추가1.jpg", "추가2.jpg"}, set())
    assert "media_run" not in {i["code"] for i in r2["items"]}  # 연속 2개는 허용(예시 첫 사진은 단독)
    items3 = [i for i in r3["items"] if i["code"] == "media_run"]
    assert items3 and items3[0]["level"] == "warn" and "연속" in items3[0]["message"]
    assert "media_run" in review.APPROVABLE  # 직접 승인 가능 — 원고 삭제·재생성 없음


def test_review_counts_gif_and_video_together():
    s = registry.get("restaurant@1.3")
    ms = manuscript.to_manuscript(s.family, _demo(s))
    first = _media_lines(ms)[0]
    ms3 = ms.replace(first, first + "\n[GIF: a.gif]\n[영상: b.mp4]", 1)
    names = {m[m.index(": ") + 2:-1] for m in _media_lines(ms3)}
    codes = {i["code"] for i in review.review(ms3, registry.review_overrides(s), names, set())["items"]}
    assert "media_run" in codes


def test_body_rules_in_every_spec_output_rules_and_route_only_for_travel():
    for s in registry.all_specs():
        o = flow.package_overrides(s, "codex", "r1", "결과", "썸네일 지시", rtype="time" if s.category == "reuse" else None)
        assert "연속 최대 2개" in o["rules"], s.spec_id
        assert ("여행 코스(아래의 한눈에 보기) 선별 기준" in o["rules"]) == (s.family == "travel"), s.spec_id
        assert "썸네일 지시" in o["rules"]
    legacy = flow.body_rules(None, True)
    assert "연속 최대 2개" in legacy and "선별 기준" in legacy
    assert "선별 기준" not in flow.body_rules(None, False)
    t = flow.TRAVEL_ROUTE_RULES
    for w in ("숙소", "교통", "출발", "관광지", "맛집", "방문 순서"):
        assert w in t


def _job(cat, title):
    jid = C.post("/api/jobs", json={"category_id": cat, "title": title, "is_test": True}).json()["id"]
    return jid, db.q1("SELECT * FROM jobs WHERE id=?", (jid,))


def _draft(jid, part):
    with db.tx() as c:
        c.execute("INSERT INTO drafts(job_id, part, version, source, manuscript, created_at) VALUES(?,?,?,?,?,?)",
                  (jid, part, 1, "manual", f"{part}편 원고", db.now()))


def test_travel_part_label_posts_not_days():
    jid, job = _job("domestic_travel", "[테스트] 한 편 여행")
    assert compose.travel_part_label(job, 1) is None  # 한 편짜리 글 — 표시 없음
    _draft(jid, 1)
    assert compose.travel_part_label(job, 1) is None
    _draft(jid, 2)
    assert compose.travel_part_label(job, 1) == "1편" and compose.travel_part_label(job, 2) == "2편"
    oid, ojob = _job("overseas_travel", "[테스트] 해외 여러 편")
    _draft(oid, 1)
    _draft(oid, 2)
    assert compose.travel_part_label(ojob, 2) is None  # 해외여행은 편수 표시 없음(일차 표시는 travel_day_label)


def test_lettering_rules_keep_part_number_out_of_lettering():
    _, job = _job("domestic_travel", "[테스트] 레터링 지시")
    t = lettering.rules_text(job)
    assert "편수 표시" in t and "편 번호를 넣지 않습니다" in t


def test_part_badge_asset_is_extracted_from_approved_example():
    # v1.0.1: 기본 편수 배지는 제주편 테이프(travel-v2, test_v101_travel_thumb). 도쿄 예시 테이프(v1)는 이전 결과 재현용으로 그대로 확인
    meta = thumb_layout.travel_part_badge("travel-v1")
    im = Image.open(thumb_layout.TRAVEL_DIR / "part_badge.png")
    assert im.mode == "RGBA" and list(im.size) == meta["size"]
    assert meta["source"].startswith("references/002_해외여행/")
    assert (ROOT / meta["source"]).exists()
    # 편수 글자 글꼴: 사용자 승인 나눔손글씨 펜(해시 고정), 크기 기준은 승인 ‘1일차’의 ‘1’ 높이
    fm = meta["font"]
    assert fm["set"] == "nanum_pen" and fm["file"] in fonts.FONT_SETS["nanum_pen"]["files"]
    assert fonts.FONT_SETS["nanum_pen"]["files"][fm["file"]]["sha256"]
    assert fm["size_ref"] == "1" and fm["ref_height"] == 38 and fm["stroke_em"] == 0


def test_part_badge_refuses_without_approved_font(tmp_path, monkeypatch):
    """글꼴이 없거나 해시가 다르면 다른 글꼴로 대신 그리지 않고 멈춘다."""
    real = fonts.status
    monkeypatch.setattr(thumb_layout.fonts, "status",
                        lambda set_id, base=None: {**real(set_id, base), "ok": False, "message": "편수 표시 글꼴 없음"} if set_id == "nanum_pen" else real(set_id, base))
    im = Image.new("RGBA", (1536, 1536))
    with pytest.raises(SpecError, match="편수 표시 글꼴 없음"):
        thumb_layout._place_part_badge(im, "1편", 900, tmp_path)
    assert im.getbbox() is None  # 아무것도 그리지 않음


def _g(tmp_path):
    g = []
    for n, v, sz in (("tl", 119, (768, 820)), ("tr", 127, (768, 820)), ("bot", 122, (1536, 716))):
        Image.new("RGB", sz, (v, v, v)).save(tmp_path / f"{n}.png")
        g.append(tmp_path / f"{n}.png")
    return g


@need_pret
@need_nanum
def test_render_travel_badge_only_when_labelled(tmp_path):
    import numpy as np
    A = thumb_layout.TRAVEL_DIR
    kw = dict(region_en="MOKPO", region_lettering=A / "lettering/지역명_목포.png", subtitle_lettering=A / "lettering/부제_1박 2일.png")
    a, ia = thumb_layout.render_travel(_g(tmp_path), tmp_path / "a.png", **kw)
    b, ib = thumb_layout.render_travel(_g(tmp_path), tmp_path / "b.png", part_label=None, **kw)
    c, ic = thumb_layout.render_travel(_g(tmp_path), tmp_path / "c.png", part_label="2편", **kw)
    assert a.read_bytes() == b.read_bytes() and "part_badge" not in ia  # 표시 없음 = 기존 결과 그대로
    assert ic["part_badge"]["text"] == "2편"
    assert ic["part_badge"]["font"] == "NanumPenScript-Regular" and ic["part_badge"]["stroke"] == 0
    x, y = ic["part_badge"]["pos"]
    w, h = ic["part_badge"]["size"]
    pa = np.asarray(Image.open(a).convert("RGB")).astype(int)
    pc = np.asarray(Image.open(c).convert("RGB")).astype(int)
    diff = np.abs(pa - pc).max(2) > 0
    ys, xs = np.nonzero(diff)
    assert ys.min() >= y - 2 and ys.max() <= y + h + 2 and xs.min() >= x - 2 and xs.max() <= x + w + 2  # 표시 자리만 바뀜
    with pytest.raises(SpecError):
        thumb_layout.render_travel(_g(tmp_path), tmp_path / "d.png", part_label="1편\n2편", **kw)


def _apply_tool():
    spec = importlib.util.spec_from_file_location("structured_revision_apply", ROOT / "tools" / "structured_revision_apply.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_apply_tool_refuses_production_data(tmp_path, capsys):
    m = _apply_tool()
    assert m.main(["--data", str(ROOT / "data"), "--job", "1", "--part", "1", "--content", "x.json", "--apply"]) == 2
    assert "운영 데이터" in capsys.readouterr().out
    assert m.main(["--data", r"C:\Projects\BLOG-LAB-STUDIO\data", "--job", "1", "--part", "1", "--content", "x.json"]) == 2
    assert m.main(["--data", str(tmp_path), "--job", "1", "--part", "1", "--content", "x.json"]) == 2  # 데이터 폴더 아님
