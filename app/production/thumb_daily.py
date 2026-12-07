"""07 일상 썸네일(승인 B안 손글씨 스케치북) — 스펙 reference/render_thumbnail.py 를 함수로 옮긴 것.

좌표·색·난수 seed·그리는 순서는 참조 코드 그대로(같은 폰트·사진·문구면 같은 결과). 바꾼 것:
- 명령줄 인수 → 함수 인수, 폰트는 fonts.status('daily') 가 확인된 파일만(없거나 해시가 다르면 SpecError — 대체 글꼴 금지)
- 긴 문구 실패 메시지를 한국어로(‘shorten thumbnail wording’ → 썸네일 문구를 줄여 달라는 안내)
원본 사진은 읽기만 하고, 결과는 새 파일로만 쓴다.
"""
from __future__ import annotations

import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from . import fonts
from .kit import SpecError

W = 1248


def render(photo_path: Path, out_path: Path, *, date: str, title: str, subtitle: str = "",
           font_dir: Path | None = None) -> Path:
    """font_dir 를 주면 해시 확인 없이 그 폴더의 UnPen.ttf·UnPenheulim.ttf 를 쓴다(테스트 전용)."""
    if font_dir is None:
        st = fonts.status("daily")
        if not st["ok"]:
            raise SpecError(st["message"])
        font_dir = Path(st["dir"])
    try:
        import numpy as np  # 종이 질감 난수(참조 코드와 같은 결과를 내려면 numpy 의 PCG64 가 필요)
    except ImportError as e:
        raise SpecError("일상 썸네일 합성에 필요한 numpy 가 설치돼 있지 않습니다(사용자 승인 후 설치: pip install numpy).") from e
    pen, flow = str(Path(font_dir) / "UnPen.ttf"), str(Path(font_dir) / "UnPenheulim.ttf")
    with Image.open(photo_path) as src:
        photo = ImageOps.exif_transpose(src).convert("RGB")
    rng = np.random.default_rng(22)

    def paper(base):
        a = np.array(base)[None, None, :] + rng.normal(0, 1.55, (W, W, 1))
        return Image.fromarray(np.clip(a, 0, 255).astype("uint8"), "RGB")

    def text(d, xy, s, f, size, fill="#453b30", anchor=None, stroke=0):
        d.text(xy, s, font=ImageFont.truetype(f, size), fill=fill, anchor=anchor, stroke_width=stroke, stroke_fill=fill)

    def pencil(d, points, c="#a29880", w=3, seed=2):
        r = random.Random(seed)
        out = []
        for a, b in zip(points, points[1:]):
            n = max(2, int(math.dist(a, b) / 13))
            for i in range(n):
                t = i / n
                out.append((a[0] + (b[0] - a[0]) * t + r.uniform(-1.6, 1.6), a[1] + (b[1] - a[1]) * t + r.uniform(-1.6, 1.6)))
        out.append(points[-1])
        d.line(out, fill=c, width=w, joint="curve")

    def star(d, x, y, r, c):
        pts = []
        for i in range(11):
            t = -math.pi / 2 + i * math.pi / 5
            rr = r if i % 2 == 0 else r * .43
            pts.append((x + rr * math.cos(t), y + rr * math.sin(t)))
        pencil(d, pts, c, 4)

    def sign(d, x, y):
        text(d, (x, y), "아래", flow, 65, "#b64639", anchor="mm", stroke=1)
        pts = [(x + 84 * math.cos(i * 2 * math.pi / 100), y + 41 * math.sin(i * 2 * math.pi / 100)) for i in range(101)]
        pencil(d, pts, "#b64639", 3, 5)
        pencil(d, [(x + 55, y - 30), (x + 77, y - 5), (x + 111, y - 51)], "#b64639", 5)

    def rings(d, xs, ys):
        for x in xs:
            for y in ys:
                d.ellipse((x - 8, y - 5, x + 8, y + 9), fill="#b6aa94")
                d.arc((x - 17, y - 25, x + 17, y + 11), 180, 350, fill="#716b60", width=4)
                d.arc((x - 16, y - 22, x + 17, y + 14), 180, 340, fill="#a69d8c", width=3)

    def pic(im, rect):
        x, y, w, h = rect
        im.paste(ImageOps.fit(photo, (w, h), method=Image.Resampling.LANCZOS, centering=(.5, .53)), (x, y))

    def fit_text(d, xy, s, f, size, max_width, stroke=0, what="문구"):
        if "\n" in s:
            raise SpecError(f"썸네일 {what}는 한 줄이어야 합니다.")
        min_size = 42 if size == 86 else 34
        while size >= min_size:
            font = ImageFont.truetype(f, size)
            if d.textbbox((0, 0), s, font=font, stroke_width=stroke)[2] <= max_width:
                text(d, xy, s, f, size, stroke=stroke)
                return
            size -= 1
        raise SpecError(f"썸네일 {what}가 너무 깁니다. 더 짧은 문구로 바꿔 주세요: {s}")

    paper((249, 246, 234))  # 참조 코드 그대로(난수 순서 유지 — 결과에는 쓰지 않음)
    im = paper((246, 242, 228))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((43, 31, 1214, 1214), radius=18, fill=None, outline="#d1c2a6", width=3)
    d.rectangle((44, 33, 84, 1212), fill="#e8deca")
    rings(d, [60], range(103, 1190, 100))
    text(d, (128, 85), "아래의 그림일기", flow, 87, stroke=1)
    text(d, (1148, 170), date, pen, 54, anchor="rs", stroke=1)
    star(d, 1014, 101, 23, "#be9d5c")
    star(d, 1057, 78, 14, "#be9d5c")
    x, y, w, h = 120, 240, 1038, 685
    d.rectangle((x - 10, y - 10, x + w + 10, y + h + 10), fill="#fffdf4")
    pic(im, (x, y, w, h))
    d = ImageDraw.Draw(im)
    pencil(d, [(x - 12, y - 12), (x + w + 12, y - 12), (x + w + 12, y + h + 12), (x - 12, y + h + 12), (x - 12, y - 12)], "#a4977b", 3)
    ov = Image.new("RGBA", (210, 54), (225, 205, 161, 200))
    ov = ov.rotate(7, expand=True, resample=Image.Resampling.BICUBIC)
    im.paste(ov, (535, 207), ov)
    d = ImageDraw.Draw(im)
    fit_text(d, (145, 959), title, pen, 86, 1000, stroke=1, what="제목")
    pencil(d, [(145, 1052), (842, 1052)], "#c3af86", 3)
    fit_text(d, (148, 1067), subtitle, flow, 56, 770, stroke=1, what="부제")
    sign(d, 1050, 1145)
    out_path = Path(out_path)
    tmp = out_path.with_name(out_path.name + ".bloglab-tmp")
    im.save(tmp, format="PNG")
    tmp.replace(out_path)
    return out_path


def date_label(iso: str) -> str:
    """스펙: 렌더에는 YYYY. MM. DD. 형식"""
    y, m, d = iso.split("-")
    return f"{y}. {m}. {d}."
