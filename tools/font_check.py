"""v0.9.0 썸네일 고정 글꼴 확인·승인 도구(사용자가 직접 실행).

    .venv\\Scripts\\python.exe tools\\font_check.py                 상태만 보기(바꾸는 것 없음)
    .venv\\Scripts\\python.exe tools\\font_check.py --approve daily  해시가 스펙과 다른 07 일상 글꼴을 ‘대조 확인 후 승인’으로 기록
    .venv\\Scripts\\python.exe tools\\font_check.py --require nanum_pen pretendard
        v0.9.5 보완(운영 적용 확인): 지정한 세트의 글꼴 해시와 함께 옮길 라이선스·출처 문서(license_files)까지 확인,
        하나라도 없거나 다르면 끝 코드 1(바꾸는 것 없음)
    .venv\\Scripts\\python.exe tools\\font_check.py --fonts-dir <다른 폴더\\fonts> --require nanum_pen
        다른 폴더(예: 복사해 둔 사본)의 글꼴을 같은 기준으로 확인(승인 기록 approved.json 은 쓰지 않음 — 해시가 정해진 세트만 판단)

- 글꼴 파일은 fonts/<세트>/ 에 둔다(Git 제외). 이 도구는 내려받지도 복사하지도 않는다
  (운영 적용 절차: docs/v0.9.5/02_운영적용_글꼴_배포_절차.md).
- --approve 는 지금 폴더에 있는 파일의 SHA-256 을 fonts/approved.json 에 적는다. 승인 시안과의 비교 결과를 확인한 뒤에만 실행한다.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.production import fonts  # noqa: E402


def check(fonts_dir: Path | None = None, require: list[str] | None = None) -> tuple[int, list[str]]:
    """(끝 코드, 출력 줄). require 세트의 글꼴(해시)·라이선스 문서가 모두 있으면 0, 아니면 1. require 가 없으면 늘 0(보기만)."""
    base = Path(fonts_dir).resolve() if fonts_dir else None
    lines, problems = [], []
    for sid, fs in fonts.FONT_SETS.items():
        st = fonts.status(sid, base)
        lines.append(f"[{sid}] {fs['label']} — {'사용 가능' if st['ok'] else '사용 불가'}")
        lines.append(f"  배포처: {fs['source']} · 라이선스: {fs['license']} · 폴더: {st['dir']}")
        for f in st["files"]:
            lines.append(f"  - {f['name']}: {f['state']} {f.get('sha256', '')}")
        docs = fs.get("license_files", [])
        missing = [n for n in docs if not (Path(st["dir"]) / n).is_file()]
        for n in docs:
            lines.append(f"  - {n}: {'missing' if n in missing else 'ok'} (라이선스·출처 문서)")
        if sid in (require or []):
            if not st["ok"]:
                problems.append(f"{sid} 글꼴 " + ", ".join(f"{f['name']}({f['state']})" for f in st["files"] if f["state"] != "ok"))
            if missing:
                problems.append(f"{sid} 문서 없음 " + ", ".join(missing))
    if require:
        problems += [f"{s}: 알 수 없는 글꼴 세트" for s in require if s not in fonts.FONT_SETS]
        lines.append("확인 결과: " + ("필수 글꼴·라이선스 모두 있음 — " + ", ".join(require) if not problems
                                       else "누락·불일치 — " + " / ".join(problems)))
    return (1 if problems else 0), lines


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--approve", choices=sorted(fonts.FONT_SETS))
    ap.add_argument("--require", nargs="+", metavar="SET", help="반드시 있어야 하는 세트(없거나 다르면 끝 코드 1)")
    ap.add_argument("--fonts-dir", type=Path, help="확인할 fonts 폴더(기본: 이 프로젝트 fonts/)")
    a = ap.parse_args()
    if a.approve and a.fonts_dir:
        ap.error("--approve 는 이 프로젝트 fonts/ 에만 씁니다(--fonts-dir 와 함께 쓰지 않음).")
    code, lines = check(a.fonts_dir, a.require)
    print("\n".join(lines))
    if a.approve:
        r = fonts.approve(a.approve)
        print(f"승인 기록: {a.approve} {len(r['approved'])}개" if r["approved"] else f"{a.approve}: 이미 사용 가능 — 기록할 것 없음")
    return code


if __name__ == "__main__":
    sys.exit(main())
