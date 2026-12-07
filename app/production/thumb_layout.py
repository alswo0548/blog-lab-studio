"""v0.9.0 05 숙소·06 제품 썸네일 — 승인 빈 레이아웃(SVG) 좌표로 실제 원본 사진 위에 글자·띠를 합성한다.

- 좌표·색·글꼴 굵기는 스펙 04_reference 의 `ARAE_STAY_05_빈_레이아웃.svg`(1000 기준 → 1248 확대)·`ARAE_PRODUCT_06_빈_레이아웃.svg`(1248) 그대로.
  스펙도 SVG는 ‘승인본 근사 좌표 초안’이라고 적고 있으므로 결과는 승인 시안과 픽셀이 같지 않다(사용자 시각 확인 필요).
- 글꼴은 Pretendard 공식 릴리스 고정 파일만(fonts.status('pretendard') — 없거나 해시가 다르면 SpecError, 대체 글꼴 금지).
- 원본 사진은 읽기만 한다(비율 유지 cover 크롭, AI 재그림 없음). 결과는 새 파일로만 쓴다.
- 긴 문구는 크기를 줄여 맞추고, 최소 크기로도 안 들어가면 문구를 줄여 달라고 알린다(임의 줄임 없음).
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from . import fonts
from .kit import SpecError

W = 1248
SS = 2  # 도형 가장자리를 부드럽게 — 2배로 그린 뒤 줄인다(글자 위치는 같은 좌표계)


def _font_dir(font_dir: Path | None) -> Path:
    if font_dir is not None:
        if not (Path(font_dir) / "Pretendard-Light.otf").is_file():
            raise SpecError(f"Pretendard 글꼴 폴더가 아닙니다: {font_dir}")
        return Path(font_dir)
    st = fonts.status("pretendard")
    if not st["ok"]:
        raise SpecError(st["message"])
    return Path(st["dir"])


class _Canvas:
    """SVG 좌표(base 크기)로 그리면 내부에서 W×SS 크기로 바꿔 그린다."""

    def __init__(self, base: int, font_dir: Path):
        self.k = W * SS / base
        self.fd = font_dir
        self.im = Image.new("RGB", (W * SS, W * SS), "#999999")
        self._fonts: dict = {}

    def s(self, v: float) -> int:
        return round(v * self.k)

    def font(self, weight: str, size: float) -> ImageFont.FreeTypeFont:
        key = (weight, size)
        if key not in self._fonts:
            self._fonts[key] = ImageFont.truetype(str(self.fd / f"Pretendard-{weight}.otf"), self.s(size))
        return self._fonts[key]

    def photo(self, src: Image.Image, box: tuple[float, float, float, float], centering=(.5, .5), mask_poly=None):
        x0, y0, x1, y1 = box
        w, h = self.s(x1) - self.s(x0), self.s(y1) - self.s(y0)
        tile = ImageOps.fit(src, (w, h), method=Image.Resampling.LANCZOS, centering=centering)
        if mask_poly is None:
            self.im.paste(tile, (self.s(x0), self.s(y0)))
            return
        m = Image.new("L", self.im.size, 0)
        ImageDraw.Draw(m).polygon([(self.s(x), self.s(y)) for x, y in mask_poly], fill=255)
        layer = Image.new("RGB", self.im.size)
        layer.paste(tile, (self.s(x0), self.s(y0)))
        self.im.paste(layer, (0, 0), m)

    def shade(self, y0: float, y1: float, max_alpha: float, clip_poly):
        """SVG linearGradient(위 투명 → 아래 검정 max_alpha)를 다각형 안에서만."""
        h = self.s(y1) - self.s(y0)
        grad = Image.linear_gradient("L").resize((1, 256)).resize((self.im.width, h))
        grad = grad.point(lambda v: round(v * max_alpha / 255))
        a = Image.new("L", self.im.size, 0)
        a.paste(grad, (0, self.s(y0)))
        clip = Image.new("L", self.im.size, 0)
        ImageDraw.Draw(clip).polygon([(self.s(x), self.s(y)) for x, y in clip_poly], fill=255)
        a = Image.composite(a, Image.new("L", self.im.size, 0), clip)
        self.im.paste(Image.new("RGB", self.im.size, "black"), (0, 0), a)

    def draw(self) -> ImageDraw.ImageDraw:
        return ImageDraw.Draw(self.im)

    def text_width(self, s: str, weight: str, size: float, spacing: float = 0) -> float:
        """SVG 좌표 단위 너비(letter-spacing 포함)."""
        f = self.font(weight, size)
        if not spacing:
            return f.getlength(s) / self.k
        return sum(f.getlength(ch) for ch in s) / self.k + spacing * (len(s) - 1)

    def text(self, xy, s, weight, size, fill, anchor="ls", spacing=0.0, stroke=0.0, stroke_fill="#ffffff"):
        d = self.draw()
        f = self.font(weight, size)
        x, y = xy
        if spacing:
            total = self.text_width(s, weight, size, spacing)
            if anchor[0] == "r":
                x -= total
            elif anchor[0] == "m":
                x -= total / 2
            for ch in s:
                d.text((self.s(x), self.s(y)), ch, font=f, fill=fill, anchor="l" + anchor[1],
                       stroke_width=self.s(stroke), stroke_fill=stroke_fill)
                x += f.getlength(ch) / self.k + spacing
            return
        d.text((self.s(x), self.s(y)), s, font=f, fill=fill, anchor=anchor, stroke_width=self.s(stroke), stroke_fill=stroke_fill)

    def fit(self, s: str, weight: str, size: float, max_w: float, min_size: float, what: str, spacing=0.0, stroke=0.0) -> float:
        if not s or "\n" in s:
            raise SpecError(f"썸네일 {what}는 한 줄 문구여야 합니다.")
        while size >= min_size:
            if self.text_width(s, weight, size, spacing) + stroke * 2 <= max_w:
                return size
            size -= 1
        raise SpecError(f"썸네일 {what}가 너무 깁니다. 더 짧은 문구로 바꿔 주세요: {s}")

    def save(self, out_path: Path) -> Path:
        out = self.im.resize((W, W), Image.Resampling.LANCZOS)
        out_path = Path(out_path)
        tmp = out_path.with_name(out_path.name + ".bloglab-tmp")
        out.save(tmp, format="PNG")
        tmp.replace(out_path)
        return out_path


def _open(p: Path) -> Image.Image:
    with Image.open(p) as src:
        return ImageOps.exif_transpose(src).convert("RGB")


def _mountain(c: _Canvas, x: float, y: float, k: float = 1.0, width: float = 2.6, fill="#ffffff"):
    """SVG `M890 962l21-28 25 28m-32 0 17-20 22 20` 산 모양(x,y = 시작점)."""
    d = c.draw()
    a = [(x, y), (x + 21 * k, y - 28 * k), (x + 46 * k, y)]
    b = [(x + 14 * k, y), (x + 31 * k, y - 20 * k), (x + 53 * k, y)]
    for pts in (a, b):
        d.line([(c.s(px), c.s(py)) for px, py in pts], fill=fill, width=c.s(width), joint="curve")


# ───────────────────────────── 05 숙소 ─────────────────────────────

def render_stay(top_photo: Path, bottom_photo: Path, out_path: Path, *, name: str, region_en: str, tagline: str,
                address: str, top_centering=(.5, .5), bottom_centering=(.5, .5), font_dir: Path | None = None) -> Path:
    """상단 외관·하단 객실 2장 + 사선(왼쪽 y=750, 오른쪽 y=596, SVG 1000 기준).

    name: 큰 숙소명(Bold 91) · region_en: 오른쪽 위 지역 로마자(예: JEJU) · tagline: 크림 띠 한 줄(SemiBold 27) · address: 핀 옆 주소(Medium 27)
    """
    c = _Canvas(1000, _font_dir(font_dir))
    top_poly = [(0, 0), (1000, 0), (1000, 596), (0, 750)]
    bot_poly = [(0, 750), (1000, 596), (1000, 1000), (0, 1000)]
    c.photo(_open(top_photo), (0, 0, 1000, 750), top_centering, top_poly)
    c.photo(_open(bottom_photo), (0, 596, 1000, 1000), bottom_centering, bot_poly)
    c.shade(445, 760, 0.40 * 255, top_poly)
    c.shade(870, 1000, 0.40 * 255, bot_poly)
    d = c.draw()
    d.line([(c.s(0), c.s(750)), (c.s(1000), c.s(596))], fill="#ffffff", width=c.s(4))
    d.rounded_rectangle((c.s(17), c.s(17), c.s(983), c.s(983)), radius=c.s(18), outline="#ffffff", width=c.s(3))
    region = (region_en or "").strip().upper()
    if not region or not region.replace(" ", "").isascii():
        raise SpecError("숙소 썸네일 오른쪽 위 지역 표기는 영문 로마자여야 합니다(예: JEJU).")
    c.text((44, 52), "STAY", "Light", 18, "#ffffff", spacing=7)
    c.fit(region, "Light", 18, 300, 18, "지역 로마자", spacing=7)
    c.text((957, 52), region, "Light", 18, "#ffffff", anchor="rs", spacing=7)
    right_of_stay = 44 + c.text_width("STAY", "Light", 18, 7) + 40
    left_of_region = 957 - c.text_width(region, "Light", 18, 7) - 40
    d.line([(c.s(max(155, right_of_stay)), c.s(46)), (c.s(min(843, left_of_region)), c.s(46))], fill="#ffffff", width=max(1, c.s(1.5)))
    c.text((40, 955), "ROOM / VIEW / MEMORY / REST", "Light", 14, "#ffffff", spacing=4)
    c.text((868, 955), "ARAE BLOG", "Light", 15, "#ffffff", anchor="rs", spacing=5)
    _mountain(c, 890, 962)
    # 크림 띠(문구 너비에 맞춰 늘림 — 승인본 기울기 20px 유지)
    tsize = c.fit(tagline, "SemiBold", 27, 700, 20, "크림 띠 문구")
    tw = c.text_width(tagline, "SemiBold", tsize)
    band_w = max(341, tw + 50)
    c.draw().polygon([(c.s(x), c.s(y)) for x, y in [(69, 468), (69 + band_w, 468), (49 + band_w, 513), (49, 513)]], fill="#F5EBCF")
    c.text((59 + band_w / 2, 501), tagline, "SemiBold", tsize, "#544638", anchor="ms")
    nsize = c.fit(name, "Bold", 91, 860, 56, "숙소명")
    c.text((69, 610), name, "Bold", nsize, "#ffffff")
    # 핀 + 주소 + 짧은 선
    pin = Image.new("L", c.im.size, 0)
    pd = ImageDraw.Draw(pin)
    pd.ellipse((c.s(73), c.s(630), c.s(95), c.s(652)), fill=255)
    pd.polygon([(c.s(74), c.s(645)), (c.s(94), c.s(645)), (c.s(84), c.s(660))], fill=255)
    pd.ellipse((c.s(80), c.s(637), c.s(88), c.s(645)), fill=0)
    c.im.paste(Image.new("RGB", c.im.size, "#ffffff"), (0, 0), pin)
    asize = c.fit(address, "Medium", 27, 760, 20, "주소")
    c.text((105, 656), address, "Medium", asize, "#ffffff")
    ax = 105 + c.text_width(address, "Medium", asize) + 22
    if ax + 60 < 960:
        c.draw().line([(c.s(ax), c.s(647)), (c.s(min(ax + 146, 960)), c.s(647))], fill="#ffffff", width=c.s(2))
    return c.save(out_path)


# ───────────────────────────── 06 제품 ─────────────────────────────

def _lum(rgb) -> float:
    def ch(v):
        v /= 255
        return v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4
    r, g, b = rgb
    return .2126 * ch(r) + .7152 * ch(g) + .0722 * ch(b)


def accent_color(hex_color: str) -> tuple[str, list[str]]:
    """제품 대표색 → 흰 글씨 대비가 부족하면(4.5:1 미만) 명도를 낮춘다. (색, 안내)"""
    h = (hex_color or "").strip().lstrip("#")
    if len(h) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in h):
        raise SpecError(f"제품 대표색은 #RRGGBB 형식이어야 합니다(받은 값: {hex_color!r}).")
    rgb = [int(h[i:i + 2], 16) for i in (0, 2, 4)]
    notes = []
    k = 1.0
    while (1.05) / (_lum([v * k for v in rgb]) + .05) < 4.5 and k > .3:
        k -= .05
    if k < 1.0:
        notes.append(f"대표색 #{h.upper()}은 흰 글씨 대비가 부족해 명도를 {round((1 - k) * 100)}% 낮췄습니다.")
    out = "#" + "".join(f"{round(v * k):02X}" for v in rgb)
    return out, notes


def render_product(photo: Path, out_path: Path, *, brand: str, product: str, reason: str, subtitle: str,
                   color: str = "#C75123", centering=(.5, .5), font_dir: Path | None = None) -> tuple[Path, list[str]]:
    """제품 사진 1장(배경, 비율 유지 cover) + 이유 띠·브랜드·제품명 강조 띠·부제·밑줄·하단 바(대표색 동기화)."""
    c = _Canvas(1248, _font_dir(font_dir))
    accent, notes = accent_color(color)
    c.photo(_open(photo), (0, 0, 1248, 1248), centering)
    dark = "#382B22"
    c.text((55, 74), "PRODUCT", "Light", 28, dark, spacing=8)
    c.text((1194, 74), "REVIEW", "Light", 28, dark, anchor="rs", spacing=8)
    d = c.draw()
    d.line([(c.s(262), c.s(65)), (c.s(1010), c.s(65))], fill="#ffffff", width=c.s(2))
    d.rounded_rectangle((c.s(20), c.s(20), c.s(1228), c.s(1228)), radius=c.s(28), outline="#ffffff", width=c.s(4))
    # 이유 띠(-3도, 그림자) — 문구 너비에 맞춤
    rsize = c.fit(reason, "Bold", 40, 760, 28, "구매·사용 이유")
    rw = max(457, c.text_width(reason, "Bold", rsize) + 56)
    band = Image.new("RGBA", (c.s(rw + 40), c.s(84 + 40)), (0, 0, 0, 0))
    bd = ImageDraw.Draw(band)
    bd.rectangle((c.s(20), c.s(20), c.s(20 + rw), c.s(104)), fill="#F5E8CF")
    f = c.font("Bold", rsize)
    bd.text((c.s(20 + rw / 2), c.s(20 + 54)), reason, font=f, fill=dark, anchor="ms")
    shadow = Image.new("RGBA", band.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rectangle((c.s(20), c.s(26), c.s(20 + rw), c.s(110)), fill=(0, 0, 0, 36))
    shadow = shadow.filter(ImageFilter.GaussianBlur(c.s(6)))
    comp = Image.alpha_composite(shadow, band).rotate(3, resample=Image.Resampling.BICUBIC, expand=True)
    cx, cy = 57 + rw / 2, 253 + 42
    c.im.paste(comp, (c.s(cx) - comp.width // 2, c.s(cy) - comp.height // 2), comp)
    # 브랜드(Black 140, 흰 외곽 13)
    bsize = c.fit(brand, "Black", 140, 1100, 80, "브랜드명", stroke=6.5)
    c.text((55, 549), brand, "Black", bsize, dark, stroke=6.5)
    # 제품명 강조 띠(사선 사각형) — 이름 길이에 맞춰 오른쪽으로 늘림
    psize = c.fit(product, "ExtraBold", 78, 1080, 48, "제품명")
    pw = c.text_width(product, "ExtraBold", psize)
    right = max(545, 70 + pw + 45)
    c.draw().polygon([(c.s(x), c.s(y)) for x, y in [(60, 580), (right, 562), (right - 25, 686), (35, 701)]], fill=accent)
    c.text((70, 668), product, "ExtraBold", psize, "#ffffff")
    ssize = c.fit(subtitle, "Bold", 48, 1100, 32, "부제", stroke=3.5)
    c.text((68, 770), subtitle, "Bold", ssize, dark, stroke=3.5)
    c.draw().line([(c.s(71), c.s(799)), (c.s(211), c.s(799))], fill=accent, width=c.s(7))
    d = c.draw()
    d.rounded_rectangle((c.s(42), c.s(1157), c.s(1206), c.s(1207)), radius=c.s(15), fill=accent, outline="#ffffff", width=c.s(2))
    c.text((65, 1191), "ITEM / REVIEW", "Light", 25, "#ffffff", spacing=6)
    c.text((1182, 1191), "ARAE BLOG", "Light", 25, "#ffffff", anchor="rs", spacing=6)
    return c.save(out_path), notes


# ───────────────────────────── 02·03 여행(TH-01) ─────────────────────────────
# 승인 레이아웃 PNG(회색 판)에서 분리한 투명 레이어(tools/travel_overlay_extract.py)를 실제 사진 3장 위에 얹고,
# 손글씨 레터링은 글꼴로 그리지 않고 ‘레터링 PNG’(승인 레터링 보관함 또는 허용된 AI 환경에서 따로 만든 투명 PNG)를 그대로 얹는다.

TRAVEL_DIR = Path(__file__).resolve().parent / "assets" / "travel_v1"  # 승인 레이아웃 레이어(overlay)·승인 예시 레터링(목포)
TRAVEL_N = 1536
# v1.0.1 여행 블로그 썸네일 공통 기준(사용자 결정 2026-12-06): 제주편을 최종 모범 답안으로 국내·해외 모든 여행 썸네일을 같은
# 지역명 크기·긴 이름 규칙·그림자·여행 기간 크기/위치·편수 배지(제주 파란 붓 테이프)로 맞춘다(tools/travel_v2_extract.py).
# travel-v1(목포 예시 크기·도쿄 예시 테이프·AI 레터링 그림자 그대로)은 이전 결과 재현·비교용으로만 남긴다.
TRAVEL_STANDARDS = {"travel-v1": TRAVEL_DIR, "travel-v2": TRAVEL_DIR.parent / "travel_v2"}
TRAVEL_STANDARD = "travel-v2"


def _std_dir(standard: str | None) -> Path:
    d = TRAVEL_STANDARDS.get(standard or TRAVEL_STANDARD)
    if d is None:
        raise SpecError(f"알 수 없는 여행 썸네일 기준입니다: {standard}")
    return d


def travel_overlay_path(standard: str | None = None) -> Path:
    """기준별 승인 레이아웃 레이어. v2는 layout.json의 overlay.file(부제 아래 테이프 크림색), 없으면 v1 레이어."""
    meta = travel_layout(standard)
    ov = meta.get("overlay")
    if isinstance(ov, dict) and ov.get("file"):
        p = _std_dir(standard or TRAVEL_STANDARD) / ov["file"]
        if not p.is_file():
            raise SpecError(f"여행 썸네일 레이어 파일이 없습니다: {p.name}")
        return p
    return TRAVEL_DIR / "overlay.png"


def travel_layout(standard: str | None = None) -> dict:
    import json
    return json.loads((_std_dir(standard) / "layout.json").read_text(encoding="utf-8"))


def _glyph_box(a: Image.Image) -> tuple[int, int, int, int] | None:
    """진한 획(α≥128)의 상자 — 그림자·번짐은 빼고 글자 크기·위치를 맞춘다."""
    return a.point(lambda v: 255 if v >= 128 else 0).getbbox()


def _normalized_lettering(let: Image.Image, color: str) -> Image.Image:
    """v2: AI 레터링의 그림자·번짐·색 차이를 버리고 글자 성분만 남긴다 — 흰 글자는 알파×밝기, 검은 글자는 알파×어둡기를
    새 알파로 삼아 지정 색 한 가지로 다시 칠한다(획 모양·질감·가장자리는 그대로, 다시 그리지 않음)."""
    import numpy as np
    a = np.asarray(let.convert("RGBA")).astype(np.float32)
    lum = (a[..., 0] * 0.299 + a[..., 1] * 0.587 + a[..., 2] * 0.114) / 255
    white = color.upper() in ("#FFFFFF", "#FFF")
    part = lum if white else 1 - lum
    alpha = a[..., 3] * np.clip((part - 0.1) / 0.9, 0, 1)  # 거의 반대색(짙은 회색 그림자 등 10% 이하)은 글자에서 완전히 뺌
    out = Image.new("RGBA", let.size, color)
    out.putalpha(Image.fromarray(np.clip(alpha, 0, 255).round().astype("uint8"), "L"))
    return out


def _place_lettering(im: Image.Image, path: Path, spec: dict, max_w: float, what: str, text: str | None = None) -> dict:
    """레터링 PNG(투명)를 기준 레터링의 진한 획 상자(높이·중심)에 맞춰 얹는다(비율 유지·다시 그리지 않음).
    v2(spec 에 color): 글자 성분만 남겨 지정 색으로 칠하고(_normalized_lettering), 지역명에는 표준 그림자(spec.shadow)를 더한다."""
    with Image.open(path) as src:
        if src.mode not in ("RGBA", "LA", "P") and "transparency" not in src.info:
            raise SpecError(f"{what} 레터링은 배경이 투명한 PNG여야 합니다: {Path(path).name}")
        let = src.convert("RGBA")
    if let.getchannel("A").getextrema()[0] == 255:
        raise SpecError(f"{what} 레터링은 배경이 투명한 PNG여야 합니다(불투명 이미지): {Path(path).name}")
    if spec.get("color"):
        let = _normalized_lettering(let, spec["color"])
    gb = _glyph_box(let.getchannel("A"))
    if not gb:
        raise SpecError(f"{what} 레터링 PNG에 글자가 없습니다: {Path(path).name}")
    gx0, gy0, gx1, gy1 = gb
    tx, ty, tw, th = spec["glyph_box"]
    k = th / (gy1 - gy0)
    rule = "height"
    if spec.get("area_per_char"):
        # v2: 글자 수 × 제주 한 글자 넓이를 넘지 않게(넓게 그린 레터링이 제주보다 커 보이지 않게)
        n = _char_count(text, Path(path).stem, (gx1 - gx0) / (gy1 - gy0), tw / th)
        ka = (n * spec["area_per_char"] / ((gx1 - gx0) * (gy1 - gy0))) ** 0.5
        if ka < k:
            k, rule = ka, "area"
    if (gx1 - gx0) * k > max_w:
        k, rule = max_w / (gx1 - gx0), "max_w"
    if abs(k - 1) > 1e-6:
        let = let.resize((max(1, round(let.width * k)), max(1, round(let.height * k))), Image.Resampling.LANCZOS)
    cx, cy = (gx0 + gx1) / 2 * k, (gy0 + gy1) / 2 * k
    x, y = round(tx + tw / 2 - cx), round(ty + th / 2 - cy)
    out = {"file": Path(path).name, "pos": [x, y], "size": [let.width, let.height], "scale": round(k, 3)}
    if spec.get("color"):
        out["glyph"] = [round((gx1 - gx0) * k), round((gy1 - gy0) * k)]
        out["size_rule"] = rule
    sh = spec.get("shadow")
    if sh:
        gh = (gy1 - gy0) * k  # 놓인 글자 높이 — 그림자 오프셋·흐림은 글자 높이 비례(긴 지역명은 함께 작아짐)
        dx, dy = round(sh["offset_em"][0] * gh), round(sh["offset_em"][1] * gh)
        blur = sh["blur_em"] * gh
        pad = round(blur * 3) + max(abs(dx), abs(dy)) + 2
        mask = Image.new("L", (let.width + 2 * pad, let.height + 2 * pad), 0)
        mask.paste(let.getchannel("A"), (pad + dx, pad + dy))
        mask = mask.filter(ImageFilter.GaussianBlur(blur)).point(lambda v: round(v * sh["opacity"]))
        shadow = Image.new("RGBA", mask.size, sh["color"])
        shadow.putalpha(mask)
        sx, sy = x - pad, y - pad
        im.alpha_composite(shadow, (max(0, sx), max(0, sy)), (max(0, -sx), max(0, -sy)))
        out["shadow"] = {"offset": [dx, dy], "blur": round(blur, 2), "opacity": sh["opacity"]}
    im.alpha_composite(let, (max(0, x), max(0, y)), (max(0, -x), max(0, -y)))
    return out


def _char_count(text: str | None, stem: str, aspect: float, ref_aspect: float) -> int:
    """레터링 글자 수(공백·기호 제외) — 넘겨받은 글자(compose: 보관함 기록·파일 이름) → 파일 이름 ‘지역명_<글자>’ →
    둘 다 없으면 기준(제주 2글자) 대비 가로세로 비로 어림."""
    import re
    if not text:
        m = re.match(r"(지역명|부제)[_\s-]+(.+)$", stem)
        text = m.group(2) if m else ""
    n = len(re.sub(r"[^0-9A-Za-z가-힣]", "", text or ""))
    return n if n else max(1, round(2 * aspect / ref_aspect))


def travel_part_badge(standard: str | None = None) -> dict:
    import json
    return json.loads((_std_dir(standard) / "part_badge.json").read_text(encoding="utf-8"))


def _place_part_badge(im: Image.Image, label: str, sub_right: float, fd: Path, standard: str | None = None) -> dict:
    """여행 썸네일 파란 표시 — v0.9.5 국내 분할 게시물 ‘N편’, v0.9.5 보완 해외여행 ‘N일차’(그 게시물의 실제 여행 일차).
    승인 해외여행 예시의 파란 테이프(part_badge.png, 예시 화소 그대로)를 예시와 같은 자리(부제 레터링 오른쪽 끝 + 예시 간격,
    예시 세로 위치)에 얹고, 승인 글자 상자 가운데에 승인 색·기울기로 글자를 넣는다.
    글자: 나눔손글씨 펜(사용자 승인 글꼴, fonts/nanum_pen — 해시 고정). 크기는 글자 ‘1’의 높이가 승인 ‘1일차’의 ‘1’ 높이
    (part_badge.json font.ref_height)와 같아지는 크기 — 다만 글자 전체가 승인 글자 상자(text_box)를 넘으면 상자에 맞게 줄인다
    (이 글꼴의 ‘일’은 ‘1’보다 훨씬 커서 ‘N일차’는 줄어듦). 줄인 만큼 획이 가늘어지지 않게 승인 획 두께(font.stroke_ref_px)를 유지하도록
    테두리를 더한다(‘N편’은 줄이지 않아 v0.9.5 승인 결과와 같음). 승인 손글씨의 원본 글꼴은 없어 같은 글꼴이라고 보장하지 않는다.
    글꼴이 없거나 해시가 다르면 만들지 않는다(대체 글꼴 없음).
    v2(v1.0.1, 사용자 결정): 테이프·위치·글자 크기 기준은 제주편(파란 붓 테이프, ‘2’ 높이) — 국내 ‘N편’·해외 ‘N일차’ 모두."""
    meta = travel_part_badge(standard)
    if not label or "\n" in label or len(label) > 4:
        raise SpecError(f"편수·일차 표시는 짧은 한 줄이어야 합니다(예: 1편·1일차): {label!r}")
    fm = meta["font"]
    st = fonts.status(fm["set"])
    if not st["ok"]:
        raise SpecError(st["message"])
    fpath = str(Path(st["dir"]) / fm["file"])
    with Image.open(_std_dir(standard) / "part_badge.png") as src:
        tape = src.convert("RGBA")
    tx, ty, tw, th = meta["text_box"]
    ss = 8  # 고해상도로 그린 뒤 줄임(손글씨 가장자리)
    f100 = ImageFont.truetype(fpath, 100 * ss)
    rb = f100.getbbox(fm["size_ref"])
    size_ref = 100 * fm["ref_height"] / ((rb[3] - rb[1]) / ss)
    lb = f100.getbbox(label)
    size = min(size_ref, 100 * th / ((lb[3] - lb[1]) / ss), 100 * tw / ((lb[2] - lb[0]) / ss))
    px = round(size * ss)
    keep = max(0.0, fm.get("stroke_ref_px", 0) * (1 - size / size_ref) / 2)  # 줄인 만큼 줄어든 획 두께를 양쪽 테두리로 보충
    stroke = round(fm["stroke_em"] * px + keep * ss)
    lay = Image.new("L", (px * (len(label) + 2), px * 3), 0)
    ImageDraw.Draw(lay).text((lay.width // 2, lay.height // 2), label, font=ImageFont.truetype(fpath, px), fill=255, anchor="mm",
                             stroke_width=stroke, stroke_fill=255)
    lay = lay.crop(lay.getbbox()).rotate(meta["angle_deg"], resample=Image.Resampling.BICUBIC, expand=True)
    lay = lay.resize((max(1, round(lay.width / ss)), max(1, round(lay.height / ss))), Image.Resampling.LANCZOS)
    glyph = Image.new("RGBA", lay.size, meta["text_color"])
    glyph.putalpha(lay)
    tape.alpha_composite(glyph, (round(tx + tw / 2 - glyph.width / 2), round(ty + th / 2 - glyph.height / 2)))
    x = round(sub_right + meta["gap_from_subtitle_right"])
    y = meta["pos"][1]
    x = min(x, im.width - tape.width - 8)
    im.alpha_composite(tape, (x, y))
    return {"text": label, "pos": [x, y], "size": [tape.width, tape.height], "font": Path(fpath).stem, "font_size": round(size, 1),
            "stroke": stroke / ss, "badge": meta["version"]}


def render_travel(photos: list[Path], out_path: Path, *, region_en: str, region_lettering: Path, subtitle_lettering: Path,
                  centerings: list | None = None, font_dir: Path | None = None, part_label: str | None = None,
                  standard: str | None = None, region_text: str | None = None) -> tuple[Path, dict]:
    """photos: [왼쪽 위, 오른쪽 위, 아래] 실제 사진(비율 유지 cover 크롭 — 다시 그리지 않음).

    region_lettering·subtitle_lettering: 지역명(흰 손글씨)·부제(검은 손글씨) 투명 PNG — 글꼴로 대신 그리지 않는다.
    region_en: 오른쪽 위 지역 영문 라벨(예: MOKPO) — 승인 글꼴을 알 수 없어 Pretendard Light로 근사(사용자 확인 항목).
    part_label: 파란 표시 글자 — 국내 분할 게시물 ‘1편’(v0.9.5)·해외여행 그 게시물의 여행 일차 ‘1일차’(v0.9.5 보완).
        None 이면 표시 없음(국내 한 편짜리 글·재사용 등 — 기존 결과와 같음). 글자는 compose 가 정한다.
    standard: 여행 썸네일 기준(기본 travel-v2 = 제주편 기준, v1.0.1). travel-v1 은 이전 결과 재현·비교용.
    region_text: 지역명 레터링 글자(크기 규칙의 글자 수) — 없으면 파일 이름 ‘지역명_<글자>’에서 읽음.
    """
    if len(photos) != 3:
        raise SpecError("여행 썸네일에는 실제 사진 3장(왼쪽 위·오른쪽 위·아래)이 필요합니다.")
    if not region_lettering or not subtitle_lettering:
        raise SpecError("지역명·부제 레터링 PNG가 모두 있어야 합니다(대체 글꼴로 그리지 않음).")
    region = (region_en or "").strip().upper()
    if not region or not region.replace(" ", "").isascii() or not region.replace(" ", "").isalpha():
        raise SpecError("오른쪽 위 지역 표기는 영문 로마자여야 합니다(예: MOKPO).")
    fd = _font_dir(font_dir)
    standard = standard or TRAVEL_STANDARD
    meta = travel_layout(standard)
    cents = list(centerings or []) + [(.5, .5)] * 3
    im = Image.new("RGBA", (TRAVEL_N, TRAVEL_N), (0, 0, 0, 255))
    for (x0, y0, x1, y1), p, cen in zip(meta["photo_slots"].values(), photos, cents):
        im.paste(ImageOps.fit(_open(p), (x1 - x0, y1 - y0), method=Image.Resampling.LANCZOS, centering=tuple(cen)), (x0, y0))
    with Image.open(travel_overlay_path(standard)) as ov:  # v2: 부제 아래 테이프만 제주 크림색(나머지 레이어는 v1 그대로)
        im.alpha_composite(ov.convert("RGBA"))
    # 오른쪽 위 지역 영문 라벨(오른쪽 끝·글자 높이·자간은 승인본 MOKPO에 맞춤)
    lab = meta["region_label"]
    f = ImageFont.truetype(str(fd / "Pretendard-Light.otf"), 27)
    spacing = 14.7
    width = sum(f.getlength(ch) for ch in region) + spacing * (len(region) - 1)
    if width > 560:
        raise SpecError(f"지역 영문 표기가 너무 깁니다(머리 선과 겹침): {region}")
    d = ImageDraw.Draw(im)
    x = lab["right"] - width
    for ch in region:
        d.text((x, lab["baseline"]), ch, font=f, fill="#ffffff", anchor="ls")
        x += f.getlength(ch) + spacing
    # 머리 선: 승인본 선 모양(행마다 회색 대비 밝기)을 그대로 — 라벨 앞 28px에서 끝냄
    hl = meta["head_line"]
    x1 = min(hl["x1_max"], round(lab["right"] - width - 28))
    gray = 119
    line = Image.new("RGBA", (max(1, x1 - hl["x0"]), len(hl["profile_vs_gray"])), (0, 0, 0, 0))
    for i, v in enumerate(hl["profile_vs_gray"]):
        if v > 0:
            ImageDraw.Draw(line).line([(0, i), (line.width, i)], fill=(255, 255, 255, round(255 * v / (255 - gray))))
        elif v < 0:
            ImageDraw.Draw(line).line([(0, i), (line.width, i)], fill=(0, 0, 0, round(255 * -v / gray)))
    im.alpha_composite(line, (hl["x0"], hl["y0"]))
    # 레터링(승인 위치·높이 기준)
    L = meta["lettering"]
    placed = {
        "region": _place_lettering(im, Path(region_lettering), L["region"], L["region"].get("max_w", 980), "지역명", region_text),
        "subtitle": _place_lettering(im, Path(subtitle_lettering), L["subtitle"], L["subtitle"].get("max_w", 620), "부제"),
    }
    info = {"layout": meta["version"], "standard": standard, "region_en": region, "lettering": placed,
            "overlay": (meta["overlay"].get("file") if isinstance(meta.get("overlay"), dict) else "travel_v1/overlay.png")}
    if part_label:
        ps = placed["subtitle"]
        with Image.open(Path(subtitle_lettering)) as src:
            sl = src.convert("RGBA")
        if L["subtitle"].get("color"):
            sl = _normalized_lettering(sl, L["subtitle"]["color"])
        gb = _glyph_box(sl.getchannel("A"))
        info["part_badge"] = _place_part_badge(im, part_label, ps["pos"][0] + gb[2] * ps["scale"], fd, standard)
    out_path = Path(out_path)
    tmp = out_path.with_name(out_path.name + ".bloglab-tmp")
    im.convert("RGB").save(tmp, format="PNG")
    tmp.replace(out_path)
    return out_path, info
