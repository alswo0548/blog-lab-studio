"""v1.0.1 여행 블로그 썸네일 공통 기준 v2 — 제주편(사용자 지정 최종 모범 답안)의 실제 수치를 떼어 기준 파일로 만든다.

    .venv\\Scripts\\python.exe tools\\travel_v2_extract.py <제주 2편 썸네일 PNG 경로>

배경(2026-12-06 사용자 검수 요청): 같은 여행 썸네일인데 제주편과 남해편의 지역명 크기·그림자·여행 기간·편수 배지·
중앙 요소 비율이 달랐다. 원인 — 제주편(2026-12-01, v0.8.1)은 이미지 생성이 썸네일 전체를 그렸고, 남해편(2026-12-05, v0.9.4+)은
앱 합성(travel_v1: 목포 예시 기준 크기·도쿄 예시 테이프)인데 AI 레터링 PNG를 그대로 얹어 그림자가 레터링마다 달랐다.
사용자 결정: 제주편을 최종 모범 답안으로, 국내·해외 모든 여행 블로그 썸네일에 같은 기준을 쓴다.

- 입력(읽기만): 제주 2편 썸네일(1254×1254, 운영·체험 데이터의 같은 파일 — SHA-256 을 기록). 사진이 들어 있어 저장소에 복사하지 않는다.
- 출력: app/production/assets/travel_v2/
    layout.json      지역명·부제 레터링의 진한 획 상자(높이·중심, 1536 기준), 긴 지역명 규칙, 표준 그림자(지역명), 배지 위치
    part_badge.png   제주편 파란 붓 테이프(글자 ‘2편’만 주변 테이프 색으로 메움, 가장자리는 파란 정도로 반투명 — 배경색 섞임 없음)
    part_badge.json  테이프 위치(부제 오른쪽 끝 + 제주 간격, 제주 세로 위치)·글자 상자·글자색·기울기·글자 크기 기준
    overlay.png      v1 승인 레이아웃 레이어에서 부제 아래 회색 테이프만 제주편 크림색으로 바꾼 것(모양·질감·투명도 그대로,
                     사용자 결정 2026-12-06 ‘제주편 기준 크림색으로 통일’)
- 그대로 쓰는 것(v1): 사진 칸·크림 붓 띠·테두리·TRAVEL/영문 라벨·머리 선·로고(제주편도 같은 레이아웃).
- 표준 그림자: 제주편 지역명 아래 크림 붓 띠(배경 밝기를 아는 곳)에서 어두워진 정도를 재어 ‘글자 획을 옮기고 흐린 검은 그림자’
  (오프셋·흐림·불투명도, 글자 높이 비례)로 맞춘 값. 승인 목포 레터링 PNG의 그림자 맞춤 값은 비교용으로만 기록.
- 다시 실행해도 같은 결과(난수 없음). 원본 파일은 바꾸지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
V1 = ROOT / "app" / "production" / "assets" / "travel_v1"
OUT = ROOT / "app" / "production" / "assets" / "travel_v2"
N = 1536
JEJU_SHA = "a977aca787bc7990fc2b21509f6fdaa1463b16747a253c14c24ffb5b48e2ee82"  # 제주 2편(운영 data·data_trial 같은 파일)
REGION_BOX = (420, 480, 1160, 800)   # 지역명 흰 획을 찾을 범위(1536 기준)
SUB_BOX = (520, 770, 980, 930)       # 부제 검은 획을 찾을 범위
BADGE_BOX = (900, 790, 1120, 920)    # 파란 테이프를 넉넉히 감싸는 상자
TAPE_BOX = (575, 845, 970, 945)      # v1 레이어의 부제 아래 회색 테이프를 감싸는 상자
CREAM_BOX = (560, 822, 925, 915)     # 제주 부제 주변 크림색을 재는 범위(글자·배지 제외)


def _components(mask: np.ndarray, box, area_min: int) -> np.ndarray:
    import cv2
    x0, y0, x1, y1 = box
    m = np.zeros_like(mask, dtype=np.uint8)
    m[y0:y1, x0:x1] = mask[y0:y1, x0:x1]
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8)
    # 글자 획만(작은 점·가는 가로 선(머리 선·띠 가장자리) 제외)
    keep = [i for i in range(1, n) if st[i, 4] >= area_min and st[i, 2] > 12 and st[i, 3] > 12 and not (st[i, 2] > 400 and st[i, 3] < 20)]
    return np.isin(lab, keep)


def _box(m: np.ndarray) -> list[int]:
    ys, xs = np.nonzero(m)
    return [int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1)]


def _fit(g: np.ndarray, obs: np.ndarray, m: np.ndarray, crop=None, blank=None) -> tuple:
    """그림자 모델 맞춤: 글자 획 g 를 (dx,dy) 옮기고 가우스 흐림(s) × 불투명도(o) — m 화소에서 obs 와 최소제곱."""
    best = None
    for dx in range(0, 20):
        for dy in range(0, 20):
            sh = np.roll(np.roll(g, dy, 0), dx, 1)
            for s in (2, 3, 4, 5, 6, 8, 10, 12):
                b = np.asarray(Image.fromarray((sh * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(s))).astype(float) / 255
                if crop:
                    b = b[crop[1]:crop[3], crop[0]:crop[2]]
                if blank is not None:
                    b = b * blank
                o = float((b[m] * obs[m]).sum() / max((b[m] ** 2).sum(), 1e-9))
                err = float(((o * b[m] - obs[m]) ** 2).sum())
                if best is None or err < best[0]:
                    best = (err, dx, dy, s, o)
    return best


def fit_shadow(big: Image.Image, region_box: list[int]) -> dict:
    """제주편 지역명 그림자 실측 — 제주는 사진 위라 그림자만 떼어 낼 수 없어, 글자 아래 크림 붓 띠(배경 밝기를 아는 곳)에서
    ‘같은 줄의 글자 먼 크림 밝기 대비 어두워진 정도’를 그림자로 보고 모델(획 이동·흐림·불투명도)을 맞춘다.
    참고로 승인 레터링 지역명_목포.png(그림자 포함 PNG)의 맞춤 값도 함께 기록한다(사용하지 않음)."""
    import cv2
    J = np.asarray(big).astype(float)
    R, G, B = J[..., 0], J[..., 1], J[..., 2]
    x0, y0, x1, y1 = REGION_BOX
    glyph = np.zeros(J.shape[:2])
    glyph[y0:y1, x0:x1] = ((R > 238) & (G > 238) & (B > 238))[y0:y1, x0:x1]
    cx0, cy0, cx1, cy1 = 440, 700, 1100, 830  # 크림 붓 띠와 글자 아랫부분이 겹치는 곳
    a = J[cy0:cy1, cx0:cx1]
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    L = a.mean(2)
    gl = glyph[cy0:cy1, cx0:cx1].astype(np.uint8)
    near = cv2.dilate(gl, np.ones((41, 41), np.uint8)).astype(bool) & ~cv2.dilate(gl, np.ones((3, 3), np.uint8)).astype(bool)
    ratio = (r - b) / np.maximum(r, 1)
    cream = (r > g) & (g > b) & (ratio > 0.06) & (ratio < 0.3) & (r > 90)
    far = cream & ~cv2.dilate(gl, np.ones((81, 81), np.uint8)).astype(bool)
    rowL = np.array([np.median(L[y][far[y]]) if far[y].sum() > 20 else 0.0 for y in range(L.shape[0])])
    m = cream & near & (rowL > 0)[:, None]
    obs = np.clip(1 - L / np.where(rowL > 0, rowL, 1)[:, None], 0, 1)
    pad = 60  # 계산량 줄이기: 그림자가 닿을 수 있는 범위만 잘라 맞춤(결과는 같음)
    sub = glyph[cy0 - pad:cy1 + pad, cx0 - pad:cx1 + pad]
    err, dx, dy, s, o = _fit(sub, obs, m, crop=(pad, pad, pad + cx1 - cx0, pad + cy1 - cy0))
    gh = region_box[3]
    # 참고: 목포 승인 레터링 PNG 의 그림자 맞춤
    mk = np.asarray(Image.open(V1 / "lettering" / "지역명_목포.png").convert("RGBA")).astype(float)
    A, Lm = mk[..., 3] / 255, mk[..., :3].mean(2) / 255
    core, shadow = np.pad(A * Lm, 30), np.pad(A * (1 - Lm), 30)
    me, mdx, mdy, ms, mo = _fit((core > 0.5).astype(float), shadow, np.ones_like(shadow, bool), blank=1 - core)
    mgh = _box(A >= 0.5)[3]
    return {"color": "#000000", "offset_em": [round(dx / gh, 4), round(dy / gh, 4)], "blur_em": round(s / gh, 4), "opacity": round(o, 3),
            "fit": {"source": "제주 2편 — 지역명 아래 크림 붓 띠 화소(글자 41px 이내, 같은 줄 먼 크림 대비 어두워진 정도)",
                    "glyph_height_px": gh, "offset_px": [dx, dy], "blur_px": s, "pixels": int(m.sum()),
                    "relative_error": round(err / float((obs[m] ** 2).sum()), 3)},
            "reference_mokpo": {"offset_em": [round(mdx / mgh, 4), round(mdy / mgh, 4)], "blur_em": round(ms / mgh, 4), "opacity": round(mo, 3),
                                "relative_error": round(me / float((shadow ** 2).sum()), 3),
                                "note": "승인 레터링 지역명_목포.png 의 그림자 — 제주편보다 옅고 짧음(사용하지 않음, 비교 기록)"}}


def extract_badge(big: Image.Image, sub_right: int) -> dict:
    import cv2
    a = np.asarray(big.crop(BADGE_BOX)).astype(float)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    blue = (b > r + 40) & (b > g + 5) & (b > 90)
    h, w = blue.shape
    fillm = np.zeros_like(blue)
    for y in range(h):  # 줄마다 테이프 범위(글자 화소 포함)
        xs = np.where(blue[y])[0]
        if len(xs) >= 6:
            fillm[y, xs.min():xs.max() + 1] = True
    white = fillm & (a.min(2) > 170) & (b >= r - 5)  # 흰 글자(크림 배경은 b<r 라 제외)
    n, lab, st, _ = cv2.connectedComponentsWithStats(white.astype(np.uint8), 8)
    text = np.isin(lab, [i for i in range(1, n) if st[i, 4] >= 15])  # 글자 획(점 같은 잡티 제외) — 크기·색 측정용
    tb = _box(text)
    tcol = np.median(a[text], 0)
    tape_col = np.median(a[blue & ~text], 0)
    # 불투명도 = 파란 정도(b-r)를 테이프 본색 대비로(붓결 가장자리 그대로) — 배경(크림·음식 사진) 색은 섞지 않는다.
    # 글자(흰 획 + 번짐 2화소)는 불투명 테이프로 메운다. 색은 ‘확실한 테이프 화소’에서 확산 채우기(반복 이웃 평균).
    span = float(tape_col[2] - tape_col[0])
    alpha = np.clip((b - r) / span, 0, 1)
    # 메울 곳: 테이프 안쪽(가장자리 5화소 안)의 ‘진한 파랑이 아닌’ 화소(글자 획·번짐) + 측정 글자 획을 2화소 넓힌 곳
    interior = cv2.erode(fillm.astype(np.uint8), np.ones((11, 11), np.uint8)).astype(bool)
    textm = (interior & ~(blue & (r <= 75))) | text
    textm = cv2.dilate(textm.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool) & fillm
    alpha[textm] = 1.0
    known = blue & ~textm & (r <= 75)
    fill = a.copy()
    unknown = alpha > 0
    for _ in range(120):
        if not (unknown & ~known).any():
            break
        acc, cnt = np.zeros_like(fill), np.zeros((h, w))
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == dx == 0:
                    continue
                sk = np.roll(np.roll(known, dy, 0), dx, 1)
                acc += np.roll(np.roll(fill, dy, 0), dx, 1) * sk[..., None]
                cnt += sk
        new = unknown & ~known & (cnt > 0)
        fill[new] = acc[new] / cnt[new][:, None]
        known |= new
    rgba = np.zeros((h, w, 4), np.uint8)
    rgba[..., :3] = np.clip(fill, 0, 255).round().astype(np.uint8)
    rgba[..., 3] = np.clip(alpha * 255, 0, 255).round().astype(np.uint8)
    tape = Image.fromarray(rgba, "RGBA")
    bb = tape.getchannel("A").point(lambda v: 255 if v >= 24 else 0).getbbox()
    tape = tape.crop(bb)
    OUT.mkdir(parents=True, exist_ok=True)
    tape.save(OUT / "part_badge.png", format="PNG")
    ox, oy = BADGE_BOX[0] + bb[0], BADGE_BOX[1] + bb[1]
    # 글자 기울기: ‘2’ 아래 끝과 ‘편’ 받침(ㄴ) 아래 끝을 잇는 선
    n, lab, st, _ = cv2.connectedComponentsWithStats(text.astype(np.uint8), 8)
    comps = sorted([tuple(int(v) for v in st[i]) for i in range(1, n) if st[i, 4] > 15])
    two = comps[0]  # 가장 왼쪽 = ‘2’
    base_r = max(comps[1:], key=lambda c: c[1] + c[3])  # 가장 아래 = 받침
    angle = -math.degrees(math.atan2((base_r[1] + base_r[3]) - (two[1] + two[3]), (base_r[0] + base_r[2] / 2) - (two[0] + two[2] / 2)))
    # 글자 상자: 제주 글자 중심 그대로, 너비·높이는 그 중심에서 테이프 안쪽(가장자리 8px 안)까지 — 긴 글자(‘N일차’)는 이 상자에 맞춰 줄임
    cx, cy = tb[0] + tb[2] / 2, tb[1] + tb[3] / 2
    row = np.where(fillm[round(cy)])[0]
    col = np.where(fillm[:, round(cx)])[0]
    hw = min(cx - (row.min() + 8), (row.max() - 8) - cx)
    hh = min(cy - (col.min() + 8), (col.max() - 8) - cy)
    text_box = [round(cx - hw - bb[0]), round(cy - hh - bb[1]), round(hw * 2), round(hh * 2)]
    meta = {
        "version": "travel-part-badge-v2-jeju",
        "source": "제주 2편 썸네일(이미지 생성 완성본, 사용자 지정 모범 답안) — 1254 → 1536 LANCZOS 후 측정",
        "source_sha256": JEJU_SHA,
        "size": [tape.width, tape.height],
        "pos": [ox, oy],
        "gap_from_subtitle_right": ox - sub_right,
        "text_box": text_box,
        "approved_text_box": [tb[0] - bb[0], tb[1] - bb[1], tb[2], tb[3]],
        "text_color": "#%02X%02X%02X" % tuple(int(round(v)) for v in tcol),
        "tape_color": "#%02X%02X%02X" % tuple(int(round(v)) for v in tape_col),
        "angle_deg": round(angle, 2),
        "approved_text": "2편",
        "font": {"set": "nanum_pen", "file": "NanumPenScript-Regular.ttf", "size_ref": "2", "ref_height": two[3], "stroke_em": 0,
                 "stroke_ref_px": 4},
        "note": "테이프는 제주편 화소 그대로(글자만 메움). 글자 ‘N편’·‘N일차’는 나눔손글씨 펜(fonts/nanum_pen, 사용자 승인 글꼴)으로 그림 — "
                "글자 ‘2’ 높이가 제주편 ‘2’ 높이(ref_height)와 같아지는 크기, 상자를 넘으면 줄이고 줄인 만큼 획 두께를 보충. "
                "제주편 손글씨의 원본 글꼴은 없어 같은 글꼴이라고 보장하지 않음.",
    }
    (OUT / "part_badge.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def make_overlay(big: Image.Image) -> dict:
    """v1 레이어의 부제 아래 회색 테이프만 제주 부제 주변 크림색으로 — 화소마다 밝기 비율(질감)·투명도·모양은 그대로."""
    with Image.open(V1 / "overlay.png") as ov:
        o = np.asarray(ov.convert("RGBA")).astype(float)
    rgb, al = o[..., :3], o[..., 3]
    mx, mn = rgb.max(-1), rgb.min(-1)
    yy, xx = np.mgrid[:N, :N]
    x0, y0, x1, y1 = TAPE_BOX
    tape = (al > 0) & (mx - mn < 14) & (mx > 140) & (mx < 228) & (yy >= y0) & (yy < y1) & (xx >= x0) & (xx < x1)
    j = np.asarray(big).astype(float)
    jm = j.max(-1)
    warm = j[..., 0] - j[..., 2]
    cx0, cy0, cx1, cy1 = CREAM_BOX
    cr = (yy >= cy0) & (yy < cy1) & (xx >= cx0) & (xx < cx1) & (jm > 200) & (warm > 8) & (warm < 45)
    cream = np.median(j[cr], 0)
    lum = rgb[tape].mean(-1)
    ref = float(np.median(lum))
    out = o.copy()
    out[..., :3][tape] = np.clip(cream[None, :] * (lum / ref)[:, None], 0, 255)
    Image.fromarray(out.round().astype(np.uint8), "RGBA").save(OUT / "overlay.png", optimize=True)
    return {"file": "overlay.png", "from": "travel_v1/overlay.png", "changed": "부제 아래 회색 테이프 색만(모양·질감·투명도 그대로)",
            "tape_pixels": int(tape.sum()), "tape_box": list(TAPE_BOX), "grey_median": round(ref, 1),
            "cream": [int(round(c)) for c in cream], "cream_pixels": int(cr.sum()),
            "basis": "제주 2편 부제 주변 크림 화소 중앙값(사용자 결정 2026-12-06: 제주편 기준 크림색으로 통일)"}


def main(src_path: str) -> dict:
    p = Path(src_path)
    sha = hashlib.sha256(p.read_bytes()).hexdigest()
    if sha != JEJU_SHA:
        raise SystemExit(f"제주 2편 썸네일이 아닙니다(SHA-256 {sha}).")
    with Image.open(p) as im:
        big = im.convert("RGB").resize((N, N), Image.Resampling.LANCZOS)
    a = np.asarray(big).astype(int)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    reg = _box(_components((r > 238) & (g > 238) & (b > 238), REGION_BOX, 400))
    sub = _box(_components((r < 80) & (g < 80) & (b < 80), SUB_BOX, 30))
    v1 = json.loads((V1 / "layout.json").read_text(encoding="utf-8"))
    shadow = fit_shadow(big, reg)
    badge = extract_badge(big, sub[0] + sub[2])
    overlay = make_overlay(big)
    layout = {
        "version": "travel-layout-v2-jeju",
        "size": N,
        "overlay": overlay,  # 사진 칸·크림 붓 띠·테두리·TRAVEL/영문 라벨·머리 선·로고는 v1 승인 레이아웃 그대로, 부제 아래 테이프만 크림색
        "photo_slots": v1["photo_slots"], "head_line": v1["head_line"], "region_label": v1["region_label"],
        "model": {"what": "제주 2편 썸네일(사용자 지정 최종 모범 답안, 2026-12-06)", "sha256": JEJU_SHA, "source_size": 1254,
                  "measure": "1536 LANCZOS 확대 후 지역명 = 흰 화소(RGB>238) 글자 덩어리, 부제 = 검은 화소(RGB<80) 글자 덩어리의 상자"},
        "lettering": {
            "region": {"glyph_box": reg, "text": "제주", "max_w": 980, "color": "#FFFFFF", "shadow": shadow,
                       "area_per_char": round(reg[2] * reg[3] / 2),
                       "rule": "제주 중심에 놓고, 글자 크기는 ① 진한 획 높이 ≤ 제주 높이 ② 진한 획 상자 넓이 ≤ 글자 수 × 제주 한 글자 넓이"
                               "(AI가 글자를 넓게 그려도 제주보다 커 보이지 않게) ③ 너비 ≤ max_w(980, 긴 지역명) 중 가장 작은 배율(비율 유지)."},
            "subtitle": {"glyph_box": sub, "text": "3박 4일", "max_w": 620, "color": "#000000", "shadow": None,
                         "rule": "진한 획 높이를 제주 높이에 맞추고 제주 중심에 놓음. 너비가 max_w(620)를 넘으면 줄임."},
        },
        "normalize": "AI 레터링의 그림자·번짐은 쓰지 않음: 지역명은 흰 성분(알파×밝기)만, 부제는 검은 성분(알파×어둡기)만 글자로 남기고 "
                     "지정 색으로 다시 칠한 뒤 지역명에만 표준 그림자를 더함 — 레터링마다 그림자가 달라지지 않게.",
        "part_badge": badge["version"],
    }
    (OUT / "layout.json").write_text(json.dumps(layout, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"layout": layout, "badge": badge}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(json.dumps(main(sys.argv[1]), ensure_ascii=False, indent=1))
