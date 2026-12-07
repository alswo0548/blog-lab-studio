"""v0.9.0 새 카테고리 폴더 만들기(05 숙소 리뷰·06 제품 리뷰·07 일상 …) — 제작 기준(스펙) 방식 전용.

- 기존 4개 카테고리(categories/restaurant 등)는 건드리지 않는다. 이미 있는 폴더는 덮어쓰지 않는다(--force 도 category.json 만 갱신 안 함).
- questions.json 은 스펙 질문지(app/production/questions/<스펙>.json) 사본(기준 화면·카테고리 API 용). 작업은 for_job 으로 스펙 질문지를 직접 쓴다.
- prompt.txt·example.txt 는 ‘이 카테고리는 스펙 팩을 쓴다’는 안내만(기존 방식 원고 기준 없음 — engine: spec_only).
- 썸네일 예시는 spec_assets/(Git 제외, references/ 와 같은 정책)에서 읽는다.

사용: .venv\\Scripts\\python.exe tools\\make_spec_categories.py [카테고리…]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.production import registry  # noqa: E402

CATS = ROOT / "categories"
PICK = "🎧 오늘의 아래 PICK"

DEFS = {
    "stay_review": {
        "name": "숙소 리뷰", "order": 5, "icon": "🏠", "color": "#8c6f52",
        "description": "숙소 후기 · 외관/객실 사선 썸네일",
        "title_format": "[지역 숙소] 숙소명 – 실제 경험",
        "thumb": ("ARAE_STAY_05_승인_썸네일.webp", [("top", "상단 (숙소 외관)"), ("bottom", "하단 (객실)")],
                  [("one_line", "크림 띠 한줄 문구", "실제 경험에서", 18), ("name", "숙소명", "", 16), ("address", "주소(짧게)", "", 24)]),
    },
    "product_review": {
        "name": "제품 리뷰", "order": 6, "icon": "📦", "color": "#c75123",
        "description": "제품 사용 후기 · 제품 사진 한 장 썸네일",
        "title_format": "[제품 리뷰] 브랜드 제품명 – 실제 사용 경험",
        "thumb": ("ARAE_PRODUCT_06_승인_썸네일.webp", [("photo", "제품 사진")],
                  [("reason", "사용 이유(크림 띠)", "실제 답변만", 18), ("brand", "브랜드명", "", 12), ("product", "제품명", "", 14),
                   ("subtitle", "부제", "미사용이면 개봉/첫인상", 16)]),
    },
    "daily": {
        "name": "일상", "order": 7, "icon": "📔", "color": "#b64639",
        "description": "일상 기록 · 손글씨 스케치북 썸네일",
        "title_format": "실제 하루를 담은 제목(키워드 포함)",
        "thumb": ("승인_썸네일_B.png", [("photo", "썸네일 사진")],
                  [("date", "날짜", "YYYY. MM. DD.", 13), ("title", "제목", "한 줄", 14), ("subtitle", "부제", "한 줄", 18)]),
    },
    # 08~10: 정형 질문지 없음(자유 입력). 썸네일은 기존 연재 실제 원본(전달 ZIP S10·O5, 09 는 기존 Work 주간 결과 사본)을 확정 예시로.
    "ai_study": {
        "name": "AI·개발 공부일지", "order": 8, "icon": "💻", "color": "#2f8f5b",
        "description": "학습 자료 기반 기술 연재 · 터미널 썸네일",
        "title_format": "AI·개발 공부일지｜메인 키워드, 핵심 질문",
        "ref_sub": "S10", "example": "00.png",
        "thumb": ([], [("series", "상단 시리즈명", "AI·개발 공부일지(고정)", 10), ("code", "가운데 실제 핵심 코드", "자료에 있는 코드 한 줄", 30),
                       ("topic", "하단 주제", "", 14), ("subtitle", "하단 부제", "", 16)]),
    },
    "ai_info": {
        "name": "AI 관련정보", "order": 9, "icon": "📰", "color": "#1f2f5a",
        "description": "주간 AI 뉴스 · 토요일 09:00(한국 시간)부터 이번 주차 제작",
        "title_format": "YYYY년 MM월 N주차 AI 뉴스｜핵심 소식",
        "ref_sub": "주간_썸네일", "example": "2026-11-28_썸네일.png",
        "thumb": ([], [("week", "주차", "YYYY년 MM월 N주차(앱이 정함)", 14), ("fixed", "고정 문구", "AI 관련 정보", 8)]),
    },
    "dev_log": {
        "name": "프로젝트 개발기록", "order": 10, "icon": "🛠️", "color": "#1d4fa0",
        "description": "프로젝트 개발 과정 연재 · 고정 썸네일 + 회차 부제",
        "title_format": "프로젝트명 개발기록｜메인 키워드, 핵심 질문",
        "ref_sub": "O5", "example": "00.png",
        "thumb": ([], [("project", "고정 제목(프로젝트명)", "기존 연재 그대로", 8), ("subtitle", "회차 부제", "좌하단 반투명 상자", 16)]),
    },
}


def make(cid: str) -> str:
    spec = registry.current(cid)
    if not spec:
        raise SystemExit(f"{cid}: 스펙이 없습니다.")
    d = CATS / cid
    if (d / "category.json").exists():
        return f"{cid}: 이미 있음(건드리지 않음)"
    q = spec.questions()
    if not q:
        raise SystemExit(f"{cid}: 스펙 질문지가 없습니다(tools/build_spec_questions.py 먼저).")
    df = DEFS[cid]
    if "example" in df:  # 08~10: 예시 위치가 하위 폴더
        ex, (slots, fields) = df["example"], df["thumb"]
        rdir = f"spec_assets/{cid}/{spec.version}/04_reference/{df['ref_sub']}"
    else:
        ex, slots, fields = df["thumb"]
        rdir = f"spec_assets/{cid}/{spec.version}/04_reference"
    if not (ROOT / rdir / ex).exists():
        print(f"  ! {cid}: 썸네일 확정 예시가 없습니다({rdir}/{ex}) — 제작 자료에서 빠집니다")
    cat = {
        "name": df["name"], "order": df["order"], "icon": df["icon"], "color": df["color"], "description": df["description"],
        "references": {"dir": rdir, "thumbnail_example": ex},
        "title_format": df["title_format"], "multi_part": False,
        "engine": "spec_only",
        "review": {"greeting_lines": 2, "pick_heading": PICK, "bottom_tags_last": True, "require_bold": False,
                   "max_line_chars": None, "media_markers": ["사진", "GIF", "영상"]},
        "thumbnail": {"template": cid, "slots": [{"key": k, "label": lb} for k, lb in slots],
                      "fields": [{"key": k, "label": lb, "hint": h, "max": m} for k, lb, h, m in fields]},
        "id": cid, "status": "active",
        **({"weekly": True} if cid == "ai_info" else {}),  # 09: 홈 카드 → 주간 주차 게이트(토요일 09:00 KST)
        "files": {"questions": "questions.json", "prompt": "prompt.txt", "example": "example.txt"},
    }
    note = (f"이 카테고리({df['name']})는 v0.9.0 제작 기준 스펙 팩(app/production/specs/{cid}/{spec.version}/)으로 만듭니다.\n"
            "이 파일은 쓰지 않습니다(기존 방식 원고 기준 없음 — 제작 자료는 스펙 팩의 제작 프롬프트·명세·예시를 씁니다).\n")
    d.mkdir(parents=True)
    (d / "category.json").write_text(json.dumps(cat, ensure_ascii=False, indent=2), encoding="utf-8")
    (d / "questions.json").write_text(json.dumps(q, ensure_ascii=False, indent=1), encoding="utf-8")
    (d / "prompt.txt").write_text(note, encoding="utf-8")
    (d / "example.txt").write_text(note, encoding="utf-8")
    return f"{cid}: 만들었습니다({spec.spec_id})"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    for cid in sys.argv[1:] or list(DEFS):
        print(make(cid))


if __name__ == "__main__":
    main()
