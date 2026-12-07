"""v1.0.0 인스타툰 공용 렌더러 — V2(ARAE_TOON_ISFJ_01_V2) render.py의 그리기 순서·수치를 그대로 옮겼다.

- 페이지 JSON(레이어 배열, 뒤로 갈수록 위)을 고정된 공용 기능으로만 그린다. 페이지별 코드·실행 코드 없음.
- V2와 같은 입력이면 픽셀까지 같다(종이 질감 시드 = 페이지의 seed — V2 가져오기는 740+번호, 새 페이지는 만들 때 정해 고정).
- V2가 예외로 멈추던 검사(텍스트 안전 영역·말풍선 가로 폭)는 여기서 문제 목록(error)으로 돌려주고, 흐름(flow)이 판단한다.
  추가 검사(말풍선 세로 여유·꼬리 위치·캔버스 밖 잘림)는 경고(warn) — 자동 검사는 시각 검수를 대신하지 않는다.
- 자산 파일·글꼴 경로는 호출한 쪽이 승인된 ID로만 풀어서 준다(ctx.asset/ctx.font). 이 모듈은 경로 문자열을 받지 않는다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

RENDERER_VERSION = "toon-render-1.0"
TOKEN = re.compile(r"\{\{(page|total)\}\}")


@dataclass
class Ctx:
    asset: Callable[[str], Path]          # 레이어의 asset 키 → 파일(승인된 것만)
    font: Callable[[str], Path]           # 글꼴 역할(title/dialogue/strong) → 파일
    page_no: int = 1
    total: int = 1
    safe_x: int = 30
    safe_y: int = 25
    line_height: float = 1.18
    sigma: float = 1.45
    issues: list = field(default_factory=list)


@lru_cache(maxsize=64)
def _font(path: str, size: int):
    return ImageFont.truetype(path, size)


def uses_tokens(page: dict) -> bool:
    return any(TOKEN.search(str(l.get("value") or "")) for l in page.get("layers") or [] if l.get("type") in ("text", "bubble"))


def fill_tokens(value: str, page_no: int, total: int) -> str:
    return TOKEN.sub(lambda m: f"{page_no if m.group(1) == 'page' else total:02}", value)


def render_page(page: dict, canvas: tuple[int, int], ctx: Ctx) -> Image.Image:
    W, H = canvas
    base = Image.new("RGB", (W, H), page["background"])
    d = ImageDraw.Draw(base)
    pid = page.get("page_id", "?")

    def issue(level: str, code: str, layer: dict | None, msg: str) -> None:
        ctx.issues.append({"level": level, "code": code, "page_id": pid, "layer_id": (layer or {}).get("layer_id", ""), "message": msg})

    def font(style: str, size: int):
        return _font(str(ctx.font(style)), int(size))

    def text(layer, x, y, value, size, style="dialogue", color="#42372f", anchor="mm"):
        f = font(style, size)
        lines = fill_tokens(str(value), ctx.page_no, ctx.total).splitlines()
        for i, s in enumerate(lines):
            cy = y + (i - (len(lines) - 1) / 2) * size * ctx.line_height
            bounds = d.textbbox((x, cy), s, font=f, anchor=anchor)
            if not (ctx.safe_x <= bounds[0] and bounds[2] <= W - ctx.safe_x and ctx.safe_y <= bounds[1] and bounds[3] <= H - ctx.safe_y):
                issue("error", "text_outside", layer, f"글자가 안전 영역 밖으로 나갑니다: “{s[:20]}”")
            d.text((x, cy), s, font=f, fill=color, anchor=anchor)

    for item in page["layers"]:
        k = item["type"]
        c = item.get("coords")
        if k == "text":
            text(item, item["x"], item["y"], item["value"], item["size"], item.get("style", "dialogue"),
                 item.get("color", "#42372f"), item.get("anchor", "mm"))
        elif k == "bubble":
            x, y, x2, y2 = c
            tx, ty = item["tip"]
            side = item["side"]
            if side == "left":
                cy = min(max(ty, y + 27), y2 - 27)
                tail = [(x + 5, cy - 13), (tx, ty), (x + 5, cy + 14)]
            elif side == "right":
                cy = min(max(ty, y + 27), y2 - 27)
                tail = [(x2 - 5, cy - 13), (tx, ty), (x2 - 5, cy + 14)]
            else:
                cx = min(max(tx, x + 39), x2 - 39)
                cy = y + 5 if side == "top" else y2 - 5
                tail = [(cx - 15, cy), (tx, ty), (cx + 16, cy)]
            d.polygon(tail, fill=item["fill"])
            d.rounded_rectangle(c, 27, fill=item["fill"])
            size = item["size"]
            value = fill_tokens(str(item["value"]), ctx.page_no, ctx.total)
            lines = value.splitlines() or [""]
            if max(font("dialogue", size).getlength(s) for s in lines) > x2 - x - 20:
                issue("error", "bubble_narrow", item, f"말풍선이 대사보다 좁습니다: “{value[:20]}”")
            block = (len(lines) - 1) * size * ctx.line_height + size
            if block > (y2 - y) - 8:
                issue("warn", "bubble_tight", item, "말풍선 세로 여유가 거의 없습니다 — 미리보기에서 확인하세요.")
            if x < tx < x2 and y < ty < y2:
                issue("warn", "tail_inside", item, "말풍선 꼬리 끝이 말풍선 안에 있습니다(화자 쪽을 가리키는지 확인).")
            text(item, (x + x2) / 2, (y + y2) / 2, value, size)
        elif k == "rect":
            d.rounded_rectangle(c, item.get("r", 0), fill=item.get("fill"), outline=item.get("outline"), width=item.get("width", 1))
        elif k == "ellipse":
            d.ellipse(c, fill=item.get("fill"), outline=item.get("outline"), width=item.get("width", 1))
        elif k in ("polygon", "line"):
            pts = list(map(tuple, item["points"]))
            if k == "polygon":
                d.polygon(pts, fill=item.get("fill"))
            else:
                d.line(pts, fill=item["color"], width=item.get("width", 2), joint="curve")
        elif k == "photo":
            with Image.open(ctx.asset(item["asset"])) as src:
                im = src.convert("RGB")
            crop = item.get("crop")
            if crop:
                im = im.crop(tuple(round(v * (im.width if i % 2 == 0 else im.height)) for i, v in enumerate(crop)))
            x, y, x2, y2 = c
            if item.get("fit") == "contain":
                inner = ImageOps.contain(im, (x2 - x, y2 - y), method=Image.Resampling.LANCZOS)
                tile = Image.new("RGB", (x2 - x, y2 - y), item.get("pad", page["background"]))
                tile.paste(inner, ((tile.width - inner.width) // 2, (tile.height - inner.height) // 2))
            else:
                tile = ImageOps.fit(im, (x2 - x, y2 - y), method=Image.Resampling.LANCZOS)
            mask = Image.new("L", tile.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, tile.width - 1, tile.height - 1), item.get("r", 0), fill=255)
            base.paste(tile, (x, y), mask)
        elif k == "actor":
            with Image.open(ctx.asset(item["asset"])) as src:
                im = src.convert("RGBA")
            im = ImageOps.contain(im, (item["w"], item["h"]), Image.Resampling.LANCZOS)
            if item.get("flip"):
                im = ImageOps.mirror(im)
            if item.get("rotation"):
                im = im.rotate(item["rotation"], Image.Resampling.BICUBIC, expand=True)
            x, y = item["x"], item["bottom"]
            if item.get("shadow"):
                mask = Image.new("L", (W, H))
                ImageDraw.Draw(mask).ellipse((x - im.width * .37, y - 12, x + im.width * .37, y + 5), fill=49)
                base.paste("#70553b", (0, 0, W, H), mask.filter(ImageFilter.GaussianBlur(8)))
            alpha = im.getchannel("A").point(lambda p: round(p * item.get("opacity", 1)))
            left, top = round(x - im.width / 2), y - im.height
            base.paste(im, (left, top), alpha)
            if not item.get("clip_ok") and (left < 0 or top < 0 or left + im.width > W or y > H):
                issue("warn", "clipped", item, "캐릭터 일부가 캔버스 밖으로 잘립니다(의도한 경우 ‘잘림 허용’).")
        else:  # schema가 먼저 막지만, 혹시 모를 입력은 그리지 않는다
            raise ValueError(f"알 수 없는 레이어 종류: {k}")
    rng = np.random.default_rng(int(page["seed"]))
    a = np.asarray(base).astype(np.int16)
    a = np.clip(a + rng.normal(0, ctx.sigma, (H, W, 1)).astype(np.int16), 0, 255).astype("uint8")
    return Image.fromarray(a)
