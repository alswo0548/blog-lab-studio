"""범용 렌더러(승인 TEMPO render_v2 + REMASTER 공용 함수 + balloon.py를 numpy 없이 옮김).

같은 계산·좌표·인코딩 설정을 쓴다:
- 장면마다 1080×1920 RGB 프레임 → libx264 고화질(hq-v1: High·slow·CRF 16·BT.709) yuv420p 조각 → concat(copy, 재인코딩 없음) + AAC 160k, faststart
- 영상: ffmpeg fps=30, 화면 채우기(scale increase + crop, focus 비율) · 사진: EXIF 회전 반영, 줌 스무스스텝(1→1.036)
- 캐릭터: 인덱스의 APNG 프레임(LANCZOS 축소), 0.1초 페이드, 대사 레이어는 .10초~끝-.06초(대사 없는 장면은 전체)
- 도입(HOOK·INTRO)만 상단 그라데이션 + ARAE TOON + 제목 + 크림 라벨(REMASTER overlay, layout=full)
- 말풍선: 안쪽 투명, 크림 손그림 윤곽(그림자 선 + 크림 선), 화자 쪽 점 두 개, 글자 크림 + 브라운 1px 외곽선 + 2px 아래 그림자
- 소리: 48kHz 모노, 프레임당 1600샘플. 효과음(게인 0.59) + 확인된 원음만(필터·페이드). BGM·TTS 없음
AI는 이 코드를 만들거나 실행하지 않는다 — 검증된 타임라인 데이터만 읽는다.
"""
from __future__ import annotations

import math
import os
import subprocess
import tempfile
import threading
import wave
from array import array
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from ..config import ffmpeg_path
from . import assets

NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class RenderError(RuntimeError):
    pass


class Cancelled(RuntimeError):
    pass


def ff(*args) -> list[str]:
    exe = ffmpeg_path()
    if not exe:
        raise RenderError("ffmpeg를 찾을 수 없습니다(설치·PATH 확인).")
    return [exe, "-hide_banner", "-loglevel", "error", *map(str, args)]


def S() -> dict:
    return assets.standard()


@lru_cache(64)
def font(role: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(assets.font_path(role)), size)


def _rgb(hexs: str) -> tuple[int, int, int]:
    h = hexs.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def colors() -> dict:
    return {k: _rgb(v) for k, v in S()["layout"]["colors"].items()}


def label(draw, xy, text, role, size, fg, back=None, maxwidth=775):
    """REMASTER render.label: 최대 너비를 넘으면 글자 크기를 줄이고, back이 있으면 둥근 상자 위에 그린다."""
    if not text:
        return
    x, y = xy
    while size > 16 and draw.textlength(text, font=font(role, size)) > maxwidth:
        size -= 1
    f = font(role, size)
    if back:
        width = math.ceil(draw.textlength(text, font=f))
        draw.rounded_rectangle((x - 18, y - 12, x + width + 20, y + size + 13), radius=S()["layout"]["intro_overlay"]["label_radius"], fill=back)
    draw.text((x, y), text, font=f, fill=fg, anchor="lt")


_still_lock = threading.Lock()


@lru_cache(12)
def still(path: str) -> Image.Image:
    with Image.open(path) as im:
        return ImageOps.exif_transpose(im).convert("RGB")


def quality() -> dict:
    """인코딩 품질 설정(제작 기준 video 항목). BLOGLAB_SF_PRESET은 테스트 전용(빠른 인코딩) — 쓰면 manifest·검수에 그대로 기록·경고."""
    v = dict(S()["video"])
    test = os.environ.get("BLOGLAB_SF_PRESET")
    if test:
        v["preset"] = test
        v["test_preset"] = True
    return v


def _resample():
    return Image.Resampling.LANCZOS if quality().get("photo_resample") == "lanczos" else Image.Resampling.BILINEAR


def prepared(im: Image.Image, size, zoom_max: float = 1.0) -> Image.Image:
    """고화질 준비: 원본이 출력보다 2배 이상 크면 화면을 채우는 데 필요한 크기의 2배까지만 한 번 줄여 둔다(LANCZOS).
    매 프레임 확대(줌)는 이 이미지에서 다시 LANCZOS로 — 원본 → 출력 사이 손실 압축·반복 저장 없음, 업스케일 없음."""
    w, h = im.size
    dw, dh = size
    need = max(dw / w, dh / h) * zoom_max  # 원본 1픽셀당 출력 픽셀 비율
    if need >= 0.5:
        return im
    f = need * 2
    return im.resize((max(dw, round(w * f)), max(dh, round(h * f))), Image.Resampling.LANCZOS, reducing_gap=3.0)


def upscale_factor(w: int, h: int, size, zoom_max: float = 1.0) -> float:
    """원본이 화면을 채우려면 몇 배로 늘어나는지(1 초과 = 업스케일 = 저해상도 원본)"""
    dw, dh = size
    return max(dw / w, dh / h) * zoom_max


def crop(im: Image.Image, size, focus, zoom) -> Image.Image:
    w, h = im.size
    dw, dh = size
    scale = max(dw / w, dh / h) * zoom
    cw, ch = dw / scale, dh / scale
    x, y = [max(0, gap) * v for gap, v in zip((w - cw, h - ch), focus)]
    return im.resize(size, _resample(), box=(x, y, min(w, x + cw), min(h, y + ch)))


@lru_cache(24)
def animation(key: str, width: int):
    meta = assets.actor_meta(key)
    frames, ends, total = [], [], 0
    with Image.open(assets.actor_file(key)) as im:
        for n in range(getattr(im, "n_frames", 1)):
            im.seek(n)
            fr = im.convert("RGBA")
            frames.append(fr.resize((width, round(width * im.height / im.width)), Image.Resampling.LANCZOS))
            total += im.info.get("duration", (meta["duration_ms"] or 1000) / max(1, getattr(im, "n_frames", 1))) or 100
            ends.append(total)
    return frames, ends, meta["loopable"]


def actor(im: Image.Image, key: str, width: int, xy, t: float, opacity: float = 1.0) -> None:
    if not key:
        return
    frames, ends, loop = animation(key, width)
    ms = (t * 1000) % ends[-1] if loop else min(t * 1000, ends[-1] - 0.01)
    fr = frames[next(i for i, end in enumerate(ends) if end > ms)]
    mask = fr.getchannel("A")
    if opacity < 1:
        o = max(0.0, opacity)
        mask = mask.point(lambda a: round(a * o))
    im.paste(fr, tuple(xy), mask)


def overlay(title: str, sub: str) -> Image.Image:
    """REMASTER overlay(layout=full): 위 620px 그라데이션, 크림 ARAE TOON·제목, 크림 상자 위 브라운 라벨"""
    W, H = S()["video"]["canvas"]
    io = S()["layout"]["intro_overlay"]
    c = colors()
    layer = Image.new("RGBA", (W, H))
    d = ImageDraw.Draw(layer)
    gh = io["gradient_height"]
    r, g, b = io["gradient_rgb"]
    for y in range(gh):
        d.line((0, y, W, y), fill=(r, g, b, round(io["gradient_alpha"] * (1 - y / gh))))
    label(d, io["brand_xy"], io["brand_text"], "title", io["brand_px"], c["cream"], maxwidth=io["max_width"])
    label(d, io["title_xy"], title, "title", io["title_px"], c["cream"], maxwidth=io["max_width"])
    if sub:
        label(d, io["label_xy"], sub, "sub", io["label_px"], c["brown"], c["cream"], maxwidth=io["max_width"])
    return layer


def draw_balloon(layer: Image.Image, lines: list[str], center, dot: int, outline_only: bool = False) -> None:
    """TEMPO assets/balloon.py와 같은 그림(초타원 윤곽 + 손떨림, 점 두 개, 글자별 자간·그림자)"""
    if not lines:
        return
    dl = S()["layout"]["dialogue"]
    c = colors()
    cream, brown = c["cream"], c["brown"]
    draw = ImageDraw.Draw(layer)
    f = font("dialogue", dl["px"])
    cx, cy = center
    tracking = dl["tracking_px"]

    def line_width(line):
        return sum(f.getlength(ch) for ch in line) + tracking * max(0, len(line) - 1)
    width = max(line_width(line) for line in lines)
    rx = width / 2 + dl["padding_x"]
    ry = ((len(lines) - 1) * dl["line_step"] + dl["px"]) / 2 + dl["padding_y"]
    points = []
    for j in range(201):
        t = 2 * math.pi * j / 200
        co, si = math.cos(t), math.sin(t)
        points.append((cx + rx * math.copysign(abs(co) ** .66, co) + 2 * math.sin(3 * t),
                       cy + ry * math.copysign(abs(si) ** .66, si) + 2.5 * math.sin(5 * t + .4)))
    draw.line(points, fill=tuple(dl["outline_shadow_rgba"]), width=dl["outline_shadow_width"], joint="curve")
    draw.line(points, fill=cream, width=dl["outline_width"], joint="curve")
    for offset, r in ((12, 6), (29, 3)):
        x = cx + dot * (rx * .41 + offset * .43)
        y = cy + ry + offset
        draw.ellipse((x - r, y - r, x + r, y + r), outline=cream, width=2)
    if outline_only:
        return
    for i, line in enumerate(lines):
        x = cx - line_width(line) / 2
        y = cy + (i - (len(lines) - 1) / 2) * dl["line_step"]
        for ch in line:
            draw.text((x, y + 2), ch, font=f, anchor="lm", fill=tuple(dl["text_shadow_rgba"]), stroke_width=2,
                      stroke_fill=tuple(dl["text_shadow_stroke_rgba"]))
            draw.text((x, y), ch, font=f, anchor="lm", fill=cream, stroke_width=1, stroke_fill=brown)
            x += f.getlength(ch) + tracking


def scene_layer(s: dict) -> Image.Image:
    W, H = S()["video"]["canvas"]
    if s["type"] not in S()["tempo"]["intro_types"] and s.get("overlay"):
        raise RenderError(f"도입 밖 장면에 상단 제목이 있습니다: {s['id']}")
    layer = overlay(s["overlay"]["title"], s["overlay"]["label"]) if s.get("overlay") else Image.new("RGBA", (W, H))
    if s["lines"] and s.get("balloon"):
        draw_balloon(layer, s["lines"], s["balloon"]["center"], s["balloon"]["dot"])
    return layer


# ───────────────────────── 소리(numpy 없이)
def readpcm(path: Path) -> array:
    with wave.open(str(path), "rb") as w:
        if not (w.getframerate() == 48000 and w.getnchannels() == 1 and w.getsampwidth() == 2):
            raise RenderError(f"효과음 형식이 다릅니다(48kHz 모노 16비트 필요): {path.name}")
        a = array("h")
        a.frombytes(w.readframes(w.getnframes()))
        return a


def add_into(mix: array, start: int, samples, gain: float) -> None:
    n = min(len(samples), len(mix) - start)
    for i in range(max(0, n)):
        mix[start + i] += samples[i] * gain


def write_pcm(path: Path, mix: array) -> None:
    out = array("h", (max(-32768, min(32767, int(round(v)))) if v == v else 0 for v in mix))
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        w.writeframes(out.tobytes())


def _run(cmd, cancel: threading.Event | None, what: str, stdin=None, stdout=None):
    p = subprocess.Popen(cmd, stdin=stdin, stdout=stdout, stderr=subprocess.PIPE, creationflags=NOWIN)
    return p


def encode_args(q: dict) -> list:
    """한 번만 인코딩(장면 조각은 이어 붙일 때 다시 인코딩하지 않음): H.264 High · CRF · slow · BT.709 표시 · yuv420p"""
    c = q["color"]
    return ["-vf", f"scale=out_color_matrix={c['matrix']}:out_range={c['range']}:flags={q['sws_flags']},format={q['pix_fmt']}",
            "-c:v", "libx264", "-preset", q["preset"],
            *(["-b:v", q["bitrate"]] if q.get("bitrate") else ["-crf", q["crf"]]),  # bitrate: 비교 시험용 평균 비트레이트 지정
            "-profile:v", q["profile"], "-level:v", q["level"],
            "-maxrate", q["maxrate"], "-bufsize", q["bufsize"], "-g", q["gop"], "-pix_fmt", q["pix_fmt"],
            # ffmpeg 9 + libx264에서는 -color_primaries/-color_trc만으로 VUI에 안 들어가므로 x264-params로도 넣는다(이어 붙여도 유지)
            "-x264-params", f"colorprim={c['primaries']}:transfer={c['trc']}:colormatrix={c['matrix']}",
            "-colorspace", c["matrix"], "-color_primaries", c["primaries"], "-color_trc", c["trc"], "-color_range", c["range"]]


def render_video(tl: dict, out_mp4: Path, refs: Path, cancel: threading.Event | None = None, progress=None,
                 full_refs: Path | None = None) -> dict:
    """타임라인 → MP4. 반환: {"mix_peaks": {장면: 최대 진폭(인코딩 전)}, "frames": 총 프레임, "quality": 사용한 인코딩 설정}
    full_refs: 장면 가운데 프레임을 최종 해상도 무손실 PNG로 저장(화질 측정용, 결과 폴더에는 남기지 않음)."""
    st = S()
    W, H = st["video"]["canvas"]
    FPS = st["video"]["fps"]
    SPF = st["video"]["samples_per_frame"]
    vcfg = q = quality()
    if full_refs is not None:
        full_refs.mkdir(parents=True, exist_ok=True)
    rows = tl["scenes"]
    media = tl["media"]
    total = sum(s["frames"] for s in rows)
    if total != tl["total_frames"]:
        raise RenderError("타임라인 총 프레임이 장면 합과 다릅니다.")
    refs.mkdir(parents=True, exist_ok=True)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    mix = array("d", bytes(8 * total * SPF))
    peaks = {}
    done = 0
    with tempfile.TemporaryDirectory(dir=out_mp4.parent) as tmp:
        tmp = Path(tmp)
        parts = []
        position = 0
        cover_im, cover_n = None, 0
        if (tl.get("cover") or {}).get("thumb"):  # v0.8.1(SF-03): 사용자가 고른 썸네일을 첫 프레임 표지로
            ct = next((x for x in tl["thumbnails"] if x["key"] == tl["cover"]["thumb"]), None)
            if not ct:
                raise RenderError(f"첫 프레임 표지로 고른 썸네일 후보({tl['cover']['thumb']})가 없습니다.")
            render_thumb(ct, tl, tmp / "_cover.png")
            cover_im = Image.open(tmp / "_cover.png").convert("RGB")
            cover_n = int(tl["cover"].get("frames") or 1)
        for s in rows:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            n = s["frames"]
            dur = n / FPS
            m = media[s["media_id"]]
            src = Path(m["path"])
            if not src.is_file():
                raise RenderError(f"원본 자료를 찾을 수 없습니다: {m['name']} ({src})")
            live = m["kind"] == "video"
            dec = None
            if live:
                fx, fy = s["focus"]
                vf = (f"fps={FPS},scale={W}:{H}:force_original_aspect_ratio=increase:flags={q['sws_flags']},"
                      f"crop={W}:{H}:(iw-ow)*{fx}:(ih-oh)*{fy}")
                dec = subprocess.Popen(ff("-sws_flags", q["sws_flags"], "-ss", s["seek"], "-i", src, "-vf", vf, "-frames:v", n,
                                          "-pix_fmt", "rgb24", "-f", "rawvideo", "-"),
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NOWIN)
                base = None
            else:
                base = prepared(still(str(src)), (W, H), max(s["zoom"]))
            piece = tmp / (s["id"] + ".mp4")
            parts.append(piece)
            enc = subprocess.Popen(ff("-f", "rawvideo", "-s", f"{W}x{H}", "-pix_fmt", "rgb24", "-r", FPS, "-i", "-", "-an", *encode_args(q), piece),
                                   stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NOWIN)
            layer = scene_layer(s)
            a = s.get("actor")
            dl = st["layout"]["dialogue"]
            fade = st["layout"]["actor"]["fade_sec"]
            ok = False
            try:
                for frame in range(n):
                    if cancel is not None and cancel.is_set():
                        raise Cancelled()
                    t = frame / FPS
                    if live:
                        buf = dec.stdout.read(W * H * 3)
                        if len(buf) < W * H * 3:
                            raise RenderError(f"{s['id']}: 영상 {m['name']}에서 프레임을 충분히 읽지 못했습니다({frame}/{n}).")
                        im = Image.frombytes("RGB", (W, H), buf)
                    else:
                        u = frame / max(1, n - 1)
                        z = s["zoom"][0] + (s["zoom"][1] - s["zoom"][0]) * u * u * (3 - 2 * u)
                        im = crop(base, (W, H), s["focus"], z)
                    if a:
                        actor(im, a["asset_key"], a["width"], a["xy"], t, min(1, t / fade, (dur - t) / fade))
                    if not s["lines"] or dl["show_from_sec"] <= t < dur - dl["hide_before_end_sec"]:
                        im.paste(layer, (0, 0), layer)
                    if cover_im is not None and s is rows[0] and frame < cover_n:
                        im = cover_im
                    if frame == n // 2:
                        im.save(refs / (s["id"] + ".jpg"), quality=95)
                        if full_refs is not None:  # 화질 측정용 무손실 기준 프레임(최종 해상도)
                            im.save(full_refs / (s["id"] + ".png"), compress_level=1)
                    enc.stdin.write(im.tobytes())
                    done += 1
                    if progress and done % 15 == 0:
                        progress(done, total)
                ok = True
            finally:
                if dec:
                    try:
                        dec.stdout.close()
                    except OSError:
                        pass
                    if not ok:
                        dec.kill()
                    dec.wait()
                try:
                    enc.stdin.close()
                except OSError:
                    pass
                if not ok:
                    enc.kill()
                err = enc.stderr.read().decode("utf-8", "replace")[-400:] if enc.stderr else ""
                rc = enc.wait()
            if rc:
                raise RenderError(f"{s['id']} 인코딩 실패(ffmpeg {rc}): {err}")
            if live and s["ambient"]["use"] and s["ambient"]["gain"] > 0:
                au = st["audio"]
                af = au["ambient_filter"] + f",afade=t=in:d={au['ambient_fade_in']},afade=t=out:st={dur - au['ambient_fade_out']:.6f}:d={au['ambient_fade_out']}"
                raw = subprocess.run(ff("-ss", s["seek"], "-i", src, "-t", dur, "-vn", "-af", af, "-ar", 48000, "-ac", 1, "-f", "s16le", "-"),
                                     capture_output=True, creationflags=NOWIN)
                if raw.returncode:
                    raise RenderError(f"{s['id']} 원음 추출 실패: {raw.stderr.decode('utf-8', 'replace')[-300:]}")
                samples = array("h")
                samples.frombytes(raw.stdout[: (len(raw.stdout) // 2) * 2])
                add_into(mix, position, samples[: n * SPF], s["ambient"]["gain"])
            if s.get("sfx"):
                sm = readpcm(assets.sfx_path(s["sfx"]["id"]))
                start = position + round(s["sfx"]["offset_frames"] / FPS * 48000)
                add_into(mix, start, sm, s["sfx"]["gain"])
            position += n * SPF
        pos = 0
        for s in rows:
            seg = mix[pos * SPF:(pos + s["frames"]) * SPF]
            peaks[s["id"]] = int(max((abs(v) for v in seg), default=0))
            pos += s["frames"]
        write_pcm(tmp / "audio.wav", mix)
        listing = tmp / "clips.txt"
        listing.write_text("\n".join("file '" + p.name + "'" for p in parts), "ascii")
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        r = subprocess.run(ff("-f", "concat", "-safe", 0, "-i", listing, "-i", tmp / "audio.wav", "-c:v", "copy", "-c:a", vcfg["audio_codec"],
                              "-b:a", vcfg["audio_bitrate"], "-ar", vcfg["audio_rate"], "-movflags", "+faststart", out_mp4),
                           capture_output=True, creationflags=NOWIN)
        if r.returncode:
            raise RenderError(f"최종 합치기 실패(ffmpeg {r.returncode}): {r.stderr.decode('utf-8', 'replace')[-400:]}")
    return {"mix_peaks": peaks, "frames": total, "quality": {k: q.get(k) for k in ("quality_profile", "crf", "preset", "profile", "level", "maxrate",
                                                                                  "bufsize", "gop", "photo_resample", "sws_flags", "test_preset", "bitrate")}}


# ───────────────────────── 썸네일(REMASTER designs.covers와 같은 구성)
def _media_image(m: dict, at: float | None = None) -> Image.Image:
    if m["kind"] == "video":
        sec = at if at is not None else max(0.0, float(m.get("duration") or 0) / 3)
        r = subprocess.run(ff("-ss", f"{sec:.3f}", "-i", m["path"], "-frames:v", 1, "-f", "image2pipe", "-vcodec", "png", "-"),
                           capture_output=True, creationflags=NOWIN)
        if r.returncode or not r.stdout:
            raise RenderError(f"영상 {m['name']}에서 썸네일용 장면을 꺼내지 못했습니다.")
        import io
        return Image.open(io.BytesIO(r.stdout)).convert("RGB")
    return still(m["path"])


def render_thumb(t: dict, tl: dict, dest: Path) -> None:
    st = S()
    th = st["thumbnails"]
    W, H = st["video"]["canvas"]
    c = colors()
    cream, brown = c["cream"], c["brown"]
    media = tl["media"]
    pic = _media_image(media[t["media_id"]])
    mode = t["mode"]
    fy = t["focus_y"]
    im = Image.new("RGB", (W, H), brown if mode == "brown" else cream)
    light = mode in ("paper", "postcard", "duo")
    if mode == "bleed":
        im = crop(pic, (W, H), (.5, fy), 1.04)
        shadow = Image.new("RGBA", (W, H))
        sd = ImageDraw.Draw(shadow)
        for y in range(1000):
            sd.line((0, y, W, y), fill=(38, 24, 16, round(204 * (1 - y / 1000) ** .65)))
        im.paste(shadow, (0, 0), shadow)
    elif mode == "postcard":
        im.paste(crop(pic, (950, 940), (.5, fy), 1), (65, 650))
    elif mode == "duo":
        im.paste(crop(pic, (W, 680), (.5, fy), 1), (0, 680))
        im.paste(crop(_media_image(media[t["second_media_id"]]), (W, 560), (.5, .4), 1), (0, 1360))
    else:
        im.paste(crop(pic, (W, 1240), (.5, fy), 1), (0, 680))
    d = ImageDraw.Draw(im)
    fg = brown if light else cream
    label(d, th["brand_xy"], "ARAE TOON", "title", th["brand_px"], fg)
    label(d, th["line1_xy"], t["line1"], "title", th["line1_px"], fg)
    label(d, th["line2_xy"], t["line2"], "title", th["line2_px"], fg)
    if t.get("actor"):
        actor(im, t["actor"]["asset_key"], t["actor"]["width"], (t["actor"]["x"], th["actor_y"]), th["actor_t"])
    d = ImageDraw.Draw(im)
    hook = tl["hook"]
    lab = f"{hook['store']}  ·  {hook['region']}" if hook.get("region") else hook["store"]
    label(d, th["label_xy"], lab, "sub", th["label_px"], brown, cream)
    dest.parent.mkdir(parents=True, exist_ok=True)
    im.save(dest, quality=94, subsampling=0)


def sheet(paths: list[Path], labels: list[str], out: Path, cols: int = 3, w: int = 240, h: int = 427) -> None:
    cream, brown = colors()["cream"], colors()["brown"]
    rows = math.ceil(len(paths) / cols)
    im = Image.new("RGB", (cols * (w + 20) + 20, rows * (h + 55) + 20), cream)
    d = ImageDraw.Draw(im)
    for i, (p, cap) in enumerate(zip(paths, labels)):
        x = 20 + (i % cols) * (w + 20)
        y = 15 + (i // cols) * (h + 55)
        with Image.open(p) as fr:
            im.paste(fr.convert("RGB").resize((w, h), Image.Resampling.LANCZOS), (x, y))
        label(d, (x, y + h + 6), cap, "sub", 23, brown, maxwidth=w)
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out, quality=93)
