"""상단 여행 코스(부드러운 U자)·작은 아래 화살표 — 담양 v5 travel.py와 같은 계산(Pillow만).

- 1~3곳 1줄, 4~6곳 2줄(U자), 7~9곳 3줄. 10곳 이상은 만들지 않고 ‘주요 장소 선별·묶음’ 안내(RouteError).
- 줄 끝은 짧은 직선(lead)과 반원을 수평 접선으로 잇고, 화살표도 같은 경로를 따른다.
- 장소가 바뀔 때만 이동(travel 0→1) 후 착지(arrival)·통통 모션, 마지막 장소는 complete.
- 화살표 PNG는 ARAETOON 02_공용_제작_자산/Travel_Route_v1(승인 SHA-256 확인, 읽기만). 새 디자인을 만들지 않는다.
- 글꼴: DAY·제목은 기준의 title(카페24 아네모네 일반), 장소명은 dialogue(Pretendard SemiBold) — 맛집과 같은 파일.
"""
from __future__ import annotations

import math
from functools import lru_cache

from PIL import Image, ImageDraw

from .. import assets
from ..render import font
from . import STANDARD_ID

STATES = ("idle", "move", "arrive", "bounce", "discover", "complete")


class RouteError(ValueError):
    pass


def TS() -> dict:
    """여행 기준(맛집 기준을 처리 중이어도 여행 계산은 항상 여행 기준 수치를 쓴다)."""
    return assets.standard(STANDARD_ID)


def T() -> dict:
    return TS()["travel"]


def C() -> dict:
    return TS()["layout"]["colors"]


def ease(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


@lru_cache(12)
def marker(state: str, px: int) -> Image.Image:
    meta = TS()["assets"]["route_markers"].get(state)
    if not meta:
        raise assets.AssetError(f"여행 화살표 상태가 기준에 없습니다: {state}")
    p = assets.resolve(meta["path"])
    if not p.is_file():
        raise assets.AssetError(f"여행 화살표 에셋이 없습니다: {p}")
    if assets._cached_sha(p) != meta["sha256"]:
        raise assets.AssetError(f"여행 화살표 에셋이 승인 때와 다릅니다: {p}")
    with Image.open(p) as im:
        return im.convert("RGBA").resize((px, px), Image.Resampling.LANCZOS)


def rows_for(n: int) -> int:
    if n < 1:
        raise RouteError("코스에 장소가 하나도 없습니다.")
    if n > T()["route"]["max_places"]:
        raise RouteError(f"코스는 1~9곳까지 그립니다(지금 {n}곳). 주요 장소를 고르거나 가까운 장소를 묶어 주세요.")
    return math.ceil(n / 3)


@lru_cache(16)
def geometry(n: int):
    """장소 n곳의 점 좌표와 점 사이 경로(각 61점). 담양 v5 geometry와 같은 값."""
    r = T()["route"]
    rows = rows_for(n)
    nodes = []
    for row in range(rows):
        count = n // rows + (row < n % rows)
        xs = [r["x_single"]] if count == 1 else [r["x_left"] + i * r["x_span"] / (count - 1) for i in range(count)]
        if row % 2:
            xs.reverse()
        nodes.extend((x, r["y_top"] + row * r["row_gap"]) for x in xs)
    segments = []
    for a, b in zip(nodes, nodes[1:]):
        pts = []
        for j in range(61):
            t = j / 60
            if a[1] == b[1]:
                pts.append((a[0] + (b[0] - a[0]) * t, a[1]))
                continue
            direction = 1 if a[0] > r["x_single"] else -1
            radius = (b[1] - a[1]) / 2
            lead = r["lead"]
            length = 2 * lead + math.pi * radius
            dist = t * length
            if dist <= lead:
                x, y = a[0] + direction * dist, a[1]
            elif dist >= length - lead:
                x, y = b[0] + direction * (length - dist), b[1]
            else:
                th = (dist - lead) / radius
                x = a[0] + direction * (lead + radius * math.sin(th))
                y = a[1] + radius * (1 - math.cos(th))
            pts.append((x, y))
        segments.append(pts)
    return nodes, segments


def label_size(name: str, active: bool) -> int:
    r = T()["route"]
    size = r["label_active_px"] if active else r["label_px"]
    while size > r["label_min_px"] and font("dialogue", size).getlength(name) > r["label_max_w"]:
        size -= 1
    return size


def label_problems(labels: list[str]) -> list[str]:
    """긴 장소명 점검: 최소 글자 크기로 줄여도 칸을 넘거나, 옆 장소명과 겹치면 알린다(자르지 않음 — 짧은 이름을 고치게 함)."""
    r = T()["route"]
    out = []
    nodes, _ = geometry(len(labels))
    boxes = []
    for (x, y), name in zip(nodes, labels):
        s = label_size(name, True)
        w = font("dialogue", s).getlength(name)
        if w > r["label_max_w"]:
            out.append(f"짧은 장소명이 너무 깁니다: ‘{name}’ — 6~8자 안팎으로 줄여 주세요.")
        lx = x - 28 if x > 750 else x + 28 if x < 200 else x
        boxes.append((lx - w / 2, lx + w / 2, y))
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            if a[2] == b[2] and a[0] < b[1] and b[0] < a[1]:
                out.append("상단 코스의 장소명이 서로 겹칩니다 — 짧은 장소명을 줄여 주세요.")
    return out


def route(day_label: str, labels: list[str], stop: int, travel: float = 1.0, reveal: float = 1.0,
          arrival: float = 1.0, show_day: bool = True) -> Image.Image:
    """travel: 이전 장소→stop 이동 비율, arrival: 이동 뒤 착지 모션(한 번)."""
    t, c = T(), C()
    r = t["route"]
    nodes, segs = geometry(len(labels))
    frame = Image.new("RGBA", tuple(r["canvas"]))
    d = ImageDraw.Draw(frame)
    bottom = int(nodes[-1][1] + 100)
    for y in range(bottom):
        d.line((0, y, r["canvas"][0], y), fill=(33, 24, 19, round(r["shade_alpha"] * min(1, (bottom - y) / r["shade_fade"]) * reveal)))

    def label(xy, s, f, fill, anchor="mm"):
        d.text(xy, s, font=f, fill=fill, anchor=anchor, stroke_width=1, stroke_fill=c["brown"])
    if show_day:
        label((85, 113), day_label, font("title", t["day_badge"]["px_to"]), c["cream"], "lm")
    progress = max(0.0, stop - 1 + ease(travel)) if stop else 0.0
    for i, points in enumerate(segs):
        shown = max(0, min(60, int((reveal * len(segs) - i) * 60)))
        done = min(shown, max(0, int((progress - i) * 60)))
        for length, col in ((shown, c["pending"]), (done, c["cream"])):
            if length:
                d.line(points[:length + 1], fill=col, width=r["line_width"], joint="curve")
    for i, ((x, y), name) in enumerate(zip(nodes, labels)):
        if i > reveal * max(1, len(segs)) + .02:
            continue
        active = i == round(progress)
        col = c["active"] if active else c["cream"] if i <= progress else c["future"]
        rr = r["dot_active_r"] if active else r["dot_r"]
        d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=col)
        lx = x - 28 if x > 750 else x + 28 if x < 200 else x
        label((lx, y + 32), name, font("dialogue", label_size(name, active)), col)
    if reveal > .82:
        x, y = nodes[stop] if travel >= 1 or stop == 0 else segs[stop - 1][round(60 * ease(travel))]
        state = ("move" if travel < 1 else "arrive" if arrival < .3 else "bounce" if arrival < 1
                 else "complete" if stop == len(nodes) - 1 else "idle")
        offset = 12 * math.sin(math.pi * arrival) if travel >= 1 else 0
        m = marker(state, r["marker_px"])
        frame.alpha_composite(m, (round(x - r["marker_px"] / 2), round(y - r["marker_px"] - offset)))
    return frame


def day_label(days: list[int]) -> str:
    days = sorted(days)
    return f"DAY {days[0]:02}" if len(days) == 1 else f"DAY {days[0]:02}–{days[-1]:02}"
