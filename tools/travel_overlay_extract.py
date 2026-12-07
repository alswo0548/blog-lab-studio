"""v0.9.0 TH-01 — 승인 여행 썸네일 레이아웃 PNG(회색 판)에서 ‘사진 위에 얹을 수 있는 투명 레이어’와 승인 레터링을 분리한다.

    .venv\\Scripts\\python.exe tools\\travel_overlay_extract.py

- 입력(읽기만): references/001_국내여행/여행 블로그글 썸네일 레이아웃.png (1536×1536, 사진 칸은 단색 회색 119·127·122)
- 출력: app/production/assets/travel_v1/
    overlay.png              사진 위에 얹는 투명 레이어(테두리·사진 구분선·브랜드 문구·산 로고·크림 붓띠·회색 띠·TRAVEL LOG)
                             — 예시 레터링(목포·1박 2일)·지역 영문 라벨(MOKPO)·머리 선은 뺐다(작업마다 바뀌는 부분)
    lettering/지역명_목포.png  승인 레터링(흰 손글씨 + 그림자) 투명 PNG
    lettering/부제_1박 2일.png 승인 레터링(검은 손글씨) 투명 PNG
    layout.json              사진 칸·레터링 위치·머리 선 모양·검증 수치
- 방법: 사진 칸 배경이 완전히 일정한 회색이라 흰 요소는 α=(I−c)/(255−c), 그림자는 α=(c−I)/c 로 정확히 분리된다.
  크림 붓띠·회색 띠는 불투명(가장자리만 색 투영으로 부분 투명). 레터링 아래 붓띠는 주변 붓띠 색으로 메운다(확산 채우기).
- 원본 파일은 바꾸지 않는다. 다시 실행해도 같은 결과(난수 없음).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "references" / "001_국내여행" / "여행 블로그글 썸네일 레이아웃.png"
OUT = ROOT / "app" / "production" / "assets" / "travel_v1"
N = 1536
SPLIT_X, SPLIT_Y = 768, 820            # 사진 칸 경계(세로 흰 선 x 765~772, 가로 흰 선 y 816~824)
BG = {"tl": 119, "tr": 127, "bot": 122}
CREAM = np.array([241, 231, 211], float)   # 붓띠 대표색(중앙값)
STRIP = np.array([196, 198, 196], float)   # 1박 2일 아래 회색 띠
REGION_BOX = (470, 515, 1075, 815)      # 예시 지역명 레터링(목포) + 그림자 영역 x0,y0,x1,y1
SUB_BOX = (600, 795, 935, 925)          # 예시 부제 레터링(1박 2일)
LABEL_BOX = (1300, 56, 1490, 94)        # 오른쪽 위 지역 영문 라벨(MOKPO)
HEAD_LINE = (255, 68, 1296, 79)         # TRAVEL ~ 지역 라벨 사이 머리 선(다시 그림)


def bg_map() -> np.ndarray:
    b = np.full((N, N), BG["bot"], float)
    b[:SPLIT_Y, :SPLIT_X] = BG["tl"]
    b[:SPLIT_Y, SPLIT_X:] = BG["tr"]
    return b


def neutral_overlay(I: np.ndarray, c: np.ndarray) -> np.ndarray:
    """회색 배경 c 위의 무채색 요소 → RGBA(흰색 또는 검정 + α). I: (H,W) 밝기"""
    out = np.zeros(I.shape + (4,), float)
    up = I > c
    a_w = np.where(up, (I - c) / np.maximum(255 - c, 1), 0)
    a_k = np.where(~up, (c - I) / np.maximum(c, 1), 0)
    out[..., :3] = np.where(up[..., None], 255.0, 0.0)
    out[..., 3] = np.clip(np.where(up, a_w, a_k), 0, 1)
    return out


def box_blur(a: np.ndarray, r: int) -> np.ndarray:
    """(H,W[,C]) 상자 블러 — 적분 영상으로(가장자리 0 채움)."""
    pad = [(r + 1, r)] + [(r + 1, r)] + ([(0, 0)] if a.ndim == 3 else [])
    p = np.pad(a, pad)
    s = p.cumsum(0).cumsum(1)
    out = s[2 * r + 1:, 2 * r + 1:] - s[:-2 * r - 1, 2 * r + 1:] - s[2 * r + 1:, :-2 * r - 1] + s[:-2 * r - 1, :-2 * r - 1]
    return out


def fill(img: np.ndarray, known: np.ndarray) -> np.ndarray:
    out = img.copy()
    unknown = ~known
    for r in (2, 4, 8, 16, 32):
        if not unknown.any():
            break
        for _ in range(6):
            k = (~unknown).astype(float)
            num = box_blur(out * k[..., None], r)
            den = box_blur(k, r)
            got = unknown & (den > 0.5)
            out[got] = num[got] / den[got][:, None]
            unknown = unknown & ~got
            if not unknown.any():
                break
    return out


def main() -> int:
    src = Image.open(SRC)
    assert src.size == (N, N), src.size
    I3 = np.asarray(src.convert("RGB")).astype(float)
    lum = I3.mean(2)
    sat = I3.max(2) - I3.min(2)
    c = bg_map()

    gray_rgb = np.repeat(c[..., None], 3, 2)
    # 사진 구분선(세로·가로) 모양: 레터링이 없는 행·열에서 그대로 가져온다
    line_v = np.repeat(lum[400:401, :], N, 0)          # 세로선 열 모양(y=400 행)
    line_h = np.repeat(lum[:, 200:201], N, 1)          # 가로선 행 모양(x=200 열)
    on_vline = np.zeros((N, N), bool)
    on_vline[:SPLIT_Y - 3, 760:777] = True
    on_hline = np.zeros((N, N), bool)
    on_hline[811:830, :] = True
    expect = gray_rgb.copy()
    expect[on_vline] = line_v[on_vline][:, None]
    expect[on_hline] = line_h[on_hline][:, None]
    el = expect.mean(2)

    # 1) 붓띠·회색 띠: 열마다 윗변·아랫변을 찾고, 레터링이 가린 열은 양옆 열에서 직선 보간
    cream_ok = (sat >= 20) & (lum >= 200) & (lum <= 242)
    strip_ok = (sat < 10) & (np.abs(lum - STRIP.mean()) < 10)
    whiteish = (lum > el + 15) & (sat < 0.1 * (lum - el))     # 흰 레터링(회색 위)
    darkish = lum < el - 4                                   # 그림자·검은 글씨
    shaded_cream = (sat >= 12) & (lum > 120) & (lum < 205)  # 그림자가 진 붓띠
    letterish = whiteish | darkish

    def edges(okmask, x0, x1, y0, y1, check_above=True, check_below=True, ignore_below=None):
        top = np.full(N, -1)
        bot = np.full(N, -1)
        occ_t = np.zeros(N, bool)
        occ_b = np.zeros(N, bool)
        for x in range(x0, x1):
            ys = np.nonzero(okmask[y0:y1, x])[0]
            if not len(ys):
                continue
            t_, b_ = ys.min() + y0, ys.max() + y0
            top[x], bot[x] = t_, b_
            if check_above:
                occ_t[x] = (letterish[t_ - 5:t_ - 1, x].any() or (lum[t_ - 5:t_ - 1, x] > 245).any()
                            or shaded_cream[t_ - 3:t_, x].sum() >= 2)
            if check_below:
                nb = letterish[b_ + 2:b_ + 6, x]
                if ignore_below is not None:
                    nb = nb & ~ignore_below[b_ + 2:b_ + 6, x]
                occ_b[x] = nb.any() or (lum[b_ + 2:b_ + 6, x] < 120).any()
        xs = np.arange(N)
        for arr, occ in ((top, occ_t), (bot, occ_b)):
            good = (arr >= 0) & ~occ
            bad = (arr >= 0) & occ
            if good.any() and bad.any():
                arr[bad] = np.interp(xs[bad], xs[good], arr[good]).round().astype(int)
        return top, bot

    b_top, b_bot = edges(cream_ok, 420, 1120, 680, 960, ignore_below=strip_ok)
    s_top, s_bot = edges(strip_ok, 585, 960, 845, 945)
    both = (b_top >= 0) & (s_top >= 0)
    b_bot[both] = np.maximum(b_bot[both], s_top[both] - 1)   # 붓띠와 회색 띠 사이 빈틈 없음(띠가 붓띠 밑에 깔림)
    hull_b = np.zeros((N, N), bool)
    hull_s = np.zeros((N, N), bool)
    for x in range(N):
        if b_top[x] >= 0:
            hull_b[b_top[x]:b_bot[x] + 1, x] = True
        if s_top[x] >= 0:
            hull_s[s_top[x]:s_bot[x] + 1, x] = True
    def close(m, k=7):
        im = Image.fromarray((m * 255).astype("uint8"))
        return np.asarray(im.filter(ImageFilter.MaxFilter(k)).filter(ImageFilter.MinFilter(k))) > 0
    hull_b = close(hull_b)        # 열 몇 개짜리 빈틈(보간 오차) 메우기
    hull_s = close(hull_s)
    hull_s &= ~hull_b
    # 붓띠 안의 진짜 빈틈(회색 그대로 보이는 찢어진 자리)은 붓띠가 아님
    hull_b &= ~(np.abs(lum - c) <= 2)
    hull_s &= ~(np.abs(lum - c) <= 2)
    hull = hull_b | hull_s
    ring = (np.asarray(Image.fromarray((hull * 255).astype("uint8")).filter(ImageFilter.MaxFilter(9))) > 0) & \
           ~(np.asarray(Image.fromarray((hull * 255).astype("uint8")).filter(ImageFilter.MinFilter(9))) > 0)

    # 2) 배경으로 설명되지 않는 픽셀 = 예시 레터링(상자 안에서만)
    def on_segment(Ia, A, Bc, tol=9.0):
        d = Bc - A
        a = np.clip(((Ia - A) * d).sum(2) / max(float((d * d).sum()), 1.0), 0, 1)
        return np.abs(Ia - (A + a[..., None] * d)).max(2) < tol
    explained = np.where(hull_b, np.abs(I3 - CREAM).max(2) <= 8, False)
    explained |= np.where(hull_s, np.abs(I3 - STRIP).max(2) <= 8, False)
    explained |= ~hull & (np.abs(I3 - expect).max(2) <= 3)
    explained |= (on_vline | on_hline) & ~hull & (np.abs(I3 - expect).max(2) <= 12)   # 구분선 자체(밝기 차이 작음)
    edge_mix = ring & (on_segment(I3, gray_rgb, np.broadcast_to(CREAM, I3.shape)) | on_segment(I3, gray_rgb, np.broadcast_to(STRIP, I3.shape))
                       | on_segment(I3, np.broadcast_to(STRIP, I3.shape), np.broadcast_to(CREAM, I3.shape)))
    sub_core = np.zeros((N, N), bool)
    sub_core[SUB_BOX[1] + 15:SUB_BOX[3] - 10, SUB_BOX[0] + 10:SUB_BOX[2] - 10] = True
    explained |= edge_mix & ~whiteish & ~(lum < 100) & ~(sub_core & hull)
    box_mask = np.zeros((N, N), bool)
    for (x0, y0, x1, y1) in (REGION_BOX, SUB_BOX):
        box_mask[y0:y1, x0:x1] = True
    # 글자 획 근처(획 + 그림자 퍼짐 14px)만 레터링 — 붓띠 가장자리 잔선은 제외
    glyph_core = box_mask & (((lum > 240) & (sat < 10)) | (lum < 100))
    near_glyph = np.asarray(Image.fromarray((glyph_core * 255).astype("uint8")).filter(ImageFilter.MaxFilter(29))) > 0
    explained |= on_vline & ~hull & ~glyph_core & (np.abs(I3 - expect).max(2) <= 60)
    near_small = np.asarray(Image.fromarray((glyph_core * 255).astype("uint8")).filter(ImageFilter.MaxFilter(11))) > 0
    letter = box_mask & ~explained & near_glyph & ~(ring & ~near_small)
    letter |= box_mask & hull & near_glyph & (np.abs(I3 - np.where(hull_s[..., None], STRIP, CREAM)).max(2) > 3)  # 획 가장자리 번짐

    # 3) 레터링 없는 배경 B
    B = I3.copy()
    fill_b = letter & hull_b
    fill_s = letter & hull_s
    fill_o = letter & ~hull
    B[fill_b] = CREAM
    B[fill_s] = STRIP
    B[fill_o] = expect[fill_o]
    faint = box_mask & ~hull & ~letter & (np.abs(I3 - expect).max(2) <= 3)   # 그림자 끝자락(3 이하)은 배경으로
    B[faint] = expect[faint]

    # 4) 레터링 RGBA(배경 B 기준: 밝으면 흰색, 어두우면 검정)
    Bl = B.mean(2)
    let = neutral_overlay(lum, Bl)
    let[..., 3] *= letter
    let[..., 3][np.abs(lum - Bl) < 3] = 0
    # 부제(검은 손글씨)와 지역명(흰 손글씨 + 그림자) 나누기: 진한 글씨 획과 그 가장자리만 부제
    sub_box = np.zeros((N, N), bool)
    sub_box[SUB_BOX[1]:SUB_BOX[3], SUB_BOX[0]:SUB_BOX[2]] = True
    core = letter & sub_box & (lum < 110)
    near = np.asarray(Image.fromarray((core * 255).astype("uint8")).filter(ImageFilter.MaxFilter(7))) > 0
    is_sub = letter & near & (lum < Bl)
    layers = {"region": let * np.where(is_sub, 0, 1)[..., None], "subtitle": let * np.where(is_sub, 1, 0)[..., None]}

    # 5) 오버레이: 회색 대비 무채색 요소 + 붓띠(불투명, 가장자리만 투영 α)
    ov = neutral_overlay(B.mean(2), c)
    for F, msk in ((CREAM, hull_b | (ring & ~hull_s)), (STRIP, hull_s)):
        d = B - gray_rgb
        f = F - gray_rgb
        a = np.clip((d * f).sum(2) / np.maximum((f * f).sum(2), 1), 0, 1)
        solid = msk & (a > 0.85)
        edge = msk & ~solid & (a > 0.02)
        ov[solid, :3] = B[solid]
        ov[solid, 3] = 1
        ov[edge, :3] = np.broadcast_to(F, B.shape)[edge]
        ov[edge, 3] = a[edge]
    # 지역 영문 라벨·머리 선 지우기(작업마다 다시 그림)
    x0, y0, x1, y1 = LABEL_BOX
    ov[y0:y1, x0:x1, 3] = 0
    hx0, hy0, hx1, hy1 = HEAD_LINE
    head_profile = (lum[hy0:hy1, 600] - BG["tl"]).round(1).tolist()
    ov[hy0:hy1, hx0:hx1, 3] = 0

    # 6) 검증: 오버레이+레터링을 원래 회색 판에 다시 얹으면 원본과 같은지(라벨·머리 선 칸 제외)
    def over(base, rgba):
        a = rgba[..., 3:4]
        return base * (1 - a) + rgba[..., :3] * a
    recon = over(over(gray_rgb, ov), let)
    diff = np.abs(recon - I3).max(2)
    skip = np.zeros((N, N), bool)
    skip[y0:y1, x0:x1] = True
    skip[hy0:hy1, hx0:hx1] = True
    dv = diff[~skip]
    stats = {"max": round(float(dv.max()), 2), "mean": round(float(dv.mean()), 4),
             "over_8": int((dv > 8).sum()), "over_24": int((dv > 24).sum()), "pixels": int(dv.size)}

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "lettering").mkdir(exist_ok=True)
    Image.fromarray(np.clip(ov * [1, 1, 1, 255], 0, 255).round().astype("uint8"), "RGBA").save(OUT / "overlay.png", optimize=True)
    meta = {"version": "travel-overlay-v1", "size": N, "source": str(SRC.relative_to(ROOT)).replace("\\", "/"),
            "photo_slots": {"top_left": [0, 0, SPLIT_X, SPLIT_Y], "top_right": [SPLIT_X, 0, N, SPLIT_Y], "bottom": [0, SPLIT_Y, N, N]},
            "head_line": {"x0": hx0, "y0": hy0, "x1_max": hx1, "profile_vs_gray": head_profile},
            "region_label": {"right": 1471, "baseline": 84, "approved_text": "MOKPO"},
            "lettering": {}, "reconstruction_diff": stats}
    for kind, box, name in (("region", REGION_BOX, "지역명_목포.png"), ("subtitle", SUB_BOX, "부제_1박 2일.png")):
        x0, y0 = 0, 0
        crop = layers[kind]
        ys, xs = np.nonzero(np.round(crop[..., 3] * 255) >= 1)
        bx0, by0, bx1, by1 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
        Image.fromarray(np.clip(crop[by0:by1, bx0:bx1] * [1, 1, 1, 255], 0, 255).round().astype("uint8"), "RGBA").save(OUT / "lettering" / name, optimize=True)
        meta["lettering"][kind] = {"file": f"lettering/{name}", "text": name.split("_", 1)[1][:-4],
                                   "box": [int(x0 + bx0), int(y0 + by0), int(bx1 - bx0), int(by1 - by0)],
                                   "center": [round(x0 + (bx0 + bx1) / 2, 1), round(y0 + (by0 + by1) / 2, 1)]}
        gy, gx = np.nonzero(crop[..., 3] >= 0.5)   # 진한 획(그림자·번짐 제외) — 새 레터링 크기·위치 기준
        meta["lettering"][kind]["glyph_box"] = [int(gx.min()), int(gy.min()), int(gx.max() + 1 - gx.min()), int(gy.max() + 1 - gy.min())]
    (OUT / "layout.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(meta["reconstruction_diff"], ensure_ascii=False), json.dumps(meta["lettering"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
