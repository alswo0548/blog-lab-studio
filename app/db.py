"""SQLite 저장소. 작업(job)·미디어·원고 버전·썸네일·GIF 기록을 보관한다."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime

from .config import DB_PATH, ensure_dirs

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  category_id TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'draft',
  publish_status TEXT NOT NULL DEFAULT '미게시',
  answers TEXT NOT NULL DEFAULT '{}',
  extra TEXT NOT NULL DEFAULT '{}',
  is_test INTEGER NOT NULL DEFAULT 0,
  gen_state TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS media (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  original_name TEXT NOT NULL,
  rel_path TEXT NOT NULL DEFAULT '',
  stored_name TEXT NOT NULL,
  kind TEXT NOT NULL,
  size INTEGER NOT NULL DEFAULT 0,
  width INTEGER, height INTEGER,
  sort INTEGER NOT NULL DEFAULT 0,
  thumb_candidate INTEGER NOT NULL DEFAULT 0,
  excluded INTEGER NOT NULL DEFAULT 0,
  part INTEGER,
  group_name TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'upload',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS drafts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  part INTEGER NOT NULL DEFAULT 1,
  version INTEGER NOT NULL DEFAULT 1,
  source TEXT NOT NULL,
  manuscript TEXT NOT NULL DEFAULT '',
  memo TEXT NOT NULL DEFAULT '',
  thumb_text TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS thumbnails (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  part INTEGER NOT NULL DEFAULT 1,
  params TEXT NOT NULL DEFAULT '{}',
  file TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS result_files (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  part INTEGER NOT NULL DEFAULT 1,
  kind TEXT NOT NULL DEFAULT 'image',
  name TEXT NOT NULL,
  path TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'work',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_media_job ON media(job_id);
CREATE INDEX IF NOT EXISTS idx_drafts_job ON drafts(job_id, part);
"""

# v0.4.0 음악 관리(추가만 — 기존 표는 바꾸지 않는다). 작업을 지워도 게시 이력은 남도록 job_id에 외래 키를 걸지 않는다.
SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS music (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  artist TEXT NOT NULL DEFAULT '',
  url TEXT NOT NULL DEFAULT '',
  variant TEXT NOT NULL DEFAULT '',
  norm_key TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS music_uses (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  music_id INTEGER NOT NULL REFERENCES music(id) ON DELETE CASCADE,
  job_id INTEGER,
  part INTEGER NOT NULL DEFAULT 1,
  pick TEXT NOT NULL DEFAULT 'auto',
  state TEXT NOT NULL DEFAULT 'reserved',
  post_title TEXT NOT NULL DEFAULT '',
  post_url TEXT NOT NULL DEFAULT '',
  published_at TEXT,
  verify TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_music_key ON music(norm_key);
CREATE INDEX IF NOT EXISTS idx_music_uses_job ON music_uses(job_id, part);
CREATE INDEX IF NOT EXISTS idx_music_uses_music ON music_uses(music_id);
"""
# v0.6.0 블로그 게시 이력·게시물 폴더·프로그램 내부 수정(추가만 — 기존 표·데이터는 바꾸지 않는다).
# 게시물은 작업을 지워도 남도록 job_id에 외래 키를 걸지 않는다.
SCHEMA_V5 = """
CREATE TABLE IF NOT EXISTS blog_posts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  blog_id TEXT NOT NULL DEFAULT '',
  log_no TEXT NOT NULL DEFAULT '',
  url TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL DEFAULT '',
  category_no TEXT NOT NULL DEFAULT '',
  category_name TEXT NOT NULL DEFAULT '',
  published_at TEXT,
  date_source TEXT NOT NULL DEFAULT '',
  job_id INTEGER,
  part INTEGER,
  link_state TEXT NOT NULL DEFAULT '',
  folder_path TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'sync',
  music_state TEXT NOT NULL DEFAULT '',
  music_line TEXT NOT NULL DEFAULT '',
  music_url TEXT NOT NULL DEFAULT '',
  music_checked_at TEXT,
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_blog_posts_key ON blog_posts(blog_id, log_no) WHERE log_no != '';
CREATE INDEX IF NOT EXISTS idx_blog_posts_job ON blog_posts(job_id, part);
CREATE TABLE IF NOT EXISTS folder_links (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER,
  post_id INTEGER,
  path TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'pending',
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_folder_links_job ON folder_links(job_id);
CREATE TABLE IF NOT EXISTS folder_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  link_id INTEGER,
  job_id INTEGER,
  action TEXT NOT NULL,
  src TEXT NOT NULL DEFAULT '',
  dst TEXT NOT NULL DEFAULT '',
  files INTEGER NOT NULL DEFAULT 0,
  bytes INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'done',
  message TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS revisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  run TEXT NOT NULL,
  mode TEXT NOT NULL DEFAULT 'codex',
  state TEXT NOT NULL DEFAULT 'waiting',
  request TEXT NOT NULL DEFAULT '',
  targets TEXT NOT NULL DEFAULT '[]',
  refs TEXT NOT NULL DEFAULT '[]',
  base TEXT NOT NULL DEFAULT '{}',
  items TEXT NOT NULL DEFAULT '[]',
  message TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_revisions_job ON revisions(job_id);
"""
# v0.7.0 콘텐츠 소재 보관함·새 콘텐츠(쇼츠·인스타툰·스레드) 기록(추가만 — 기존 표·데이터는 바꾸지 않는다).
# 작업을 지워도 소재·콘텐츠 기록은 남도록 job_id에 외래 키를 걸지 않는다.
SCHEMA_V6 = """
CREATE TABLE IF NOT EXISTS materials (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  ctype TEXT NOT NULL DEFAULT 'instatoon',
  direction TEXT NOT NULL DEFAULT '',
  job_id INTEGER,
  post_url TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'manual',
  favorite INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'todo',
  memo TEXT NOT NULL DEFAULT '',
  results TEXT NOT NULL DEFAULT '[]',
  norm_key TEXT NOT NULL DEFAULT '',
  ext_key TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_materials_key ON materials(norm_key);
CREATE INDEX IF NOT EXISTS idx_materials_job ON materials(job_id);
CREATE TABLE IF NOT EXISTS contents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ctype TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  material_id INTEGER,
  job_id INTEGER,
  state TEXT NOT NULL DEFAULT 'draft',
  options TEXT NOT NULL DEFAULT '{}',
  platforms TEXT NOT NULL DEFAULT '{}',
  results TEXT NOT NULL DEFAULT '[]',
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_contents_type ON contents(ctype);
"""
# v0.8.0 아래툰 숏폼: 블로그와 독립된 상태(작업당 한 줄)·검수를 통과한 버전·작업 기록(실패 포함)
SCHEMA_V7 = """
CREATE TABLE IF NOT EXISTS shortforms (
  job_id INTEGER PRIMARY KEY,
  state TEXT NOT NULL DEFAULT 'none',
  current_version INTEGER,
  last_task TEXT NOT NULL DEFAULT '{}',
  platforms TEXT NOT NULL DEFAULT '{}',
  media_dir TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shortform_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL,
  version INTEGER NOT NULL,
  parent INTEGER,
  kind TEXT NOT NULL DEFAULT 'create',
  dir TEXT NOT NULL,
  recommended TEXT NOT NULL DEFAULT '',
  selected TEXT NOT NULL DEFAULT '',
  standard_id TEXT NOT NULL DEFAULT '',
  prompt_version TEXT NOT NULL DEFAULT '',
  request TEXT NOT NULL DEFAULT '{}',
  changes TEXT NOT NULL DEFAULT '[]',
  verification TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  UNIQUE(job_id, version)
);
CREATE TABLE IF NOT EXISTS shortform_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL,
  task TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL DEFAULT '',
  message TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sfv_job ON shortform_versions(job_id);
CREATE INDEX IF NOT EXISTS idx_sfl_job ON shortform_log(job_id);
"""
# v0.9.0(DB 8): 주간 AI 뉴스 주차 기록 — 같은 주차 중복 생성 금지(UNIQUE), 실행 lease·복구 상태(app/production/weekly.py)
SCHEMA_V8 = """
CREATE TABLE IF NOT EXISTS weekly_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  category TEXT NOT NULL,
  week_id TEXT NOT NULL,
  state TEXT NOT NULL,
  job_id INTEGER,
  run_id TEXT NOT NULL DEFAULT '',
  lease_until TEXT,
  heartbeat_at TEXT,
  attempts INTEGER NOT NULL DEFAULT 1,
  message TEXT NOT NULL DEFAULT '',
  history TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(category, week_id)
);
"""
# v1.0.0(DB 9): 여행 쇼츠 일차 단위·버전, 파생 소재 추천 기록, 인스타툰·스레드 콘텐츠 버전(추가만 — 기존 표·데이터는 바꾸지 않는다).
# 맛집 숏폼(shortforms: 작업당 한 줄)은 그대로 두고, 여행은 (작업, 일차 단위) 별로 따로 기록한다.
SCHEMA_V9 = """
CREATE TABLE IF NOT EXISTS travel_units (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL,
  unit_key TEXT NOT NULL,
  days TEXT NOT NULL DEFAULT '[]',
  state TEXT NOT NULL DEFAULT 'none',
  current_version INTEGER,
  plan TEXT NOT NULL DEFAULT '{}',
  last_task TEXT NOT NULL DEFAULT '{}',
  platforms TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(job_id, unit_key)
);
CREATE INDEX IF NOT EXISTS idx_tu_job ON travel_units(job_id);
CREATE TABLE IF NOT EXISTS travel_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  unit_id INTEGER NOT NULL,
  version INTEGER NOT NULL,
  parent INTEGER,
  kind TEXT NOT NULL DEFAULT 'create',
  dir TEXT NOT NULL,
  recommended TEXT NOT NULL DEFAULT '',
  selected TEXT NOT NULL DEFAULT '',
  standard_id TEXT NOT NULL DEFAULT '',
  changes TEXT NOT NULL DEFAULT '[]',
  verification TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  UNIQUE(unit_id, version)
);
CREATE INDEX IF NOT EXISTS idx_tv_unit ON travel_versions(unit_id);
CREATE TABLE IF NOT EXISTS derive_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL,
  fingerprint TEXT NOT NULL,
  source_revision TEXT NOT NULL DEFAULT '',
  prompt_version TEXT NOT NULL DEFAULT '',
  trigger TEXT NOT NULL DEFAULT 'manual',
  state TEXT NOT NULL DEFAULT 'queued',
  items TEXT NOT NULL DEFAULT '[]',
  message TEXT NOT NULL DEFAULT '',
  usage TEXT NOT NULL DEFAULT '{}',
  source TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dr_job ON derive_runs(job_id);
CREATE INDEX IF NOT EXISTS idx_dr_fp ON derive_runs(fingerprint);
CREATE TABLE IF NOT EXISTS content_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  content_id INTEGER NOT NULL,
  version INTEGER NOT NULL,
  parent INTEGER,
  kind TEXT NOT NULL DEFAULT 'create',
  dir TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'made',
  changed TEXT NOT NULL DEFAULT '[]',
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  UNIQUE(content_id, version)
);
CREATE INDEX IF NOT EXISTS idx_cv_content ON content_versions(content_id);
"""
SCHEMA_VERSION = 9


# 기존 DB에 없는 열을 추가(1차 버전 DB 호환)
MIGRATIONS = {
    "jobs": [("uid", "TEXT NOT NULL DEFAULT ''"), ("mode", "TEXT NOT NULL DEFAULT ''"),
             ("published_at", "TEXT")],  # v0.7.0 사용자가 정한 게시일(링크 없이도 게시 완료 기록)
    "media": [("src_path", "TEXT NOT NULL DEFAULT ''"), ("fingerprint", "TEXT NOT NULL DEFAULT ''"),
              ("full_quality", "INTEGER NOT NULL DEFAULT 0"),
              ("thumb_slot", "TEXT NOT NULL DEFAULT ''"), ("thumb_part", "INTEGER")],  # v0.6.0 여러 장 썸네일 칸 지정
    "thumbnails": [("source", "TEXT NOT NULL DEFAULT 'template'"), ("name", "TEXT NOT NULL DEFAULT ''")],
    "music_uses": [("post_id", "INTEGER"),  # v0.6.0 실제 블로그 게시물 연결
                   ("verify", "TEXT NOT NULL DEFAULT ''")],  # v0.6.1 게시 확인 근거(post·user·status·pending)
    "folder_log": [("detail", "TEXT NOT NULL DEFAULT ''")],  # v0.6.1 옮기기 기록(게시물·계획 확인값)
    # v0.7.0 블로그/쇼츠 음악 구분·사용자가 직접 정한 상태(자동 기록이 덮어쓰지 않음)·쇼츠 곡 부가 정보
    "music": [("scope", "TEXT NOT NULL DEFAULT 'blog'"), ("manual_state", "TEXT NOT NULL DEFAULT ''"),
              ("manual_at", "TEXT"), ("extra", "TEXT NOT NULL DEFAULT '{}'"),
              # v0.7.1(BUG-06) 수동 상태를 정한 순간의 마지막 사용 기록 번호 — 같은 초 안의 새 예약도 정확히 ‘그 뒤’로 판단
              ("manual_seq", "INTEGER")],
    # v1.0.0 소재 보관함 확장: 자유 텍스트·제작 대상(여러 개)·첨부·원본 근거·사실 구분·플랫폼별 상태(기존 ctype·state는 그대로 호환)
    "materials": [("body", "TEXT NOT NULL DEFAULT ''"), ("targets", "TEXT NOT NULL DEFAULT '[]'"),
                  ("attachments", "TEXT NOT NULL DEFAULT '[]'"), ("source_ref", "TEXT NOT NULL DEFAULT '{}'"),
                  ("fact_mode", "TEXT NOT NULL DEFAULT ''"), ("plat_state", "TEXT NOT NULL DEFAULT '{}'"),
                  ("archived", "INTEGER NOT NULL DEFAULT 0")],
    # v1.0.0 인스타툰·스레드: 현재 버전·게시한 버전(게시 후 수정해도 게시 기록은 그 버전을 가리킴)
    "derive_runs": [("source", "TEXT NOT NULL DEFAULT '{}'")],  # 추천 원본(작업·붙여 넣은 글) 정보
    "contents": [("current_version", "INTEGER"), ("published_version", "INTEGER"), ("post_url", "TEXT NOT NULL DEFAULT ''"),
                 ("published_at", "TEXT")],
}


def _migrate(c: sqlite3.Connection) -> None:
    for table, cols in MIGRATIONS.items():
        have = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        if not have:  # 아직 없는 표(구조 생성 순서상) — 만들 때 같은 열이 들어가지 않으므로 다음 실행에서 추가
            continue
        for name, decl in cols:
            if name not in have:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
    for r in c.execute("SELECT id FROM jobs WHERE uid=''").fetchall():
        c.execute("UPDATE jobs SET uid=? WHERE id=?", (f"job{r[0]}", r[0]))


def new_uid() -> str:
    import secrets
    return datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    ensure_dirs()
    con = sqlite3.connect(DB_PATH, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


_con: sqlite3.Connection | None = None


def _missing_columns(c: sqlite3.Connection) -> bool:
    """v0.6.1: 같은 구조 버전 안에서 열만 추가할 때도(이미 있는 표) 바꾸기 전에 사본을 남기기 위해"""
    try:
        for table, cols in MIGRATIONS.items():
            have = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
            if have and any(n not in have for n, _ in cols):
                return True
    except sqlite3.Error:
        return False
    return False


def _user_tables(c: sqlite3.Connection) -> dict[str, int]:
    """사용자 표별 행 수(sqlite 내부 표 제외)"""
    out = {}
    for (name,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall():
        out[name] = c.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
    return out


class BackupError(RuntimeError):
    pass


def _backup_before_upgrade(c: sqlite3.Connection, ver: int) -> str | None:
    """구조를 바꾸기 전 DB 사본(SQLite 백업 API — 일관된 사본).
    v0.7.1(BUG-07): 작업 표가 비어 있어도 음악·게시물·소재 등 어느 표에든 사용자 데이터가 있으면 사본을 만든다(작업 수로 판단하지 않음).
    사본은 무결성 검사·표별 행 수 비교로 확인하고, 확인에 실패하면 구조를 바꾸지 않는다(BackupError)."""
    try:
        counts = _user_tables(c)
    except sqlite3.Error as e:
        raise BackupError(f"업데이트 전 데이터 확인에 실패했습니다({e})") from e
    if not any(counts.values()):
        return None  # 새 DB(사용자 데이터 없음)
    from .config import DATA
    d = DATA / "backups"
    d.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = d / f"blog_lab_v{ver}_before_v{SCHEMA_VERSION}_{stamp}.db"
    n = 1
    while out.exists():  # 같은 초에 두 번 — 기존 사본을 덮어쓰지 않는다
        n += 1
        out = d / f"blog_lab_v{ver}_before_v{SCHEMA_VERSION}_{stamp}_{n}.db"
    dst = sqlite3.connect(out)
    try:
        c.backup(dst)
        ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
        got = _user_tables(dst)
    finally:
        dst.close()
    if ok != "ok" or got != counts:
        raise BackupError(f"업데이트 전 사본 확인에 실패했습니다(무결성 {ok}, 표·행 수 {'같음' if got == counts else '다름'}) — "
                          f"구조를 바꾸지 않았습니다. 사본: {out}")
    return str(out)


def _statements(script: str) -> list[str]:
    """스크립트를 문장 단위로 나눈다(sqlite3.complete_statement 기준 — 문자열 안의 ;는 나누지 않음)."""
    out, buf = [], ""
    for line in script.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            if buf.strip().rstrip(";").strip():
                out.append(buf.strip())
            buf = ""
    if buf.strip():
        out.append(buf.strip())
    return out


def upgrade(c: sqlite3.Connection, ver: int) -> None:
    """구조 생성·v4/v5 표 추가·열 추가·버전 기록을 한 트랜잭션으로(v0.4.1, v0.6.0).
    executescript()는 실행 전에 자동 커밋하므로 쓰지 않는다 — 중간에 실패하면 전부 되돌려 부분 변경이 남지 않는다."""
    prev = c.isolation_level
    c.isolation_level = None  # 트랜잭션을 직접 관리
    try:
        c.execute("BEGIN IMMEDIATE")
        try:
            for s in _statements(SCHEMA):
                c.execute(s)
            if ver < SCHEMA_VERSION:
                for s in _statements(SCHEMA_V4) + _statements(SCHEMA_V5) + _statements(SCHEMA_V6) + _statements(SCHEMA_V7) + _statements(SCHEMA_V8) + _statements(SCHEMA_V9):  # 모두 IF NOT EXISTS — 이미 있는 표는 그대로
                    c.execute(s)
            _migrate(c)
            if ver < SCHEMA_VERSION:
                c.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
    finally:
        c.isolation_level = prev


MIGRATION_INFO: dict = {}


def con() -> sqlite3.Connection:
    global _con
    if _con is None:
        c = connect()
        ver = c.execute("PRAGMA user_version").fetchone()[0]
        try:
            backup = _backup_before_upgrade(c, ver) if ver < SCHEMA_VERSION or _missing_columns(c) else None
        except BaseException:
            c.close()  # 사본을 확인하지 못하면 구조를 바꾸지 않는다
            raise
        try:
            upgrade(c, ver)
        except sqlite3.Error as e:
            c.close()
            raise RuntimeError(f"데이터베이스 업데이트에 실패했습니다({e}). 기존 데이터는 바뀌지 않았습니다"
                               + (f" — 업데이트 전 사본: {backup}" if backup else "") + ".") from e
        MIGRATION_INFO.update(from_version=ver, to_version=SCHEMA_VERSION, backup=backup)
        _con = c
    return _con


_depth = 0  # 같은 스레드 안에서 겹친 tx() 깊이(_lock을 가진 스레드만 바꾼다)


@contextmanager
def tx():
    """트랜잭션. v0.7.1: 안쪽에서 다시 tx()를 열면 저장점(SAVEPOINT)으로 — 안쪽이 끝나도 커밋하지 않고
    바깥 트랜잭션이 끝날 때 한 번에 커밋한다(바깥이 실패하면 안쪽 변경도 모두 되돌림). 안쪽만 실패하면 안쪽 변경만 되돌린다."""
    global _depth
    with _lock:
        c = con()
        if _depth == 0:
            if not c.in_transaction:
                c.execute("BEGIN")
            _depth = 1
            try:
                yield c
                c.commit()
            except BaseException:
                c.rollback()
                raise
            finally:
                _depth = 0
            return
        name = f"sp{_depth}"
        c.execute(f"SAVEPOINT {name}")
        _depth += 1
        try:
            yield c
            c.execute(f"RELEASE {name}")
        except BaseException:
            c.execute(f"ROLLBACK TO {name}")
            c.execute(f"RELEASE {name}")
            raise
        finally:
            _depth -= 1


def q(sql: str, args=()) -> list[dict]:
    with _lock:
        return [dict(r) for r in con().execute(sql, args).fetchall()]


def q1(sql: str, args=()) -> dict | None:
    rows = q(sql, args)
    return rows[0] if rows else None


def jload(s: str | None, default=None):
    if not s:
        return default if default is not None else {}
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return default if default is not None else {}


def jdump(v) -> str:
    return json.dumps(v, ensure_ascii=False)
