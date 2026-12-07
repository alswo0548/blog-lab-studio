"""여행 쇼츠 렌더러 — 담양 v5 render_trip.py의 연출을 같은 수치로 옮기고 실제 영상 장면을 더했다.

- 도입: 하이라이트(실제 영상이면 영상이 재생되는 상태, 사진이면 1→1.035 줌) 위에 ARAE TOON·정보형 제목·후킹 라벨·DAY.
  85프레임부터 15프레임 동안 제목이 위로 빠지며 코스가 그려지고 DAY가 왼쪽 위로 옮겨 간다(검은 화면·별도 카드 없음).
- 본편: 장면마다 사진(1→1.042 줌, 초점 위치) 또는 실제 영상 구간(시작~끝, 원본 소리 없음). 상단 코스는 장소가 바뀔 때만
  화살표가 이동·착지하고, 같은 장소의 다음 컷에서는 그대로 있다. 하단 캐릭터+말풍선은 left·center·right·높이.
- 엔딩: 하이라이트로 돌아와(사진은 줌 역방향, 영상은 하이라이트 직전 구간 또는 거꾸로 재생) 마지막 6프레임에 도입 제목이
  다시 나타나 첫 프레임과 이어진다(루프).
- 소리: 효과음만(도입 info · 엔딩 happy, 담양 v5 값). BGM·TTS·내레이션·원본 영상 소리 없음.
- 인코딩: 맛집 고화질 기준(hq-v1: H.264 High·CRF 16·slow·BT.709·yuv420p·faststart)으로 한 번만.
AI는 이 코드를 만들거나 고치지 않는다 — 검증된 일차 계획(plan) 데이터만 읽는다.
"""
from __future__ import annotations

import math
import subprocess
import tempfile
import threading
from array import array
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from ... import araetoon
from .. import assets
from ..render import (Cancelled, RenderError, add_into, draw_balloon, encode_args, ff, font, quality, readpcm,
                      write_pcm, NOWIN)
from . import STANDARD_ID
from .route import T, TS, C, day_label, ease, route

SIZE = (1080, 1920)


def ramp(x: float) -> float:
    return max(0.0, min(1.0, x))


def F() -> dict:
    return T()["frames"]


# ───────────────────────── 미디어
@lru_cache(6)
def _photo_bg(path: str, focus: float) -> Image.Image:
    pad = tuple(T()["zoom"]["background_pad"])
    with Image.open(path) as original:
        im = ImageOps.exif_transpose(original).convert("RGB")
    return ImageOps.fit(im, pad, method=Image.Resampling.LANCZOS, centering=(focus, .5))


def photo_shot(path: str, focus: float, zoom: float) -> Image.Image:
    im = _photo_bg(path, round(float(focus), 4))
    w, h = im.size
    dx, dy = (w - w / zoom) / 2, (h - h / zoom) / 2
    return im.resize(SIZE, Image.Resampling.BILINEAR, box=(dx, dy, w - dx, h - dy)).convert("RGBA")


def _raw(path: str, start: float, n: int, fx: float, cancel):
    vf = (f"fps=30,scale={SIZE[0]}:{SIZE[1]}:force_original_aspect_ratio=increase:flags=lanczos,"
          f"crop={SIZE[0]}:{SIZE[1]}:(iw-{SIZE[0]})*{fx}:(ih-{SIZE[1]})/2,format=rgb24")
    cmd = ff("-ss", f"{max(0.0, start):.3f}", "-i", path, "-t", f"{n / 30 + 0.2:.3f}", "-an", "-vf", vf,
             "-frames:v", str(n), "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1")
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NOWIN)
    size = SIZE[0] * SIZE[1] * 3
    got = 0
    try:
        while got < n:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            buf = p.stdout.read(size)
            if len(buf) < size:
                break
            got += 1
            yield buf
    finally:
        p.stdout.close()
        p.kill() if p.poll() is None else None
        p.wait()


def video_frames(path: str, start: float, n: int, focus: float, cancel: threading.Event | None = None, reverse: bool = False):
    """실제 영상 [start, start+n/30) → 1080×1920 RGBA 프레임 n장(화면 채우기 + 초점 위치 크롭, 회전 메타 반영, 소리 없음).
    영상이 짧아 프레임이 모자라면 마지막 프레임을 유지한다(계획 검증에서 미리 막지만 안전장치).
    reverse: 거꾸로(루프 엔딩용) — 프레임을 임시 파일에 쓰고 뒤에서부터 읽는다(메모리에 모두 올리지 않음)."""
    fx = max(0.0, min(1.0, float(focus)))
    size = SIZE[0] * SIZE[1] * 3
    if not reverse:
        last, got = None, 0
        for buf in _raw(path, start, n, fx, cancel):
            last, got = buf, got + 1
            yield Image.frombytes("RGB", SIZE, buf).convert("RGBA")
        if not got:
            raise RenderError(f"영상 구간을 읽지 못했습니다(손상·형식 문제 가능): {Path(path).name} {start:.2f}s")
        for _ in range(n - got):
            yield Image.frombytes("RGB", SIZE, last).convert("RGBA")
        return
    with tempfile.TemporaryFile() as tf:
        got = 0
        for buf in _raw(path, start, n, fx, cancel):
            tf.write(buf)
            got += 1
        if not got:
            raise RenderError(f"영상 구간을 읽지 못했습니다(손상·형식 문제 가능): {Path(path).name} {start:.2f}s")
        tf.seek((got - 1) * size)
        first_of_rev = tf.read(size)
        for _ in range(n - got):  # 모자라면 마지막 프레임부터 유지
            yield Image.frombytes("RGB", SIZE, first_of_rev).convert("RGBA")
        for i in range(got - 1, -1, -1):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            tf.seek(i * size)
            yield Image.frombytes("RGB", SIZE, tf.read(size)).convert("RGBA")


def media_frame(m: dict, at: float, focus: float) -> Image.Image:
    """커버·미리보기용 한 장(영상은 at초 프레임)."""
    if m["kind"] == "video":
        return next(video_frames(m["path"], at, 1, focus))
    return photo_shot(m["path"], focus, 1.0)


# ───────────────────────── 겹침 레이어
@lru_cache(24)
def actor_image(key: str) -> Image.Image:
    box = tuple(T()["speaker"]["actor_box"])
    with Image.open(araetoon.file(key)) as im:
        img = im.convert("RGBA")
    bb = img.getbbox()
    if bb:
        img = img.crop(bb)
    img.thumbnail(box, Image.Resampling.LANCZOS)
    return img


def _line_w(line: str) -> float:
    dl = TS()["layout"]["dialogue"]
    f = font("dialogue", dl["px"])
    return sum(f.getlength(ch) for ch in line) + dl["tracking_px"] * max(0, len(line) - 1)


@lru_cache(48)
def speaker(actor: str | None, lines: tuple, side: str) -> Image.Image:
    sp = T()["speaker"]
    overlay = Image.new("RGBA", (SIZE[0], sp["overlay_h"]))
    width = max(_line_w(line) for line in lines)
    half = width / 2 + 62
    cx = max(half + sp["x_min"], min(sp["centers"][side], sp["x_max"] - half))
    direction = 1 if side == "right" else -1
    draw_balloon(overlay, list(lines), (cx, sp["balloon_y"]), direction)
    if actor:
        img = actor_image(actor)
        ax = round(cx + direction * (half * .52) - img.width / 2)
        overlay.alpha_composite(img, (max(sp["actor_x_min"], min(sp["actor_x_max"] - img.width, ax)), sp["actor_y"]))
    return overlay


def composite(scene: Image.Image, layer: Image.Image, xy, opacity: float) -> None:
    if opacity <= 0:
        return
    if opacity < 1:
        layer = layer.copy()
        layer.putalpha(layer.getchannel("A").point(lambda v: int(v * opacity)))
    scene.alpha_composite(layer, (int(xy[0]), int(xy[1])))


def speak(scene, actor, lines, t, duration, side, y):
    if not lines:
        return
    fade = F()["dialogue_fade"]
    a = min(ease(t / fade), ease((duration - 1 - t) / fade))
    delta = round((1 - a) * 24 + 3 * math.sin(t * .12))
    slide = round((1 - a) * T()["speaker"]["slide"][side])
    composite(scene, speaker(actor, tuple(lines), side), (slide, y + delta), a)


def _fit_px(text: str, role: str, px: int, max_w: int) -> int:
    while px > 20 and font(role, px).getlength(text) > max_w:
        px -= 1
    return px


@lru_cache(8)
def title_layer(title: str, hook: str) -> Image.Image:
    tt, c = T()["title"], C()
    layer = Image.new("RGBA", SIZE)
    d = ImageDraw.Draw(layer)
    y0, y1 = tt["band"]
    for y in range(y0, y1):
        a = round(tt["band_alpha"] * min(1, (y - y0) / 117, (y1 - y) / 130))
        d.line((0, y, SIZE[0], y), fill=(34, 23, 20, max(0, a)))
    left = tt["left"]
    d.text((left, tt["brand_y"]), "ARAE TOON", font=font("dialogue", tt["brand_px"]), anchor="lm", fill=c["cream"], stroke_width=1, stroke_fill=c["brown"])
    px = _fit_px(title, "title", tt["title_px"], tt["title_max_px"])
    d.text((left, tt["title_y"]), title, font=font("title", px), anchor="lm", fill=c["cream"], stroke_width=2, stroke_fill=c["brown"])
    if hook:
        hp = _fit_px(hook, "dialogue", tt["hook_px"], tt["title_max_px"] - 43)
        w = font("dialogue", hp).getlength(hook)
        hy0, hy1 = tt["hook_box_y"]
        d.rounded_rectangle((left, hy0, left + w + 43, hy1), radius=tt["hook_radius"], fill=c["cream"])
        d.text((left + 21, (hy0 + hy1) // 2), hook, anchor="lm", font=font("dialogue", hp), fill=c["brown"])
    return layer


def day_badge(scene: Image.Image, label: str, p: float, alpha: float = 1.0) -> None:
    b, c = T()["day_badge"], C()
    x = round(b["from"][0] + (b["to"][0] - b["from"][0]) * ease(p))
    y = round(b["from"][1] + (b["to"][1] - b["from"][1]) * ease(p))
    f = font("title", round(b["px_from"] + (b["px_to"] - b["px_from"]) * ease(p)))
    w = max(175, int(f.getlength(label)) + 12)
    dd = Image.new("RGBA", (w, 65))
    ImageDraw.Draw(dd).text((2, 33), label, font=f, anchor="lm", fill=c["cream"], stroke_width=2, stroke_fill=c["brown"])
    composite(scene, dd, (x - 2, y - 33), alpha)


# ───────────────────────── 계획 → 프레임
def labels_of(plan: dict) -> list[str]:
    return [p["short"] for p in plan["route"]]


def stop_of(plan: dict, place_id: str) -> int:
    for i, p in enumerate(plan["route"]):
        if p["id"] == place_id:
            return i
    raise RenderError(f"코스에 없는 장소의 장면입니다: {place_id}")


def total_frames(plan: dict) -> int:
    return F()["intro"] + sum(int(s["frames"]) for s in plan["scenes"]) + F()["ending"]


def _scene_frames(m: dict, s: dict, cancel):
    n = int(s["frames"])
    if m["kind"] == "video":
        yield from video_frames(m["path"], float(s.get("start") or 0), n, float(s.get("focus", .5)), cancel)
    else:
        zmax = T()["zoom"]["photo"]
        for t in range(n):
            yield photo_shot(m["path"], float(s.get("focus", .5)), 1 + zmax * ease(t / max(1, n - 1)))


def _intro_frames(m: dict, hl: dict, cancel):
    n = F()["intro"]
    if m["kind"] == "video":
        yield from video_frames(m["path"], float(hl.get("start") or 0), n, float(hl.get("focus", .5)), cancel)
    else:
        z = T()["zoom"]["intro"]
        for t in range(n):
            yield photo_shot(m["path"], float(hl.get("focus", .5)), 1 + z * ease(t / (n - 1)))


def _ending_frames(m: dict, hl: dict, cancel):
    """루프 이음매: 마지막 프레임이 도입 첫 프레임과 같은 화면이 되게."""
    n = F()["ending"]
    if m["kind"] == "video":
        start = float(hl.get("start") or 0)
        if start >= n / 30:  # 하이라이트 직전 구간이 이어서 재생되다 도입 첫 장면에서 끝남
            yield from video_frames(m["path"], start - n / 30, n, float(hl.get("focus", .5)), cancel)
        else:  # 앞 구간이 없으면 도입 구간을 거꾸로 — 마지막 프레임 = 도입 첫 프레임
            yield from video_frames(m["path"], start, n, float(hl.get("focus", .5)), cancel, reverse=True)
    else:
        z = T()["zoom"]["intro"]
        for t in range(n):
            yield photo_shot(m["path"], float(hl.get("focus", .5)), 1 + z * (1 - ease(t / (n - 1))))


def _audio(plan: dict, total: int, out: Path) -> dict:
    sx = TS()["sfx"]
    mix = array("d", [0.0]) * (total * 1600)
    used = []
    a = sx["intro"]
    add_into(mix, round(a["at_ms"] / 1000 * 48000), readpcm(assets.sfx_path(a["id"])), a["volume"])
    used.append({"id": a["id"], "at": a["at_ms"] / 1000})
    e = sx["ending"]
    at = (total - F()["ending"] - e["frames_before_end"]) / 30
    add_into(mix, round(at * 48000), readpcm(assets.sfx_path(e["id"])), e["volume"])
    used.append({"id": e["id"], "at": round(at, 3)})
    write_pcm(out, mix)
    return {"sfx": used, "bgm": False, "tts": False, "narration": False, "source_audio": False}


RENDER_REV = "bloglab-travel-render/1"


def _sig(path: str) -> list:
    st = Path(path).stat()
    return [str(Path(path).resolve()), st.st_size, st.st_mtime_ns]


def segments(plan: dict) -> list[dict]:
    """도입·장면마다·엔딩 조각 목록. key = 그 조각 화면을 정하는 모든 입력의 해시(원본 파일 크기·수정 시각 포함).
    입력이 같으면 화면도 같으므로 이전 렌더 조각을 다시 쓴다(부분 렌더). 효과음·소리는 조각과 별개로 매번 전체를 합친다."""
    import hashlib
    import json as _j
    media = plan["media"]
    label = plan.get("day_label") or day_label(plan["days"])
    labels = labels_of(plan)
    hl = plan["highlight"]
    hm = media[hl["media"]]
    std = assets._cached_sha(assets.STANDARD_DIR / f"{STANDARD_ID}.json")
    base = {"rev": RENDER_REV, "std": std, "q": {k: quality().get(k) for k in ("crf", "preset", "profile", "test_preset")},
            "label": label, "labels": labels}

    def key(d: dict) -> str:
        return hashlib.sha256(_j.dumps(base | d, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]
    head = {"title": plan["title"], "hook": plan.get("hook") or "", "hl": [_sig(hm["path"]), hl.get("start", 0), hl.get("focus", .5)]}
    out = [{"id": "intro", "n": F()["intro"], "key": key({"seg": "intro"} | head)}]
    last = -1
    for s in plan["scenes"]:
        m = media[s["media"]]
        stop = stop_of(plan, s["place"])
        sc = {k: s.get(k) for k in ("frames", "start", "focus", "actor", "lines", "side", "position_y", "dialogue_delay")}
        out.append({"id": s["id"], "n": int(s["frames"]), "stop": stop, "last": last,
                    "key": key({"seg": "scene", "s": sc, "m": _sig(m["path"]), "kind": m["kind"], "stop": stop, "last": last})})
        last = stop
    end = plan["ending"]
    out.append({"id": "ending", "n": F()["ending"],
                "key": key({"seg": "ending", "end": {k: end.get(k) for k in ("lines", "side", "actor", "position_y")}} | head)})
    return out


def render_video(plan: dict, out_mp4: Path, cancel: threading.Event | None = None, progress=None, cache_dir: Path | None = None) -> dict:
    """일차 계획 → MP4 1개. 조각(도입·장면·엔딩)마다 같은 인코딩 설정으로 따로 만들고 concat(copy)로 잇는다.
    cache_dir이 있으면 입력이 같은 조각은 다시 그리지 않고 그대로 쓴다(부분 렌더 — 바뀐 장면만 새로 인코딩).
    반환: 프레임 수·영상/사진 사용 시간·소리·인코딩 설정·조각 재사용 내역."""
    import shutil
    assets.set_active(STANDARD_ID)
    media = plan["media"]
    label = plan.get("day_label") or day_label(plan["days"])
    labels = labels_of(plan)
    total = total_frames(plan)
    title = title_layer(plan["title"], plan.get("hook") or "")
    fr = F()
    stable = [route(label, labels, i) for i in range(len(labels))]
    q = quality()
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    usage = {"video_frames": 0, "photo_frames": 0, "scenes": [], "segments": {"rendered": [], "reused": []}}
    hl = plan["highlight"]
    hm = media[hl["media"]]
    end = plan["ending"]
    segs = segments(plan)
    by_id = {s["id"]: s for s in plan["scenes"]}
    done = [0]

    def frames_of(seg: dict):
        if seg["id"] == "intro":
            for t, im in enumerate(_intro_frames(hm, hl, cancel)):
                p = ramp((t - fr["reveal_start"]) / fr["reveal_len"])
                if p:
                    composite(im, route(label, labels, 0, reveal=p, show_day=False), (0, 0), ease(p))
                composite(im, title, (0, -round(T()["title"].get("lift", fr["title_lift"]) * ease(p))), 1 - ease(p))
                day_badge(im, label, p)
                yield im
        elif seg["id"] == "ending":
            for t, im in enumerate(_ending_frames(hm, hl, cancel)):
                composite(im, stable[-1], (0, 0), ease((fr["ending"] - 1 - t) / T()["ending"]["fade_route_frames"]))
                speak(im, end.get("actor") or T()["ending"]["actor"], end["lines"], t, fr["ending"], end.get("side") or "right",
                      int(end.get("position_y") or T()["ending"]["position_y"]))
                k = T()["ending"]["reappear_frames"]
                re_ = ease((t - fr["ending"] + k + 1) / k)
                composite(im, title, (0, 0), re_)
                day_badge(im, label, 0, re_)
                yield im
        else:
            s = by_id[seg["id"]]
            m = media[s["media"]]
            stop, last, n = seg["stop"], seg["last"], seg["n"]
            delay = int(s.get("dialogue_delay") or 0)
            for t, im in enumerate(_scene_frames(m, s, cancel)):
                moving = last >= 0 and last != stop and t < fr["move_window"]
                ov = (route(label, labels, stop, travel=ramp(t / fr["travel_frames"]), arrival=ramp((t - fr["travel_frames"]) / fr["arrive_frames"]))
                      if moving else stable[stop])
                im.alpha_composite(ov)
                if t >= delay and s.get("lines"):
                    speak(im, s.get("actor"), s["lines"], t - delay, n - delay, s.get("side") or "left", int(s.get("position_y") or 1000))
                yield im

    def encode(seg: dict, dest: Path) -> None:
        tmp = dest.with_name(dest.stem + ".part.mp4")
        cmd = ff("-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{SIZE[0]}x{SIZE[1]}", "-framerate", "30", "-i", "pipe:0",
                 "-an", *encode_args(q), "-r", "30", str(tmp))
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NOWIN)
        n = 0
        try:
            for im in frames_of(seg):
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                proc.stdin.write(im.convert("RGB").tobytes())
                n += 1
                done[0] += 1
                if progress and done[0] % 15 == 0:
                    progress(done[0] / total)
            proc.stdin.close()
            err = proc.stderr.read().decode("utf-8", "replace")
            if proc.wait():
                raise RenderError("영상 인코딩 실패: " + err[-400:])
        except BaseException:
            try:
                proc.stdin.close()
            except OSError:
                pass
            proc.kill()
            proc.wait()
            tmp.unlink(missing_ok=True)
            raise
        if n != seg["n"]:
            tmp.unlink(missing_ok=True)
            raise RenderError(f"{seg['id']} 프레임 수가 계획과 다릅니다({n} ≠ {seg['n']}).")
        tmp.replace(dest)

    with tempfile.TemporaryDirectory(prefix="bloglab_travel_") as td:
        tdp = Path(td)
        wav = tdp / "mix.wav"
        sound = _audio(plan, total, wav)
        parts = []
        for i, seg in enumerate(segs):
            name = f"{i:02d}_{seg['id']}_{seg['key']}.mp4"
            cached = cache_dir / f"{seg['key']}.mp4" if cache_dir else None
            if cached is not None and cached.is_file() and cached.stat().st_size > 0:
                usage["segments"]["reused"].append(seg["id"])
                done[0] += seg["n"]
                parts.append(cached)
                continue
            dest = tdp / name
            encode(seg, dest)
            usage["segments"]["rendered"].append(seg["id"])
            if cache_dir is not None:
                cache_dir.mkdir(parents=True, exist_ok=True)
                tmpc = cache_dir / f"{seg['key']}.tmp"
                shutil.copy2(dest, tmpc)
                tmpc.replace(cache_dir / f"{seg['key']}.mp4")
            parts.append(dest)
        listing = tdp / "clips.txt"
        listing.write_text("\n".join("file '" + str(p).replace("\\", "/").replace("'", "'\\''") + "'" for p in parts), "utf-8")
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        tmp = out_mp4.with_suffix(".part.mp4")
        r = subprocess.run(ff("-y", "-f", "concat", "-safe", 0, "-i", listing, "-i", wav, "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                              "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-t", f"{total / 30:.6f}", "-movflags", "+faststart", tmp),
                           capture_output=True, creationflags=NOWIN)
        if r.returncode:
            tmp.unlink(missing_ok=True)
            raise RenderError(f"조각 합치기 실패(ffmpeg {r.returncode}): {r.stderr.decode('utf-8', 'replace')[-400:]}")
        tmp.replace(out_mp4)
    for seg in segs[1:-1]:
        s = by_id[seg["id"]]
        m = media[s["media"]]
        usage["video_frames" if m["kind"] == "video" else "photo_frames"] += seg["n"]
        usage["scenes"].append({"id": s["id"], "media": s["media"], "kind": m["kind"], "frames": seg["n"],
                                "start": s.get("start", 0) if m["kind"] == "video" else None, "place": s["place"]})
    usage["intro"] = {"media": hl["media"], "kind": hm["kind"], "start": hl.get("start", 0)}
    usage.update(frames=total, seconds=round(total / 30, 3), sound=sound,
                 quality={k: q.get(k) for k in ("quality_profile", "crf", "preset", "profile", "test_preset") if k in q})
    return usage


def render_covers(plan: dict, dest: Path) -> list[dict]:
    """일차별 썸네일 후보(기본 3개: recommended·B·C) — 1080×1920 JPG. 실제 대표 사진 또는 영상 프레임 + 제목·DAY."""
    assets.set_active(STANDARD_ID)
    dest.mkdir(parents=True, exist_ok=True)
    label = plan.get("day_label") or day_label(plan["days"])
    title = title_layer(plan["title"], plan.get("hook") or "")
    out = []
    for cv in plan["covers"]:
        m = plan["media"][cv["media"]]
        im = media_frame(m, float(cv.get("at") or 0), float(cv.get("focus", .5)))
        im.alpha_composite(title)
        day_badge(im, label, 0)
        p = dest / f"{cv['key']}.jpg"
        im.convert("RGB").save(p, quality=T()["covers"]["quality"], subsampling=0)
        out.append({"key": cv["key"], "file": p.name, "media": cv["media"]})
    return out
