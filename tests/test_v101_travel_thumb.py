"""v1.0.1 — 여행 블로그 썸네일 디자인 일관성(사용자 검수 요청 2026-12-06: 제주편을 최종 모범 답안으로).

원인(조사 결과): 제주편(v0.8.1)은 이미지 생성이 썸네일 전체를 그렸고, 남해편(v0.9.4+)은 앱 합성(travel-v1: 목포 예시 크기·
도쿄 예시 테이프)인데 AI 레터링 PNG를 그대로 얹어 그림자가 레터링마다 달랐다(남해 레터링은 그림자 없음).
수정: 공통 기준 travel-v2(제주편 실측) — 지역명·부제 크기·위치, 긴/넓은 지역명 규칙, 표준 그림자, 제주 파란 붓 테이프 배지.
AI 레터링은 글자 성분만 남겨(그림자·번짐 제거) 같은 그림자를 넣는다. travel-v1 은 이전 결과 재현용으로 그대로 남는다.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app.production import compose, fonts, lettering, thumb_layout

ROOT = Path(__file__).resolve().parents[1]
V2 = ROOT / "app" / "production" / "assets" / "travel_v2"
A = thumb_layout.TRAVEL_DIR
need_fonts = pytest.mark.skipif(not (fonts.status("pretendard")["ok"] and fonts.status("nanum_pen")["ok"]),
                                reason="Pretendard·나눔손글씨 펜 글꼴이 설치되지 않은 환경(fonts/ 는 Git 제외)")
JEJU_SHA = "a977aca787bc7990fc2b21509f6fdaa1463b16747a253c14c24ffb5b48e2ee82"


def _g(tmp_path):
    g = []
    for n, v, sz in (("tl", 119, (768, 820)), ("tr", 127, (768, 820)), ("bot", 122, (1536, 716))):
        Image.new("RGB", sz, (v, v, v)).save(tmp_path / f"{n}.png")
        g.append(tmp_path / f"{n}.png")
    return g


def _letter(path: Path, w: int, h: int, *, halo: bool = False, scale: float = 1.0, color=(255, 255, 255)) -> Path:
    """손글씨 대신 ‘두 획’ 모양의 투명 레터링(가로 w × 세로 h, 진한 획). halo=True 면 AI가 넣은 듯한 어두운 그림자를 더한다."""
    W, H = round((w + 80) * scale), round((h + 80) * scale)
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    s = lambda v: round(v * scale)  # noqa: E731
    if halo:
        for x0 in (0, w // 2 + 10):
            d.rectangle([s(40 + x0 + 12), s(40 + 14), s(40 + x0 + w // 2 - 10 + 12), s(40 + h + 14)], fill=(20, 20, 20, 150))
    for x0 in (0, w // 2 + 10):
        d.rectangle([s(40 + x0), s(40), s(40 + x0 + w // 2 - 10), s(40 + h)], fill=(*color, 255))
    im.save(path)
    return path


def test_v2_standard_measured_from_jeju_and_default():
    lay = thumb_layout.travel_layout()
    assert thumb_layout.TRAVEL_STANDARD == "travel-v2" and lay["version"] == "travel-layout-v2-jeju"
    assert lay["model"]["sha256"] == JEJU_SHA                      # 제주 2편(운영·체험 같은 파일)에서 잰 값
    L = lay["lettering"]
    assert L["region"]["glyph_box"] == [497, 525, 513, 274] and L["region"]["color"] == "#FFFFFF"
    assert L["subtitle"]["glyph_box"] == [579, 817, 330, 101] and L["subtitle"]["color"] == "#000000" and L["subtitle"]["shadow"] is None
    sh = L["region"]["shadow"]
    assert sh["fit"]["glyph_height_px"] == 274 and 0.3 < sh["opacity"] < 0.8 and sh["offset_em"][1] > 0  # 아래쪽으로 떨어지는 그림자
    assert L["region"]["area_per_char"] == round(513 * 274 / 2)
    # 사진 칸·머리 선·영문 라벨·크림 붓 띠·테두리·로고 레이어는 v1 승인 레이아웃 그대로
    v1 = thumb_layout.travel_layout("travel-v1")
    assert lay["photo_slots"] == v1["photo_slots"] and lay["head_line"] == v1["head_line"] and lay["region_label"] == v1["region_label"]
    b = thumb_layout.travel_part_badge()
    im = Image.open(V2 / "part_badge.png")
    assert im.mode == "RGBA" and list(im.size) == b["size"] and b["source_sha256"] == JEJU_SHA
    assert b["pos"] == [936, 815] and b["gap_from_subtitle_right"] == 27 and b["approved_text"] == "2편"
    assert b["font"]["set"] == "nanum_pen" and b["font"]["size_ref"] == "2" and b["font"]["ref_height"] == 41
    with pytest.raises(Exception):
        thumb_layout.travel_layout("travel-v9")


def test_lettering_normalize_drops_ai_shadow():
    let = Image.new("RGBA", (40, 10), (0, 0, 0, 0))
    let.paste(Image.new("RGBA", (10, 10), (255, 255, 255, 255)), (0, 0))     # 흰 글자
    let.paste(Image.new("RGBA", (10, 10), (10, 10, 10, 180)), (20, 0))       # AI가 넣은 어두운 그림자
    n = thumb_layout._normalized_lettering(let, "#FFFFFF")
    a = np.asarray(n)
    assert a[5, 5, 3] == 255 and tuple(a[5, 5, :3]) == (255, 255, 255)
    assert a[5, 25, 3] <= 10                                                # 그림자 화소는 글자에서 빠짐
    b = np.asarray(thumb_layout._normalized_lettering(Image.new("RGBA", (4, 4), (0, 0, 0, 255)), "#000000"))
    assert b[0, 0, 3] == 255 and tuple(b[0, 0, :3]) == (0, 0, 0)            # 부제(검은 글자)는 어두운 성분을 글자로


@need_fonts
def test_ai_shadow_variation_gives_same_result(tmp_path):
    """같은 글자인데 AI가 그림자를 넣은 레터링/안 넣은 레터링 → v2 결과는 같은 그림자(레터링마다 그림자가 달라지지 않음)."""
    g = _g(tmp_path)
    plain = _letter(tmp_path / "지역명_남해.png", 520, 270)
    (tmp_path / "h").mkdir()
    halo = _letter(tmp_path / "h" / "지역명_남해.png", 520, 270, halo=True)
    sub = A / "lettering/부제_1박 2일.png"
    a, ia = thumb_layout.render_travel(g, tmp_path / "a.png", region_en="NAMHAE", region_lettering=plain, subtitle_lettering=sub)
    b, ib = thumb_layout.render_travel(g, tmp_path / "b.png", region_en="NAMHAE", region_lettering=halo, subtitle_lettering=sub)
    pa = np.asarray(Image.open(a).convert("RGB")).astype(int)
    pb = np.asarray(Image.open(b).convert("RGB")).astype(int)
    assert np.abs(pa - pb).max() <= 1, np.abs(pa - pb).max()
    assert ia["standard"] == "travel-v2" and ia["lettering"]["region"]["shadow"]["opacity"] > 0.3
    # 그림자가 실제로 들어감: 같은 레터링을 v1(그림자 없는 레터링 그대로)로 얹은 것보다 글자 아래가 어둡다
    v1, _ = thumb_layout.render_travel(g, tmp_path / "v1.png", region_en="NAMHAE", region_lettering=plain, subtitle_lettering=sub, standard="travel-v1")
    p1 = np.asarray(Image.open(v1).convert("L")).astype(int)
    p2 = np.asarray(Image.open(a).convert("L")).astype(int)
    x, y = ia["lettering"]["region"]["pos"]
    gw, gh = ia["lettering"]["region"]["glyph"]
    band = (slice(y + 40 + gh + 2, y + 40 + gh + 14), slice(x + 60, x + gw // 3))
    assert p2[band].mean() < p1[band].mean() - 5


@need_fonts
@pytest.mark.parametrize("scale", [0.4, 1.0, 2.5])
def test_jeju_shaped_lettering_lands_on_jeju_box(tmp_path, scale):
    """제주와 같은 비율(513×274)의 2글자 레터링은 원래 크기와 상관없이 제주 진한 획 상자에 놓인다."""
    p = _letter(tmp_path / "지역명_제주.png", 513, 274, scale=scale)
    _, info = thumb_layout.render_travel(_g(tmp_path), tmp_path / "o.png", region_en="JEJU", region_lettering=p,
                                         subtitle_lettering=A / "lettering/부제_1박 2일.png")
    r = info["lettering"]["region"]
    gw, gh = r["glyph"]
    assert abs(gh - 274) <= 2 and abs(gw / gh - 513 / 274) < 0.03, r  # 작은 그림(0.4배)은 그릴 때 반올림으로 너비가 몇 px 달라짐
    k = r["scale"]
    cx = r["pos"][0] + (40 + 513 / 2) * scale * k   # _letter: 획 상자가 그림 안 (40, 40) 에서 시작
    cy = r["pos"][1] + (40 + 274 / 2) * scale * k
    assert abs(cx - (497 + 513 / 2)) <= 2 and abs(cy - (525 + 274 / 2)) <= 2, (cx, cy)


@need_fonts
def test_size_rule_wide_long_and_tall_names(tmp_path):
    lay = thumb_layout.travel_layout()["lettering"]["region"]
    sub = A / "lettering/부제_1박 2일.png"
    g = _g(tmp_path)
    # 넓게 벌려 그린 2글자(남해 사례) → 높이를 다 채우지 않고 넓이를 제주 2글자만큼(제주보다 커 보이지 않음)
    w = _letter(tmp_path / "지역명_남해.png", 820, 274)
    _, i = thumb_layout.render_travel(g, tmp_path / "w.png", region_en="NAMHAE", region_lettering=w, subtitle_lettering=sub)
    gw, gh = i["lettering"]["region"]["glyph"]
    assert i["lettering"]["region"]["size_rule"] == "area" and gh < 274 and abs(gw * gh - 2 * lay["area_per_char"]) / (2 * lay["area_per_char"]) < 0.03
    # 좁고 높은 2글자 → 높이 한도(제주 높이)
    t = _letter(tmp_path / "지역명_경주.png", 300, 274)
    _, i = thumb_layout.render_travel(g, tmp_path / "t.png", region_en="GYEONGJU", region_lettering=t, subtitle_lettering=sub)
    assert i["lettering"]["region"]["size_rule"] == "height" and abs(i["lettering"]["region"]["glyph"][1] - 274) <= 2
    # 긴 지역명(7글자) → 너비 한도 980
    lg = _letter(tmp_path / "지역명_블라디보스토크.png", 1800, 274)
    _, i = thumb_layout.render_travel(g, tmp_path / "l.png", region_en="VLADIVOSTOK", region_lettering=lg, subtitle_lettering=sub)
    assert i["lettering"]["region"]["size_rule"] == "max_w" and i["lettering"]["region"]["glyph"][0] <= 980
    # 글자 수는 넘겨받은 글자(보관함 기록)가 파일 이름보다 우선 — 보관함 파일 이름은 ‘<해시>_지역명.png’
    hp = _letter(tmp_path / "abc123_지역명.png", 820, 274)
    _, i3 = thumb_layout.render_travel(g, tmp_path / "h2.png", region_en="NAMHAE", region_lettering=hp, subtitle_lettering=sub, region_text="남해")
    _, i4 = thumb_layout.render_travel(g, tmp_path / "w2.png", region_en="NAMHAE", region_lettering=w, subtitle_lettering=sub)
    assert i3["lettering"]["region"]["glyph"] == i4["lettering"]["region"]["glyph"]
    assert thumb_layout._char_count(None, "abc123_지역명", 3.0, 1.87) == 3  # 이름 규칙 밖이면 가로세로 비로 어림
    assert thumb_layout._char_count(None, "지역명_다낭 ", 3.0, 1.87) == 2


@need_fonts
def test_subtitle_and_badge_follow_jeju(tmp_path):
    g = _g(tmp_path)
    sub = _letter(tmp_path / "부제_2박 3일.png", 330, 101, color=(0, 0, 0))
    _, info = thumb_layout.render_travel(g, tmp_path / "o.png", region_en="NAMHAE", region_lettering=A / "lettering/지역명_목포.png",
                                         subtitle_lettering=sub, part_label="1편")
    s = info["lettering"]["subtitle"]
    assert abs(s["glyph"][0] - 330) <= 2 and abs(s["glyph"][1] - 101) <= 2 and "shadow" not in s
    pb = info["part_badge"]
    sub_right = s["pos"][0] + 40 * s["scale"] + s["glyph"][0]
    assert pb["badge"] == "travel-part-badge-v2-jeju" and pb["pos"][1] == 815 and abs(pb["pos"][0] - (sub_right + 27)) <= 2
    out = np.asarray(Image.open(tmp_path / "o.png").convert("RGB")).astype(int)
    x, y = pb["pos"]
    w, h = pb["size"]
    tape = out[y:y + h, x:x + w]
    blue = (tape[..., 2] > tape[..., 0] + 80)
    assert blue.mean() > 0.4 and np.median(tape[blue], 0)[2] > 170          # 제주 파란 붓 테이프
    assert (tape.min(2) > 225).sum() > 150                                  # 흰 글자 ‘1편’


@need_fonts
def test_v2_day_label_fits_text_box_and_keeps_stroke():
    meta = thumb_layout.travel_part_badge()
    tx, ty, tw, th = meta["text_box"]
    for label in ("1일차", "7일차", "10일차"):
        im = Image.new("RGBA", (1536, 1536), (0, 0, 0, 255))
        info = thumb_layout._place_part_badge(im, label, 894, A)
        assert info["text"] == label and info["badge"] == "travel-part-badge-v2-jeju"
        x, y = info["pos"]
        tape = np.asarray(im.convert("RGB").crop((x, y, x + meta["size"][0], y + meta["size"][1]))).astype(int)
        ys, xs = np.nonzero(tape.min(2) > 200)
        assert xs.min() >= tx - 3 and xs.max() <= tx + tw + 3 and ys.min() >= ty - 3 and ys.max() <= ty + th + 3, label
    two = thumb_layout._place_part_badge(Image.new("RGBA", (1536, 1536)), "2편", 894, A)
    assert two["stroke"] == 0                                               # ‘N편’은 제주 ‘2’ 높이 그대로(줄이지 않음)


def test_compose_passes_lettering_text_and_rules_say_standard():
    assert compose._lettering_text("result:레터링/지역명_남해.png") == "남해"
    assert compose._lettering_text("asset:lettering/지역명_목포.png") == "목포"
    assert compose._lettering_text("result:레터링/아무이름.png") == ""
    assert [v["text"] for v in thumb_layout.travel_layout("travel-v1")["lettering"].values()] == ["목포", "1박 2일"]  # 승인 예시 레터링 목록은 그대로
    job = {"category_id": "domestic_travel", "id": 0, "extra": "{}"}
    t = lettering.rules_text(job)
    assert "제주편 기준" in t and "그림자" in t and "편 번호를 넣지 않습니다" in t


TRIAL = ROOT / "data_trial"


@need_fonts
@pytest.mark.skipif(not (TRIAL / "blog_lab.db").is_file(), reason="체험 데이터(data_trial) 없음")
def test_real_namhae_v1_reproduces_and_v2_rebuilds_without_touching_sources(tmp_path):
    """실자료(읽기만): 남해 1편 썸네일을 같은 사진·레터링으로 다시 합성 — v1 은 기존 파일과 화소까지 같고(기존 기준 불변),
    v2 는 제주 기준 크기·그림자·배지로 새로 만든다. 원본 사진·레터링·기존 썸네일 파일은 바뀌지 않는다."""
    import hashlib
    db = sqlite3.connect(f"file:{TRIAL / 'blog_lab.db'}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    row = db.execute("SELECT * FROM thumbnails WHERE id=15 AND job_id=15").fetchone()
    if not row or not Path(row["file"]).is_file():
        pytest.skip("남해 썸네일 기록 없음")
    c = json.loads(row["params"])["compose"]
    uid = Path(row["file"]).parents[2].name
    photos = [TRIAL / "work" / uid / "media" / db.execute("SELECT stored_name FROM media WHERE id=?", (i,)).fetchone()[0] for i in c["photos"]]
    let = next((TRIAL / "work" / uid / "제작폴더" / "회차").glob("*/결과/레터링"))
    rl, sl = let / c["region_lettering"].split("/", 1)[1], let / c["subtitle_lettering"].split("/", 1)[1]
    files = photos + [rl, sl, Path(row["file"])]
    if not all(p.is_file() for p in files):
        pytest.skip("남해 원본 자료 없음")
    before = [hashlib.sha256(p.read_bytes()).hexdigest() for p in files]
    o1, _ = thumb_layout.render_travel(photos, tmp_path / "v1.png", region_en="NAMHAE", region_lettering=rl, subtitle_lettering=sl,
                                       part_label="1편", standard="travel-v1")
    assert np.array_equal(np.asarray(Image.open(o1).convert("RGB")), np.asarray(Image.open(row["file"]).convert("RGB")))
    _, info = thumb_layout.render_travel(photos, tmp_path / "v2.png", region_en="NAMHAE", region_lettering=rl, subtitle_lettering=sl,
                                         part_label="1편", region_text="남해")
    gw, gh = info["lettering"]["region"]["glyph"]
    assert gh <= 274 and gw * gh <= 513 * 274 * 1.02                        # 제주보다 커지지 않음(이전 v1: 높이 312)
    assert info["part_badge"]["badge"] == "travel-part-badge-v2-jeju" and "shadow" in info["lettering"]["region"]
    assert [hashlib.sha256(p.read_bytes()).hexdigest() for p in files] == before


def test_v2_subtitle_tape_is_jeju_cream_only_tape_changes():
    """사용자 결정(2026-12-06): 부제 아래 테이프는 제주편 기준 크림색으로 통일 — 모양·질감·투명도와 다른 레이어는 그대로."""
    import hashlib
    ov = thumb_layout.travel_layout()["overlay"]
    assert ov["file"] == "overlay.png" and ov["from"] == "travel_v1/overlay.png" and ov["cream"] == [240, 229, 211]
    assert thumb_layout.travel_overlay_path("travel-v1") == A / "overlay.png"   # 이전 기준은 회색 테이프 그대로(재현용)
    assert thumb_layout.travel_overlay_path() == V2 / "overlay.png"
    assert hashlib.sha256((A / "overlay.png").read_bytes()).hexdigest() == "3a3c6a83a705e1f0439776129c44ed51c3f410481eab0832b88fc128714b48cc"
    v1 = np.asarray(Image.open(A / "overlay.png").convert("RGBA")).astype(int)
    v2 = np.asarray(Image.open(V2 / "overlay.png").convert("RGBA")).astype(int)
    assert (v1[..., 3] == v2[..., 3]).all()                                  # 모양·투명도 그대로
    diff = np.abs(v1 - v2).max(-1) > 0
    ys, xs = np.nonzero(diff)
    x0, y0, x1, y1 = ov["tape_box"]
    assert xs.min() >= x0 and xs.max() < x1 and ys.min() >= y0 and ys.max() < y1  # 테이프 상자 밖은 한 화소도 바뀌지 않음
    assert diff.sum() == ov["tape_pixels"]
    tape = v2[diff][:, :3]
    med = np.median(tape, 0)
    assert np.abs(med - np.array([240, 229, 211])).max() <= 3                 # 제주 크림색
    old = v1[diff][:, :3]
    assert (old.max(-1) - old.min(-1)).max() < 14                             # 바뀐 곳은 원래 회색(저채도)만
    warm = tape[:, 0] - tape[:, 2]
    assert np.median(warm) > 20 and (warm > 8).mean() > 0.95                # 이제 따뜻한 크림색(밝은 질감 화소만 255에서 잘림)


@need_fonts
def test_render_v2_uses_cream_overlay_and_v1_keeps_grey(tmp_path):
    g = _g(tmp_path)
    reg = _letter(tmp_path / "지역명_제주.png", 513, 274)
    sub = _letter(tmp_path / "부제_3박 4일.png", 330, 101, color=(0, 0, 0))
    out = {}
    for std in ("travel-v1", "travel-v2"):
        _, info = thumb_layout.render_travel(g, tmp_path / f"{std}.png", region_en="JEJU", region_lettering=reg, subtitle_lettering=sub,
                                             part_label="2편", standard=std, region_text="제주")
        out[std] = (np.asarray(Image.open(tmp_path / f"{std}.png").convert("RGB")).astype(int), info)
    assert out["travel-v2"][1]["overlay"] == "overlay.png" and out["travel-v1"][1]["overlay"] == "travel_v1/overlay.png"
    # 테이프 화소 중 글자·배지에 덮이지 않은 곳(렌더 결과가 레이어 색 그대로인 곳)에서 색 비교
    o1 = np.asarray(Image.open(A / "overlay.png").convert("RGBA")).astype(int)
    o2 = np.asarray(Image.open(V2 / "overlay.png").convert("RGBA")).astype(int)
    tape = (np.abs(o1 - o2).max(-1) > 0) & (o1[..., 3] == 255)
    r1, r2 = out["travel-v1"][0], out["travel-v2"][0]
    free = tape & (np.abs(r1 - o1[..., :3]).max(-1) <= 2) & (np.abs(r2 - o2[..., :3]).max(-1) <= 2)
    assert free.sum() > 200  # 테이프 대부분은 부제 글자·배지·그림자에 덮이고 가장자리만 그대로 보임
    w1, w2 = (r1[..., 0] - r1[..., 2])[free], (r2[..., 0] - r2[..., 2])[free]
    assert np.median(w1) < 3 and np.median(w2) > 20
