"""음악 관리(v0.4.0): 게시물별 ‘🎧 오늘의 아래 PICK’ 추천곡 목록·사용 이력.

상태(곡 단위, 사용 이력에서 계산)
- unused(미사용) · reserved(제작 예약·사용 예정) · produced(원고 제작 완료) · published(게시 완료)
- AI 제작 성공 = produced. 실제 네이버 게시는 사용자가 ‘게시완료’로 바꿀 때만 published(자동 감지·로그인·크롤링 없음).

원칙
- 무작위 선택은 미사용 곡에서만(다른 작업에 예약·제작·게시된 곡 제외). 모자라면 있는 만큼만 배정하고 알린다.
  이미 쓴 곡을 반복 추천하거나 없는 곡·링크를 만들지 않는다.
- 직접 지정한 곡이 우선. 이미 사용한 곡은 사용자가 확인했을 때만 다시 쓴다(allow_reuse).
- 제작 실패·취소 → 자동 선택 예약만 되돌림(직접 지정은 유지). 작업 삭제 → 게시되지 않은 사용 이력은 되돌림, 게시 이력은 남김.
- (v0.4.1) 사용 이력은 실제 원고의 곡(제목·가수)을 기준으로 맞춘다. 예약 곡과 원고 곡이 다르면 예약 곡을 ‘제작 완료’로 바꾸지 않고
  사용자 확인(원고 곡으로 기록 / 곡만 바꾸기)을 기다린다. 원고 없이 예약만 된 곡은 게시 완료가 되지 않는다.
  게시 이력이 있는 곡은 삭제할 수 없다(이력 보존). 등록·예약은 DB 잠금 안에서 검사와 기록을 함께 한다(동시 실행 안전).
- (v0.7.0) 사용자가 직접 정한 상태(music.manual_state)가 있으면 화면·무작위 선택은 그 상태를 따른다. 자동 기록(사용 이력)은
  manual_state를 바꾸지 않는다(‘자동 기록 따르기’로 사용자가 직접 해제). 수동 ‘미사용’ 곡도 그 뒤 새로 예약되면 다른 작업에 주지 않는다.
  scope: blog(블로그 추천곡) / shorts(쇼츠 음악 — 블로그 추천곡 선택에서 제외, 음원 파일은 다루지 않음).
"""
from __future__ import annotations

import random
import re
import unicodedata

from . import db

STATE_LABEL = {"unused": "미사용", "reserved": "사용 예정", "produced": "원고 제작 완료", "published": "게시 완료"}
# v0.6.1 게시 확인 근거(music_uses.verify): 실제 게시물에서 곡 확인 / 사용자가 직접 확인 / 작업을 게시 완료로 직접 표시 /
# 게시물은 연결됐지만 곡은 아직 확인 못 함(게시 완료로 세지 않음) / 이전 버전 기록
VERIFY_LABEL = {"post": "게시물에서 확인", "user": "사용자 확인", "status": "게시 완료로 직접 표시",
                "pending": "게시물 연결 · 곡 확인 필요", "": "이전 기록"}
ACTIVE = ("reserved", "produced", "published")
SCOPES = {"blog": "블로그 음악", "shorts": "쇼츠 음악"}
SHORTS_PLATFORMS = {"reels": "인스타 릴스", "youtube": "유튜브 쇼츠", "clip": "네이버 클립"}
_RANK = {"unused": 0, "reserved": 1, "produced": 2, "published": 3}
SEP_RE = re.compile(r"\s+[–—-]\s+")
URL_IN_RE = re.compile(r"https?://[^\s)\]]+")
_MD_LINK_RE = re.compile(r"\[([^\]\n]*)\]\(\s*(https?://[^\s)]+)\s*\)")  # [글](주소)


def _trim_sep(text: str) -> str:
    """링크를 뺀 뒤 남은 구분 기호·빈 괄호 정리"""
    t = re.sub(r"\(\s*\)|\[\s*\]", "", text.replace("**", ""))
    return t.strip().strip("|:：·,").strip().rstrip("–—-").strip()


def _split_song_line(text: str) -> dict:
    """v0.4.2: 한 줄에서 곡 정보와 링크를 나눈다.
    form: md_song([가수 – 곡명](주소)) / md_label(가수 – 곡명 [듣기](주소)) / plain(가수 – 곡명 https://…) / none(링크 없음)"""
    t = text or ""
    for m in _MD_LINK_RE.finditer(t):
        if SEP_RE.search(m.group(1).replace("**", "")):
            return {"song": m.group(1).replace("**", "").strip(), "url": m.group(2), "form": "md_song", "token": m.group(0)}
    m = _MD_LINK_RE.search(t)
    if m:
        return {"song": _trim_sep(t[:m.start()] + t[m.end():]), "url": m.group(2), "form": "md_label", "token": m.group(0)}
    m = URL_IN_RE.search(t)
    if m:
        return {"song": _trim_sep(t[:m.start()] + t[m.end():]), "url": m.group(0), "form": "plain", "token": m.group(0)}
    return {"song": t.replace("**", "").strip(), "url": "", "form": "none", "token": ""}


class MusicError(ValueError):
    pass


class MusicShort(MusicError):
    """자동 음악 관리가 켜져 있는데 미사용 곡이 모자람 — 사용자가 처리 방법을 고르기 전에는 제작을 시작하지 않는다."""
    def __init__(self, parts: list[int], available: int, questionnaire: list[int] | None = None):
        self.parts, self.available, self.questionnaire = parts, available, list(questionnaire or [])
        qn = (f"질문지에 직접 적은 곡({', '.join(f'{p}편' for p in self.questionnaire)})을 먼저 배정하면 " if self.questionnaire else "")
        super().__init__(f"음악 목록에 미사용 곡이 모자랍니다({qn}{', '.join(f'{p}편' for p in parts)}에 배정할 곡 없음, 남은 미사용 곡 {available}곡). "
                         "추천곡 칸에서 곡을 직접 지정하거나, 음악 목록에 곡을 추가하거나, 해당 편은 기존 추천 방식(AI가 제작 기준대로 고름)을 쓰도록 선택하세요.")


def _n(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"\((?:feat|ft|with|prod)\.?[^)]*\)", "", s)  # 피처링 표기 차이
    return "".join(ch for ch in s if unicodedata.category(ch)[0] in ("L", "N"))


def _artist_key(a: str) -> str:
    a = unicodedata.normalize("NFKC", a or "")
    a = re.sub(r"\([^)]*\)", "", a)  # ‘이젤 (EJel)’ = ‘이젤’
    return _n(a)


def norm_key(title: str, artist: str, variant: str = "") -> str:
    return f"{_n(title)}|{_artist_key(artist)}|{_n(variant)}"


def same_song(found: dict, assigned: dict) -> bool:
    """원고의 곡과 기록된 곡이 같은지: 제목이 같고, 양쪽 모두 가수가 있으면 가수도 같아야 한다."""
    if not _n(found.get("title")) or _n(found.get("title")) != _n(assigned.get("title")):
        return False
    a, b = _artist_key(found.get("artist", "")), _artist_key(assigned.get("artist", ""))
    return not a or not b or a == b


def _label(r: dict) -> str:
    return (f"{r.get('artist')} – {r.get('title')}" if r.get("artist") else str(r.get("title") or "")).strip()


def _clean_url(u: str) -> str:
    u = (u or "").strip()
    if u and not re.match(r"^https?://", u):
        raise MusicError("링크는 http:// 또는 https:// 로 시작해야 합니다.")
    return u[:500]


def _row_state(uses: list[dict]) -> str:
    st = "unused"
    for u in uses:
        if u["state"] in ACTIVE and _RANK[u["state"]] > _RANK[st]:
            st = u["state"]
    return st


_SENTENCE_RE = re.compile(r"해\s?주|해줘|사용해|넣어|부탁|들어가는|틀어")


def looks_like_sentence(text: str) -> bool:
    """v0.7.0: 곡 제목·가수 칸에 요청 문장이 들어간 경우(질문지 자유 입력) — 곡으로 등록하지 않거나 ‘확인 필요’로 표시"""
    t = (text or "").strip()
    return len(t.split()) > 5 or bool(_SENTENCE_RE.search(t)) or " / " in t


def _uses_after(uses: list[dict], at: str | None, seq: int | None = None) -> list[dict]:
    """수동 상태를 정한 ‘뒤’에 생긴 사용 기록. v0.7.1(BUG-06): 기록 번호(manual_seq)로 비교한다 — 초 단위 시각 비교는
    같은 초에 생긴 새 예약을 놓쳤다. manual_seq가 없는 이전 기록(v0.7.0)만 시각으로 비교."""
    if seq is not None:
        return [u for u in uses if u["state"] in ACTIVE and int(u.get("id") or 0) > int(seq)]
    return [u for u in uses if u["state"] in ACTIVE and (not at or (u.get("updated_at") or "") > at)]


def _max_use_id(c) -> int:
    return c.execute("SELECT COALESCE(MAX(id), 0) FROM music_uses").fetchone()[0]


def _scope(r: dict | None) -> str:
    return (r or {}).get("scope") or "blog"


def require_blog(mid: int) -> dict:
    """v0.7.1(BUG-05): 블로그 추천곡 흐름(예약·직접 지정·질문지·곡 바꾸기·게시 기록)에는 블로그 음악만 — 쇼츠 음악은 거부"""
    r = get(mid)
    if _scope(r) != "blog":
        raise MusicError(f"‘{_label(r)}’은(는) 쇼츠 음악이라 블로그 추천곡으로 쓸 수 없습니다(블로그 음악으로 따로 등록하세요).")
    return r


def effective_state(row: dict, uses: list[dict]) -> str:
    """수동 상태가 있으면 그 상태, 없으면 사용 이력에서 계산한 상태.
    v0.7.1(BUG-06): 수동 ‘미사용’ 뒤에 새로 예약·사용된 기록이 있으면 그 기록의 상태(목록에서 ‘미사용’으로 남아 다시 고르지 않게)."""
    m = row.get("manual_state") or ""
    if m == "unused":
        after = _uses_after(uses, row.get("manual_at"), row.get("manual_seq"))
        return _row_state(after) if after else "unused"
    return m if m in STATE_LABEL else _row_state(uses)


def list_music(q: str = "", state: str = "", scope: str = "") -> dict:
    rows = db.q("SELECT * FROM music ORDER BY id DESC")
    if scope in SCOPES:
        rows = [r for r in rows if (r.get("scope") or "blog") == scope]
    uses = db.q("SELECT u.*, j.title AS job_title FROM music_uses u LEFT JOIN jobs j ON j.id=u.job_id ORDER BY u.id")
    by: dict[int, list] = {}
    for u in uses:
        by.setdefault(u["music_id"], []).append(u)
    out = []
    qn = _n(q)
    for r in rows:
        us = by.get(r["id"], [])
        r["scope"] = r.get("scope") or "blog"
        r["extra"] = db.jload(r.get("extra"))
        r["auto_state"] = _row_state(us)
        r["state"] = effective_state(r, us)
        r["manual"] = bool(r.get("manual_state"))
        r["state_label"] = STATE_LABEL[r["state"]]
        r["auto_state_label"] = STATE_LABEL[r["auto_state"]]
        r["suspect"] = looks_like_sentence(r["title"]) or looks_like_sentence(r["artist"])
        r["uses"] = [u for u in us if u["state"] in ACTIVE]
        last = max((u for u in r["uses"]), key=lambda u: u["id"], default=None)
        r["post_title"] = (last or {}).get("post_title") or (last or {}).get("job_title") or ""
        r["post_url"] = (last or {}).get("post_url") or ""
        r["published_at"] = max((u["published_at"] for u in r["uses"] if u.get("published_at")), default=None)
        pub = [u for u in r["uses"] if u["state"] == "published"]  # v0.6.0 실제 게시 기준 사용 횟수
        r["use_count"] = len(pub)
        r["last_used"] = max((u["published_at"] for u in pub if u.get("published_at")), default=None)
        r["posts"] = [{"title": u.get("post_title") or u.get("job_title") or "", "url": u.get("post_url") or "",
                       "published_at": u.get("published_at"), "post_id": u.get("post_id"), "job_id": u.get("job_id"),
                       "use_id": u["id"], "editable": use_edit_scope(u) == "direct",
                       "verify": u.get("verify") or "", "verify_label": VERIFY_LABEL.get(u.get("verify") or "", "")} for u in pub]
        # 게시물은 연결됐지만 곡을 확인하지 못한 기록(원고에만 있는 곡) — 게시 완료로 세지 않고 확인을 기다린다
        r["pending"] = [{"use_id": u["id"], "title": u.get("post_title") or u.get("job_title") or "", "url": u.get("post_url") or "",
                         "job_id": u.get("job_id"), "part": u.get("part")}
                        for u in r["uses"] if u["state"] == "produced" and (u.get("verify") or "") == "pending"]
        if r["state"] == "produced" and r["pending"] and not r["manual"]:
            r["state_label"] = VERIFY_LABEL["pending"]
        # 관련 게시물·작업(최근 사용 기록) — 화면의 ‘관련 게시물’ 칸
        r["related"] = [{"job_id": u.get("job_id"), "part": u.get("part"), "title": u.get("post_title") or u.get("job_title") or "",
                         "url": u.get("post_url") or "", "state": u["state"], "state_label": STATE_LABEL[u["state"]]}
                        for u in r["uses"]][-5:]
        out.append(r)
    counts = {k: sum(1 for r in out if r["state"] == k) for k in STATE_LABEL}
    if qn:
        out = [r for r in out if qn in _n(r["title"]) or qn in _n(r["artist"])]
    if state in STATE_LABEL:
        out = [r for r in out if r["state"] == state]
    return {"items": out, "total": len(rows), "counts": counts}


def get(mid: int) -> dict:
    r = db.q1("SELECT * FROM music WHERE id=?", (mid,))
    if not r:
        raise MusicError("곡을 찾을 수 없습니다.")
    return r


def find_dup(title: str, artist: str, variant: str = "", exclude: int | None = None, scope: str = "blog") -> dict:
    """같은 곡(정규화 키 동일)과 비슷한 곡(제목만 같음 — 다른 가수·커버일 수 있음). v0.7.0: 같은 구분(블로그/쇼츠) 안에서만"""
    key = norm_key(title, artist, variant)
    sc = scope if scope in SCOPES else "blog"
    same = [r for r in db.q("SELECT * FROM music WHERE norm_key=?", (key,)) if r["id"] != exclude and (r.get("scope") or "blog") == sc]
    tn = _n(title)
    similar = [r for r in db.q("SELECT * FROM music") if r["id"] != exclude and r["norm_key"] != key and _n(r["title"]) == tn
               and (r.get("scope") or "blog") == sc]
    return {"same": same, "similar": similar}


def _clean_extra(extra: dict | None) -> dict:
    """쇼츠 곡 부가 정보: 사용한 영상(이름·주소)·플랫폼별 사용 여부만 보관(음원 파일은 다루지 않음)"""
    e = extra if isinstance(extra, dict) else {}
    out = {"video": str(e.get("video") or "").strip()[:200]}
    vu = str(e.get("video_url") or "").strip()
    out["video_url"] = vu[:500] if re.match(r"^https?://", vu) else ""
    out["platforms"] = {k: bool((e.get("platforms") or {}).get(k)) for k in SHORTS_PLATFORMS}
    return out


def add(title: str, artist: str = "", url: str = "", note: str = "", variant: str = "", allow_similar: bool = True,
        scope: str = "blog", extra: dict | None = None, state: str = "") -> dict:
    title, artist, variant = (title or "").strip()[:200], (artist or "").strip()[:200], (variant or "").strip()[:60]
    if not title:
        raise MusicError("곡 제목을 입력하세요.")
    url = _clean_url(url)
    scope = scope if scope in SCOPES else "blog"
    if state and state not in STATE_LABEL:
        raise MusicError("알 수 없는 상태입니다.")
    with db.tx() as c:  # 같은 잠금 안에서 중복 검사와 등록(동시에 같은 곡을 두 번 등록하지 않게)
        d = find_dup(title, artist, variant, scope=scope)
        if d["same"]:
            raise MusicError(f"이미 등록된 곡입니다: {d['same'][0]['artist']} – {d['same'][0]['title']}")
        if d["similar"] and not allow_similar:
            raise MusicError("제목이 같은 다른 곡이 있습니다(가수·커버 버전이 다르면 ‘구분’ 칸에 적어 등록하세요).")
        cur = c.execute("INSERT INTO music(title, artist, url, variant, norm_key, note, scope, extra, manual_state, manual_at, manual_seq,"
                        " created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (title, artist, url, variant, norm_key(title, artist, variant), (note or "")[:500], scope,
                         db.jdump(_clean_extra(extra)) if scope == "shorts" else "{}", state, db.now() if state else None,
                         _max_use_id(c) if state else None, db.now(), db.now()))
    return get(cur.lastrowid) | {"similar": d["similar"]}


def find_or_add(title: str, artist: str = "", url: str = "", note: str = "") -> int:
    """같은 곡이 있으면 그 곡, 없으면 등록(검사·등록을 한 잠금 안에서)"""
    url = (url or "").strip()
    if not re.match(r"^https?://", url):  # 형식이 틀린 링크는 버린다(예외로 바깥 트랜잭션을 되돌리지 않게)
        url = ""
    with db.tx():
        d = find_dup(title, artist)
        if d["same"]:
            return d["same"][0]["id"]
        return add(title, artist, url, note)["id"]


def update(mid: int, **kv) -> dict:
    """곡 정보 수정. v0.7.0: swap=True면 제목↔가수를 바꾼다(질문지에서 거꾸로 등록된 곡), scope·쇼츠 부가 정보·수동 상태(state)도 함께.
    state: 상태 이름이면 수동 상태로 고정, 'auto'면 수동 상태 해제(사용 이력 기준)."""
    r = get(mid)
    title = (kv.get("title", r["title"]) or "").strip()[:200]
    artist = (kv.get("artist", r["artist"]) or "").strip()[:200]
    if kv.get("swap"):
        title, artist = artist, title
    variant = (kv.get("variant", r["variant"]) or "").strip()[:60]
    if not title:
        raise MusicError("곡 제목을 입력하세요.")
    url = _clean_url(kv.get("url", r["url"]))
    scope = kv.get("scope") or r.get("scope") or "blog"
    if scope not in SCOPES:
        raise MusicError("알 수 없는 음악 구분입니다.")
    extra = _clean_extra(kv["extra"]) if "extra" in kv else db.jload(r.get("extra"))
    st = kv.get("state")
    if st is not None and st not in STATE_LABEL and st not in ("auto", ""):
        raise MusicError("알 수 없는 상태입니다.")
    if scope != _scope(r) and db.q1("SELECT id FROM music_uses WHERE music_id=? AND state IN ('reserved','produced','published')", (mid,)):
        raise MusicError("블로그 게시물에 예약·사용된 기록이 있는 곡은 구분을 바꿀 수 없습니다(사용 기록 보존). "
                         "쇼츠에도 쓰려면 쇼츠 음악으로 따로 등록하세요 — 같은 곡도 구분별로 상태·이력이 따로 관리됩니다.")
    with db.tx() as c:
        if find_dup(title, artist, variant, exclude=mid, scope=scope)["same"]:
            raise MusicError("같은 곡이 이미 등록되어 있습니다.")
        c.execute("UPDATE music SET title=?, artist=?, url=?, variant=?, norm_key=?, note=?, scope=?, extra=?, updated_at=? WHERE id=?",
                  (title, artist, url, variant, norm_key(title, artist, variant), (kv.get("note", r["note"]) or "")[:500],
                   scope, db.jdump(extra if scope == "shorts" else {}), db.now(), mid))
        if st is not None:
            m = st if st in STATE_LABEL else ""
            c.execute("UPDATE music SET manual_state=?, manual_at=?, manual_seq=? WHERE id=?",
                      (m, db.now() if m else None, _max_use_id(c) if m else None, mid))
    return get(mid)


def set_state(mid: int, state: str) -> dict:
    """사용자가 상태를 직접 정한다(자동 기록이 덮어쓰지 않음). 'auto'는 직접 정한 상태를 해제."""
    return update(mid, state=state)


def delete(mid: int) -> dict:
    get(mid)
    with db.tx() as c:
        act = db.q("SELECT state FROM music_uses WHERE music_id=? AND state IN ('reserved','produced','published')", (mid,))
        if any(u["state"] == "published" for u in act):
            raise MusicError("게시 완료 기록이 있는 곡은 지울 수 없습니다(어느 게시물에 쓴 곡인지 기록을 보존합니다). "
                             "정보가 틀렸다면 ‘수정’으로 고치세요.")
        if act:
            raise MusicError("작성 중인 작업에 예약·사용된 곡은 지울 수 없습니다. 작업에서 곡을 바꾼 뒤 지우세요.")
        c.execute("DELETE FROM music WHERE id=?", (mid,))
    return {"deleted": True}


def parse_line(line: str) -> dict | None:
    """‘가수 – 곡명 | 링크 | 메모’ 또는 ‘가수 - 곡명 https://…’ 한 줄"""
    line = (line or "").strip().lstrip("-*•·").strip()
    if not line or line.startswith("#"):
        return None
    parts = [p.strip() for p in line.split("|")]
    head = parts[0]
    url = next((p for p in parts[1:] if p.startswith("http")), "")
    sp = _split_song_line(head)  # v0.4.2: 같은 줄 링크·[글](주소)·[가수 – 곡명](주소)
    if sp["url"]:
        url = url or sp["url"]
        head = sp["song"]
    note = next((p for p in parts[1:] if p and not p.startswith("http")), "")
    sp = SEP_RE.split(head, maxsplit=1)
    if len(sp) == 2:
        artist, title = sp[0].strip(), sp[1].strip()
    else:
        artist, title = "", head
    return {"artist": artist, "title": title, "url": url, "note": note} if title else None


def bulk_add(text: str, published: bool = False) -> dict:
    added, skipped = [], []
    for line in (text or "").splitlines():
        p = parse_line(line)
        if not p:
            continue
        try:
            r = add(p["title"], p["artist"], p["url"], p["note"])
            added.append(r)
            if published:
                _use(r["id"], None, 1, "imported", "published", post_title="(이전 게시물)", published_at=db.now())
        except MusicError as e:
            skipped.append({"line": line.strip()[:120], "reason": str(e)})
    return {"added": len(added), "skipped": skipped}


def mark_external(mid: int, post_title: str = "", post_url: str = "", published_at: str = "") -> dict:
    """앱 밖에서 이미 게시한 곡(이전 게시물)으로 기록 — 무작위 선택에서 빠진다."""
    require_blog(mid)
    _use(mid, None, 1, "imported", "published", post_title=(post_title or "(이전 게시물)")[:200],
         post_url=_clean_url(post_url), published_at=(published_at or db.now())[:30])
    return get(mid)


def _use(mid, job_id, part, pick, state, post_title="", post_url="", published_at=None) -> int:
    """블로그 게시물 사용 기록(예약·제작·게시). v0.7.1(BUG-05): 쇼츠 음악은 여기에 기록하지 않는다(모든 경로의 마지막 방어선)."""
    require_blog(mid)
    with db.tx() as c:
        cur = c.execute("INSERT INTO music_uses(music_id, job_id, part, pick, state, post_title, post_url, published_at, created_at, updated_at)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?)", (mid, job_id, part, pick, state, post_title, post_url, published_at, db.now(), db.now()))
    return cur.lastrowid


def _job_uses(job_id: int) -> list[dict]:
    return db.q("SELECT u.*, m.title, m.artist, m.url FROM music_uses u JOIN music m ON m.id=u.music_id"
                " WHERE u.job_id=? AND u.state IN ('reserved','produced','published') ORDER BY u.part, u.id", (job_id,))


def available_ids(exclude_job: int | None = None) -> list[int]:
    """무작위 선택에 쓸 수 있는 블로그 곡. v0.7.0: 사용자가 ‘미사용’으로 정한 곡은 그 뒤 새 사용 기록이 없으면 다시 쓸 수 있고,
    다른 상태로 직접 정한 곡은 쓰지 않는다. 쇼츠 음악은 제외."""
    uses: dict[int, list] = {}
    for u in db.q("SELECT id, music_id, state, updated_at FROM music_uses WHERE state IN ('reserved','produced','published')"):
        uses.setdefault(u["music_id"], []).append(u)
    out = []
    for r in db.q("SELECT id, scope, manual_state, manual_at, manual_seq FROM music ORDER BY id"):
        if (r.get("scope") or "blog") != "blog":
            continue
        m = r.get("manual_state") or ""
        us = uses.get(r["id"], [])
        if m == "unused":
            if not _uses_after(us, r.get("manual_at"), r.get("manual_seq")):
                out.append(r["id"])
        elif not m and not us:
            out.append(r["id"])
    return out


# ───────────────────────── 작업과 연결
def questionnaire_songs(job: dict) -> dict[int, str]:
    """질문지의 추천곡 질문 답변 {편: 답변}. 사용자가 직접 적은 곡·분위기가 있으면 무작위 선택보다 우선한다."""
    from .categories import for_job
    try:
        cat = for_job(job)  # v0.9.0: 스펙 작업은 그 버전 질문지
    except Exception:  # noqa: BLE001
        return {}
    answers = db.jload(job["answers"])
    out: dict[int, str] = {}
    for sh in cat["questions"]["sheets"]:
        part = int(sh.get("repeat_index") or 1) if sh.get("repeat_group") else None
        for b in sh["blocks"]:
            if b.get("type") == "question" and re.search(r"추천곡|PICK", b.get("question") or ""):
                v = str(answers.get(f"{sh['name']}!{b['cell']}") or "").strip()
                if v:
                    out[part or 0] = v
    return out


def needed_parts(job: dict) -> list[int]:
    from .package import expected_posts
    try:
        e = expected_posts(job) or {}
    except Exception:  # noqa: BLE001
        e = {}
    n = e.get("exact") or e.get("min") or 1
    return list(range(1, max(1, min(int(n), 20)) + 1))


def job_status(job_id: int) -> dict:
    job = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job:
        raise MusicError("작업을 찾을 수 없습니다.")
    uses = _job_uses(job_id)
    parts = needed_parts(job)
    for u in uses:
        if u["part"] not in parts:
            parts.append(u["part"])
    qs = questionnaire_songs(job)
    rows = []
    for p in sorted(parts):
        u = next((x for x in reversed(uses) if x["part"] == p), None)  # 편마다 최신 기록
        q = qs.get(p) or qs.get(0)
        rows.append({"part": p, "use": u, "questionnaire": q,
                     "music": ({"id": u["music_id"], "title": u["title"], "artist": u["artist"], "url": u["url"],
                                "state": u["state"], "state_label": STATE_LABEL[u["state"]], "pick": u["pick"]} if u else None)})
    return {"parts": rows, "available": len(available_ids()),
            "library": db.q1("SELECT COUNT(*) n FROM music WHERE COALESCE(scope,'blog')='blog'")["n"],
            "fallback": sorted(fallback_parts(job))}


AUTO_NOTES = ("원고에서 자동 등록", "원고에서 확인 후 등록", "질문지에서 등록")


def curated_count() -> int:
    """사용자가 직접 넣은 곡 수(원고·질문지에서 앱이 자동 등록한 곡 제외). 0이면 음악 목록을 쓰지 않는 것으로 본다."""
    q = ",".join("?" * len(AUTO_NOTES))
    return db.q1(f"SELECT COUNT(*) n FROM music WHERE note NOT IN ({q}) AND COALESCE(scope,'blog')='blog'", AUTO_NOTES)["n"]


def fallback_parts(job: dict) -> set[int]:
    """사용자가 ‘기존 추천 방식’(AI가 제작 기준대로 곡을 고름)을 고른 편"""
    return {int(x) for x in (db.jload(job.get("extra")).get("music_fallback") or {}).get("parts", [])}


def set_fallback(job_id: int, parts: list[int], on: bool = True) -> dict:
    """미사용 곡이 모자랄 때 사용자가 고른 처리: 해당 편은 기존 추천 방식으로(선택 기록을 남김)"""
    with db.tx() as c:
        job = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
        if not job:
            raise MusicError("작업을 찾을 수 없습니다.")
        extra = db.jload(job["extra"])
        cur = set(int(x) for x in (extra.get("music_fallback") or {}).get("parts", []))
        cur = (cur | set(parts)) if on else (cur - set(parts))
        extra["music_fallback"] = {"parts": sorted(cur), "at": db.now()}
        c.execute("UPDATE jobs SET extra=? WHERE id=?", (db.jdump(extra), job_id))
    return job_status(job_id)


def _questionnaire_song(answer: str) -> dict | None:
    """질문지 답변이 ‘가수 – 곡명’ 형식이면 그 곡(분위기·‘추천받기’ 같은 답변은 None)"""
    text = (answer or "").strip()
    first = text.splitlines()[0] if text else ""
    if not first or not SEP_RE.search(first):
        return None
    head, _, memo = first.partition(" / ")  # v0.7.0: ‘가수 – 곡명 / 메모’ → 메모는 곡 제목에 넣지 않는다
    p = parse_line(head)
    if not p or not p.get("artist") or not p.get("title"):
        return None
    if looks_like_sentence(p["artist"]) or looks_like_sentence(p["title"]):
        return None  # 요청 문장(‘…에 ○○ 사용해주고’) — 곡으로 등록하지 않고 AI가 질문지 답변을 따른다
    if memo.strip():
        p["note"] = memo.strip()[:200]
    return p


def _plan(job_id: int, parts: list[int] | None = None) -> dict:
    """v0.4.2: 예약 계획(쓰지 않음). 부족 점검(shortage)과 실제 예약(auto_assign)이 같은 계산을 쓴다.
    1) 질문지에 ‘가수 – 곡명’으로 적은 곡을 먼저 반영하고 그 곡은 남은 곡 수에서 뺀다
       (질문지 곡이 미사용 곡이면 다른 편에 줄 수 없음 — 다편 제작에서 부족을 놓치던 원인).
    2) 같은 작업의 다른 편에 이미 있는 곡은 중복 배정하지 않는다(그 편은 일반 배정 대상).
    3) 남은 미사용 곡 = 어느 작업에도 예약·제작·게시되지 않은 곡 − 이번 질문지 곡."""
    job = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    st = job_status(job_id)
    fb = fallback_parts(job)
    own_ids = [r["use"]["music_id"] for r in st["parts"] if r["use"]]
    used_keys = {r["norm_key"] for r in db.q(f"SELECT norm_key FROM music WHERE id IN ({','.join('?' * len(own_ids))})", own_ids)} if own_ids else set()
    qplan, targets = [], []
    for r in st["parts"]:
        if r["use"] or (parts is not None and r["part"] not in parts):
            continue
        song = _questionnaire_song(r["questionnaire"]) if r["questionnaire"] else None
        if song:
            key = norm_key(song["title"], song["artist"])
            if key not in used_keys:
                used_keys.add(key)
                row = db.q1("SELECT id FROM music WHERE norm_key=? AND COALESCE(scope,'blog')='blog'", (key,))
                qplan.append({"part": r["part"], "song": song, "music_id": row["id"] if row else None})
                continue
            # 같은 곡이 이 작업의 다른 편에 이미 있음 → 이 편은 일반 배정 대상
        elif r["questionnaire"]:
            continue  # 분위기·‘추천받기’ 같은 답변: AI가 질문지 답변을 따른다(기존 방식)
        if r["part"] not in fb:
            targets.append(r["part"])
    taken = {q["music_id"] for q in qplan if q["music_id"]}
    pool = [m for m in available_ids() if m not in taken]
    return {"job": job, "st": st, "fb": fb, "qplan": qplan, "targets": targets, "pool": pool, "short": targets[len(pool):]}


def auto_assign(job_id: int, parts: list[int] | None = None, strict: bool = False) -> dict:
    """편별 추천곡 예약(편마다 다른 곡).
    1) 질문지에 ‘가수 – 곡명’으로 직접 적은 곡을 먼저 예약(사용자가 직접 정한 곡이므로 이미 쓴 곡이어도 그대로).
    2) 직접 지정·질문지 답변·‘기존 추천 방식’ 선택이 없는 편에 미사용 곡을 무작위 예약.
    strict=True(제작 시작 전): 곡이 모자란 편이 있으면 아무것도 예약하지 않고 MusicShort —
    사용자 선택 없이 AI 추천 방식으로 넘기지 않는다."""
    with db.tx():  # 검사·선택·기록을 한 잠금 안에서(다른 작업과 같은 곡을 동시에 고르지 않게)
        pl = _plan(job_id, parts)
        job, st, fb, targets = pl["job"], pl["st"], pl["fb"], pl["targets"]
        if strict and pl["short"] and curated_count():
            raise MusicShort(pl["short"], len(pl["pool"]), [q["part"] for q in pl["qplan"]])  # 아무것도 예약하지 않은 상태
        got, short, qdone = [], [], []
        for q in pl["qplan"]:
            song = q["song"]
            mid = find_or_add(song["title"], song["artist"], song.get("url", ""), "질문지에서 등록")
            uid = _use(mid, job_id, q["part"], "questionnaire", "reserved", post_title=job["title"])
            qdone.append({"part": q["part"], "music_id": mid, "use_id": uid})
        pool = [m for m in available_ids()]  # 질문지 곡 예약 뒤 다시 계산(같은 곡을 두 번 주지 않게)
        rnd = random.SystemRandom()
        rnd.shuffle(pool)
        for p in targets:
            if not pool:
                short.append(p)
                continue
            mid = pool.pop()
            uid = _use(mid, job_id, p, "auto", "reserved", post_title=job["title"])
            got.append({"part": p, "music_id": mid, "use_id": uid})
    return {"assigned": got, "short": short, "questionnaire": qdone, "fallback": sorted(fb),
            "skipped_questionnaire": [r["part"] for r in st["parts"] if r["questionnaire"] and not r["use"]
                                      and not any(q["part"] == r["part"] for q in qdone)]}


def shortage(job_id: int) -> dict:
    """제작 시작 전 점검(예약하지 않음): 자동 음악 관리로 곡을 배정해야 하는데 미사용 곡이 모자란 편"""
    pl = _plan(job_id)
    targets, fb, qparts = pl["targets"], pl["fb"], [q["part"] for q in pl["qplan"]]
    if not curated_count():
        # 사용자가 음악 목록에 곡을 넣은 적이 없으면(비어 있거나 원고에서 자동 등록된 곡만) 음악 관리를 쓰지 않는 것으로 보고
        # 기존 방식(질문지·제작 기준) 그대로 — v0.4.0 이전과 같음
        return {"parts": [], "available": 0, "needed": len(targets), "fallback": sorted(fb), "questionnaire": qparts, "empty": True}
    return {"parts": pl["short"], "available": len(pl["pool"]), "needed": len(targets), "fallback": sorted(fb),
            "questionnaire": qparts, "empty": False}


def release_uses(use_ids: list[int]) -> int:
    """이번 시도에서 만든 예약만 되돌린다(제작 시작 실패 등)"""
    if not use_ids:
        return 0
    with db.tx() as c:
        q = ",".join("?" * len(use_ids))
        return c.execute(f"UPDATE music_uses SET state='released', updated_at=? WHERE id IN ({q}) AND state='reserved'",
                         [db.now(), *use_ids]).rowcount


def assign(job_id: int, part: int, music_id: int | None = None, new: dict | None = None, allow_reuse: bool = False) -> dict:
    """직접 지정: 목록의 곡 또는 새 곡(자동 등록). 이미 사용한 곡은 allow_reuse=True일 때만."""
    job = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job:
        raise MusicError("작업을 찾을 수 없습니다.")
    with db.tx():  # 중복 검사·반납·예약을 한 잠금 안에서
        if new:
            d = find_dup(new.get("title", ""), new.get("artist", ""), new.get("variant", ""))
            music_id = d["same"][0]["id"] if d["same"] else add(new.get("title", ""), new.get("artist", ""), new.get("url", ""),
                                                                 new.get("note", ""), new.get("variant", ""))["id"]
        require_blog(music_id)
        if db.q1("SELECT id FROM music_uses WHERE job_id=? AND part=? AND state='published'", (job_id, part)):
            raise MusicError(f"{part}편은 이미 게시 완료로 기록되어 곡을 바꿀 수 없습니다. 게시 상태를 ‘미게시’로 바꾼 뒤 바꾸세요.")
        others = [u for u in db.q("SELECT * FROM music_uses WHERE music_id=? AND state IN ('reserved','produced','published')", (music_id,))
                  if not (u["job_id"] == job_id and u["part"] == part)]
        if others and not allow_reuse:
            st = STATE_LABEL[_row_state(others)]
            raise MusicError(f"이미 다른 게시물에 쓰인 곡입니다({st}). 같은 곡을 다시 쓰려면 확인 후 진행하세요.")
        release(job_id, part, only_unpublished=True)
        _use(music_id, job_id, part, "manual", "reserved", post_title=job["title"])
    if job["status"] in ("generated", "done") and db.q1("SELECT id FROM drafts WHERE job_id=? AND part=?", (job_id, part)):
        pass  # 원고가 이미 있으면 상태는 원고 반영(곡 바꾸기) 때 produced로 바꾼다
    return job_status(job_id)


def release(job_id: int, part: int | None = None, only_auto: bool = False, only_unpublished: bool = True) -> int:
    sql = "UPDATE music_uses SET state='released', updated_at=? WHERE job_id=? AND state IN (" + \
          ("'reserved'" if only_auto else "'reserved','produced'") + ")"
    args: list = [db.now(), job_id]
    if part is not None:
        sql += " AND part=?"
        args.append(part)
    if only_auto:
        sql += " AND pick='auto'"
    with db.tx() as c:
        return c.execute(sql, args).rowcount


def release_job(job_id: int) -> int:
    """작업 삭제: 게시되지 않은 예약·제작 이력은 되돌리고 게시 이력은 남긴다."""
    n = release(job_id)
    with db.tx() as c:
        c.execute("UPDATE music_uses SET job_id=NULL, updated_at=? WHERE job_id=? AND state='published'", (db.now(), job_id))
    return n


_CORNER_RE = re.compile(r"^(#{1,6}\s|\*\*\s*)?[^\w\s\[(\"'“‘]")  # 이모지 등으로 시작하는 다음 코너 제목


def pick_section(manuscript: str, pick_heading: str = "🎧 오늘의 아래 PICK") -> dict | None:
    """원고의 추천곡 코너에서 ‘가수 – 곡명’ 줄과 링크를 읽는다.
    반환: line(곡 줄 번호)·artist·title·url·url_line(링크 줄 번호 또는 None)·heading·end(코너 마지막 내용 줄 번호)"""
    from .review import TAG_LINE_RE, norm_text
    lines = (manuscript or "").replace("\r\n", "\n").split("\n")
    key = norm_text(pick_heading)
    start = next((i for i, l in enumerate(lines) if norm_text(l.replace("**", "")) == key), None)
    if start is None:
        return None
    song_i, song_sp, url, url_i, last = None, None, "", None, start
    for i in range(start + 1, min(len(lines), start + 12)):
        t = lines[i].strip().strip("\u200b")
        if not t:
            continue
        if TAG_LINE_RE.match(t) or re.match(r"^#{1,6}\s", t) or (song_i is not None and _CORNER_RE.match(t) and not URL_IN_RE.search(t)):
            break
        last = i
        sp = _split_song_line(t)
        if song_i is None and SEP_RE.search(sp["song"]):  # 곡 줄(링크가 같은 줄에 있어도)
            song_i, song_sp = i, sp
            if sp["url"] and not url:
                url, url_i = sp["url"], i
            continue
        if sp["url"] and not url:
            url, url_i = sp["url"], i
    if song_i is None:
        return None
    p = parse_line(song_sp["song"])
    return {"line": song_i, "artist": p["artist"], "title": p["title"], "url": url, "url_line": url_i,
            "heading": start, "end": last, "same_line": url_i == song_i, "form": song_sp["form"] if url_i == song_i else "none",
            "token": song_sp["token"] if url_i == song_i else "", "song_text": song_sp["song"]} if p else None


def _latest_drafts(job_id: int) -> list[dict]:
    return db.q("SELECT d.part, d.manuscript FROM drafts d JOIN (SELECT part, MAX(version) v FROM drafts WHERE job_id=? GROUP BY part) x"
                " ON d.part=x.part AND d.version=x.v WHERE d.job_id=?", (job_id, job_id))


def _pick_heading(job: dict) -> str:
    from .categories import for_job
    try:
        return (for_job(job, with_questions=False).get("review") or {}).get("pick_heading") or "🎧 오늘의 아래 PICK"
    except Exception:  # noqa: BLE001
        return "🎧 오늘의 아래 PICK"


def _part_use(job_id: int, part: int) -> dict | None:
    return db.q1("SELECT u.*, m.title, m.artist, m.url FROM music_uses u JOIN music m ON m.id=u.music_id"
                 " WHERE u.job_id=? AND u.part=? AND u.state IN ('reserved','produced','published') ORDER BY u.id DESC LIMIT 1",
                 (job_id, part))


def mark_produced(job_id: int) -> dict:
    """원고를 가져오거나 고친 뒤: 실제 원고의 곡(제목·가수)을 기준으로 편별 사용 이력을 맞춘다.
    - 예약 곡 = 원고 곡 → ‘원고 제작 완료’
    - 예약·제작 곡 ≠ 원고 곡(또는 원고에서 곡을 못 찾음) → 예약 곡을 ‘제작 완료’로 바꾸지 않고(이미 제작 완료였다면 ‘사용 예정’으로 되돌림)
      불일치로 알린다. 사용자가 ‘원고 곡으로 기록’(accept_found)하거나 ‘곡만 바꾸기’로 맞출 때까지 기다린다.
    - 앱이 원고에서 읽어 기록한 곡(detected)은 원고가 바뀌면 새 곡으로 다시 기록한다.
    - 게시 완료 기록은 바꾸지 않는다."""
    job = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job:
        return {}
    ph = _pick_heading(job)
    out = {"produced": [], "detected": [], "mismatch": []}
    with db.tx() as c:
        for d in _latest_drafts(job_id):
            sec = pick_section(d["manuscript"], ph)
            u = _part_use(job_id, d["part"])
            if u and u["state"] == "published":
                if sec and not same_song(sec, u):
                    out["mismatch"].append({"part": d["part"], "assigned": _label(u), "found": _label(sec)})
                continue
            if u and sec and same_song(sec, u):
                if u["state"] == "reserved":
                    c.execute("UPDATE music_uses SET state='produced', post_title=?, updated_at=? WHERE id=?", (job["title"], db.now(), u["id"]))
                    out["produced"].append(d["part"])
                continue
            if u and u["pick"] == "detected":  # 원고에서 읽은 기록 → 원고가 바뀌었으니 다시 읽는다
                c.execute("UPDATE music_uses SET state='released', updated_at=? WHERE id=?", (db.now(), u["id"]))
                u = None
            if u:  # 예약·직접 지정 곡과 원고 곡이 다름 → 사용자 확인 대기
                if u["state"] == "produced":
                    c.execute("UPDATE music_uses SET state='reserved', updated_at=? WHERE id=?", (db.now(), u["id"]))
                out["mismatch"].append({"part": d["part"], "assigned": _label(u), "found": _label(sec) if sec else ""})
                continue
            if sec:
                mid = find_or_add(sec["title"], sec["artist"], sec["url"], "원고에서 자동 등록")
                _use(mid, job_id, d["part"], "detected", "produced", post_title=job["title"])
                out["detected"].append(d["part"])
    return out


def mismatches(job_id: int) -> list[dict]:
    """예약·직접 지정한 곡과 실제 원고의 추천곡이 다른 편(제목·가수 기준)"""
    job = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job:
        return []
    ph = _pick_heading(job)
    out = []
    for d in _latest_drafts(job_id):
        u = _part_use(job_id, d["part"])
        if not u or u["pick"] == "detected":
            continue
        sec = pick_section(d["manuscript"], ph)
        if sec and not same_song(sec, u):
            out.append({"part": d["part"], "assigned": _label(u), "found": _label(sec), "state": u["state"]})
        elif not sec:
            out.append({"part": d["part"], "assigned": _label(u), "found": "(추천곡 코너에서 곡을 찾지 못함)", "state": u["state"]})
    return out


def accept_found(job_id: int, part: int) -> dict:
    """사용자가 ‘원고의 곡이 맞다’고 확인: 예약 곡을 되돌리고 원고의 실제 곡으로 사용 이력을 바꾼다(원고는 바꾸지 않음)."""
    job = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job:
        raise MusicError("작업을 찾을 수 없습니다.")
    d = next((x for x in _latest_drafts(job_id) if x["part"] == part), None)
    if not d:
        raise MusicError(f"{part}편 원고가 없습니다.")
    sec = pick_section(d["manuscript"], _pick_heading(job))
    with db.tx() as c:
        u = _part_use(job_id, part)
        if u and u["state"] == "published":
            raise MusicError("게시 완료로 기록된 곡은 바꾸지 않습니다. 게시 상태를 ‘미게시’로 바꾼 뒤 다시 확인하세요.")
        if u and sec and same_song(sec, u):
            return {"part": part, "changed": False}
        if u:
            c.execute("UPDATE music_uses SET state='released', updated_at=? WHERE id=?", (db.now(), u["id"]))
        if sec:
            mid = find_or_add(sec["title"], sec["artist"], sec["url"], "원고에서 확인 후 등록")
            _use(mid, job_id, part, "detected", "produced", post_title=job["title"])
    return {"part": part, "changed": True, "found": _label(sec) if sec else ""}


def mark_published(job_id: int, published: bool, post_url: str = "", published_at: str = "") -> int:
    """게시 완료: 실제 원고와 일치가 확인된(원고 제작 완료) 곡만 ‘게시 완료’로. 원고 없이 예약만 된 곡은 바꾸지 않는다.
    v0.7.0: published_at — 사용자가 확인 창에서 정한 게시일(없으면 지금)."""
    job = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job:
        return 0
    if published:
        mark_produced(job_id)
    with db.tx() as c:
        if published:
            return c.execute("UPDATE music_uses SET state='published', published_at=COALESCE(published_at, ?), post_title=?,"
                             " post_url=CASE WHEN ?!='' THEN ? ELSE post_url END,"
                             " verify=CASE WHEN verify IN ('post','user') THEN verify ELSE 'status' END, updated_at=?"
                             " WHERE job_id=? AND state='produced'",
                             ((published_at or db.now())[:30], job["title"], post_url, post_url, db.now(), job_id)).rowcount
        # 게시물에서 곡을 확인한 기록(post)은 게시 상태 표시와 무관하게 실제 게시 사실이므로 되돌리지 않는다
        return c.execute("UPDATE music_uses SET state='produced', published_at=NULL, verify='', updated_at=?"
                         " WHERE job_id=? AND state='published' AND verify NOT IN ('post','user')",
                         (db.now(), job_id)).rowcount


def _link_line(url: str) -> str:
    return f"[{'YouTube에서 듣기' if re.search(r'youtu\.?be', url) else '듣기'}]({url})"


def swap_in_manuscript(manuscript: str, new: dict, pick_heading: str, old: dict | None = None) -> tuple[str, list[str]]:
    """추천곡 코너의 ‘가수 – 곡명’ 줄과 링크만 바꾼다(나머지 원고는 그대로).
    - 기존 링크 O · 새 링크 X → 기존 링크 제거(링크만 있던 줄은 줄째 제거)
    - 기존 링크 X · 새 링크 O → 코너 마지막 내용 줄 다음에 링크 줄 추가
    - 둘 다 O → 링크만 교체
    반환: (새 원고, 안내 목록). 곡 줄을 찾지 못하면 MusicError."""
    sec = pick_section(manuscript, pick_heading)
    if not sec:
        raise MusicError("원고에서 추천곡 코너의 ‘가수 – 곡명’ 줄을 찾지 못했습니다. 원고를 직접 고쳐 저장하세요.")
    crlf = "\r\n" in manuscript
    lines = manuscript.replace("\r\n", "\n").split("\n")
    line = lines[sec["line"]]
    lead = line[:len(line) - len(line.lstrip())]
    bold = line.strip().startswith("**")
    txt = _label(new)
    new_url = (new.get("url") or "").strip()
    notes: list[str] = []
    drop = None

    def put_song(src: str) -> str:
        """곡 이름 부분만 바꾼다. v0.4.3: ‘**가수** – **곡명**’처럼 원본 서식(굵게)이 정규화된 곡 문자열과 달라도
        서식을 건너뛰며 찾아 그 자리만 바꾸고 원래 굵게 형식을 살린다(찾지 못하면 줄 앞 들여쓰기·굵게만 살려 새로 씀)."""
        st = sec.get("song_text") or ""
        if st and st in src:
            return src.replace(st, txt, 1)
        chars = [c for c in st if not c.isspace()]
        if chars:
            pat = r"(?:\*\*)?" + r"(?:\*\*|\s)*".join(re.escape(c) for c in chars) + r"(?:\*\*)?"
            m = re.search(pat, src)
            if m:
                stars = m.group(0).count("**")
                if stars >= 4 and new.get("artist"):
                    rep_txt = f"**{new.get('artist')}** – **{new.get('title')}**"
                elif stars >= 2:
                    rep_txt = f"**{txt}**"
                else:
                    rep_txt = txt
                return src[:m.start()] + rep_txt + src[m.end():]
        return lead + (f"**{txt}**" if bold else txt)

    if sec.get("same_line") and sec["url"]:
        # v0.4.2: ‘가수 – 곡명 https://…’ · ‘가수 – 곡명 [듣기](주소)’ · ‘[가수 – 곡명](주소)’ 한 줄 형식
        if sec["form"] == "md_song":
            out_line = line.replace(sec["token"], f"[{txt}]({new_url})" if new_url else txt, 1)
        else:
            base = line.replace(sec["token"], "\x00", 1)       # 링크 자리 표시
            base = put_song(base) if "\x00" in base else base
            if new_url:
                tok = sec["token"].replace(sec["url"], new_url) if sec["form"] == "md_label" else new_url
                out_line = base.replace("\x00", tok, 1)
            else:
                out_line = re.sub(r"\s*(\|\s*)?(\(\s*\x00\s*\)|\x00)", "", base, count=1).rstrip()
                out_line = re.sub(r"\s*[|:：–—-]\s*$", "", out_line)
        if (new_url and new_url not in out_line) or (sec["url"] != new_url and sec["url"] in out_line) or "\x00" in out_line:
            # v0.4.3: 형식을 살린 교체가 어긋나면(링크 누락·기존 링크 잔존) 곡 줄을 새로 쓴다 — 실제 결과와 안내를 맞춤
            out_line = lead + (f"**{txt}**" if bold else txt) + (f" {new_url}" if new_url else "")
        lines[sec["line"]] = out_line
        notes.append("새 곡의 링크로 바꿨습니다." if new_url else "새 곡에 링크가 없어 기존 곡의 링크를 지웠습니다.")
    else:
        lines[sec["line"]] = put_song(line)
    if sec.get("same_line"):
        pass  # 링크는 위에서 같은 줄 안에서 처리함
    elif sec["url"] and sec["url_line"] is not None:
        i = sec["url_line"]
        if new_url:
            lines[i] = lines[i].replace(sec["url"], new_url)
        else:
            rest = re.sub(r"\[[^\]]*\]\(\s*" + re.escape(sec["url"]) + r"\s*\)", "", lines[i]).replace(sec["url"], "")
            if re.search(r"[0-9A-Za-z가-힣]", re.sub(r"(링크|듣기|바로가기|YouTube|유튜브)\s*[:：]?", "", rest)):
                lines[i] = rest.rstrip()
            else:
                drop = i
            notes.append("새 곡에 링크가 없어 기존 곡의 링크를 지웠습니다.")
    elif new_url:
        lines.insert(sec["end"] + 1, _link_line(new_url))
        notes.append("새 곡의 링크 줄을 추천곡 코너 끝에 넣었습니다.")
    if drop is not None:
        del lines[drop]
    # 고른 이유 문구가 이전 곡을 말하고 있으면 사용자에게 확인 요청(문구는 자동으로 바꾸지 않음)
    old = old or {"title": sec["title"], "artist": sec["artist"]}
    keys = [k for k in (_n(old.get("title")), _artist_key(old.get("artist", ""))) if len(k) >= 2]
    if keys and not same_song(old, new):
        after = pick_section("\n".join(lines), pick_heading)
        lo, hi = (after["heading"] + 1, after["end"]) if after else (sec["heading"] + 1, sec["end"])
        hit = [lines[i].strip() for i in range(lo, hi + 1) if i < len(lines) and (not after or i != after["line"])
               and not URL_IN_RE.search(lines[i]) and any(k in _n(lines[i]) for k in keys)]
        if hit:
            notes.append("추천곡 설명에 이전 곡을 가리키는 문구가 남아 있습니다: “" + hit[0][:60]
                         + "” — 새 곡에 맞게 직접 고치거나 부분 수정을 요청하세요.")
    out = "\n".join(lines)
    return (out.replace("\n", "\r\n") if crlf else out), notes


def package_md(job_id: int) -> str:
    """제작 자료 07_추천곡.md — 앱이 지정한 곡(편별). 지정이 없으면 기존 방식(질문지 답변·제작 기준)."""
    st = job_status(job_id)
    lines = ["# 추천곡 (🎧 오늘의 아래 PICK)", ""]
    any_set = False
    # v0.4.3: 이 작업의 다른 편에 이미 배정(또는 먼저 질문지로 지정)된 곡 — 질문지에 같은 곡을 또 적은 편은 그 곡을 쓰지 않는다
    seen = {norm_key(r["music"]["title"], r["music"]["artist"] or ""): r["part"] for r in st["parts"] if r["music"]}
    dup: dict[int, tuple[dict, int]] = {}
    for r in st["parts"]:
        song = _questionnaire_song(r["questionnaire"]) if (r["questionnaire"] and not r["music"]) else None
        if song:
            k = norm_key(song["title"], song["artist"])
            if k in seen:
                dup[r["part"]] = (song, seen[k])
            else:
                seen[k] = r["part"]
    for r in st["parts"]:
        m = r["music"]
        if r["part"] in dup and not m:
            any_set = True
            song, owner = dup[r["part"]]
            lines.append(f"- {r['part']}편: 질문지에 적은 ‘{_label(song)}’은 {owner}편에 이미 쓰는 곡이라 이 편에는 쓰지 않습니다. "
                         "이 지시가 질문지 답변보다 우선합니다 — 이 작업의 다른 편·이미 쓴 곡과 겹치지 않는 다른 곡을 제작 기준대로 고르세요"
                         "(지어낸 곡·지어낸 링크 금지, 고른 이유도 새 곡 기준으로)."
                         + (" 사용자가 기존 추천 방식을 골랐습니다." if r["part"] in st.get("fallback", []) else ""))
            continue
        if m:
            any_set = True
            lines.append(f"- {r['part']}편: {m['artist'] + ' – ' if m['artist'] else ''}{m['title']}"
                         + (f" / 링크: {m['url']}" if m["url"] else " / 링크: (없음 — 링크를 지어내지 말 것)")
                         + {"manual": " (사용자가 직접 지정)", "questionnaire": " (질문지에 적은 곡)"}.get(m["pick"], " (음악 목록에서 배정)"))
        elif r["questionnaire"]:
            lines.append(f"- {r['part']}편: 질문지 답변의 추천곡을 따릅니다 → {r['questionnaire'][:200]}")
        elif r["part"] in st.get("fallback", []):
            any_set = True
            lines.append(f"- {r['part']}편: 사용자가 기존 추천 방식을 골랐습니다(제작 기준대로 곡을 고르되 이미 쓴 곡·지어낸 곡은 피함).")
        else:
            lines.append(f"- {r['part']}편: 앱에서 지정한 곡이 없습니다(기존 제작 기준대로).")
    lines += ["", "규칙",
              "- 위에 지정한 곡을 다른 곡으로 바꾸지 마세요. 곡 정보가 사실과 다르다고 판단되면 바꾸지 말고 MEMO에 적으세요.",
              "- 표기는 제작 기준의 ‘가수 – 곡명’ 형식. 링크가 주어진 경우에만 그 링크를 씁니다(새 링크를 만들거나 찾은 링크로 바꾸지 않음).",
              "- 고른 이유 1~2줄은 질문지 답변을 우선 사용하고, 없으면 곡 정보만으로 짧게 씁니다(지어낸 경험·추억 금지)."]
    return "\n".join(lines) + "\n" if any_set or any(r["questionnaire"] for r in st["parts"]) else ""


# ───────────────────────── v0.6.0 실제 블로그 게시물 연동
def _post_key(url: str):
    from .blog import parse_post_url
    return parse_post_url(url or "")


def _valid_url(u: str) -> str:
    u = (u or "").strip()
    return u[:500] if re.match(r"^https?://", u) else ""


def record_post_song(post: dict, artist: str, title: str, url: str = "", checked: bool = False) -> dict:
    """실제 블로그 게시물에서 확인한 곡을 ‘게시 완료’로 기록한다(곡 정보는 게시물·사용자 입력에서만 — 만들지 않음).
    - 같은 곡은 음악 목록에 한 줄만(정규화 키), 같은 게시물에는 기록 하나만(post_id).
    - 게시물이 작업 편에 연결되어 있고 그 편의 기록 곡이 같으면 그 기록을 게시 완료로 바꾼다(새 기록을 만들지 않음).
    - 이전에 ‘이전 게시물’로 등록해 둔 같은 곡(게시물 미연결)이 있으면 그 기록에 게시물을 연결한다.
    - 이미 다른 곡으로 기록된 게시물은 자동으로 바꾸지 않는다(checked=True — 사용자가 직접 확인했을 때만 바꿈)."""
    title, artist = (title or "").strip()[:200], (artist or "").strip()[:200]
    if not title:
        raise MusicError("곡명을 확인하지 못했습니다.")
    url = _valid_url(url)
    pub = post.get("published_at") or None
    purl = post.get("url") or ""
    ptitle = (post.get("title") or "")[:200]
    pkey = _post_key(purl)
    with db.tx() as c:
        d = find_dup(title, artist)
        new_song = not d["same"]
        mid = d["same"][0]["id"] if d["same"] else add(title, artist, url, "블로그 게시물에서 확인")["id"]
        if not new_song and url:
            c.execute("UPDATE music SET url=?, updated_at=? WHERE id=? AND url=''", (url, db.now(), mid))
        base = {"music_id": mid, "new_song": new_song, "song": _label({"artist": artist, "title": title})}

        how = "user" if checked else "post"  # v0.6.1: 사용자가 직접 확인 / 실제 게시물에서 읽음

        def attach(uid: int, job_id=None, part=None) -> dict:
            c.execute("UPDATE music_uses SET state='published', post_id=?, post_url=?, post_title=CASE WHEN ?!='' THEN ? ELSE post_title END,"
                      " published_at=COALESCE(?, published_at), job_id=COALESCE(job_id, ?), part=COALESCE(?, part), verify=?, updated_at=? WHERE id=?",
                      (post["id"], purl, ptitle, ptitle, pub, job_id, part, how, db.now(), uid))
            return base | {"use_id": uid, "new_use": False}

        cur = [dict(r) for r in c.execute("SELECT * FROM music_uses WHERE post_id=? AND state IN ('reserved','produced','published') ORDER BY id",
                                          (post["id"],)).fetchall()]
        same = next((u for u in cur if u["music_id"] == mid), None)
        if same:
            return attach(same["id"])
        if cur and not checked:
            return base | {"conflict": True, "use_id": None, "new_use": False}
        for u in cur:  # 사용자가 직접 고친 곡 → 이 게시물의 이전 곡 기록 정리
            if u["pick"] == "blog":
                c.execute("UPDATE music_uses SET state='released', updated_at=? WHERE id=?", (db.now(), u["id"]))
            else:
                c.execute("UPDATE music_uses SET post_id=NULL, verify=CASE WHEN verify='pending' THEN '' ELSE verify END, updated_at=? WHERE id=?",
                          (db.now(), u["id"]))
        if post.get("job_id"):
            u = _part_use(post["job_id"], post.get("part") or 1)
            if u and u["music_id"] == mid and not u.get("post_id"):
                return attach(u["id"])
        # 게시물 주소가 같은 기존 게시 기록(이전 버전에서 ‘게시 완료’ + 주소 입력)
        if pkey:
            for u in c.execute("SELECT * FROM music_uses WHERE music_id=? AND post_id IS NULL AND state='published' AND post_url!=''", (mid,)).fetchall():
                if _post_key(u["post_url"]) == pkey:
                    return attach(u["id"])
        orphan = c.execute("SELECT * FROM music_uses WHERE music_id=? AND job_id IS NULL AND post_id IS NULL AND state='published'"
                           " AND post_url='' ORDER BY id LIMIT 1", (mid,)).fetchone()
        if orphan:
            return attach(orphan["id"])
        r = c.execute("INSERT INTO music_uses(music_id, job_id, part, pick, state, post_title, post_url, published_at, post_id, verify, created_at, updated_at)"
                      " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                      (mid, post.get("job_id"), post.get("part") or 1, "blog", "published", ptitle, purl, pub, post["id"], how, db.now(), db.now()))
        return base | {"use_id": r.lastrowid, "new_use": True}


def link_post_uses(post: dict) -> dict:
    """게시물을 작업 편에 연결했을 때: 블로그에서 읽은 곡 기록과 작업의 곡 기록을 하나로 맞춘다.
    - 같은 곡: 작업 기록을 게시 완료로(게시물 연결), 블로그에서 따로 만든 기록은 합쳐서 정리
    - 다른 곡: 둘 다 그대로 두고 불일치로 알린다(실제 게시물 곡이 바뀐 것일 수 있음 — 임의로 고치지 않음)
    - 게시물 곡을 아직 모름: 기존 정책대로 원고 제작 완료 곡을 게시 완료로"""
    job_id, part = post.get("job_id"), post.get("part") or 1
    if not job_id:
        return {}
    out = {"merged": False, "mismatch": None}
    with db.tx() as c:
        blog_uses = [dict(r) for r in c.execute("SELECT * FROM music_uses WHERE post_id=? AND state='published' ORDER BY id", (post["id"],)).fetchall()]
        u = _part_use(job_id, part)
        if u and any(b["id"] == u["id"] for b in blog_uses):
            return out
        if blog_uses:
            b = blog_uses[0]
            if u and u["music_id"] == b["music_id"]:
                c.execute("UPDATE music_uses SET state='published', post_id=?, post_url=?, published_at=COALESCE(?, published_at), verify=?, updated_at=? WHERE id=?",
                          (post["id"], post.get("url") or "", b["published_at"], b.get("verify") or "post", db.now(), u["id"]))
                if b["pick"] == "blog":
                    c.execute("UPDATE music_uses SET state='released', updated_at=? WHERE id=?", (db.now(), b["id"]))
                out["merged"] = True
            elif u:
                out["mismatch"] = {"part": part, "assigned": _label(u), "posted": post.get("music_line") or ""}
            else:
                c.execute("UPDATE music_uses SET job_id=?, part=?, updated_at=? WHERE id=? AND job_id IS NULL", (job_id, part, db.now(), b["id"]))
                out["merged"] = True
        elif u and u["state"] == "produced" and post.get("music_state") != "found":
            # v0.6.1: 게시물에서 곡을 아직 확인하지 못했으면 게시 완료로 바꾸지 않는다(원고에만 있는 곡).
            # 게시물만 연결해 두고 ‘곡 확인 필요’로 — 이후 게시 이력 확인에서 같은 곡이 읽히거나 사용자가 확인하면 게시 완료.
            # 원고 제작 완료 상태도 사용 중으로 보므로 중복 추천 방지는 그대로다.
            c.execute("UPDATE music_uses SET post_id=?, post_url=?, post_title=?, verify='pending', updated_at=? WHERE id=?",
                      (post["id"], post.get("url") or "", (post.get("title") or "")[:200], db.now(), u["id"]))
            out["pending"] = True
    return out


def unlink_post_uses(post: dict, old_job: int) -> int:
    """게시물 연결을 풀거나 다른 작업으로 옮겼을 때: 이전 작업 쪽 곡 기록에서 이 게시물을 떼어 낸다.
    - 블로그에서 읽어 만든 기록(pick=blog): 작업 연결만 풀고 게시물 곡 기록으로 남김(게시물에서 확인한 사실)
    - 작업의 곡 기록: 원고 제작 완료로 되돌림(게시물 정보 지움). 게시물에서 곡을 확인했던 기록이면
      게시물 쪽 곡 기록을 따로 남긴다(게시 이력·중복 방지 유지)
    반환: 바꾼 기록 수"""
    n = 0
    with db.tx() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM music_uses WHERE post_id=? AND job_id=? AND state IN ('reserved','produced','published')",
                                           (post["id"], old_job)).fetchall()]
        for u in rows:
            if u["pick"] == "blog":
                c.execute("UPDATE music_uses SET job_id=NULL, updated_at=? WHERE id=?", (db.now(), u["id"]))
            else:
                c.execute("UPDATE music_uses SET state=CASE WHEN state='published' THEN 'produced' ELSE state END, post_id=NULL, post_url='',"
                          " post_title='', published_at=NULL, verify='', updated_at=? WHERE id=?", (db.now(), u["id"]))
                if u["state"] == "published" and (u.get("verify") or "") in ("post", "user"):
                    c.execute("INSERT INTO music_uses(music_id, job_id, part, pick, state, post_title, post_url, published_at, post_id, verify, created_at, updated_at)"
                              " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                              (u["music_id"], None, 1, "blog", "published", (post.get("title") or "")[:200], post.get("url") or "",
                               u["published_at"] or post.get("published_at"), post["id"], u["verify"], db.now(), db.now()))
            n += 1
    return n


def confirm_use(use_id: int) -> dict:
    """‘곡 확인 필요’ 기록을 사용자가 실제 게시물에서 확인했을 때만 게시 완료로(확인 근거: 사용자 확인)"""
    u = db.q1("SELECT * FROM music_uses WHERE id=?", (use_id,))
    if not u or u["state"] != "produced" or (u.get("verify") or "") != "pending" or not u.get("post_id"):
        raise MusicError("확인 대기 중인 곡 기록이 아닙니다.")
    p = db.q1("SELECT published_at FROM blog_posts WHERE id=?", (u["post_id"],))
    with db.tx() as c:
        c.execute("UPDATE music_uses SET state='published', verify='user', published_at=COALESCE(?, published_at, ?), updated_at=? WHERE id=?",
                  ((p or {}).get("published_at"), db.now(), db.now(), use_id))
    return db.q1("SELECT * FROM music_uses WHERE id=?", (use_id,))


# ───────────────────────── v0.7.1(BUG-03) 관련 게시물(사용 이력) 직접 고치기
def use_edit_scope(u: dict) -> str:
    """사용 기록을 어디서 고치는지: direct(이 화면 — 앱 밖 게시물로 직접 등록한 기록) / job(작업의 게시 정보) / post(블로그 게시 이력)"""
    if u.get("post_id"):
        return "post"
    if u.get("job_id"):
        return "job"
    return "direct"


def edit_use(use_id: int, post_title: str | None = None, post_url: str | None = None, published_at: str | None = None,
             release: bool = False) -> dict:
    """앱 밖 게시물로 직접 등록한 사용 기록(작업·블로그 게시물에 연결되지 않은 기록)만 고치거나 기록에서 뺀다(행은 지우지 않음).
    작업에 연결된 기록은 작업의 ‘게시 정보’에서, 블로그 게시물에서 확인한 기록은 블로그 게시 이력에서 고친다(같은 정보를 두 곳에서 따로 바꾸지 않게)."""
    u = db.q1("SELECT * FROM music_uses WHERE id=?", (use_id,))
    if not u or u["state"] not in ACTIVE:
        raise MusicError("고칠 수 있는 사용 기록이 아닙니다.")
    where = use_edit_scope(u)
    if where == "job":
        raise MusicError(f"작업 #{u['job_id']}에 연결된 기록입니다 — 작업의 ‘게시 정보’에서 게시일·주소를 고치면 함께 바뀝니다.")
    if where == "post":
        raise MusicError("블로그 게시물에서 확인한 기록입니다 — 블로그 게시 이력에서 게시물 정보를 고치세요.")
    with db.tx() as c:
        if release:
            c.execute("UPDATE music_uses SET state='released', updated_at=? WHERE id=?", (db.now(), use_id))
        else:
            f = {}
            if post_title is not None:
                f["post_title"] = (post_title or "").strip()[:200] or "(이전 게시물)"
            if post_url is not None:
                f["post_url"] = _clean_url(post_url)
            if published_at is not None:
                d = (published_at or "").strip()[:10]
                if d and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
                    raise MusicError("게시일은 YYYY-MM-DD 형식으로 입력하세요.")
                f["published_at"] = d or None
            if f:
                c.execute(f"UPDATE music_uses SET {', '.join(k + '=?' for k in f)}, updated_at=? WHERE id=?", (*f.values(), db.now(), use_id))
    return db.q1("SELECT * FROM music_uses WHERE id=?", (use_id,))
