"""references/ 원본(수정 금지)을 읽어 categories/<id>/ 작업용 제작 기준을 생성한다.

생성물
- questions.json : Excel 질문지의 실제 시트·섹션·질문·필수/선택·드롭다운·장면표를 그대로 옮긴 폼 스키마.
                   각 입력은 원본 셀 주소(시트!셀)를 키로 가져 Excel 가져오기/내보내기에 그대로 쓰인다.
- prompt.txt / example.txt : 카테고리 프롬프트·예시 원고의 작업 사본 (앱의 '제작 기준'에서 수정·버전관리)

이미 categories/<id>/ 가 있으면 덮어쓰지 않는다(--force 로 재생성). category.json 은 손으로 관리한다.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.excel_schema import parse_workbook  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "references"
CAT = ROOT / "categories"

SOURCES = {
    "domestic_travel": {
        "dir": "001_국내여행",
        "xlsx": "04_BLOG_LAB_국내여행_질의응답.xlsx",
        "prompt": "BLOG_LAB_국내해외_여행_최종프롬프트.txt",
        "example": "여행 블로그글 예시.txt",
    },
    "overseas_travel": {
        "dir": "002_해외여행",
        "xlsx": "BLOG_LAB_해외여행_질의응답.xlsx",
        "prompt": "BLOG_LAB_해외여행_최종프롬프트.txt",
        "example": "여행 블로그글 예시.txt",
    },
    "restaurant": {
        "dir": "003_맛집",
        "xlsx": "BLOG_LAB_맛집_공용_질의응답.xlsx",
        "prompt": "BLOG_LAB_맛집_최종프롬프트.txt",
        "example": "맛집 블로그글 예시.txt",
    },
    "climbing": {
        "dir": "004_클라이밍",
        "xlsx": "BLOG_LAB_클라이밍_질의응답.xlsx",
        "prompt": "BLOG_LAB_클라이밍_프롬프트.txt",
        "example": "클라이밍 블로그글 예시.txt",
    },
}


def build(cid, force=False):
    src = SOURCES[cid]
    d = REF / src["dir"]
    out = CAT / cid
    out.mkdir(parents=True, exist_ok=True)
    schema = parse_workbook(d / src["xlsx"])
    schema["source_xlsx"] = f"references/{src['dir']}/{src['xlsx']}"
    sheets = schema["sheets"]
    qpath = out / "questions.json"
    if force or not qpath.exists():
        qpath.write_text(json.dumps(schema, ensure_ascii=False, indent=1), encoding="utf-8")
    for key, name in (("prompt", "prompt.txt"), ("example", "example.txt")):
        p = out / name
        if force or not p.exists():
            shutil.copyfile(d / src[key], p)
    nq = sum(1 for s in sheets for b in s["blocks"] if b["type"] == "question")
    nt = sum(1 for s in sheets for b in s["blocks"] if b["type"] == "table")
    print(f"{cid}: sheets={len(sheets)} questions={nq} tables={nt}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    force = "--force" in sys.argv
    for cid in SOURCES:
        build(cid, force)
