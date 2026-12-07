"""제작 기준(스펙) 작업의 앱 흐름 연결.

1. 작업 고정: 새 작업은 만들 때 카테고리의 현재 스펙(spec_id)을 jobs.extra.production 에 고정한다(pin).
   이미 있는 작업(고정 없음)은 기존 방식 그대로 — 과거 작업·게시물은 바뀌지 않는다.
2. 제작 자료: 스펙 작업이면 01(제작 기준)·04(예시)·05(결과 형식)를 스펙 팩 내용으로 쓴다(package.py 에서 호출).
3. 결과 변환(materialize): AI 가 결과/content_N편.json 을 쓰면 앱이
   - 스펙 검수(validate)를 통과한 것만
   - 결과/result.md(기존 형식, 회차 표식 포함)와 결과/본문_N편.html(승인 디자인 A 복사 화면)을 결정적으로 만든다.
   AI 가 result.md 를 직접 썼으면 덮어쓰지 않고 ‘확인 필요’로 남긴다. Codex 실행 중에는 만들지 않는다.
4. 보관: 가져온 원고의 구조화 원고는 최종 결과 폴더 구조화원고/<편>편_<원고해시>.json 에 보관 —
   원고를 직접 고치면(해시가 바뀌면) 승인 디자인 HTML 은 ‘원고 수정됨’으로 표시(임의로 다시 그리지 않음).
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

from . import registry
from .kit import SpecError
from .manuscript import to_manuscript

STATE_FILE = "production_state.json"  # 회차 폴더(결과/ 밖) — 결과 목록에 섞이지 않게
JSON_RE = re.compile(r"^content(?:_(\d+)편)?\.json$")
STORE_SUB = "구조화원고"
# v0.9.4: 검수·변환 규칙이 바뀌면(이 값을 올림) 같은 JSON 이라도 다시 검사한다 — 이전 규칙의 실패 결과를 계속 돌려주지 않게(복구 가능).
CHECKER_REV = "2026-12-05.1"
THUMB_KEYS = ("thumbnail_filename", "thumbnail")  # 패밀리별 썸네일 파일 이름 칸(숙소·제품·일상의 thumbnail 은 사진 선택·생성 이름)


def job_spec(job: dict) -> registry.Spec | None:
    from .. import db
    p = db.jload(job.get("extra") or "{}").get("production") or {}
    sid = p.get("spec_id")
    if not sid:
        return None
    return registry.get(sid)


def uses_music(job: dict) -> bool:
    """이 작업 원고에 추천곡(PICK)이 들어가는지. 기존 방식 작업은 항상 True(기존 동작 그대로), 09 주간 AI 뉴스 스펙은 False."""
    s = job_spec(job)
    return True if not s else bool(registry.review_overrides(s).get("require_pick", True))


def spec_default() -> bool:
    """새 작업 기본 제작 방식이 제작 기준(스펙)인지. 설정 production_spec(기본 켜짐).
    BLOGLAB_PRODUCTION_SPEC=0 은 기존 방식 회귀 테스트 전용(기존 테스트가 기존 result.md 흐름을 그대로 검증)."""
    import os
    from ..config import load_settings
    env = os.environ.get("BLOGLAB_PRODUCTION_SPEC")
    if env in ("0", "1"):
        return env == "1"
    return bool(load_settings().get("production_spec", True))


def pin(category_id: str, engine: str | None = None, spec_only: bool = False) -> dict | None:
    """새 작업 extra.production 값. engine: 'spec'|'legacy'(작업 만들 때 직접 고름) — 없으면 기본값.
    카테고리에 스펙이 없거나 기존 방식이면 None. spec_only(v0.9.0 새 카테고리 — 기존 방식 원고 기준이 없음)는 항상 고정."""
    s = registry.current(category_id)
    if not s:
        if spec_only:
            raise SpecError("이 카테고리의 제작 기준(스펙)을 찾을 수 없습니다.")
        return None
    if spec_only:
        if engine == "legacy":
            raise SpecError("이 카테고리는 제작 기준 방식(구조화 원고)만 지원합니다.")
    elif engine == "legacy" or (engine != "spec" and not spec_default()):
        return None
    return {"spec_id": s.spec_id, "pinned_at": time.strftime("%Y-%m-%d %H:%M:%S")}


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def manuscript_key(text: str) -> str:
    return hashlib.sha256((text or "").replace("\r\n", "\n").strip().encode("utf-8")).hexdigest()[:16]


# ───────────────────────── 제작 자료(START 작업지시·자료 01/04/05)

# v0.9.5 실사용 피드백: 본문 사진·문단 배치(전체 카테고리 공통)와 여행 코스 선별 기준. 승인 스펙 폴더(제작 프롬프트·예시 JSON)는 바꾸지 않고
# 결과 형식 지시에 덧붙인다(승인 디자인·문체·카테고리 특화 기준은 그대로 — 블록 배치와 코스 내용 선별만).
BODY_LAYOUT_COMMON = """## 본문 사진·문단 배치 (전체 카테고리 공통 — 예시 JSON 의 블록 구성보다 이 기준이 우선)
- 사진·GIF·영상 등 삽입 미디어는 **연속 최대 2개**까지만 둡니다(종류를 합쳐 3개 이상 연달아 두지 않음). 미디어 다음에는 그 미디어와 이어지는 문단이 옵니다.
- 한 장면·장소의 사진이 3장 이상이면 사진을 빼지 말고, 같은 소제목 아래에서 ‘사진 1~2개 + 문단’을 여러 번 반복합니다(사진 수를 줄여 맞추지 않음).
- 소제목당 문단 개수는 제한하지 않습니다. 같은 주제(같은 장소·같은 장면)는 소제목을 새로 만들지 않고 이어서 씁니다. 모든 소제목에 같은 문단·사진 개수를 맞추지 않습니다.
- 문단마다 바로 위 사진과 이어지는 실제 경험·정보·감상·에피소드를 충분히 씁니다. 질문지 답변·자료에 없는 경험은 만들지 않습니다.
- 문단마다 기존 기준 그대로: 모바일 기준 5~6줄 안팎(1~6줄), 핵심 내용 강조 한 곳. 사진 위치는 기존처럼 파일명으로 표시합니다."""

BODY_LAYOUT_HOW = {
    "experience": "- JSON 표기: 이야기 블록의 `media` 는 최대 2개. 같은 소제목 아래 다음 ‘사진 + 문단’은 바로 뒤에 `\"continue\": true` 블록으로 씁니다(heading 없이 media·lines·highlight 만). 첫 이야기 블록은 continue 를 쓰지 않습니다.",
    "travel": "- JSON 표기: 이야기 블록의 `media` 는 최대 2개. 같은 소제목 아래 다음 ‘사진 + 문단’은 바로 뒤에 `\"continue\": true` 블록으로 씁니다(heading 없이 media·lines·highlight 만). 일차마다 첫 이야기 블록은 continue 를 쓰지 않고, 마무리 표시(`is_closing`)는 마무리 소제목 블록에 둡니다.",
    "climbing": "- JSON 표기: 이야기 블록의 `media` 는 최대 2개. 같은 소제목 아래 다음 ‘사진 + 문단’은 바로 뒤에 `\"continue\": true` 블록으로 씁니다(heading·label·link 없이 kind·media·lines·highlight — kind 는 앞 소제목 블록과 같게). 첫 이야기 블록은 continue 를 쓰지 않습니다.",
    "card": "- JSON 표기: 이야기 블록 하나에 미디어 파일 1개(기존 구조). 같은 소제목 아래 다음 ‘사진 + 문단’은 바로 뒤에 `\"continue\": true` 블록으로 씁니다(heading·label 없이 file·kind·lines·highlight). 총평(section: review)은 총평 소제목 블록에 둡니다.",
    "product": "- JSON 표기: 이야기 블록 하나에 미디어 파일 1개(기존 구조). 같은 소제목 아래 다음 ‘사진 + 문단’은 바로 뒤에 `\"continue\": true` 블록으로 씁니다(heading·label 없이 file·kind·lines·highlight). 제품마다 첫 이야기 블록은 continue 를 쓰지 않습니다.",
    "daily": "- JSON 표기: 이야기 블록 하나에 미디어 1개(기존 구조). 소제목·레이블이 모두 빈 블록(`\"heading\": \"\", \"label\": \"\"`)이 앞 소제목 아래에 이어지는 ‘사진 + 문단’입니다(기존 표기 그대로).",
    "notes": "- JSON 표기: 섹션 하나에 미디어 1개(기존 구조). 같은 소제목 아래 다음 ‘사진 + 문단’은 바로 뒤에 `\"continue\": true` 섹션으로 씁니다(kind \"story\", heading·label 없이 media·lines·highlight).",
    "reuse": "- JSON 표기: 항목·마무리의 `media` 는 최대 2개(이 콘텐츠는 항목마다 블록 하나인 기존 구조를 유지합니다).",
}

TRAVEL_ROUTE_RULES = """## 여행 코스(아래의 한눈에 보기) 선별 기준 (국내·해외여행 공통)
- 독자가 여행 계획에 참고할 **관광지·맛집 중심**으로 간결하게 씁니다: 주요 관광지·맛집·카페·전통시장·체험시설·여행 목적지로서 의미 있는 장소.
- 코스에 넣지 않음: 출발·귀가 과정, 버스·기차·택시 등 단순 교통수단 이동, 숙소(체크인·체크아웃·도착·복귀·숙소 안 일상), 관광 목적이 아닌 단순 이동 동선, 의미 없는 중복 방문지.
- 실제로 방문한 장소만, 실제 방문 순서 그대로 씁니다. 장소 설명은 핵심 한 줄로 짧게.
- 코스에서 뺀 숙소·이동 과정·개인 에피소드도 실제 경험이나 유용한 정보라면 본문에는 기존처럼 씁니다.
- 코스의 제목·브랜드 문구·글꼴·크기·색·화살표·여백·정렬은 앱이 승인 디자인(여행 코스 A안) 그대로 그립니다 — 이 기준은 코스에 넣을 장소 선별만 정합니다."""


def body_rules(family: str | None, travel: bool = False) -> str:
    """결과 형식 지시에 덧붙일 v0.9.5 본문 배치(+ 여행 코스) 기준. family 없음 = 기존 방식(result.md) 원고."""
    out = [BODY_LAYOUT_COMMON]
    if family in BODY_LAYOUT_HOW:
        out.append(BODY_LAYOUT_HOW[family])
    elif family is None:
        out.append("- 원고 표기: 미디어 줄(`[사진: …]`·`[GIF: …]`·`[영상: …]`)은 연속 2줄까지. 같은 소제목 아래 다음 사진은 문단 뒤에 이어서 씁니다(소제목 없이).")
    if travel:
        out.append("\n" + TRAVEL_ROUTE_RULES)
    return "\n".join(out)


OUTPUT_RULES = """# 결과 형식 (BLOG LAB STUDIO 제작 기준 {spec_id})

이 작업은 **구조화 원고(JSON)** 로 결과를 냅니다. HTML·CSS·result.md 는 만들지 않습니다(앱이 승인 디자인 템플릿으로 만듭니다).

## 원고 파일: `{R}결과/content_1편.json`
- 여러 편이면 `content_2편.json` … 처럼 편마다 파일 하나. UTF-8 JSON 하나만(주석·코드 블록 표시 없이).
- 구조와 필드 이름은 `{R}자료/04_예시_구조화원고.json`(가상 예시)과 `{R}자료/01_제작기준_프롬프트.txt`의 입력·데이터 명세를 그대로 따릅니다.
- 예시는 **구조 참고용 가상 데이터**입니다. 장소·메뉴·문장·파일명·추천곡을 옮기지 마세요. 실제 원고는 반드시 `{demo_flag}`.
- 미디어 파일명은 `{R}자료/03_사진목록.md`의 파일명을 글자 그대로 씁니다(없는 파일 금지).
- 메인 키워드·제목 후보 5개(각각 키워드 포함·추천 이유)·도입부 키워드 정확히 1회·이야기 블록 키워드 1~2회·이야기 블록 1~6줄·강조 문구 정확히 한 곳 규칙을 지킵니다.
- 확인하지 못한 사실은 지어내지 말고 ‘미확인’으로 두고, 확인이 필요한 점은 JSON 의 review_notes(목록)에 적습니다(없으면 빈 목록).
- 예시 JSON 의 최상위 칸은 모두 씁니다(칸을 빼지 않음). **썸네일 파일 이름 칸**(`thumbnail_filename`)은 완성 썸네일을 `결과/` 에 실제로 저장했을 때만 그 파일 이름을 쓰고, 최종 썸네일을 만들지 못했거나 후보(`결과/후보/`)만 남겼으면 빈 문자열 `""` 로 둡니다(원고는 썸네일과 따로 검수·가져옵니다 — 칸을 지우거나 null 로 쓰지 않음).
- JSON 은 한 번에 완성해 저장하고, 고칠 때는 필요한 부분만 고칩니다(같은 파일을 처음부터 여러 번 다시 쓰지 않음 — 사용량 절약).
- 저장 후 앱이 자동 검수합니다. 검수를 통과하지 못한 편의 원고는 가져오지 않습니다(다른 편·썸네일과 따로 판단).

{body_rules}

{thumb_rules}
"""


def package_overrides(spec: registry.Spec, mode: str, run: str, R: str, thumb_rules: str, rtype: str | None = None) -> dict:
    """package._base_materials 가 쓸 01·04·05 내용. rtype: 재사용 콘텐츠 유형(유형별 제작 프롬프트·검수 예시)."""
    parts = []
    if spec.category == "reuse" and rtype:
        pd = spec.dir / "02_prompt"
        for name in ("공통_제작프롬프트.txt", f"{rtype}_제작프롬프트.txt", "입출력_및_통합명세.md", "동적_질의응답_검수.md"):
            if (pd / name).exists():
                parts.append(f"=== {name} ===\n" + (pd / name).read_text(encoding="utf-8"))
        tm = spec.dir / "01_design" / "썸네일_제작명세.md"
        if tm.exists():
            parts.append("=== 썸네일_제작명세.md ===\n" + tm.read_text(encoding="utf-8"))
        ex = spec.dir / "03_data" / f"{rtype}_검수예시.json"
        return {"prompt": "\n\n".join(parts), "example_name": "04_예시_구조화원고.json",
                "example": ex.read_text(encoding="utf-8") if ex.exists() else "{}",
                "rules": OUTPUT_RULES.format(spec_id=spec.spec_id, R=R, demo_flag="\"is_demo\": false", thumb_rules=thumb_rules,
                                             body_rules=body_rules(spec.family))}
    common = next(iter(sorted(spec.dir.glob("**/전체_10개_카테고리_공통_실제원고_제작기준.txt"))), None)
    pp = spec.dir / "02_prompt" / "production_prompt.txt"
    if pp.exists():
        parts.append(f"=== 제작 프롬프트 ({spec.label}) ===\n" + pp.read_text(encoding="utf-8"))
    for p in sorted((spec.dir / "02_prompt").glob("*.md")):
        parts.append(f"=== {p.name} ===\n" + p.read_text(encoding="utf-8"))
    if common:
        parts.append("=== 공통 실제 원고 제작 기준 ===\n" + common.read_text(encoding="utf-8"))
    ex = spec.dir / "03_data" / "example_demo.json"
    example = ex.read_text(encoding="utf-8") if ex.exists() else "{}"
    demo_key = "\"demo\": false" if spec.family in ("card", "product", "daily") else "\"is_demo\": false"
    return {
        "prompt": "\n\n".join(parts),
        "example_name": "04_예시_구조화원고.json",
        "example": example,
        "rules": OUTPUT_RULES.format(spec_id=spec.spec_id, R=R, demo_flag=demo_key, thumb_rules=thumb_rules,
                                     body_rules=body_rules(spec.family, spec.family == "travel")),
    }


# ───────────────────────── 결과 변환

def _run_dir(job_id: int, run: str) -> Path:
    from .. import package
    return package.run_dir(job_id, run)


def _load_state(rd: Path) -> dict:
    try:
        return json.loads((rd / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def load_content(raw: bytes) -> tuple[dict, list[str]]:
    """구조화 원고 JSON 읽기. 내용 손실이 없는 형식 오류만 고쳐 읽고(원본 파일은 그대로) 고친 내역을 돌려준다.
    고치는 것: 전체를 감싼 코드 블록 표시(```json … ```), 객체·목록 끝의 남는 쉼표. 그 밖의 오류는 고치지 않고 그대로 실패."""
    text = raw.decode("utf-8-sig")
    try:
        return json.loads(text), []
    except ValueError as first:
        err = first
    repairs: list[str] = []
    t = text.strip()
    m = re.fullmatch(r"```[ \t]*(?:json|JSON)?[ \t]*\r?\n(.*?)\r?\n[ \t]*```", t, re.S)
    if m:
        t = m.group(1)
        repairs.append("전체를 감싼 코드 블록 표시(```)를 뺌")
    out, n, in_str, esc_ = [], 0, False, False
    i = 0
    while i < len(t):
        ch = t[i]
        if in_str:
            out.append(ch)
            if esc_:  # 앞 글자가 역슬래시 — 이 글자는 이스케이프된 글자(따옴표여도 문자열 끝 아님)
                esc_ = False
            elif ch == "\\":
                esc_ = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str, esc_ = True, False
            out.append(ch)
        elif ch == ",":
            j = i + 1
            while j < len(t) and t[j] in " \t\r\n":
                j += 1
            if j < len(t) and t[j] in "}]":
                n += 1  # 남는 쉼표(값이 없음) — 지워도 내용이 바뀌지 않음
            else:
                out.append(ch)
        else:
            out.append(ch)
        i += 1
    if n:
        repairs.append(f"객체·목록 끝의 남는 쉼표 {n}개를 뺌")
    if not repairs:
        raise SpecError(f"JSON 형식이 올바르지 않습니다({err}). 내용 손실 없이 고칠 수 있는 오류가 아니라 자동으로 고치지 않았습니다.")
    try:
        d = json.loads("".join(out))
    except ValueError as e:
        raise SpecError(f"JSON 형식이 올바르지 않습니다({e}). 안전하게 고칠 수 있는 부분만 고쳐도 읽을 수 없어 고치지 않았습니다.") from e
    return d, repairs


def thumb_state(d: dict) -> str:
    """구조화 원고의 썸네일 칸 상태: named(완성 썸네일 파일 이름 있음) · pending(미확정, "") · none(칸 없음 — 08~10 등)."""
    for k in THUMB_KEYS:
        if k in d and isinstance(d[k], str):
            return "named" if d[k].strip() else "pending"
    return "none"


def _demo(spec: registry.Spec, d: dict) -> bool:
    return bool(d.get("is_demo") if "is_demo" in d else d.get("demo"))


def app_checks(d: dict) -> None:
    """스펙 검수 뒤 앱 공통 검사: 대표사진(본문 첫 사진)과 썸네일(네이버 대표사진 지정)은 서로 다른 파일."""
    hero = d.get("hero_filename") or ((d.get("hero") or {}).get("filename") if isinstance(d.get("hero"), dict) else None)
    thumb = d.get("thumbnail_filename") or (d.get("thumbnail") if isinstance(d.get("thumbnail"), str) else None)
    if hero and thumb and hero.strip() == thumb.strip():
        raise SpecError(f"대표사진과 썸네일이 같은 파일입니다({hero}). 대표사진은 실제 사진, 썸네일은 확정 디자인으로 만든 별도 파일이어야 합니다.")


def _thumb_block(spec: registry.Spec, d: dict) -> list[str]:
    out = []
    ts = d.get("thumbnail_selection") or {}
    for k, v in ts.items():
        if isinstance(v, str) and v.strip():
            out.append(f"{k}: {v}")
    name = d.get("thumbnail_filename") or d.get("thumbnail")
    if name:
        out.append(f"file: {name}")
    if d.get("thumbnail_subtitle"):
        out.append(f"subtitle: {d['thumbnail_subtitle']}")
    return out


def _memo(spec: registry.Spec, d: dict, name: str, repairs: list[str] | None = None) -> str:
    kw = d.get("main_keyword") or d.get("keyword") or ""
    src = d.get("main_keyword_source") or ""
    lines = [f"제작 기준: {spec.label} ({spec.spec_id}) — {name}에서 앱이 만든 원고(승인 디자인 HTML: 본문_N편.html)",
             f"메인 키워드: {kw}" + (f" (출처 {src})" if src else ""), "제목 후보:"]
    for i, c in enumerate(d.get("title_candidates") or [], 1):
        lines.append(f"{i}. {c.get('title', '')} — {c.get('reason', '')}" + (" ← 선택" if c.get("title") == d.get("title") else ""))
    if repairs:
        lines.append(f"JSON 형식 자동 복구({name} 원본 파일은 그대로): " + " · ".join(repairs))
    if thumb_state(d) == "pending":
        lines.append("썸네일 미확정: 원고만 가져왔습니다. ‘결과·검수 → 썸네일’에서 후보를 고르거나 앱 합성으로 확정하세요.")
    notes = d.get("review_notes") or []
    if notes:
        lines.append("확인 필요:")
        lines += [f"- {n if isinstance(n, str) else json.dumps(n, ensure_ascii=False)}" for n in notes]
    return "\n".join(lines)


def build_result_md(spec: registry.Spec, run: str, docs: list[tuple[int, str, dict]], repairs: dict | None = None) -> str:
    out = [f"<<<RUN {run}>>>"]
    for part, name, d in docs:
        out += [f"<<<POST {part}>>>", "<<<MANUSCRIPT>>>", to_manuscript(spec.family, d).rstrip("\n"), "<<<MEMO>>>",
                _memo(spec, d, name, (repairs or {}).get(name)),
                "<<<THUMBNAIL>>>", *_thumb_block(spec, d), "<<<END>>>"]
    return "\n".join(out) + "\n"


def materialize(job: dict, run: str | None = None, *, force: bool = False) -> dict:
    """결과/content_N편.json → 결과/result.md·본문_N편.html. 반환: {state, parts, errors, message}."""
    from .. import codex_runner, db, package
    spec = job_spec(job)
    st = db.jload(job["gen_state"])
    run = run or st.get("run")
    if not spec or not run:
        return {"state": "none"}
    if not force and codex_runner.is_running(job["id"]):
        return {"state": "running", "message": "Codex 실행 중에는 결과를 변환하지 않습니다."}
    rd = _run_dir(job["id"], run)
    res = rd / "결과"
    if not res.is_dir():
        return {"state": "none"}
    found = []
    for p in sorted(res.iterdir()):
        m = JSON_RE.match(p.name) if p.is_file() else None
        if m:
            found.append((int(m.group(1) or 1), p))
    if not found:
        return {"state": "none", "spec_id": spec.spec_id}
    found.sort()
    raw = {p.name: p.read_bytes() for _, p in found}
    sig = {k: _sha(v) for k, v in raw.items()}
    prev = _load_state(rd)
    rmd = res / package.RESULT_FILE
    if prev.get("sig") == sig and prev.get("spec_id") == spec.spec_id and prev.get("checker") == CHECKER_REV \
            and prev.get("state") in ("ok", "partial", "error", "conflict"):
        if prev.get("state") not in ("ok", "partial") or (rmd.exists() and _sha(rmd.read_bytes()) == prev.get("result_sha")):
            return prev
    errors, docs, parts_seen, repairs = [], [], set(), {}
    for part, p in found:
        if part in parts_seen:
            errors.append(f"{p.name}: 같은 편 번호의 원고 파일이 여럿입니다.")
            continue
        parts_seen.add(part)
        try:
            d, fixed = load_content(raw[p.name])
            if fixed:
                repairs[p.name] = fixed
            if not isinstance(d, dict):
                raise SpecError("JSON 최상위는 객체여야 합니다.")
            if _demo(spec, d):
                raise SpecError("가상(demo) 원고입니다. 실제 원고는 demo 값을 false 로 써야 합니다.")
            spec.validate(d)
            app_checks(d)
            from .. import hero as _hero
            _hero.spec_check(job, part, d)  # v0.9.1 FIX-02: 사용자가 고른 대표사진과 정확히 같은지
            if spec.category == "reuse":  # 재사용: 원본 스냅샷·요청과 대조(원본 목록·링크·사진·유형·시간대·개수·후보 확인)
                from . import reuse_flow
                reuse_flow.job_checks(job, d)
            rendered = spec.render(d)
            docs.append((part, p.name, d, rendered))
        except (ValueError, KeyError, TypeError, IndexError, AttributeError) as e:  # SpecError 는 ValueError
            msg = str(e) if isinstance(e, SpecError) else f"구조가 명세와 다릅니다({e.__class__.__name__}: {e})"
            errors.append(f"{p.name}: {msg}")
    state = {"spec_id": spec.spec_id, "checker": CHECKER_REV, "sig": sig, "checked_at": time.time(), "parts": [x[0] for x in docs],
             "thumbs": {str(x[0]): thumb_state(x[2]) for x in docs}, "repairs": repairs}
    if errors and not docs:
        state.update(state="error", errors=errors, message="구조화 원고 자동 검수에 실패해 원고를 만들지 않았습니다: " + " / ".join(errors)[:800])
        _save_state(rd, state)
        return state
    # v0.9.4: 편마다 따로 판단 — 검수를 통과한 편만 원고로 만들고(실패한 편은 가져오지 않음), 실패 사유는 그대로 알린다(state=partial)
    md = build_result_md(spec, run, [(part, name, d) for part, name, d, _ in docs], repairs)
    if rmd.exists() and _sha(rmd.read_bytes()) != prev.get("result_sha") and rmd.read_text(encoding="utf-8", errors="replace") != md:
        state.update(state="conflict", errors=["result.md 를 AI 가 직접 썼습니다."],
                     message="결과 폴더에 앱이 만들지 않은 result.md 가 있어 덮어쓰지 않았습니다. 내용을 확인한 뒤 지우거나 그대로 가져오세요.")
        _save_state(rd, state)
        return state
    for part, _, _, rendered in docs:
        _atomic_write(res / f"본문_{part}편.html", rendered.html)
        if rendered.text is not None:
            _atomic_write(res / f"본문_{part}편.txt", rendered.text)
    _atomic_write(rmd, md)
    pend = [k for k, v in state["thumbs"].items() if v == "pending"]
    msg = f"구조화 원고 {len(docs)}편을 검수해 원고를 만들었습니다."
    if pend:
        msg += " 썸네일 미확정: " + ", ".join(f"{k}편" for k in pend) + "(원고는 따로 가져올 수 있음)."
    if repairs:
        msg += " JSON 형식 자동 복구: " + "; ".join(f"{k} — {' · '.join(v)}" for k, v in repairs.items()) + "."
    if errors:
        bad = sorted({int(m.group(1) or 1) for e in errors for m in [JSON_RE.match(e.split(":", 1)[0])] if m})
        msg = (f"검수를 통과한 {', '.join(str(x[0]) + '편' for x in docs)} 원고만 만들었습니다. 통과하지 못한 편"
               + (f"({', '.join(f'{x}편' for x in bad)})" if bad else "") + "은 가져오지 않습니다: " + " / ".join(errors)[:600] + " " + msg)
        state.update(errors=errors, failed_parts=bad)
    state.update(state="partial" if errors else "ok", result_sha=_sha(rmd.read_bytes()), message=msg)
    _save_state(rd, state)
    return state


def _atomic_write(p: Path, text: str) -> None:
    tmp = p.with_name(p.name + ".bloglab-tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(p)


def _save_state(rd: Path, state: dict) -> None:
    _atomic_write(rd / STATE_FILE, json.dumps(state, ensure_ascii=False, indent=1))


# ───────────────────────── 가져온 원고 ↔ 구조화 원고 보관

def remember(job: dict, run: str, posts: list[dict]) -> int:
    """result.md 에서 가져온 편마다 그 편의 구조화 원고를 최종 결과 폴더에 보관(원고 해시로 연결). 반환: 보관한 편 수."""
    from ..media import results_dir
    spec = job_spec(job)
    if not spec:
        return 0
    rd = _run_dir(job["id"], run)
    st = _load_state(rd)
    if st.get("state") not in ("ok", "partial"):
        return 0
    n = 0
    for post in posts:
        part = post.get("part")
        p = rd / "결과" / ("content.json" if part == 1 and (rd / "결과" / "content.json").exists() else f"content_{part}편.json")
        if not part or not p.is_file():
            continue
        try:
            d, _ = load_content(p.read_bytes())
        except (OSError, ValueError):
            continue
        if to_manuscript(spec.family, d).strip() != (post.get("manuscript") or "").strip():
            continue  # 가져온 원고가 JSON 변환본과 다르면 연결하지 않음
        out = results_dir(job["id"]) / STORE_SUB
        out.mkdir(parents=True, exist_ok=True)
        key = manuscript_key(post["manuscript"])
        _atomic_write(out / f"{part}편_{key}.json", json.dumps({"spec_id": spec.spec_id, "part": part, "run": run, "data": d},
                                                              ensure_ascii=False, indent=1))
        n += 1
    return n


def approved_html(job: dict, part: int, manuscript: str) -> dict:
    """최신 원고의 승인 디자인 HTML(A 복사 화면). 원고를 직접 고쳤으면 state=edited."""
    from ..media import results_dir
    spec = job_spec(job)
    if not spec:
        return {"state": "none", "message": "이 작업은 제작 기준(스펙) 작업이 아닙니다(기존 방식)."}
    p = results_dir(job["id"]) / STORE_SUB / f"{part}편_{manuscript_key(manuscript)}.json"
    if not p.is_file():
        others = sorted((results_dir(job["id"]) / STORE_SUB).glob(f"{part}편_*.json")) if (results_dir(job["id"]) / STORE_SUB).is_dir() else []
        return {"state": "edited" if others else "missing", "spec_id": spec.spec_id,
                "message": ("원고를 직접 고쳐 승인 디자인 HTML 과 내용이 다릅니다. 게시용 원고(서식 복사)를 쓰거나, 수정 요청으로 구조화 원고를 다시 만드세요."
                            if others else "이 편의 구조화 원고가 없습니다(기존 방식으로 가져온 원고).")}
    doc = json.loads(p.read_text(encoding="utf-8"))
    s = registry.get(doc["spec_id"])
    data, thumb = with_current_thumbnail(job, part, doc["data"])
    r = s.render(data)
    return {"state": "ok", "spec_id": s.spec_id, "html": r.html, "text": r.text, "thumbnail": thumb}


def with_current_thumbnail(job: dict, part: int, d: dict) -> tuple[dict, dict]:
    """v0.9.4: 구조화 원고의 썸네일 칸이 미확정("")이면, 그 편에 확정한 썸네일 기록(가장 최근)의 파일 이름을 HTML 삽입 표시에만 넣는다.
    반환: (렌더용 사본, {state: named|current|pending|none, name})."""
    from .. import db
    st = thumb_state(d)
    if st != "pending":
        return d, {"state": st, "name": next((d[k] for k in THUMB_KEYS if isinstance(d.get(k), str)), "")}
    row = db.q1("SELECT file FROM thumbnails WHERE job_id=? AND part=? ORDER BY id DESC LIMIT 1", (job["id"], part))
    if not row:
        return d, {"state": "pending", "name": ""}
    key = next(k for k in THUMB_KEYS if k in d)
    return {**d, key: Path(row["file"]).name}, {"state": "current", "name": Path(row["file"]).name}
