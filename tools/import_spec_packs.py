"""v0.9.0 전달 ZIP(압축 해제본 delivery/extracted/)에서 앱 제작 스펙 팩을 만든다.

- 텍스트 기준 파일(fragments·shell·제작 프롬프트·명세·질문 스키마·예시 JSON·참조 출력)은
  app/production/specs/<카테고리>/<버전>/ 에 복사(Git 추적).
- 제작에 쓰는 새 질문지 XLSX(02_prompt/*.xlsx, 수십 KB)는 스펙 폴더에 함께 둔다(Git 추적 — 질문지 스키마 생성 원본).
- 그 밖의 이미지·이전 질문지 같은 바이너리 참고 자료는 spec_assets/<카테고리>/<버전>/ 에 복사(Git 제외 — references/와 같은 정책).
- 원본 ZIP·압축 해제본은 읽기만 한다. 이미 있는 스펙 버전 폴더는 덮어쓰지 않는다(--force 없이는 멈춤).
- 각 스펙 폴더에 manifest.json(원본 ZIP 이름·SHA-256, 파일별 SHA-256·원본 상대 경로)을 남긴다.

사용: .venv\\Scripts\\python.exe tools\\import_spec_packs.py [--force]
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "delivery" / "extracted"
ZIPS = ROOT / "delivery" / "zips"
SPECS = ROOT / "app" / "production" / "specs"
ASSETS = ROOT / "spec_assets"
TEXT_EXT = {".json", ".html", ".txt", ".md", ".js", ".svg"}
SKIP_NAMES = {"render.py", "render_thumbnail.py", "test_reference.py", "test_daily.py", "test_reuse.py", "weekly_gate.py"}
REF_CODE = {"render.py", "render_thumbnail.py", "weekly_gate.py"}  # 참조 코드는 실행하지 않고 원문만 reference/ 에 보관(포팅 대조용)

# (카테고리 ID, 버전, ZIP 이름(확장자 제외), ZIP 내부 기준 폴더)
PACKS = [
    ("restaurant", "1.3", "ARAE_FOOD_01_v1.3_Claude_전달용", ""),
    ("domestic_travel", "1.1", "ARAE_DOMESTIC_TRAVEL_02_v1.1_Claude_전달용", ""),
    ("overseas_travel", "1.1", "ARAE_OVERSEAS_TRAVEL_03_v1.1_Claude_전달용", ""),
    ("climbing", "1.0", "ARAE_CLIMBING_04_v1.0_Claude_전달용", ""),
    ("stay_review", "1.0", "ARAE_STAY_05_v1.0_Claude_전달용", ""),
    ("product_review", "1.0", "ARAE_PRODUCT_06_v1.0_Claude_전달용", "ARAE_PRODUCT_06_v1.0"),
    ("daily", "1.0", "ARAE_DAILY_07_v1.0_Claude_전달용", "ARAE_DAILY_07_v1.0"),
    ("ai_study", "1.0", "ARAE_STUDY_08_v1.0_Claude_전달용", ""),
    ("ai_info", "1.0", "ARAE_AI_NEWS_09_v1.0_Claude_전달용", ""),
    ("dev_log", "1.0", "ARAE_PROJECT_10_v1.0_Claude_전달용", ""),
    ("reuse", "1.0", "ARAE_CONTENT_REUSE_v1.0_Claude_전달용", ""),
]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build(cid: str, ver: str, zname: str, inner: str, force: bool) -> dict:
    base = SRC / zname / inner if inner else SRC / zname
    if not base.is_dir():
        raise SystemExit(f"압축 해제본이 없습니다: {base}")
    out, aout = SPECS / cid / ver, ASSETS / cid / ver
    if out.exists() and not force:
        raise SystemExit(f"이미 있습니다(덮어쓰지 않음): {out}")
    if force:
        shutil.rmtree(out, ignore_errors=True)
        shutil.rmtree(aout, ignore_errors=True)
    files = []
    for p in sorted(base.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(base)
        if p.name in SKIP_NAMES and p.name not in REF_CODE:
            continue
        if p.name in REF_CODE:
            dst = out / "reference" / (p.name + ".txt")  # 실행 파일이 아닌 원문 보관
            kind = "reference_code"
        elif p.suffix.lower() in TEXT_EXT:
            dst = out / rel
            kind = "text"
        elif p.suffix.lower() == ".xlsx" and rel.parts[0] == "02_prompt":
            dst = out / rel
            kind = "template"
        else:
            dst = aout / rel
            kind = "asset"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dst)
        files.append({"source": rel.as_posix(), "path": dst.relative_to(out if kind != "asset" else aout).as_posix(),
                      "kind": kind, "sha256": sha(p), "bytes": p.stat().st_size})
    z = ZIPS / f"{zname}.zip"
    man = {"category": cid, "version": ver, "zip": z.name, "zip_sha256": sha(z) if z.exists() else None,
           "inner": inner, "files": files}
    (out / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"category": cid, "version": ver, "text": sum(f["kind"] != "asset" for f in files), "assets": sum(f["kind"] == "asset" for f in files)}


def main() -> None:
    force = "--force" in sys.argv
    for cid, ver, zname, inner in PACKS:
        print(json.dumps(build(cid, ver, zname, inner, force), ensure_ascii=False))


if __name__ == "__main__":
    main()
