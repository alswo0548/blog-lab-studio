"""MP4 → GIF (FFmpeg, 무료). 원본 영상은 그대로 두고 결과 GIF만 작업 폴더에 새로 만든다."""
from __future__ import annotations

import subprocess
from pathlib import Path

from .config import ffmpeg_path
from .media import safe_name


class GifError(ValueError):
    pass


def make_gif(src: Path, out_dir: Path, base_name: str, start: float, end: float, width: int, fps: int,
             colors: int = 128) -> Path:
    ff = ffmpeg_path()
    if not ff:
        raise GifError("FFmpeg를 찾을 수 없습니다. README의 FFmpeg 설치 안내를 확인하세요.")
    if not (0 <= start < end):
        raise GifError("구간이 올바르지 않습니다(시작 < 끝).")
    dur = end - start
    if dur > 30:
        raise GifError("GIF 구간은 30초 이하로 지정하세요.")
    width = max(160, min(int(width), 1280))
    fps = max(5, min(int(fps), 30))
    colors = max(32, min(int(colors), 256))
    out_dir.mkdir(parents=True, exist_ok=True)
    name = safe_name(f"{Path(base_name).stem}_{start:.1f}-{end:.1f}s_{width}px_{fps}fps.gif")
    out = out_dir / name
    vf = (f"fps={fps},scale={width}:-1:flags=lanczos,split[s0][s1];"
          f"[s0]palettegen=max_colors={colors}:stats_mode=diff[p];[s1][p]paletteuse=dither=bayer:bayer_scale=4")
    r = subprocess.run([ff, "-y", "-loglevel", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(src),
                        "-vf", vf, "-loop", "0", str(out)], capture_output=True, text=True, timeout=300,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0 or not out.exists():
        raise GifError("GIF 변환 실패: " + (r.stderr or "")[-400:])
    return out
