"""플랫폼별 업로드 정보(네이버 클립·유튜브 쇼츠·인스타그램 릴스).

AI는 구조화된 재료만 쓴다(도입 문구·경험·장소 정보와 근거·추가 해시태그·유튜브 제목·스튜디오 태그).
최종 게시용 글은 이 모듈이 platforms_v1.json(브랜드·고정 해시태그·블로그 연결 문구·한도)으로 조립하고 검사한다.
- 📍(장소명 앞) 외 이모티콘 금지, 마크다운 금지, 플랫폼별 금지 브랜드명(클립: 아래툰/ARAETOON, 쇼츠: 아래툰) 검사
- 블로그 게시글 URL은 실제로 게시·등록된 주소만 쓴다(없으면 ‘게시 후 갱신’ 안내 — 주소를 만들지 않음)
- 가격·영업시간 등 바뀔 수 있는 정보와 근거가 약한 정보는 ‘확인 필요’로 표시(게시용 글에는 표시 문구를 넣지 않음)
"""
from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache

from .. import db
from .assets import STANDARD_DIR

SCHEMA = "araetoon-shortform-captions/1"
PLATFORMS = ("naver_clip", "youtube", "instagram")
# v0.9.0(SHORT-03·04): 새 버전부터 platforms_v2.json(해시태그 한도·블로그 상세 후기 링크 영역). v1 파일·이미 등록된 결과 파일은 그대로.
PLATFORMS_FILE = "platforms_v2.json"
LINK_RE = re.compile(r"https://[^\s<>\"']{8,300}")

CAPTIONS_SCHEMA_TEXT = """{
  "schema": "araetoon-shortform-captions/1",
  "category": "맛집",                    // 콘텐츠 분류(맛집·카페·여행·숙소 등)
  "place": {
    "name": "장소명(블로그 원고·질문지 표기)",
    "tag": "네이버 장소 태그로 검색할 이름(가게명+지점)",
    "info": [                            // 이 콘텐츠에 필요한 항목만 골라서(모든 항목 강제 금지)
      {"label": "주소|영업시간|전화번호|주차|가격|입장료|예약·방문 참고", "value": "…",
       "source": "근거(질문지 D번호·원고 n편 문장·사진 ID)", "needs_check": false}   // 바뀔 수 있거나 근거가 약하면 true
    ]
  },
  "naver_clip": {"intro": "짧은 도입 문구 1~2줄", "story": "실제 방문 경험·영상 주요 내용(2~4문장, 줄바꿈 허용)",
                 "hashtags": ["#지역맛집", "#가게명", "#음식명"]},          // v2: 고정 태그 없음 — 관련성 높은 5개까지
  "youtube": {"title": "쇼츠 제목(과장·낚시 없이)", "intro": "…", "story": "…",
              "hashtags": ["#지역맛집", "#음식명"],                          // 고정 태그(#아래로그 #ARAELOG)는 앱이 붙임
              "studio_tags": ["지역 맛집", "가게명", "음식명"]},             // 유튜브 스튜디오 태그(해시 없이 낱말)
  "instagram": {"intro": "…", "story": "…", "hashtags": ["#지역맛집"]}      // 고정 태그(#아래툰 #ARAETOON)는 앱이 붙임
}"""

# 이모지(그림 문자) 범위 — 📍만 허용
EMOJI = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F900-\U0001F9FF\U00002190-\U000021FF\U00002B00-\U00002BFF"
                   "\U0000FE0F\U0000200D\U000024C2\U0001F1E6-\U0001F1FF\U00002300-\U000023FF\U00003030\U0000303D\U00003297\U00003299]")


class CaptionError(ValueError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__(" / ".join(problems[:8]))


@lru_cache(2)
def config() -> dict:
    return json.loads((STANDARD_DIR / PLATFORMS_FILE).read_text(encoding="utf-8"))


def content_tag_room(p: str) -> int:
    """AI가 고를 수 있는 해시태그 수 = 플랫폼 한도 − 고정 태그(고정 태그도 한도에 포함)."""
    pc = config()["platforms"][p]
    return max(0, pc["hashtag_max"] - len(pc["fixed_hashtags"]))


def clean_link(v) -> dict:
    """사용자가 붙여 넣은 블로그 게시물 주소(SHORT-04). 형식만 확인 — 주소를 만들거나 고치지 않는다."""
    url = str((v or {}).get("url") if isinstance(v, dict) else v or "").strip()
    if not url:
        return {}
    if not LINK_RE.fullmatch(url):
        raise CaptionError(["블로그 게시물 주소는 https:// 로 시작하는 실제 주소 하나만 넣어 주세요(공백 없이)."])
    return {"url": url, "source": "사용자 입력"}


def bad_emoji(text: str) -> list[str]:
    allowed = set(config()["emoji_allowed"])
    return sorted({ch for ch in EMOJI.findall(text or "") if ch not in allowed and ch not in ("‍", "️")}
                  | ({"(이모지 결합 문자)"} if ("‍" in (text or "") or "️" in (text or "")) else set()))


def _clean_text(v, where: str, probs: list[str], need: bool = True, maxlen: int = 1500) -> str:
    s = str(v or "").replace("\r\n", "\n").strip()
    s = re.sub(r"\n{3,}", "\n\n", s)
    if need and not s:
        probs.append(f"{where}이(가) 비었습니다.")
    if len(s) > maxlen:
        probs.append(f"{where}이(가) 너무 깁니다({len(s)}자).")
    e = bad_emoji(s)
    if e:
        probs.append(f"{where}에 쓸 수 없는 이모티콘이 있습니다({' '.join(e)}) — 📍(장소명 앞)만 허용합니다.")
    if "📍" in s:
        probs.append(f"{where}에는 📍를 넣지 않습니다(장소 정보 줄에 앱이 붙임).")
    for m in config()["markdown_forbidden"]:
        if m in s:
            probs.append(f"{where}에 마크다운 기호가 있습니다(‘{m.strip()}’) — 순수 텍스트만.")
            break
    if re.search(r"https?://", s):
        probs.append(f"{where}에 주소(URL)를 넣지 않습니다(플랫폼별 링크 방식은 앱이 안내).")
    return s


def _tags(v, where: str, probs: list[str]) -> list[str]:
    if not isinstance(v, list):
        return []
    out = []
    for t in v:
        t = "#" + str(t).strip().lstrip("#").replace(" ", "")
        if len(t) < 2:
            continue
        if bad_emoji(t) or not re.fullmatch(r"#[0-9A-Za-z가-힣_]+", t):
            probs.append(f"{where} 해시태그 형식이 잘못되었습니다({t}).")
            continue
        out.append(t)
    return list(dict.fromkeys(out))


def validate(raw: dict) -> dict:
    """AI가 준 업로드 정보 재료 → 정리된 재료. 문제가 있으면 CaptionError."""
    probs: list[str] = []
    cfg = config()
    if not isinstance(raw, dict):
        raise CaptionError(["업로드 정보(captions)가 없습니다."])
    place = raw.get("place") if isinstance(raw.get("place"), dict) else {}
    out = {"schema": SCHEMA, "category": _clean_text(raw.get("category") or "맛집", "콘텐츠 분류", probs, maxlen=20),
           "place": {"name": _clean_text(place.get("name"), "장소명", probs, maxlen=40),
                     "tag": _clean_text(place.get("tag") or place.get("name"), "장소 태그", probs, maxlen=60), "info": []}}
    info = place.get("info") if isinstance(place.get("info"), list) else []
    for it in info[:8]:
        if not isinstance(it, dict):
            continue
        label = _clean_text(it.get("label"), "장소 정보 항목 이름", probs, maxlen=12)
        value = _clean_text(it.get("value"), f"장소 정보({label})", probs, maxlen=120)
        src = str(it.get("source") or "").strip()[:200]
        if label == "장소명":
            continue
        if not src:
            probs.append(f"장소 정보({label})에 근거(source)가 없습니다 — 확인되지 않은 정보는 넣지 않습니다.")
        check = bool(it.get("needs_check")) or any(v in label for v in cfg["volatile_labels"])
        out["place"]["info"].append({"label": label, "value": value, "source": src, "needs_check": check})
    for p in PLATFORMS:
        c = raw.get(p) if isinstance(raw.get(p), dict) else {}
        pc = cfg["platforms"][p]
        o = {"intro": _clean_text(c.get("intro"), f"{pc['label']} 도입 문구", probs, maxlen=200),
             "story": _clean_text(c.get("story"), f"{pc['label']} 경험 내용", probs, maxlen=900),
             "hashtags": [t for t in _tags(c.get("hashtags"), pc["label"], probs) if t not in pc["fixed_hashtags"]][:content_tag_room(p)]}
        if p == "youtube":
            o["title"] = _clean_text(c.get("title"), "유튜브 쇼츠 제목", probs, maxlen=pc["title_max"])
            st = c.get("studio_tags") if isinstance(c.get("studio_tags"), list) else []
            tags = []
            for t in st:
                t = str(t).replace(",", " ").replace("#", "").strip()
                if t and not bad_emoji(t):
                    tags.append(t[:40])
            o["studio_tags"] = list(dict.fromkeys(tags))
            if not o["studio_tags"]:
                probs.append("유튜브 스튜디오 태그가 비었습니다.")
        for w in pc["forbidden_words"]:
            for f, txt in o.items():
                if isinstance(txt, str) and w.lower() in txt.lower():
                    probs.append(f"{pc['label']} {f}에 쓰지 않는 브랜드명(‘{w}’)이 있습니다.")
                if isinstance(txt, list) and any(w.replace(' ', '').lower() in str(x).lower() for x in txt):
                    probs.append(f"{pc['label']} {f}에 쓰지 않는 브랜드명(‘{w}’)이 있습니다.")
        out[p] = o
    if probs:
        raise CaptionError(list(dict.fromkeys(probs)))
    return out


# ───────── v0.8.1(SF-06): 근거(source) 실제 확인 — 아무 문자열이나 ‘확인됨’으로 보지 않는다
SOURCE_REF = re.compile(r"질문지|질의|답변|원고|메모|사진|영상|게시글|가게 정보|제목|[A-Za-z]{1,2}\d{1,3}")


def _norm(s) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣]", "", str(s or "")).lower()


def source_corpus(job: dict) -> str:
    """확인할 수 있는 근거 전체(질의응답·이 회차 최신 원고·메모·작업 제목) — 비교용으로 정규화."""
    from .collect import texts
    t = texts(job)
    return _norm(" ".join([t.get("qa") or "", t.get("manuscript") or "" if t.get("has_manuscript") else "", t.get("title") or ""]))


def verify_value(value: str, source: str, corpus: str) -> tuple[bool, str]:
    """값이 실제 근거(질문지·원고)에 있는지. (확인됨, 사유)"""
    if not str(source or "").strip():
        return False, "근거(source)가 비어 있음"
    if not SOURCE_REF.search(str(source)):
        return False, f"근거 표기(‘{str(source)[:30]}’)가 질문지·원고·사진 등 확인할 수 있는 자료를 가리키지 않음"
    v = _norm(value)
    if not v:
        return False, "값이 비어 있음"
    if v in corpus:
        return True, ""
    toks = [_norm(x) for x in re.findall(r"[0-9A-Za-z가-힣]{2,}", str(value))]
    toks = [x for x in toks if x]
    if toks and sum(1 for x in toks if x in corpus) / len(toks) >= 0.7:
        return True, ""
    return False, "질문지·원고에서 이 값을 찾지 못함"


def verify_sources(c: dict, job: dict) -> None:
    """재료의 장소 정보마다 verified·verify_note를 채운다(근거 확인 실패 → 게시용 글에서 빼고 ‘게시 전 확인’으로)."""
    try:
        corpus = source_corpus(job)
    except Exception as e:  # noqa: BLE001
        corpus, err = "", f"근거 자료를 읽지 못함({e.__class__.__name__})"
    else:
        err = ""
    for it in c.get("place", {}).get("info", []):
        ok, why = (False, err) if err else verify_value(it.get("value"), it.get("source"), corpus)
        it["verified"], it["verify_note"] = ok, why


def _urls(text: str) -> list[str]:
    return re.findall(r"https?://[^\s)\]]+", text or "")


def rule_check(p: str, r: dict, place_name: str, link: dict) -> list[str]:
    """게시용 글 규칙 검사 — 자동 작성본과 직접 고친 글에 똑같이 쓴다. 위반 문구 목록(없으면 []).
    고정 해시태그·📍 한 번(장소명 앞)·📍 외 이모티콘 금지·플랫폼 금지 브랜드명·블로그 유도 문구·마크다운 금지·
    유튜브 제목/스튜디오 태그·글자 수·해시태그 개수·실제가 아닌 게시글 주소 금지."""
    cfg = config()
    pc = cfg["platforms"][p]
    body = r.get("body") or ""
    out: list[str] = []
    texts = [("글", body)] + ([("제목", r.get("title") or ""), ("스튜디오 태그", r.get("studio_tags") or "")] if p == "youtube" else [])
    for where, t in texts:
        e = bad_emoji(t)
        if e:
            out.append(f"{where}에 📍 외 이모티콘이 있습니다({' '.join(e)}).")
        for w in pc["forbidden_words"]:
            if w.lower() in t.lower():
                out.append(f"{where}에 {pc['label']}에서 쓰지 않는 브랜드명(‘{w}’)이 있습니다.")
        for m in cfg["markdown_forbidden"]:
            if m in t:
                out.append(f"{where}에 마크다운 기호(‘{m.strip()}’)가 있습니다 — 순수 텍스트만.")
                break
    n_pin = body.count(cfg["place_pin"])
    if n_pin != 1:
        out.append(f"📍는 장소명 앞에 한 번만 씁니다(지금 {n_pin}번).")
    elif place_name and f"{cfg['place_pin']}{place_name}" not in body:
        out.append(f"📍 바로 뒤에 장소명(‘{place_name}’)이 없습니다.")
    if pc["cta"] not in body:
        out.append(f"블로그 유도 문구가 없습니다(‘{pc['cta']}’).")
    tags = re.findall(r"#[0-9A-Za-z가-힣_]+", body)
    for t in pc["fixed_hashtags"]:
        if t not in tags:
            out.append(f"고정 해시태그 {t}가 없습니다.")
    if not tags:
        out.append(f"해시태그가 없습니다({pc['label']}는 관련성 높은 해시태그를 최대 {pc['hashtag_max']}개까지 씁니다).")
    if len(tags) > pc["hashtag_max"]:
        out.append(f"해시태그가 {len(tags)}개입니다({pc['label']} 최대 {pc['hashtag_max']}개).")
    if len(body) > pc["body_max"]:
        out.append(f"글이 {len(body)}자입니다({pc['label']} 최대 {pc['body_max']}자).")
    if p == "youtube":
        title, st = (r.get("title") or "").strip(), (r.get("studio_tags") or "").strip()
        if not title:
            out.append("쇼츠 제목이 비었습니다.")
        elif len(title) > pc["title_max"]:
            out.append(f"쇼츠 제목이 {len(title)}자입니다(최대 {pc['title_max']}자).")
        if not st:
            out.append("유튜브 스튜디오 태그가 비었습니다.")
        elif len(st) > pc["studio_tags_max_chars"]:
            out.append(f"스튜디오 태그가 {len(st)}자입니다(최대 {pc['studio_tags_max_chars']}자).")
        if "#" in st:
            out.append("스튜디오 태그에는 #을 붙이지 않습니다(쉼표로 구분한 낱말).")
    real = (link or {}).get("url") or ""
    allowed = {u.rstrip("/") for u in (real, cfg.get("blog_url", "")) if u}
    for u in _urls(" ".join(t for _, t in texts)):
        if u.rstrip("/.,") not in allowed:
            out.append(f"확인되지 않은 주소가 있습니다({u[:60]}) — 실제로 게시·등록된 게시글 주소만 씁니다.")
        elif p == "naver_clip":
            out.append("네이버 클립 소개글에는 주소를 넣지 않습니다(업로드 화면의 ‘콘텐츠 링크’로 연결).")
    return list(dict.fromkeys(out))


def edit_hash(o: dict) -> str:
    """직접 고친 글의 확인값(본문·제목·스튜디오 태그). 규칙 위반을 확인한 그 글 그대로일 때만 ‘확인함’."""
    key = {k: str(o.get(k) or "") for k in ("body", "title", "studio_tags")}
    return hashlib.sha256(json.dumps(key, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:24]


def effective_link(c: dict, job: dict) -> dict:
    """업로드 정보에 쓸 블로그 게시물 주소: 사용자가 이 숏폼에 직접 넣은 주소 → 작업 게시 정보·블로그 연결 주소 순. 없으면 url=''."""
    base = blog_link(job)
    own = (c or {}).get("link") or {}
    if own.get("url"):
        return {**base, "url": own["url"], "source": "사용자 입력", "auto_url": base["url"]}
    return {**base, "auto_url": base["url"]}


def blog_link(job: dict) -> dict:
    """이 회차의 실제 블로그 게시글 주소(게시 완료·등록된 것만). 없으면 url=''."""
    extra = db.jload(job.get("extra"))
    url = (extra.get("post_url") or "").strip()
    src = "작업 게시 정보" if url else ""
    if not url:
        r = db.q1("SELECT url FROM blog_posts WHERE job_id=? AND link_state!='merged' AND url!='' ORDER BY COALESCE(part,1), id LIMIT 1",
                  (job["id"],))
        if r:
            url, src = r["url"], "블로그 게시물 연결"
    return {"url": url, "source": src, "published": job.get("publish_status") == "게시완료"}


def _hashtags(p: str, extra: list[str]) -> list[str]:
    pc = config()["platforms"][p]
    tags = list(dict.fromkeys(pc["fixed_hashtags"] + [t for t in extra if t not in pc["fixed_hashtags"]]))
    return tags[: pc["hashtag_max"]]


def _place_block(c: dict) -> str:
    pin = config()["place_pin"]
    lines = [f"{pin}{c['place']['name']}"]
    for it in c["place"]["info"]:
        if it.get("verified") is False:
            continue  # v0.8.1: 근거를 확인하지 못한 정보는 게시용 글에 넣지 않음(‘게시 전 확인’에만)
        lines.append(f"{it['label']}: {it['value']}")
    return "\n".join(lines)


def assemble(c: dict, job: dict, settings: dict | None = None) -> dict:
    """정리된 재료 → 플랫폼별 게시용 텍스트·안내·파일 내용. 순서: 도입 → 경험 → 장소 정보 → 블로그 유도 → 해시태그."""
    cfg = config()
    link = effective_link(c, job)
    prof = (settings or {}).get("sf_profile_link") or {}
    out = {"version": cfg["version"], "blog": link, "check_needed": [], "platforms": {}, "unverified": []}
    c = json.loads(json.dumps(c))  # 재료 원본은 바꾸지 않음(확인 결과는 조립본에만)
    verify_sources(c, job)
    for it in c["place"]["info"]:
        if not it.get("verified"):
            out["unverified"].append({"label": it["label"], "value": it["value"], "source": it["source"], "note": it.get("verify_note", "")})
            out["check_needed"].append(f"{it['label']}: {it['value']} (근거 확인 안 됨 — {it.get('verify_note') or '확인 불가'} · 게시용 글에서 뺐습니다)")
        elif it["needs_check"]:
            out["check_needed"].append(f"{it['label']}: {it['value']} (근거: {it['source'] or '없음'})")
    place = _place_block(c)
    for p in PLATFORMS:
        pc = cfg["platforms"][p]
        m = c[p]
        tags = _hashtags(p, m["hashtags"])
        cta = pc["cta"]
        warn = []
        if pc.get("detail_link"):  # SHORT-04: 프로필 안내 + ‘장소명 상세 후기’ + 실제 게시물 주소(없으면 빈 칸 — 주소를 만들지 않음)
            name = c["place"]["name"] or job.get("title") or ""
            cta = "\n".join(x for x in (pc["cta"], pc["detail_line"].format(place=name), link["url"]) if x)
            if not link["url"]:
                warn.append("블로그 게시물 주소가 아직 없습니다 — 업로드 정보의 ‘블로그 게시물 링크’ 칸에 붙여 넣으면 ‘상세 후기’ 줄 아래에 들어갑니다.")
        body = "\n\n".join(x for x in (m["intro"], m["story"], place, cta, " ".join(tags)) if x)
        if len(body) > pc["body_max"]:
            warn.append(f"소개글이 {pc['label']} 권장 길이({pc['body_max']}자)를 넘습니다({len(body)}자).")
        r = {"label": pc["label"], "brand": pc["brand"], "file": pc["file"], "body": body, "hashtags": tags, "cta": pc["cta"],
             "link_mode": pc["link_mode"], "link_guide": pc["link_guide"], "warnings": warn,
             "hashtag_max": pc["hashtag_max"], "hashtag_rule": pc.get("hashtag_rule", "")}
        if p == "naver_clip":
            r["guide"] = {"place_tag": c["place"]["tag"], "category": c["category"], "blog_url": link["url"],
                          "blog_url_note": "" if link["url"] else "블로그 게시 전이라 게시글 주소가 없습니다. 블로그 게시·주소 등록 뒤 ‘블로그 링크 반영’을 누르세요."}
        if p == "youtube":
            r["title"] = m["title"]
            st, total = [], 0
            for t in m["studio_tags"]:
                if total + len(t) + 2 > pc["studio_tags_max_chars"]:
                    break
                st.append(t)
                total += len(t) + 2
            r["studio_tags"] = ", ".join(st)
            r["handle"] = pc["handle"]
        ov = ((c.get("overrides") or {}).get(p)) or {}
        if ov:  # 사용자가 직접 고쳐 저장한 게시용 글(그대로 쓰되 규칙 위반은 알림)
            for k in ("body", "title", "studio_tags"):
                if k in ov and (k != "title" or p == "youtube") and (k != "studio_tags" or p == "youtube"):
                    r[k] = ov[k]
            r["edited"] = True
        # v0.8.1(SF-06): 자동 작성본·직접 고친 글 모두 같은 규칙으로 검사
        r["rule_violations"] = rule_check(p, r, c["place"]["name"], link)
        if r.get("edited") and r["rule_violations"]:
            conf = ov.get("confirmed") if isinstance(ov.get("confirmed"), dict) else {}
            r["rules_confirmed"] = conf.get("hash") == edit_hash(r)
            r["warnings"].insert(0, ("직접 고친 글이 기본 규칙과 다릅니다(저장할 때 확인함): " if r["rules_confirmed"]
                                     else "직접 고친 글이 기본 규칙과 다릅니다 — 확인이 필요합니다: ") + " / ".join(r["rule_violations"][:6]))
        if p in ("youtube", "instagram") and not prof.get(p):
            r["warnings"].append(f"{pc['label']} 프로필에 아래 BLOG 링크를 설정했는지 확인하세요(설정 → 아래툰 숏폼에서 ‘설정함’ 표시).")
        r["file_text"] = _file_text(p, r, out["check_needed"])
        out["platforms"][p] = r
    return out


def _file_text(p: str, r: dict, check: list[str] | None = None) -> str:
    """다운로드용 파일 내용 — 항목 이름 줄 아래 바로 복사할 수 있는 순수 텍스트.
    바뀔 수 있거나 근거가 약한 정보는 게시용 글에는 넣지 않고 맨 끝 ‘게시 전 확인’ 칸에만 적는다."""
    tail = ("\n[게시 전 확인 필요 — 이 칸은 올리지 마세요]\n" + "\n".join(f"- {x}" for x in check) + "\n") if check else ""
    return _file_body(p, r) + tail


def _file_body(p: str, r: dict) -> str:
    if p == "youtube":
        return (f"[쇼츠 제목]\n{r['title']}\n\n[쇼츠 설명란]\n{r['body']}\n\n[유튜브 스튜디오 태그]\n{r['studio_tags']}\n\n"
                f"[채널]\n{r['brand']} {r['handle']}\n")
    if p == "naver_clip":
        g = r["guide"]
        return (f"[소개글]\n{r['body']}\n\n[장소 태그]\n{g['place_tag']}\n\n[콘텐츠 카테고리]\n{g['category']}\n\n"
                f"[블로그 게시글 URL]\n{g['blog_url'] or '(블로그 게시 전 — 게시·주소 등록 뒤 앱에서 블로그 링크 반영)'}\n\n"
                f"[링크 연결]\n{r['link_guide']}\n")
    return f"[소개글]\n{r['body']}\n\n[링크 안내]\n{r['link_guide']}\n"


def check_assembled(a: dict) -> list[str]:
    """조립 결과 최종 검사 — 자동 작성본의 규칙 위반은 문제(등록 차단).
    직접 고친 글도 같은 rule_check를 거치지만 사용자의 글이므로 고치거나 막지 않는다: 저장할 때 위반 내용을 보여 주고
    확인을 받으며(flow.start_captions_edit 409), 그 뒤에는 edited_warnings로 계속 경고만 한다."""
    cfg = config()
    probs = []
    for p, r in a["platforms"].items():
        if r.get("edited"):
            continue
        pc = cfg["platforms"][p]
        viol = r.get("rule_violations")
        if viol is None:  # v0.8.0 형식 조립본
            viol = rule_check(p, r, "", a.get("blog") or {})
        probs += [f"{pc['label']}: {v}" for v in viol]
        if r.get("hashtags") and not r["body"].rstrip().endswith(r["hashtags"][-1]):
            probs.append(f"{pc['label']}: 순서(블로그 유도 → 해시태그)가 맞지 않음")
    return probs


def edited_warnings(a: dict) -> list[str]:
    """직접 고친 글의 규칙 위반(확인 여부 포함) — 검수 기록·화면 경고용."""
    cfg = config()
    out = []
    for p, r in a["platforms"].items():
        if r.get("edited") and r.get("rule_violations"):
            tag = "확인함" if r.get("rules_confirmed") else "확인 필요"
            out += [f"{cfg['platforms'][p]['label']}(직접 고친 글·{tag}): {v}" for v in r["rule_violations"]]
    return out
