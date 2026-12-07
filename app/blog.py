"""실제 네이버 블로그 게시 이력·음악 이력 연동(v0.6.0).

- 공개 화면만 읽는다: 글 목록(PostTitleListAsync), RSS, 공개 글 화면(PostView). 로그인·쿠키·인증 우회·비공개 글 접근 없음.
- 앱은 네이버에 글을 올리거나 고치지 않는다(읽기 전용). 요청 사이에 쉬어 가며 한 번에 하나만 동기화한다.
- 확인하지 못한 정보는 만들지 않는다: 게시일을 모르면 비워 두고, 추천곡 줄이 애매하면 ‘확인 필요’로 남긴다.
- 공개 게시물에서 가져오지 못하면 CSV·Excel 가져오기, 게시물 주소 직접 등록, 직접 입력으로 대신한다.
"""
from __future__ import annotations

import csv
import html as htmllib
import io
import json
import re
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime

from . import db
from .config import load_settings

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) BLOG-LAB-STUDIO/0.6 (personal, read-only)"
DELAY = 0.6            # 요청 사이 쉬는 시간(초)
MAX_BYTES = 4 * 1024**2
DATE_RANK = {"": 0, "relative": 1, "list": 2, "page": 3, "rss": 4, "csv": 5, "manual": 6}


class BlogError(ValueError):
    pass


# ───────────────────────── 주소
URL_RES = [
    re.compile(r"^https?://(?:m\.)?blog\.naver\.com/([A-Za-z0-9_-]+)/(\d{6,})"),
    re.compile(r"^https?://(?:m\.)?blog\.naver\.com/(?:PostView|PostView\.naver|PostView\.nhn)\?(.*)$"),
]


def blog_id(url: str | None = None) -> str:
    u = (url if url is not None else load_settings().get("blog_url") or "").strip()
    m = re.match(r"^https?://(?:m\.)?blog\.naver\.com/([A-Za-z0-9_-]+)/?$", u)
    if not m:
        raise BlogError("설정에서 블로그 주소(https://blog.naver.com/아이디)를 먼저 입력하세요.")
    return m.group(1)


def parse_post_url(url: str) -> tuple[str, str] | None:
    u = (url or "").strip()
    m = URL_RES[0].match(u)
    if m:
        return m.group(1), m.group(2)
    m = URL_RES[1].match(u)
    if m:
        q = urllib.parse.parse_qs(m.group(1))
        b, n = (q.get("blogId") or [""])[0], (q.get("logNo") or [""])[0]
        if re.fullmatch(r"[A-Za-z0-9_-]+", b) and n.isdigit():
            return b, n
    return None


def post_url(bid: str, log_no: str) -> str:
    return f"https://blog.naver.com/{bid}/{log_no}"


# ───────────────────────── 가져오기(테스트에서 바꿔 끼울 수 있게 모듈 변수)
def _http_get(url: str) -> str:
    if not url.startswith(("https://blog.naver.com/", "https://rss.blog.naver.com/", "https://m.blog.naver.com/")):
        raise BlogError("네이버 블로그 공개 주소만 읽습니다.")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})
    with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 — 고정된 네이버 공개 주소만
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise BlogError("응답이 너무 큽니다.")
    return data.decode("utf-8", errors="replace")


FETCH = _http_get


def _get(url: str) -> str:
    try:
        return FETCH(url)
    except BlogError:
        raise
    except Exception as e:  # noqa: BLE001 — 네트워크 오류는 사람이 읽을 수 있게
        raise BlogError(f"블로그에 접속하지 못했습니다({type(e).__name__}). 인터넷 연결을 확인하거나 CSV 가져오기를 쓰세요.") from e


# ───────────────────────── 날짜
def parse_kdate(s: str, now: datetime | None = None) -> tuple[str | None, str]:
    """네이버 표기 → (ISO 시각 또는 날짜, 출처). ‘2026. 11. 26. 20:12’ → page, ‘2026. 10. 17.’ → list(날짜만),
    ‘7시간 전’·‘3분 전’·‘방금 전’ → relative(대략값). 알 수 없으면 (None, '')."""
    s = (s or "").strip()
    m = re.match(r"^(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})\.?\s*(?:(\d{1,2}):(\d{2}))?", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            if m.group(4):
                return datetime(y, mo, d, int(m.group(4)), int(m.group(5))).isoformat(timespec="minutes"), "page"
            return datetime(y, mo, d).date().isoformat(), "list"
        except ValueError:
            return None, ""
    now = now or datetime.now()
    m = re.match(r"^(\d+)\s*(분|시간)\s*전", s)
    if m:
        delta = timedelta(minutes=int(m.group(1))) if m.group(2) == "분" else timedelta(hours=int(m.group(1)))
        return (now - delta).isoformat(timespec="minutes"), "relative"
    if s.startswith("방금"):
        return now.isoformat(timespec="minutes"), "relative"
    return None, ""


def _better_date(old_val, old_src, new_val, new_src) -> tuple:
    if not new_val:
        return old_val, old_src
    if not old_val or DATE_RANK.get(new_src, 0) > DATE_RANK.get(old_src or "", 0):
        return new_val, new_src
    return old_val, old_src


# ───────────────────────── 목록·RSS·글
def fetch_list(bid: str, max_pages: int = 40) -> list[dict]:
    out, seen = [], set()
    for page in range(1, max_pages + 1):
        raw = _get(f"https://blog.naver.com/PostTitleListAsync.naver?blogId={bid}&viewdate=&currentPage={page}"
                   "&categoryNo=0&parentCategoryNo=&countPerPage=30")
        raw = re.sub(r'\\(?=[^"\\/bfnrtu])', "", raw)  # 네이버 응답의 잘못된 \' 이스케이프
        try:
            d = json.loads(raw)
        except json.JSONDecodeError as e:
            raise BlogError("블로그 글 목록 형식을 읽지 못했습니다(네이버 화면 구조가 바뀌었을 수 있음). CSV 가져오기를 쓰세요.") from e
        if d.get("resultCode") not in (None, "S"):
            raise BlogError(f"블로그 글 목록을 읽지 못했습니다: {d.get('resultMessage') or d.get('resultCode')}")
        new = [p for p in d.get("postList") or [] if p.get("logNo") and p["logNo"] not in seen]
        if not new:
            break
        for p in new:
            seen.add(p["logNo"])
            dt, src = parse_kdate(p.get("addDate") or "")
            out.append({"log_no": str(p["logNo"]), "title": urllib.parse.unquote_plus(p.get("title") or "").strip(),
                        "category_no": str(p.get("categoryNo") or ""), "date": dt, "date_source": src,
                        "open": str(p.get("openType") or "")})
        if len(new) < 30:
            break
        time.sleep(DELAY)
    return out


def fetch_rss(bid: str) -> dict[str, dict]:
    try:
        root = ET.fromstring(_get(f"https://rss.blog.naver.com/{bid}.xml"))
    except (BlogError, ET.ParseError):
        return {}
    out = {}
    for it in root.iter("item"):
        p = parse_post_url(it.findtext("link") or "")
        if not p:
            continue
        pub = None
        try:
            pub = parsedate_to_datetime(it.findtext("pubDate") or "").replace(tzinfo=None).isoformat(timespec="minutes")
        except (TypeError, ValueError):
            pass
        out[p[1]] = {"title": (it.findtext("title") or "").strip(), "category_name": (it.findtext("category") or "").strip(), "date": pub}
    return out


def _text(fragment: str) -> str:
    t = re.sub(r"<br\s*/?>", "\n", fragment, flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)
    return htmllib.unescape(t).replace("​", "").replace("﻿", "")


PARA_RE = re.compile(r'<p class="se-text-paragraph[^"]*"[^>]*>(.*?)</p>', re.S)
HREF_RE = re.compile(r'href="(https?://[^"]+)"')
SONG_SEP_RE = re.compile(r"\s+[–—\-·|]\s+|\s+[–—]\s*$")


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    return "".join(ch for ch in s if unicodedata.category(ch)[0] in ("L", "N"))


def parse_post_html(page: str, pick_heading: str = "🎧 오늘의 아래 PICK") -> dict:
    """공개 글 화면 → 제목·카테고리·게시 표기·추천곡. 추천곡: 코너 제목 다음 첫 내용 줄의 ‘가수 – 곡명’."""
    title = ""
    m = re.search(r'<meta property="og:title" content="([^"]*)"', page)
    if m:
        title = htmllib.unescape(m.group(1)).strip()
    cat = ""
    m = re.search(r"categoryName\s*=\s*'([^']*)'", page) or re.search(r'categoryName\s*[:=]\s*"([^"]*)"', page)
    if m:
        cat = htmllib.unescape(urllib.parse.unquote(m.group(1))).strip()
    m = re.search(r'se_publishDate[^>]*>([^<]+)<', page)
    date_raw = htmllib.unescape(m.group(1)).strip() if m else ""
    # 문단(위치 포함) → 줄
    lines: list[tuple[int, str]] = []
    for pm in PARA_RE.finditer(page):
        for ln in _text(pm.group(1)).split("\n"):
            lines.append((pm.start(), ln.strip()))
    key = _norm(pick_heading)
    music = {"state": "none", "artist": "", "title": "", "url": "", "line": ""}
    hi = next((i for i, (_, l) in enumerate(lines) if l and _norm(l) == key), None)
    if hi is None:  # 이모지 없이 같은 제목만 있는 경우
        core = _norm(re.sub(r"^\W+", "", pick_heading))
        hi = next((i for i, (_, l) in enumerate(lines) if l and _norm(l) == core), None)
    if hi is not None:
        song = next(((pos, l) for pos, l in lines[hi + 1:hi + 6] if l and not l.startswith("▶")), None)
        start = lines[hi][0]
        nxt = next((pos for pos, l in lines[hi + 1:] if l and re.match(r"^[^\w\s\[(\"'“‘▶]", l) and pos > start), None)
        seg = page[start:nxt] if nxt else page[start:start + 6000]
        url = next((htmllib.unescape(u) for u in HREF_RE.findall(seg) if re.search(r"youtu\.?be", u)), "")
        if song:
            text = song[1]
            parts = SONG_SEP_RE.split(text, maxsplit=1)
            artist, stitle = (parts[0].strip(), parts[1].strip()) if len(parts) == 2 else ("", "")
            music = {"state": "found" if artist and stitle else "unclear", "artist": artist, "title": stitle,
                     "url": url.replace("&amp;", "&")[:500], "line": text[:200]}
        else:
            music = {"state": "unclear", "artist": "", "title": "", "url": url, "line": ""}
    return {"title": title, "category_name": cat, "date_raw": date_raw, "music": music}


# ───────────────────────── 저장
def _row(bid: str, log_no: str) -> dict | None:
    return db.q1("SELECT * FROM blog_posts WHERE blog_id=? AND log_no=?", (bid, log_no))


def upsert_post(bid: str, log_no: str, *, title: str = "", category_no: str = "", category_name: str = "",
                date: str | None = None, date_source: str = "", source: str = "sync", url: str = "") -> tuple[dict, bool]:
    """같은 게시물(블로그 아이디 + 글 번호)은 한 줄만. 반환: (행, 새로 만들었는지)"""
    with db.tx() as c:
        cur = c.execute("SELECT * FROM blog_posts WHERE blog_id=? AND log_no=?", (bid, log_no)).fetchone()
        if not cur:  # v0.7.1(BUG-09): 실제 글 번호는 없지만 같은 게시물 주소로 기록된 줄 → 그 줄에 글 번호를 채운다
            for x in c.execute("SELECT * FROM blog_posts WHERE log_no='' AND url!='' AND link_state!='merged'").fetchall():
                if parse_post_url(x["url"]) == (bid, log_no):
                    c.execute("UPDATE blog_posts SET blog_id=?, log_no=?, updated_at=? WHERE id=?", (bid, log_no, db.now(), x["id"]))
                    cur = c.execute("SELECT * FROM blog_posts WHERE id=?", (x["id"],)).fetchone()
                    break
        if cur:
            cur = dict(cur)
            pub, src = _better_date(cur["published_at"], cur["date_source"], date, date_source)
            c.execute("UPDATE blog_posts SET title=?, category_no=?, category_name=?, published_at=?, date_source=?, updated_at=? WHERE id=?",
                      (title or cur["title"], category_no or cur["category_no"], category_name or cur["category_name"],
                       pub, src, db.now(), cur["id"]))
            created = False
            pid = cur["id"]
        else:
            r = c.execute("INSERT INTO blog_posts(blog_id, log_no, url, title, category_no, category_name, published_at, date_source,"
                          " source, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                          (bid, log_no, url or post_url(bid, log_no), title, category_no, category_name, date,
                           date_source if date else "", source, db.now(), db.now()))
            created = True
            pid = r.lastrowid
    return db.q1("SELECT * FROM blog_posts WHERE id=?", (pid,)), created


def _apply_page(post: dict, info: dict, fetched_at: datetime) -> dict:
    pub, src = parse_kdate(info["date_raw"], fetched_at)
    pub, src = _better_date(post["published_at"], post["date_source"], pub, src)
    m = info["music"]
    with db.tx() as c:
        c.execute("UPDATE blog_posts SET title=CASE WHEN title='' THEN ? ELSE title END, category_name=CASE WHEN ?!='' THEN ? ELSE category_name END,"
                  " published_at=?, date_source=?, music_state=?, music_line=?, music_url=?, music_checked_at=?, updated_at=? WHERE id=?",
                  (info["title"], info["category_name"], info["category_name"], pub, src, m["state"],
                   (f"{m['artist']} – {m['title']}" if m["state"] == "found" else m["line"]), m["url"], db.now(), db.now(), post["id"]))
    return db.q1("SELECT * FROM blog_posts WHERE id=?", (post["id"],))


# ───────────────────────── 작업 연결
def _title_key(s: str) -> str:
    return _norm(s)


def draft_titles() -> list[dict]:
    """작업의 최신 원고 첫 줄(제목) — 게시물 제목과 비교"""
    rows = db.q("SELECT d.job_id, d.part, d.manuscript FROM drafts d JOIN (SELECT job_id, part, MAX(version) v FROM drafts GROUP BY job_id, part) x"
                " ON d.job_id=x.job_id AND d.part=x.part AND d.version=x.v")
    out = []
    for r in rows:
        first = next((l.strip() for l in (r["manuscript"] or "").split("\n") if l.strip()), "")
        first = re.sub(r"^#{1,6}\s+", "", first).replace("**", "").strip()
        if first:
            out.append({"job_id": r["job_id"], "part": r["part"], "title": first, "key": _title_key(first)})
    return out


def auto_link(post_ids: list[int] | None = None) -> list[dict]:
    """원고 제목과 게시물 제목이 정확히 같으면(공백·기호 무시) 작업 편에 연결. 이미 연결된 게시물·편은 건드리지 않는다."""
    titles = draft_titles()
    by_key: dict[str, list] = {}
    for t in titles:
        by_key.setdefault(t["key"], []).append(t)
    taken = {(r["job_id"], r["part"]) for r in db.q("SELECT job_id, part FROM blog_posts WHERE job_id IS NOT NULL")}
    posts = db.q("SELECT * FROM blog_posts WHERE job_id IS NULL AND link_state NOT IN ('rejected','merged')")
    linked = []
    for p in posts:
        if post_ids is not None and p["id"] not in post_ids:
            continue
        cands = [t for t in by_key.get(_title_key(p["title"]), []) if (t["job_id"], t["part"]) not in taken]
        if len(cands) == 1:
            t = cands[0]
            try:
                link(p["id"], t["job_id"], t["part"], state="auto")
            except BlogError:  # 연결할 수 없는 편(작업이 바뀜 등) — 자동 연결하지 않고 확인 대상으로 남김
                continue
            taken.add((t["job_id"], t["part"]))
            linked.append({"post_id": p["id"], "job_id": t["job_id"], "part": t["part"], "title": p["title"]})
    return linked


def suggestions(job_id: int) -> list[dict]:
    """작업과 비슷한 게시물 후보(자동 연결하지 않음 — 사용자가 확인): 제목 낱말 겹침 + 날짜."""
    j = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not j:
        return []
    words = {w for w in re.split(r"[\s\[\]|｜·,()]+", j["title"]) if len(w) >= 2}
    for t in draft_titles():
        if t["job_id"] == job_id:
            words |= {w for w in re.split(r"[\s\[\]|｜·,()]+", t["title"]) if len(w) >= 2}
    out = []
    for p in db.q("SELECT * FROM blog_posts WHERE job_id IS NULL AND link_state!='merged' ORDER BY published_at DESC"):
        hit = [w for w in words if _norm(w) and _norm(w) in _norm(p["title"])]
        if not hit:
            continue
        score = len(hit)
        if p["published_at"] and p["published_at"][:10] >= (j["created_at"] or "")[:10]:
            score += 1
        out.append({**p, "score": score, "hits": hit[:6]})
    return sorted(out, key=lambda x: -x["score"])[:8]


def required_parts(job_id: int) -> dict:
    """v0.6.1: 이 작업이 게시해야 하는 편 번호. 연결된 게시물 ‘개수’가 아니라 실제 필요한 ‘번호’로 확인한다.
    - 실제로 만든 원고의 편 번호 + 질문지가 요구한 편수(정확히 n편이면 1~n, 최소 n편이면 1~max(n, 만든 편))
    - sure=False: 원고도 질문지 편수도 없어 1편으로 가정한 경우(폴더 이동 등은 확인 필요로)
    반환 {"parts": [1, 2], "sure": bool, "expected": {...} | None}"""
    from . import package
    job = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job:
        raise BlogError("작업을 찾을 수 없습니다.")
    made = {r["part"] for r in db.q("SELECT DISTINCT part FROM drafts WHERE job_id=? AND part>=1", (job_id,))}
    try:
        exp = package.expected_posts(job)
    except Exception:  # noqa: BLE001 — 카테고리 기준을 읽지 못해도 만든 원고 기준으로는 판단
        exp = None
    need = set(made)
    if exp and exp.get("exact"):
        need |= set(range(1, int(exp["exact"]) + 1))
    elif exp and exp.get("min"):
        need |= set(range(1, max([int(exp["min"]), *made]) + 1))
    sure = bool(need)
    return {"parts": sorted(need or {1}), "sure": sure, "expected": exp}


def publish_coverage(job_id: int) -> dict:
    """필요한 편마다 연결된 게시물이 있는지 — {need, linked, missing, invalid(필요 없는 편 번호에 연결된 게시물), complete}"""
    rp = required_parts(job_id)
    need = set(rp["parts"])
    rows = db.q("SELECT id, part, title, published_at, date_source FROM blog_posts WHERE job_id=?", (job_id,))
    linked = {r["part"] for r in rows if r["part"] in need}
    invalid = [r for r in rows if r["part"] not in need]
    return {"need": sorted(need), "linked": sorted(linked), "missing": sorted(need - linked), "invalid": invalid,
            "sure": rp["sure"], "complete": rp["sure"] and need <= linked and not invalid}


def _job_extra(c, job_id: int) -> dict:
    r = c.execute("SELECT extra FROM jobs WHERE id=?", (job_id,)).fetchone()
    return db.jload(r[0]) if r else {}


def link(post_id: int, job_id: int | None, part: int | None = None, state: str = "manual") -> dict:
    p = db.q1("SELECT * FROM blog_posts WHERE id=?", (post_id,))
    if not p:
        raise BlogError("게시물을 찾을 수 없습니다.")
    old_job = p["job_id"]
    if job_id is not None:
        if not db.q1("SELECT id FROM jobs WHERE id=?", (job_id,)):
            raise BlogError("작업을 찾을 수 없습니다.")
        try:
            part = 1 if part is None or part == "" else int(part)  # 0·음수는 1편으로 바꾸지 않고 거부
        except (TypeError, ValueError) as e:
            raise BlogError("편 번호가 올바르지 않습니다.") from e
        rp = required_parts(job_id)
        if part not in rp["parts"]:  # v0.6.1: 작업에 없는 편 번호(예: 2편짜리 작업에 98편)로 연결하지 않는다
            rng = ", ".join(f"{x}편" for x in rp["parts"])
            raise BlogError(f"이 작업에는 {part}편이 없습니다. 연결할 수 있는 편: {rng}")
        dup = db.q1("SELECT id, title FROM blog_posts WHERE job_id=? AND part=? AND id!=?", (job_id, part, post_id))
        if dup:
            raise BlogError(f"이 작업의 {part}편에는 이미 다른 게시물이 연결되어 있습니다: {dup['title']}")
    with db.tx() as c:
        c.execute("UPDATE blog_posts SET job_id=?, part=?, link_state=?, updated_at=? WHERE id=?",
                  (job_id, part if job_id is not None else None, state if job_id is not None else "rejected", db.now(), post_id))
    # 게시 완료 상태 맞추기(필요한 모든 편 번호에 게시물이 있을 때만 · 원고·제작 단계는 만들지 않음)
    for jid in {x for x in (old_job, job_id) if x}:
        _sync_publish_status(jid)
    p = db.q1("SELECT * FROM blog_posts WHERE id=?", (post_id,))
    from . import music
    try:
        if old_job and old_job != job_id:  # 연결 해제·다른 작업으로 옮김: 이전 작업 쪽 음악 기록을 게시물에서 떼어 낸다
            music.unlink_post_uses(p, old_job)
        if job_id is not None:
            music.link_post_uses(p)
    except Exception:  # noqa: BLE001 — 음악 기록 연결 실패가 게시물 연결을 막지 않게
        pass
    return p


def user_publish_date(job: dict | None) -> str | None:
    """v0.7.1(BUG-01) 사용자가 확정한 게시일(게시 완료 확인 창에서 정하거나 고친 날짜, YYYY-MM-DD).
    게시물 동기화가 자동으로 게시 완료로 바꾼 작업(published_by_blog)은 그 뒤 사용자 기록(게시 완료·수정)이 없으면 None."""
    if not job or job.get("publish_status") != "게시완료" or not job.get("published_at"):
        return None
    ex = db.jload(job.get("extra"))
    log = [x for x in ex.get("publish_log") or [] if x.get("action") in ("publish", "unpublish", "edit")]
    if ex.get("published_by_blog") and not (log and log[-1]["action"] != "unpublish"):
        return None
    return str(job["published_at"])[:10]


def publish_info(job: dict, posts: list[dict] | None = None) -> dict:
    """v0.7.1(BUG-01) 작업 게시일 한 가지 기준(보관함 목록·상세·날짜 필터·폴더 옮기기가 모두 이 값을 쓴다).
    우선순위: ① 사용자가 확정한 게시일(링크 없이 게시 완료·게시 정보 수정) ② 연결된 실제 게시물 중 가장 이른 게시일
    ③ 동기화가 자동으로 게시 완료로 바꾸며 남긴 날짜. ①과 ②가 다르면 conflict=True(①을 쓰고 화면에 함께 알림)."""
    if posts is None:
        posts = db.q("SELECT published_at FROM blog_posts WHERE job_id=?", (job["id"],))
    pdates = sorted(str(x["published_at"]) for x in posts if x.get("published_at"))  # 게시물 게시일은 확인한 정밀도 그대로(시각 포함 가능)
    post_date = pdates[0] if pdates else None
    user = user_publish_date(job)
    if user:
        date, src = user, "user"
    elif post_date:
        date, src = post_date, "post"
    elif job.get("publish_status") == "게시완료" and job.get("published_at"):
        date, src = str(job["published_at"]), "auto"
    else:
        date, src = None, None
    return {"date": date, "source": src, "user_date": user, "post_date": post_date,
            "conflict": bool(user and post_date and user != post_date[:10])}  # 날짜(일) 기준으로 비교


def _sync_publish_status(job_id: int) -> None:
    """게시물 연결로 게시 완료가 된 작업만 자동으로 되돌린다(사용자가 직접 게시 완료로 바꾼 작업은 그대로)."""
    cov = publish_coverage(job_id)
    with db.tx() as c:
        ex = _job_extra(c, job_id)
        st = c.execute("SELECT publish_status FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not st:
            return
        if cov["complete"] and st[0] != "게시완료":
            ex["published_by_blog"] = True
            # 실제 게시물 날짜만(없으면 비워 둠). v0.7.1(BUG-01): 가장 이른 게시일(MIN) — 보관함·폴더 계획과 같은 기준
            pd = c.execute("SELECT MIN(published_at) FROM blog_posts WHERE job_id=?", (job_id,)).fetchone()[0]
            c.execute("UPDATE jobs SET publish_status='게시완료', published_at=COALESCE(published_at, ?), extra=?, updated_at=? WHERE id=?",
                      ((pd or None) and str(pd)[:10], db.jdump(ex), db.now(), job_id))
        elif not cov["complete"] and st[0] == "게시완료" and ex.get("published_by_blog"):
            ex.pop("published_by_blog", None)
            c.execute("UPDATE jobs SET publish_status='미게시', extra=?, updated_at=? WHERE id=?", (db.jdump(ex), db.now(), job_id))


# ───────────────────────── 동기화(백그라운드 한 번에 하나)
_lock = threading.Lock()
STATE: dict = {"state": "idle"}


def sync_status() -> dict:
    return dict(STATE)


def start_sync(full: bool = False) -> dict:
    bid = blog_id()
    if not _lock.acquire(blocking=False):
        raise BlogError("이미 동기화 중입니다.")
    STATE.clear()
    STATE.update(state="running", started=db.now(), done=0, total=0, step="글 목록 읽는 중", blog_id=bid, full=full)

    def work():
        try:
            STATE["report"] = sync(bid, full=full, progress=lambda d, t, s: STATE.update(done=d, total=t, step=s))
            STATE["state"] = "done"
        except Exception as e:  # noqa: BLE001
            STATE.update(state="failed", message=str(e))
        finally:
            STATE["ended"] = db.now()
            _lock.release()
    threading.Thread(target=work, daemon=True).start()
    return sync_status()


def sync(bid: str, full: bool = False, progress=None) -> dict:
    """최초 일괄 동기화(full=True: 모든 글 화면 다시 확인) / 이후 증분(새 글·아직 확인 못한 글만 화면 확인)."""
    from . import music
    progress = progress or (lambda *a: None)
    listed = fetch_list(bid)
    rss = fetch_rss(bid)
    rep = {"listed": len(listed), "new": 0, "fetched": 0, "music_found": 0, "music_registered": 0, "music_existing": 0,
           "unclear": [], "no_music": 0, "errors": [], "linked": [], "rss": len(rss)}
    rows = []
    for it in listed:
        r = rss.get(it["log_no"], {})
        date, src = (r["date"], "rss") if r.get("date") else (it["date"], it["date_source"])
        row, created = upsert_post(bid, it["log_no"], title=it["title"] or r.get("title", ""), category_no=it["category_no"],
                                   category_name=r.get("category_name", ""), date=date, date_source=src)
        rep["new"] += created
        rows.append(row)
    names = {r["category_no"]: r["category_name"] for r in db.q("SELECT category_no, category_name FROM blog_posts WHERE blog_id=? AND category_name!=''", (bid,))}
    with db.tx() as c:  # RSS에 없는 오래된 글의 카테고리 이름 — 같은 번호의 이름으로 채움
        for no, nm in names.items():
            c.execute("UPDATE blog_posts SET category_name=? WHERE blog_id=? AND category_no=? AND category_name=''", (nm, bid, no))
    todo = [r for r in rows if full or not r["music_checked_at"] or r["date_source"] in ("relative", "list", "")]
    pick = "🎧 오늘의 아래 PICK"
    for i, row in enumerate(todo):
        progress(i, len(todo), f"글 확인 중 ({i + 1}/{len(todo)})")
        try:
            page = _get(f"https://blog.naver.com/PostView.naver?blogId={bid}&logNo={row['log_no']}&redirect=Dlog&widgetTypeCall=true&directAccess=false")
            info = parse_post_html(page, pick)
            row = _apply_page(row, info, datetime.now())
            rep["fetched"] += 1
            m = info["music"]
            if m["state"] == "found":
                rep["music_found"] += 1
                res = music.record_post_song(row, m["artist"], m["title"], m["url"])
                rep["music_registered" if res.get("new_song") else "music_existing"] += 1
            elif m["state"] == "unclear":
                rep["unclear"].append({"post_id": row["id"], "title": row["title"], "line": m["line"]})
            else:
                rep["no_music"] += 1
        except BlogError as e:
            rep["errors"].append(f"{row['title'][:30]}: {e}")
        except Exception as e:  # noqa: BLE001
            rep["errors"].append(f"{row['title'][:30]}: {type(e).__name__}")
        if i + 1 < len(todo):
            time.sleep(DELAY)
    progress(len(todo), len(todo), "작업과 연결 확인 중")
    rep["linked"] = auto_link()
    rep["merge_candidates"] = len(merge_candidates())  # v0.7.1(BUG-09): 직접 등록 기록과 같은 글일 수 있는 게시물(자동으로 합치지 않음)
    rep["at"] = db.now()
    _save_last(rep)
    return rep


def _save_last(rep: dict) -> None:
    from .config import DATA
    try:
        (DATA / "blog_sync_last.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def last_report() -> dict | None:
    from .config import DATA
    try:
        return json.loads((DATA / "blog_sync_last.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


# ───────────────────────── 직접 등록·CSV/Excel
def _fetch_page(bid: str, log_no: str) -> tuple[dict | None, str | None]:
    """글 화면 하나 읽기(DB는 건드리지 않음) — (화면 정보, 오류)"""
    try:
        return parse_post_html(_get(f"https://blog.naver.com/PostView.naver?blogId={bid}&logNo={log_no}&redirect=Dlog&widgetTypeCall=true&directAccess=false")), None
    except BlogError as e:
        return None, str(e)


def add_by_url(url: str, fetch: bool = True, title: str = "", date: str = "", category: str = "",
               artist: str = "", song: str = "", song_url: str = "", *, prefetched: tuple | None = None, auto: bool = True) -> dict:
    """게시물 주소 직접 등록. fetch=True면 그 글 화면 하나만 읽어 제목·날짜·추천곡을 채운다(실패하면 입력값만).
    v0.7.1: prefetched=(화면 정보, 오류) — 트랜잭션 밖에서 미리 읽은 결과(DB 잠금 중에 접속하지 않게). auto=False면 제목 자동 연결 생략."""
    from . import music
    p = parse_post_url(url)
    if not p:
        raise BlogError("네이버 블로그 게시물 주소(https://blog.naver.com/아이디/글번호)를 입력하세요.")
    bid, log_no = p
    d, src = _manual_date(date)
    row, created = upsert_post(bid, log_no, title=title.strip(), category_name=category.strip(), date=d, date_source=src, source="manual")
    info, err = prefetched if prefetched is not None else (_fetch_page(bid, log_no) if fetch else (None, None))
    if info:
        row = _apply_page(row, info, datetime.now())
    res = None
    if song.strip():
        res = music.record_post_song(row, artist.strip(), song.strip(), song_url.strip(), checked=True)
    elif info and info["music"]["state"] == "found":
        m = info["music"]
        res = music.record_post_song(row, m["artist"], m["title"], m["url"])
    if auto:
        auto_link([row["id"]])
    return {"post": db.q1("SELECT * FROM blog_posts WHERE id=?", (row["id"],)), "created": created, "fetch_error": err, "music": res}


class BlogDuplicate(BlogError):
    """v0.7.0: 주소 없이 등록하려는 게시물과 제목이 같은 기록이 이미 있음(사용자가 확인하면 그래도 등록)"""
    def __init__(self, rows: list[dict]):
        self.rows = rows
        super().__init__("제목이 같은 게시물 기록이 이미 있습니다: " + ", ".join(f"{r['title']}({(r['published_at'] or '날짜 모름')[:10]})" for r in rows[:3]))


def _check_target(job_id, part, same_post_id: int | None = None) -> tuple[int | None, int | None]:
    """v0.7.1(BUG-04) 저장 전에 연결할 작업·편 번호를 확인(없는 작업·없는 편·이미 다른 게시물이 있는 편이면 아무것도 저장하지 않음)"""
    if job_id in (None, "", 0, "0"):
        return None, None
    try:
        jid = int(job_id)
    except (TypeError, ValueError) as e:
        raise BlogError("작업 번호가 올바르지 않습니다 — 게시물을 저장하지 않았습니다.") from e
    if not db.q1("SELECT id FROM jobs WHERE id=?", (jid,)):
        raise BlogError(f"작업 #{jid}을(를) 찾을 수 없습니다 — 게시물을 저장하지 않았습니다.")
    try:
        pt = 1 if part in (None, "") else int(part)
    except (TypeError, ValueError) as e:
        raise BlogError("편 번호가 올바르지 않습니다 — 게시물을 저장하지 않았습니다.") from e
    rp = required_parts(jid)
    if pt not in rp["parts"]:
        raise BlogError(f"이 작업에는 {pt}편이 없습니다(연결할 수 있는 편: {', '.join(f'{x}편' for x in rp['parts'])}) — 게시물을 저장하지 않았습니다.")
    dup = db.q1("SELECT id, title FROM blog_posts WHERE job_id=? AND part=? AND id!=?", (jid, pt, same_post_id or 0))
    if dup:
        raise BlogError(f"이 작업의 {pt}편에는 이미 다른 게시물이 연결되어 있습니다: {dup['title']} — 게시물을 저장하지 않았습니다.")
    return jid, pt


def add_missing(url: str = "", title: str = "", date: str = "", category: str = "", job_id: int | None = None,
                part: int | None = None, artist: str = "", song: str = "", song_url: str = "", fetch: bool = False,
                force: bool = False) -> dict:
    """v0.7.0(BL-06) 누락건 등록: 동기화로 못 찾은 게시물을 사용자가 직접 기록한다.
    주소가 있으면 주소 기준으로 한 줄만(기존 add_by_url — 이미 있으면 빈 정보만 보완), 없으면 제목·게시일로 기록한다.
    입력하지 않은 정보는 만들지 않는다(게시일·곡을 모르면 비워 둠). 작업 연결·추천곡도 함께 기록할 수 있다.
    v0.7.1(BUG-04): 작업·편 번호·게시일·주소를 저장 전에 모두 확인하고, 게시물·추천곡·작업 연결을 한 트랜잭션으로 —
    하나라도 실패하면 아무것도 남기지 않는다(부분 저장 없음)."""
    from . import music
    title = (title or "").strip()[:200]
    url = (url or "").strip()
    pk = parse_post_url(url) if url else None
    if url and not pk:
        raise BlogError("네이버 블로그 게시물 주소(https://blog.naver.com/아이디/글번호)를 입력하세요.")
    if not url and not title:
        raise BlogError("게시물 주소가 없으면 제목을 입력하세요.")
    _manual_date(date)  # 형식 확인(틀리면 저장 전 거부)
    if (artist or "").strip() and not (song or "").strip():
        raise BlogError("가수를 적었다면 곡명도 입력하세요.")
    existing = _row(*pk) if pk else None
    jid, pt = _check_target(job_id, part, existing["id"] if existing else None)
    if not url:
        key = _title_key(title)
        dup = [x for x in db.q("SELECT * FROM blog_posts WHERE link_state!='merged'") if _title_key(x["title"]) == key]
        if dup and not force:
            raise BlogDuplicate(dup)
    pre = _fetch_page(*pk) if (pk and fetch) else None  # 접속은 트랜잭션 밖에서
    with db.tx():
        if url:
            r = add_by_url(url, fetch=False, title=title, date=date, category=category, artist=artist, song=song, song_url=song_url,
                           prefetched=pre, auto=jid is None)
            post, created, err = r["post"], r["created"], r["fetch_error"]
        else:
            d, src = _manual_date(date)
            try:
                bid = blog_id()
            except BlogError:
                bid = ""
            with db.tx() as c:
                cur = c.execute("INSERT INTO blog_posts(blog_id, log_no, url, title, category_name, published_at, date_source, source, created_at, updated_at)"
                                " VALUES(?,?,?,?,?,?,?,?,?,?)", (bid, "", "", title, (category or "").strip()[:60], d, src if d else "",
                                                                 "manual", db.now(), db.now()))
            post = db.q1("SELECT * FROM blog_posts WHERE id=?", (cur.lastrowid,))
            created, err = True, None
            if (song or "").strip():
                music.record_post_song(post, (artist or "").strip(), song.strip(), (song_url or "").strip(), checked=True)
                with db.tx() as c:
                    c.execute("UPDATE blog_posts SET music_state='found', music_line=? WHERE id=?",
                              (f"{artist.strip()} – {song.strip()}" if (artist or "").strip() else song.strip(), post["id"]))
        if jid:
            post = link(post["id"], jid, pt)
    return {"post": db.q1("SELECT * FROM blog_posts WHERE id=?", (post["id"],)), "created": created, "fetch_error": err,
            "merge_candidates": merge_candidates(post["id"])}


# ───────────────────────── v0.7.1(BUG-09) 직접 등록(링크 없음) ↔ 동기화로 찾은 실제 게시물
def _words(t: str) -> set[str]:
    return {_norm(w) for w in re.split(r"[\s\[\]|｜·,()]+", t or "") if len(w) >= 2 and _norm(w)}


def merge_candidates(manual_id: int | None = None) -> list[dict]:
    """주소 없이 직접 등록한 게시물과 같은 글일 수 있는 실제 게시물 후보(제목·게시일·카테고리로 점수).
    자동으로 합치지 않는다 — 사용자가 보고 ‘같은 게시물’로 확인할 때만 merge_manual. 제목 근거가 없으면(날짜·카테고리만 같음) 후보로도 내지 않는다."""
    manual = db.q("SELECT * FROM blog_posts WHERE log_no='' AND link_state!='merged'" + (" AND id=?" if manual_id else ""),
                  (manual_id,) if manual_id else ())
    if not manual:
        return []
    real = db.q("SELECT * FROM blog_posts WHERE log_no!='' AND link_state!='merged'")
    out = []
    for m in manual:
        mk, mw = _title_key(m["title"]), _words(m["title"])
        cands = []
        for r in real:
            reasons, score = [], 0
            if mk and _title_key(r["title"]) == mk:
                score += 3
                reasons.append("제목 같음")
            else:
                hit = mw & _words(r["title"])
                if len(hit) >= 2:
                    score += 1 + (len(hit) >= 3)
                    reasons.append(f"제목 낱말 {len(hit)}개 겹침")
            if not reasons:
                continue  # 제목 근거 없음 — 날짜·카테고리만으로는 후보로도 내지 않음
            if m["published_at"] and r["published_at"] and str(m["published_at"])[:10] == str(r["published_at"])[:10]:
                score += 2
                reasons.append("게시일 같음")
            if m["category_name"] and r["category_name"] and _norm(m["category_name"]) == _norm(r["category_name"]):
                score += 1
                reasons.append("카테고리 같음")
            if score < 3:
                continue
            block = ""
            if m["job_id"] and r["job_id"] and (m["job_id"], m["part"]) != (r["job_id"], r["part"]):
                block = f"실제 게시물이 다른 작업(#{r['job_id']} {r['part']}편)에 연결되어 있어 합칠 수 없습니다 — 연결을 먼저 정리하세요."
            cands.append({"id": r["id"], "title": r["title"], "url": r["url"], "published_at": r["published_at"],
                          "category_name": r["category_name"], "job_id": r["job_id"], "part": r["part"], "score": score,
                          "reasons": reasons, "blocked": block})
        if cands:
            out.append({"manual": {k: m[k] for k in ("id", "title", "published_at", "category_name", "job_id", "part", "music_line")},
                        "candidates": sorted(cands, key=lambda x: -x["score"])[:3]})
    return out


def merge_manual(manual_id: int, post_id: int) -> dict:
    """사용자가 확인한 ‘같은 게시물’ 합치기: 직접 등록한 기록(작업 연결·추천곡 이력·폴더 연결 보존)에 실제 게시물의 글 번호·주소·게시일을 넣고,
    동기화로 따로 생긴 줄은 지우지 않고 ‘합쳐짐’으로 남긴다(목록·게시일·폴더 계산에서 빠짐). 다음 동기화는 합친 줄을 갱신한다."""
    from . import music
    with db.tx() as c:
        m = db.q1("SELECT * FROM blog_posts WHERE id=?", (manual_id,))
        r = db.q1("SELECT * FROM blog_posts WHERE id=?", (post_id,))
        if not m or m["log_no"] or m["link_state"] == "merged":
            raise BlogError("주소 없이 직접 등록한 게시물 기록이 아닙니다(이미 합쳤을 수 있음).")
        if not r or not r["log_no"] or r["link_state"] == "merged" or r["id"] == m["id"]:
            raise BlogError("합칠 실제 게시물(글 번호가 있는 기록)을 찾을 수 없습니다.")
        if m["job_id"] and r["job_id"] and (m["job_id"], m["part"]) != (r["job_id"], r["part"]):
            raise BlogError(f"실제 게시물이 다른 작업(#{r['job_id']} {r['part']}편)에 연결되어 있어 합치지 않았습니다 — 연결을 먼저 정리하세요.")
        job_id = m["job_id"] or r["job_id"]
        part = m["part"] if m["job_id"] else r["part"]
        pub, src = _better_date(m["published_at"], m["date_source"], r["published_at"], r["date_source"])
        now = db.now()
        c.execute("UPDATE blog_posts SET log_no='', job_id=NULL, part=NULL, link_state='merged', note=?, updated_at=? WHERE id=?",
                  (f"게시물 기록 #{manual_id}(직접 등록)과 같은 게시물로 합침 · 원래 글 번호 {r['log_no']}", now, r["id"]))
        c.execute("UPDATE blog_posts SET blog_id=?, log_no=?, url=?, title=?, category_no=?, category_name=?, published_at=?, date_source=?,"
                  " job_id=?, part=?, link_state=CASE WHEN ? IS NULL THEN link_state ELSE COALESCE(NULLIF(link_state,''),'manual') END,"
                  " music_state=CASE WHEN music_state='' THEN ? ELSE music_state END, music_line=CASE WHEN music_line='' THEN ? ELSE music_line END,"
                  " music_url=CASE WHEN music_url='' THEN ? ELSE music_url END, music_checked_at=COALESCE(music_checked_at, ?),"
                  " folder_path=CASE WHEN folder_path='' THEN ? ELSE folder_path END,"
                  " note=TRIM(note || ' ' || ?), updated_at=? WHERE id=?",
                  (r["blog_id"], r["log_no"], r["url"], r["title"] or m["title"], r["category_no"], r["category_name"] or m["category_name"],
                   pub, src, job_id, part, job_id, r["music_state"], r["music_line"], r["music_url"], r["music_checked_at"], r["folder_path"],
                   f"(동기화 기록 #{r['id']}과 합침 · 직접 등록 제목: {m['title']})"[:300], now, manual_id))
        mine = {u["music_id"] for u in db.q("SELECT music_id FROM music_uses WHERE post_id=? AND state IN ('reserved','produced','published')", (manual_id,))}
        conflict = []
        for u in db.q("SELECT * FROM music_uses WHERE post_id=? AND state IN ('reserved','produced','published')", (r["id"],)):
            if u["music_id"] in mine:  # 같은 곡 기록이 이미 있음 — 동기화 쪽 중복 기록은 사용 안 함으로(행은 남김)
                c.execute("UPDATE music_uses SET state='released', updated_at=? WHERE id=?", (now, u["id"]))
            else:
                c.execute("UPDATE music_uses SET post_id=?, job_id=CASE WHEN pick='blog' THEN COALESCE(job_id, ?) ELSE job_id END,"
                          " part=CASE WHEN pick='blog' AND job_id IS NULL THEN COALESCE(?, part) ELSE part END, updated_at=? WHERE id=?",
                          (manual_id, job_id, part, now, u["id"]))
                if mine:
                    conflict.append(u["music_id"])
        c.execute("UPDATE folder_links SET post_id=?, updated_at=? WHERE post_id=?", (manual_id, now, r["id"]))
        if job_id:
            _sync_publish_status(job_id)
    merged = db.q1("SELECT * FROM blog_posts WHERE id=?", (manual_id,))
    if job_id:
        try:
            music.link_post_uses(merged)
        except Exception:  # noqa: BLE001 — 음악 기록 맞추기 실패가 합치기를 되돌리지 않게(기록은 그대로)
            pass
    return {"post": merged, "merged_from": post_id,
            "music_conflict": bool(conflict),
            "message": ("두 기록의 추천곡이 다릅니다 — 게시물의 ‘곡 입력’으로 실제 곡을 확인해 주세요." if conflict else "")}


def _manual_date(s: str) -> tuple[str | None, str]:
    s = (s or "").strip()
    if not s:
        return None, ""
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d", "%Y.%m.%d", "%Y. %m. %d.", "%Y/%m/%d"):
        try:
            d = datetime.strptime(s, fmt)
            return (d.isoformat(timespec="minutes") if "%H" in fmt else d.date().isoformat()), "manual"
        except ValueError:
            continue
    v, _ = parse_kdate(s)
    if v:
        return v, "manual"
    raise BlogError(f"게시일 형식을 알 수 없습니다: {s} (예: 2026-11-27)")


CSV_COLUMNS = ["게시물 주소", "제목", "게시일", "블로그 카테고리", "아티스트", "곡명", "곡 링크"]
_ALIASES = {"게시물 주소": ("게시물 주소", "url", "주소", "게시물url", "링크"), "제목": ("제목", "title", "게시물 제목"),
            "게시일": ("게시일", "날짜", "date", "실제 게시일"), "블로그 카테고리": ("블로그 카테고리", "카테고리", "category"),
            "아티스트": ("아티스트", "가수", "artist"), "곡명": ("곡명", "곡", "노래", "title_song", "song"), "곡 링크": ("곡 링크", "곡링크", "song_url", "유튜브")}


def template_csv() -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_COLUMNS)
    w.writerow(["https://blog.naver.com/아이디/123456789012", "(예시) 게시물 제목", "2026-11-27", "국내여행", "가수", "곡명", "https://www.youtube.com/watch?v=..."])
    return ("﻿" + buf.getvalue()).encode("utf-8")


def _rows_from_upload(name: str, data: bytes) -> list[dict]:
    if name.lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        it = ws.iter_rows(values_only=True)
        head = [str(x or "").strip() for x in next(it, [])]
        rows = [dict(zip(head, ["" if v is None else (v.strftime("%Y-%m-%d") if hasattr(v, "strftime") else str(v)) for v in r])) for r in it]
        wb.close()
    else:
        text = data.decode("utf-8-sig", errors="replace")
        rows = list(csv.DictReader(io.StringIO(text)))
    out = []
    for r in rows:
        norm = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
        o = {}
        for col, names in _ALIASES.items():
            o[col] = next((norm[n.lower()] for n in names if n.lower() in norm and norm[n.lower()]), "")
        if any(o.values()) and not o["제목"].startswith("(예시)"):
            out.append(o)
    return out


def import_file(name: str, data: bytes) -> dict:
    """CSV/Excel 가져오기: 줄마다 게시물(주소 필수) + 선택적으로 곡. 같은 게시물·같은 곡은 다시 만들지 않는다(접속하지 않음)."""
    from . import music
    rows = _rows_from_upload(name, data)
    if not rows:
        raise BlogError("가져올 줄이 없습니다. 첫 줄에 " + ", ".join(CSV_COLUMNS) + " 머리글이 있어야 합니다.")
    rep = {"rows": len(rows), "posts_new": 0, "posts_updated": 0, "songs": 0, "songs_new": 0, "errors": []}
    for i, r in enumerate(rows, start=2):
        try:
            p = parse_post_url(r["게시물 주소"])
            if not p:
                raise BlogError("게시물 주소가 네이버 블로그 글 주소가 아닙니다")
            d, src = _manual_date(r["게시일"])
            row, created = upsert_post(p[0], p[1], title=r["제목"], category_name=r["블로그 카테고리"], date=d,
                                       date_source="csv" if src else "", source="csv")
            rep["posts_new" if created else "posts_updated"] += 1
            if r["곡명"]:
                res = music.record_post_song(row, r["아티스트"], r["곡명"], r["곡 링크"], checked=True)
                rep["songs"] += 1
                rep["songs_new"] += bool(res.get("new_song"))
        except (BlogError, ValueError) as e:
            rep["errors"].append(f"{i}행: {e}")
    rep["linked"] = auto_link()
    return rep


def set_post_music(post_id: int, artist: str, title: str, url: str = "") -> dict:
    """‘확인 필요’ 게시물의 곡을 사용자가 직접 확인해 입력"""
    from . import music
    p = db.q1("SELECT * FROM blog_posts WHERE id=?", (post_id,))
    if not p:
        raise BlogError("게시물을 찾을 수 없습니다.")
    if not title.strip():
        raise BlogError("곡명을 입력하세요.")
    res = music.record_post_song(p, artist.strip(), title.strip(), url.strip(), checked=True)
    with db.tx() as c:
        c.execute("UPDATE blog_posts SET music_state='found', music_line=?, updated_at=? WHERE id=?",
                  (f"{artist.strip()} – {title.strip()}" if artist.strip() else title.strip(), db.now(), post_id))
    return res


def list_posts() -> list[dict]:
    return db.q("SELECT p.*, j.title AS job_title FROM blog_posts p LEFT JOIN jobs j ON j.id=p.job_id WHERE p.link_state!='merged'"
                " ORDER BY COALESCE(p.published_at, '') DESC, p.id DESC")
