"""경로·제한값 등 앱 전역 설정. 앱 코드와 사용자 데이터(data/)를 분리한다."""
from __future__ import annotations

import json
import re
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFERENCES = ROOT / "references"          # 원본 참고자료: 읽기 전용
CATEGORIES = ROOT / "categories"          # 제작 기준(작업 사본, 버전 관리)
WEB = ROOT / "web"
DATA = Path(os.environ.get("BLOGLAB_DATA", ROOT / "data")).absolute()  # 상대 경로로 지정해도 절대 경로로
# 영구 보관: DB(작업 기록·원고 텍스트)·설정·최종 결과물. 사진·영상은 영구 보관하지 않는다.
DB_PATH = DATA / "blog_lab.db"
SETTINGS_PATH = DATA / "settings.json"
SESSION_LOCK = DATA / ".running"           # 비정상 종료 감지용
# 임시: 작업별 사진 사본·미리보기·변환 캐시·제작 자료 폴더. 작업 종료 시 정리한다.
WORK = DATA / "work"
JOBS = WORK                                # (이전 이름 호환)
LEGACY_JOBS = DATA / "jobs"                # 1차 버전의 작업 폴더(있으면 정리 화면에 표시)
# 최종 결과물(원고·썸네일·가져온 이미지·GIF). 정리 기능이 절대 삭제하지 않는다.
RESULTS_DEFAULT = DATA / "results"

HOST = "127.0.0.1"                         # 외부 공개 금지: localhost 전용
PORT = int(os.environ.get("BLOGLAB_PORT", "8765"))

# 업로드·ZIP 보호 한도
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
VIDEO_EXT = {".mp4", ".mov", ".m4v"}
ALLOWED_EXT = IMAGE_EXT | VIDEO_EXT
ZIP_MAX_ENTRIES = 2000
ZIP_MAX_TOTAL = 6 * 1024**3        # 압축 해제 총량 6GB
ZIP_MAX_FILE = 2 * 1024**3         # 파일 1개 2GB
ZIP_MAX_RATIO = 200                # 1MB 이상 파일의 압축비 상한(압축 폭탄 방지)

DEFAULT_SETTINGS = {
    "production_spec": True,       # v0.9.0: 새 작업은 만들 때의 제작 기준(스펙) 버전에 고정 — 끄면 기존 방식(result.md) 그대로. 기존 작업은 영향 없음
    "production_mode": "codex",    # v0.4.0 기본: codex(Codex 자동 제작) | work(ChatGPT Work) | claude | manual
    "ai_image_max": 2048,          # 제작 자료 폴더에 넣는 사진의 긴 변(px). 0 = 원본 그대로 복사
    "strip_metadata": True,        # 제작 자료 사진·영상 사본에서 위치 등 메타데이터 제거
    "results_dir": "",             # 비우면 data/results
    "ai_mode": "package",          # (Claude 방식 내부) package | cli
    "cli_enabled": False,
    "cli_path": "",
    "cli_extra_usage_confirmed": False,
    "cli_timeout_sec": 900,
    # Codex 자동 제작(BETA) — 모델·추론 강도는 비우면 CLI 기본값. 목록은 ~/.codex/models_cache.json 기준
    "codex_model": "",
    "codex_effort": "",
    "codex_revision_effort": "low",   # 부분 수정은 낮은 추론 강도로 시작
    "codex_search": True,             # 내장 웹 검색(호스팅 도구, 샌드박스 네트워크 아님)
    "codex_attach_images": True,      # 썸네일 예시·후보 사진을 실행 시 첨부(-i)
    "codex_timeout_min": 60,
    "codex_path": "",
    "defaults_version": 4,            # v0.4.0 기본값 1회 적용 여부. 새 설치는 이미 Codex 기본이라 4, v0.3.2 설정 파일에는 이 값이 없어 1회 적용
    # v0.4.0
    "music_auto": True,               # 새 글 제작 자료를 만들 때 음악 목록의 미사용 곡을 편마다 무작위 예약
    "notify_browser": False,          # 작업 완료 시 브라우저 알림(사용자가 켤 때만, 권한은 브라우저가 묻는다)
    "log_follow": True,               # 실시간 로그 자동 스크롤 기본값
    "user_name": "",                  # 머리말 인사에 쓸 이름(비우면 인사만)
    # v0.6.0
    "blog_url": "https://blog.naver.com/imin_96",  # 게시 이력·음악 이력 동기화(공개 글만 읽음, 로그인 없음)
    "blog_root": "",                  # 블로그 관리 폴더(비우면 폴더 관리 꺼짐). 예: OneDrive 문서 안의 블로그 폴더
    "blog_pending_dir": "",           # 업로드 예정 폴더 이름(비우면 ‘업로드예정’이 들어간 폴더 자동 인식)
    "blog_uploaded_dir": "",          # 게시 완료 폴더 이름(비우면 ‘업로드된’이 들어간 폴더 자동 인식)
    # v0.7.0
    "gif_tool_dir": "",               # GIF 변환기 저장 위치(비우면 결과 폴더\GIF 변환)
    "character_dir": "",              # 캐릭터 에셋 폴더(읽기 전용 — 확정 에셋을 덮어쓰지 않음)
    "desktop_links": {"blog": "https://blog.naver.com/imin_96", "instatoon": "", "youtube": ""},  # 바탕화면 캐릭터 바로가기(미정은 빈 값)
    # v0.8.0 아래툰 숏폼: ARAETOON 브랜드 자산 프로젝트 폴더(읽기 전용 참조 — 캐릭터 인덱스·글꼴·효과음). 비우면 숏폼 제작 꺼짐
    "araetoon_dir": "",
    # v0.8.0 숏폼 업로드 정보: 각 플랫폼 프로필에 아래 BLOG 링크를 실제로 설정했는지(사용자 표시 — 미설정이면 안내)
    "sf_profile_link": {"youtube": False, "instagram": False},
    # v1.0.0 블로그 원고가 정상 완성되면 인스타툰·스레드 소재를 자동 추천(추천만 — 저장·제작·게시 아님, 같은 원고는 한 번)
    "derive_auto": True,
    # v1.0.0 스레드 글 길이 경고 기준(앱 기준 — 플랫폼 공식 한도라고 단정하지 않음, 글을 자르지 않음)
    "thread_warn_chars": 500,
}


WORK_VIDEO_MAX = 500 * 1024**2      # 제작 자료 폴더에 복사할 영상 1개 최대 용량(넘으면 목록에만 표시)


def ensure_dirs() -> None:
    for p in (DATA, WORK):
        p.mkdir(parents=True, exist_ok=True)


def real(p: Path | str) -> Path:
    """심볼릭 링크·Windows 정션까지 풀어낸 실제 경로(대소문자 무시 비교용)"""
    return Path(os.path.normcase(os.path.realpath(os.path.abspath(str(p)))))


def is_within(child: Path | str, parent: Path | str) -> bool:
    """child가 parent와 같거나 그 안에 있는지(실제 경로 기준)"""
    c, p = real(child), real(parent)
    return c == p or p in c.parents


def check_results_dir(p: Path | str) -> Path:
    """최종 결과 폴더 검증: 임시 폴더·앱 폴더·원본 자료와 겹치면 거부한다(정리 시 결과물 삭제 방지)."""
    p = Path(str(p)).expanduser()
    if not p.is_absolute():
        raise ValueError("결과 폴더는 전체 경로로 적어주세요.")
    r = real(p)
    if r.parent == r:
        raise ValueError("드라이브 최상위 폴더는 결과 폴더로 쓸 수 없습니다.")
    if is_within(r, WORK) or is_within(WORK, r):
        raise ValueError("결과 폴더는 임시 작업 폴더(data\\work)와 겹칠 수 없습니다. 임시 자료 정리 때 결과물이 지워질 수 있습니다.")
    for name, q in (("원본 참고자료(references)", REFERENCES), ("제작 기준(categories)", CATEGORIES),
                    ("프로그램(app)", ROOT / "app"), ("화면(web)", WEB)):
        if is_within(r, q) or is_within(q, r):
            raise ValueError(f"결과 폴더는 {name} 폴더와 겹칠 수 없습니다.")
    if r.exists() and not r.is_dir():
        raise ValueError("결과 폴더 위치에 같은 이름의 파일이 있습니다.")
    from . import trial  # v0.9.3 TRIAL-01: 실사용 테스트에서는 복사본 데이터 폴더 안만(운영 결과 폴더에 쓰지 않음)
    if trial.active() and not is_within(r, DATA):
        raise ValueError(f"실사용 테스트 환경에서는 저장 위치를 시험용 데이터 폴더({DATA}) 안으로만 정할 수 있습니다.")
    return p


def results_root() -> Path:
    """최종 결과 폴더. 설정 파일을 직접 고쳐 잘못된 경로가 들어가도 사용 직전에 다시 검증한다."""
    s = load_settings().get("results_dir") or ""
    p = check_results_dir(Path(s) if s else RESULTS_DEFAULT)
    p.mkdir(parents=True, exist_ok=True)
    return check_results_dir(p)  # 만든 뒤(정션 등) 한 번 더


def load_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    if SETTINGS_PATH.exists():
        try:
            s.update(json.loads(SETTINGS_PATH.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            pass
    return s


def save_settings(s: dict) -> dict:
    s = {k: v for k, v in s.items() if k in DEFAULT_SETTINGS}
    if "production_mode" in s and s["production_mode"] not in ("codex", "work", "claude", "manual"):
        s.pop("production_mode")
    if "ai_image_max" in s:
        try:
            s["ai_image_max"] = max(0, min(8000, int(s["ai_image_max"])))
        except (TypeError, ValueError):
            s.pop("ai_image_max")
    if "strip_metadata" in s:
        s["strip_metadata"] = bool(s["strip_metadata"])
    if s.get("cli_enabled"):
        from .claude_cli import CLI_LIVE_VERIFIED
        if not CLI_LIVE_VERIFIED:
            raise ValueError("CLI 자동 실행은 실제 계정 인증 검증 전이라 켤 수 없습니다.")
    if s.get("results_dir"):
        s["results_dir"] = str(check_results_dir(s["results_dir"]))
    for k in ("codex_search", "codex_attach_images", "music_auto", "notify_browser", "log_follow"):
        if k in s:
            s[k] = bool(s[k])
    if "codex_timeout_min" in s:
        try:
            s["codex_timeout_min"] = max(5, min(240, int(s["codex_timeout_min"])))
        except (TypeError, ValueError):
            s.pop("codex_timeout_min")
    for k in ("codex_model", "codex_effort", "codex_revision_effort"):
        if k in s:
            s[k] = str(s[k] or "").strip()[:60]
            if s[k] and not all(ch.isalnum() or ch in "._-" for ch in s[k]):
                raise ValueError("모델·추론 강도 값 형식이 올바르지 않습니다.")
    if "user_name" in s:
        s["user_name"] = str(s["user_name"] or "").strip()[:20]
    if "blog_url" in s:
        u = str(s["blog_url"] or "").strip()
        if u and not re.match(r"^https?://(m\.)?blog\.naver\.com/[A-Za-z0-9_-]+/?$", u):
            raise ValueError("블로그 주소는 https://blog.naver.com/아이디 형식으로 적어주세요.")
        s["blog_url"] = u.rstrip("/")
    if "blog_root" in s:
        r = str(s["blog_root"] or "").strip().strip('"')
        if r:
            rp = Path(r)
            if not rp.is_absolute() or not rp.is_dir():
                raise ValueError("블로그 관리 폴더는 이 PC에 있는 폴더의 전체 경로로 적어주세요.")
            if is_within(rp, DATA) or is_within(DATA, rp) or is_within(rp, ROOT):
                raise ValueError("블로그 관리 폴더는 프로그램 폴더·데이터 폴더와 겹치면 안 됩니다.")
        s["blog_root"] = r
    for k in ("blog_pending_dir", "blog_uploaded_dir"):
        if k in s:
            v = str(s[k] or "").strip()
            if v and (any(ch in v for ch in '\\/:*?"<>|') or v in (".", "..")):
                raise ValueError('폴더 이름에는 경로 기호(\\ / : * ? " < > |)를 쓸 수 없습니다.')
            s[k] = v[:80]
    if s.get("gif_tool_dir"):
        s["gif_tool_dir"] = str(check_results_dir(str(s["gif_tool_dir"]).strip().strip('"')))
    if "character_dir" in s:
        r = str(s["character_dir"] or "").strip().strip('"')
        if r and (not Path(r).is_absolute() or not Path(r).is_dir()):
            raise ValueError("캐릭터 에셋 폴더는 이 PC에 있는 폴더의 전체 경로로 적어주세요.")
        s["character_dir"] = r
    if "araetoon_dir" in s:
        r = str(s["araetoon_dir"] or "").strip().strip('"')
        if r:
            rp = Path(r)
            if not rp.is_absolute() or not rp.is_dir():
                raise ValueError("ARAETOON 폴더는 이 PC에 있는 폴더의 전체 경로로 적어주세요.")
            if is_within(rp, DATA) or is_within(DATA, rp) or is_within(rp, ROOT) or is_within(ROOT, rp):
                raise ValueError("ARAETOON 폴더는 프로그램 폴더·데이터 폴더와 겹치면 안 됩니다.")
        s["araetoon_dir"] = r
    if "derive_auto" in s:
        s["derive_auto"] = bool(s["derive_auto"])
    if "thread_warn_chars" in s:
        try:
            s["thread_warn_chars"] = max(50, min(5000, int(s["thread_warn_chars"])))
        except (TypeError, ValueError):
            raise ValueError("스레드 길이 경고 기준은 숫자로 적어 주세요.")
    if "sf_profile_link" in s:
        d = s["sf_profile_link"] if isinstance(s["sf_profile_link"], dict) else {}
        s["sf_profile_link"] = {k: bool(d.get(k)) for k in ("youtube", "instagram")}
    if "desktop_links" in s:
        d = s["desktop_links"] if isinstance(s["desktop_links"], dict) else {}
        out = {}
        for k in ("blog", "instatoon", "youtube"):
            u = str(d.get(k) or "").strip()
            if u and not re.match(r"^https://", u):
                raise ValueError("바로가기 주소는 https:// 로 시작해야 합니다.")
            out[k] = u[:300]
        s["desktop_links"] = out
    s.pop("defaults_version", None)  # 내부 값 — 화면에서 바꾸지 않음
    if s.get("codex_path"):
        cp = Path(str(s["codex_path"]))
        if not cp.is_absolute() or cp.suffix.lower() in (".cmd", ".bat"):
            raise ValueError("Codex 경로는 codex.exe(또는 codex.js) 전체 경로로 적어주세요(.cmd/.bat 제외).")
    merged = {**load_settings(), **s}
    SETTINGS_PATH.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    return merged


def apply_v4_defaults() -> bool:
    """v0.4.0: 새 콘텐츠의 기본 제작 방식을 Codex 자동 제작으로 1회 바꾼다(이후 사용자가 바꾼 값은 유지).
    이미 만든 작업의 제작 방식(jobs.mode)은 바꾸지 않는다."""
    if not SETTINGS_PATH.exists():
        return False
    try:
        cur = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if int(cur.get("defaults_version") or 0) >= 4:
        return False
    cur["production_mode"] = "codex"
    cur["defaults_version"] = 4
    SETTINGS_PATH.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
    return True


def ffmpeg_path() -> str | None:
    return shutil.which("ffmpeg")
