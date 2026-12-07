"""v0.9.5 여행 썸네일 편수 표시 — 승인 해외여행 썸네일 예시의 ‘파란 테이프(1일차)’를 그대로 떼어 재사용 자산으로 만든다.

    .venv\\Scripts\\python.exe tools\\travel_part_badge_extract.py

- 입력(읽기만): references/002_해외여행/여행 블로그글 썸네일 예시.png (1254×1254, 승인 해외여행 완성 예시)
- 출력: app/production/assets/travel_v1/
    part_badge.png   파란 테이프(톱니 모양 양 끝·색·질감 그대로)에서 글자(1일차)만 주변 테이프 색으로 메운 투명 PNG(1536 기준 크기)
    part_badge.json  위치(부제 레터링 오른쪽 끝 기준 간격·세로 위치), 글자 상자·글자색·기울기, 검증 수치
- 방법: 파란 화소(B가 R·G보다 뚜렷이 큼)로 테이프 줄마다의 범위를 잡아 테이프 모양을 만들고, 그 안의 흰 글자 화소만
  주변 파란 화소 평균으로 메운다(확산 채우기). 1254 → 1536(여행 합성 기준 크기) 비율로 LANCZOS 확대.
- 글자는 이미지에서 다시 쓰지 않는다(앱이 편 번호 ‘N편’을 승인 글자 상자 크기·위치·색·기울기에 맞춰 넣는다).
- 원본 파일은 바꾸지 않는다. 다시 실행해도 같은 결과(난수 없음).
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "references" / "002_해외여행" / "여행 블로그글 썸네일 예시.png"
OUT = ROOT / "app" / "production" / "assets" / "travel_v1"
N = 1536
BOX = (728, 700, 866, 756)        # 파란 테이프를 넉넉히 감싸는 상자(1254 기준) x0,y0,x1,y1
SUB_RIGHT = 730                   # 예시 부제 레터링(4박 5일) ‘일’ 획의 오른쪽 끝(1254 기준, 진한 화소 열 합으로 측정)


def main() -> dict:
    src = Image.open(SRC).convert("RGB")
    k = N / src.width
    a = np.asarray(src.crop(BOX)).astype(float)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    blue = (b > r + 40) & (b > g + 5) & (b > 90)
    h, w = blue.shape
    mask = np.zeros_like(blue)
    for y in range(h):  # 줄마다 테이프 범위(글자 화소 포함)
        xs = np.where(blue[y])[0]
        if len(xs) >= 6:
            mask[y, xs.min():xs.max() + 1] = True
    text = mask & (a.min(2) > 150)                   # 테이프 안 흰 글자(글자 상자·글자색 측정용)
    light = mask & ((r > 75) | ~blue)                # 글자와 글자 가장자리(테이프 R≈45 보다 밝은 화소)
    hole = light.copy()                              # 메울 화소 — 가장자리 번짐까지 2화소 넓힘
    for _ in range(2):
        hole = hole | (np.roll(hole, 1, 0) | np.roll(hole, -1, 0) | np.roll(hole, 1, 1) | np.roll(hole, -1, 1))
    hole &= mask
    ys, xs = np.where(text)
    tbox = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
    tcol = np.median(a[text], 0)
    # 확산 채우기: 메울 화소를 이웃 파란 화소 평균으로(반복)
    fill = a.copy()
    known = mask & ~hole
    for _ in range(60):
        if not (hole & ~known).any():
            break
        acc = np.zeros_like(fill)
        cnt = np.zeros((h, w))
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == dx == 0:
                    continue
                sk = np.roll(np.roll(known, dy, 0), dx, 1)
                sf = np.roll(np.roll(fill, dy, 0), dx, 1)
                acc += sf * sk[..., None]
                cnt += sk
        new = hole & ~known & (cnt > 0)
        fill[new] = acc[new] / cnt[new][:, None]
        known = known | new
    rgba = np.zeros((h, w, 4), np.uint8)
    rgba[..., :3] = np.clip(fill, 0, 255).round().astype(np.uint8)
    rgba[..., 3] = np.where(mask, 255, 0)
    tape = Image.fromarray(rgba, "RGBA")
    ys2, xs2 = np.where(mask)
    bb = (int(xs2.min()), int(ys2.min()), int(xs2.max()) + 1, int(ys2.max()) + 1)
    tape = tape.crop(bb)
    size = (round(tape.width * k), round(tape.height * k))
    big = tape.resize(size, Image.Resampling.LANCZOS)
    OUT.mkdir(parents=True, exist_ok=True)
    big.save(OUT / "part_badge.png", format="PNG")
    # 테이프 윗변 기울기(줄마다 첫 파란 열이 아니라, 열마다 첫 테이프 줄로 직선 맞춤)
    cols = [(x, np.where(mask[:, x])[0].min()) for x in range(w) if mask[:, x].any()]
    cols = cols[len(cols) // 5: -len(cols) // 5]  # 톱니 끝 제외
    X = np.array([c[0] for c in cols], float)
    Y = np.array([c[1] for c in cols], float)
    slope = float(np.polyfit(X, Y, 1)[0])
    ox, oy = BOX[0] + bb[0], BOX[1] + bb[1]
    meta = {
        "version": "travel-part-badge-v1",
        "source": "references/002_해외여행/여행 블로그글 썸네일 예시.png",
        "source_size": src.width,
        "scale": round(k, 6),
        "size": list(size),
        "pos": [round(ox * k), round(oy * k)],
        "gap_from_subtitle_right": round((ox - SUB_RIGHT) * k),
        "text_box": [round((ox + tbox[0] - bb[0]) * k - round(ox * k)), round((oy + tbox[1] - bb[1]) * k - round(oy * k)),
                     round((tbox[2] - tbox[0]) * k), round((tbox[3] - tbox[1]) * k)],
        "text_color": "#%02X%02X%02X" % tuple(int(round(v)) for v in tcol),
        "angle_deg": round(-math.degrees(math.atan(slope)), 2),
        "approved_text": "1일차",
        # 글자 글꼴은 화소에서 뽑을 수 없어 사용자 비교 승인 값을 그대로 둔다(2026-12-05, ‘1’ 높이 38px·획 두께는 승인 글자에서 잼)
        "font": {"set": "nanum_pen", "file": "NanumPenScript-Regular.ttf", "size_ref": "1", "ref_height": 38, "stroke_em": 0, "stroke_ref_px": 5},
        "note": "테이프는 승인 예시 화소 그대로(글자만 메움). 글자 ‘N편’은 나눔손글씨 펜(fonts/nanum_pen, OFL)으로 그림 — 크기는 글자 ‘1’ 높이가 승인 ‘1일차’의 ‘1’ 높이(ref_height 38px)와 같아지는 크기, 이때 획 두께가 승인 글자와 같아(가로·세로 획 길이 중앙값 5px) 굵기 보정 없음(stroke_em 0). 승인 글자의 원본 글꼴은 없어 같은 글꼴이라고 보장하지 않음(사용자 비교 승인 항목).",
    }
    (OUT / "part_badge.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(main(), ensure_ascii=False, indent=1))
