"""v0.9.1 FIX-03 재사용 콘텐츠 후보 추천·선택·동적 질문.

흐름: 게시물 선택(start) → 원본 분석(읽기 전용 스냅샷의 원고·답변·사진) → 장소·항목 추출 → 중복 병합 →
후보·근거 미리보기 → 사용자 선택·제외·이름 수정 → 부족한 정보만 질문 → 원고 제작.

- 분석은 앱 안에서 규칙으로만 한다(비용 0, 외부 호출·AI 호출 없음). 같은 스냅샷이면 저장된 분석을 다시 쓴다.
- 한 게시물에서 여러 장소를 뽑고(지도 삽입 줄·일정 경로·질문지 상호·장소 소제목), 같은 장소는 여러 게시물에서 합치되
  출처는 모두 남긴다. 이름이 다르면(다른 지점) 따로 두고, 이름이 같아도 주소가 다르면 나눠서 ‘충돌’로 표시한다.
- 후보 ID 는 유형·정규화 이름·주소로 정해지는 고정 값(P-xxxxxxxxxx) — 다시 분석해도 같다.
- 필드 상태: known(원본에서 확인) / unknown(못 찾음) / conflict(원본끼리 다름) / user_confirmed(사용자가 답함).
  확인된(known·user_confirmed) 값은 다시 묻지 않고, 필수 필드 중 unknown·conflict 만 묻는다.
- 확정한 후보 ID·이름은 extra.reuse_selection 에 저장하고 제작 자료(09·10)로 넘긴다. 원고 검사는 문자열 포함이 아니라
  items[].id 와 확정 후보 ID 를 정확히 비교한다(reuse_flow.job_checks).
- 원본 게시물·게시 상태·사진은 바꾸지 않는다(스냅샷만 읽음). XLSX 를 만들거나 고치지 않는다.
- 맛집 TOP5 는 순위가 아니다 — 순위 입력·순위 표현을 받지 않는다.

v0.9.2(독립 재검수 REUSE-01·02):
- 원본 문장 판정은 단어 포함이 아니라 절 단위로 부정·가정·추측·전해 들은 말·일반 안내를 구분한다(_judge_field). 확실할 때만 known,
  애매하면 unknown(이유 문장은 doubt 로 남겨 질문에 보여 줌), 원본끼리 다르면 conflict. 부정적 평가는 추천 이유가 되지 않고,
  실제 방문 문장(과거 표현)이 없는 장소는 추천 이유를 확정하지 않는다. 완벽한 의미 분석이 아니므로 애매하면 사용자에게 묻는다.
- 후보 사진은 (원본 ID, 파일 이름) 조합으로 확정한다. 같은 게시물의 다른 장소 사진은 자동으로 허용하지 않고, 사진이 없거나
  모자라면 사용자가 그 후보 원본 사진에서 직접 고른다(sel.photos — 최신 기록 사용, 원본 사진·게시물은 그대로).
"""
from __future__ import annotations

import hashlib
import re
import unicodedata

from .. import db
from .renderers.reuse import RANK_RE, TYPES

ANALYZER = "reuse-candidates-v3"  # v0.9.2: 부정·가정·일반 안내 판정, 사진 원본ID+파일 이름 · v0.9.3: 경험 주체·방문 여부
PLACE_TYPES = ("01_food_top5", "02_time", "03_rain")
ITEM_TYPES = ("04_caution", "05_tips")
STATES = ("known", "unknown", "conflict", "user_confirmed")
MAX_CANDIDATES = 40
MAX_ANSWER = 500

# 후보별로 확인할 내용(스펙 동적_질의응답.json 의 후보 단위 항목). (id, 질문, 필수, 선택지, 원본에서 찾는 단서)
_EVAL = (r"맛있|맛집|좋았|좋아|좋은|추천|만족|친절|최고|분위기|깔끔|든든|신선|부드|바삭|진하|감동|예쁘|예뻤|예뻐|멋지|멋졌|멋있|"
         r"아름다|훌륭|힐링|여유|재방문|또 가|쫄깃|시원|고소|담백|푸짐|가성비|달콤|촉촉|신기")
FIELDS: dict[str, list[tuple]] = {
    "01_food_top5": [
        ("reason", "이 곳을 추천하는 이유", True, None, _EVAL),
        ("experience", "꼭 넣고 싶은 실제 경험(선택)", False, None, None),
    ],
    "02_time": [
        ("reason", "이 시간대에 추천하는 이유", True, None, _EVAL + r"|아침|오전|점심|오후|저녁|노을|일몰|일출|한산|붐비"),
        ("duration", "체류 시간(실제/예상 구분)", True, None, r"\d+\s*(시간|분)|반나절|하루 종일|잠깐"),
        ("experience", "실제로 방문한 시간대와 기억에 남은 경험", True, None, None),
    ],
    "03_rain": [
        ("reason", "비가 와도 추천하는 이유", True, None, _EVAL + r"|실내|비가 와도|우천"),
        ("rain_visit", "실제로 비 오는 날 방문했나요?", True, ["예", "아니오", "모름"], r"비가|비 오|비오|우천|빗|우산"),
        ("indoor", "실내·실외·혼합 중 무엇인가요?", True, ["실내", "실외", "혼합"], r"실내|실외|야외"),
        ("caution", "우천 시 주의할 점", True, None, r"주의|조심|미끄|휴무|대기|웨이팅|우산|젖"),
    ],
    "04_caution": [
        ("event", "직접 겪은 일인가요, 일반 주의사항인가요?", True, ["직접 겪은 일", "일반 주의사항"], r"겪|당했|당할 뻔|당황|직접|실제로|저도|제가|저희"),
        ("why", "왜 주의해야 하나요?", True, None, r"때문|위험|사기|분실|도난|소매치기|바가지|피해"),
        ("response", "당시 어떻게 대처했나요?", False, None, r"대처|신고|연락|해결|도움|경찰|대사관"),
        ("prevention", "독자에게 알려 줄 예방 방법", True, None, r"미리|챙기|조심|주의|확인하|피하|두지|보관|마세요|하세요|다니세요|두세요|메고"),
    ],
    "05_tips": [
        ("before", "가기 전에 알았으면 좋았을 정보", True, None, r"미리|알았으면|가기 전|전에|예약|준비"),
        ("method", "실제로 도움이 된 방법", True, None, r"방법|이용|사용|했더니|하면|덕분"),
        ("detail", "교통·예약·결제·시간대 보충 정보(선택)", False, None, r"교통|예약|결제|버스|지하철|택시|카드|현금|시간|오픈|마감"),
        ("reason", "이 방법을 추천하는 이유", True, None, _EVAL + r"|편하|편리|아낄|절약|빠르"),
    ],
}
_ITEM_KEYS = {"04_caution": r"주의|조심|사기|소매치기|도난|분실|위험|피해|바가지|당황|트러블|조심하",
              "05_tips": r"팁|꿀팁|tip|미리|알아두|준비|챙기|방법|교통|예약|결제|환전|유심|이심|와이파이"}
# 장소 이름으로 쓰지 않는 일반 소제목
_GENERIC = re.compile(r"한눈에|궁금|한줄평|추천곡|PICK|메뉴|가격|기본 ?정보|정보 정리|위치|주차|영업|FAQ|마무리|총평|요약|"
                      r"방문 기록|여행 정보|준비물|일정|DAY|오시는 길|찾아가|소개|들어가며|인사|아래의|마치며|정리|후기$|느낀 점|이야기$",
                      re.I)
_MAP_RE = re.compile(r"^\[네이버 지도 삽입:\s*(.+?)\]\s*$")
_MEDIA_RE = re.compile(r"^\[(?:사진|GIF|영상|동영상):\s*(.+?)\]\s*$")
_FACT_RE = re.compile(r"^([가-힣A-Za-z ]{1,10})\s*[:：]\s*(.+)$")
_HEAD_RE = re.compile(r"^#{2,3}\s+(.+?)\s*$")
_NAME_Q = re.compile(r"상호|가게 이름|식당 이름|장소 이름")
_ADDR_KEYS = ("주소", "위치")


class CandidateError(ValueError):
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


class SelectionMissing(Exception):
    """제작 시작 전 후보 확정·필수 답변이 끝나지 않음(409 code=reuse_selection_missing)."""

    def __init__(self, message: str, pending: list[dict] | None = None):
        super().__init__(message)
        self.message = message
        self.pending = pending or []


def norm(s: str) -> str:
    """같은 장소 판정용 이름 정규화 — 유니코드 호환 정규화·소문자·공백·문장부호 제거(지점명은 그대로 남아 다른 지점은 다른 값)."""
    s = unicodedata.normalize("NFKC", s or "").lower()
    return re.sub(r"[\s\W_]+", "", s)


def _cid(rtype: str, key: str, addr: str = "") -> str:
    return "P-" + hashlib.sha1(f"{rtype}|{key}|{norm(addr)}".encode("utf-8")).hexdigest()[:10]


def _reuse(job: dict) -> dict:
    return (db.jload(job.get("extra") or "{}") or {}).get("reuse") or {}


def enabled(job: dict) -> bool:
    """후보 선택 방식 작업인지(v0.9.1 부터 새로 만든 재사용 작업). 이전 작업은 기존 ‘후보 확인 답변’ 방식 그대로."""
    return bool(_reuse(job).get("candidate_mode"))


# ---------------------------------------------------------------- 원고 분석
def _sections(text: str) -> list[dict]:
    """원고를 소제목 단위로 나눈다: heading·텍스트 줄·사진(원래 이름)·지도 삽입 이름·사실(라벨: 값)."""
    secs = [{"heading": "", "lines": [], "photos": [], "maps": [], "facts": {}}]
    for raw in (text or "").splitlines():
        ln = raw.strip()
        if not ln:
            continue
        m = _HEAD_RE.match(ln)
        if m:
            secs.append({"heading": m.group(1).strip(), "lines": [], "photos": [], "maps": [], "facts": {}})
            continue
        s = secs[-1]
        if (m := _MAP_RE.match(ln)):
            s["maps"].append(m.group(1).strip())
        elif (m := _MEDIA_RE.match(ln)):
            s["photos"].append(m.group(1).strip())
        elif (m := _FACT_RE.match(ln)) and len(m.group(2)) <= 120:
            s["facts"].setdefault(m.group(1).strip(), m.group(2).strip())
        else:
            s["lines"].append(ln)
    return secs


def _route_stops(sec: dict) -> list[str]:
    if "한눈에" not in sec["heading"]:
        return []
    out = []
    for ln in sec["lines"]:
        if ln in ("↓", "→") or ln.upper().startswith("DAY"):
            continue
        name = re.split(r"\s+[—–-]\s+", ln, maxsplit=1)[0].strip()
        if 1 < len(name) <= 40:
            out.append(name)
    return out


def _answer_names(post: dict) -> list[str]:
    """원본 질문지에서 상호·장소 이름 칸(읽기만). 카테고리 질문지의 질문 문구로 칸을 찾는다."""
    from ..categories import CategoryError, get_category
    try:
        q = get_category(post["category_id"]).get("questions") or {}
    except CategoryError:
        return []
    out = []
    ans = post.get("answers") or {}
    for sh in (q.get("sheets") or [])[:1]:
        for b in sh.get("blocks") or []:
            if b.get("cell") and _NAME_Q.search(b.get("question") or ""):
                v = " ".join(str(ans.get(f"{sh.get('name')}!{b['cell']}") or "").split())
                if 1 < len(v) <= 40:
                    out.append(v)
    return out


def _post_region(post: dict, cache: dict) -> str:
    from .reuse_flow import _region_cells
    ans = post.get("answers") or {}
    vals = [" ".join(str(ans.get(c) or "").split()) for c in _region_cells(post["category_id"], cache)]
    return next((v[:40] for v in vals if v), "")


def _related(name: str, heading: str) -> bool:
    a, b = norm(name), norm(heading)
    return len(a) >= 2 and len(b) >= 2 and (a in b or b in a)


def _extract_post(rtype: str, post: dict, rcache: dict) -> list[dict]:
    """게시물 하나에서 장소(01~03)·항목(04·05) 후보를 뽑는다. 각 후보는 근거(소제목·줄·사진)를 가진다."""
    files = {}
    for f in post.get("files") or []:
        if f.get("available"):
            files[f.get("original_filename") or f["filename"]] = f["filename"]
            files[f["filename"]] = f["filename"]
    secs = []
    for part, text in sorted((post.get("manuscripts") or {}).items(), key=lambda x: int(x[0]) if str(x[0]).isdigit() else 0):
        secs += _sections(text)
    region = _post_region(post, rcache)
    found: list[dict] = []

    def add(name: str, how: str, name_state: str = "known", secs_: list[dict] | None = None):
        name = " ".join(name.split())[:60]
        if not name or any(norm(x["name"]) == norm(name) for x in found):
            return None
        found.append({"name": name, "how": how, "name_state": name_state, "secs": secs_ or []})
        return found[-1]

    if rtype in ITEM_TYPES:
        key = re.compile(_ITEM_KEYS[rtype], re.I)
        for s in secs:
            h = s["heading"]
            if not h or _GENERIC.search(h) and not key.search(h):
                continue
            if key.search(h) or any(key.search(x) for x in s["lines"]):
                add(h, "소제목", secs_=[s])
    else:
        for s in secs:
            for m in s["maps"]:
                add(m, "지도 삽입")
        for n in _answer_names(post):
            add(n, "질문지 상호")
        for s in secs:
            for n in _route_stops(s):
                add(n, "일정 경로")
        if not found:  # 지도·상호·경로가 없으면 사진이 있는 장소 소제목 — 이름은 사용자 확인 필요
            for s in secs:
                if s["heading"] and s["photos"] and not _GENERIC.search(s["heading"]):
                    add(s["heading"], "소제목", "unknown")
        if not found:  # 그래도 없으면 글 제목(한 글 = 한 곳) — 이름 확인 필요
            add(post.get("title") or post["id"], "글 제목", "unknown")
        single = len(found) == 1
        for c in found:
            if c["secs"]:
                continue
            rel = [s for s in secs if any(norm(m) == norm(c["name"]) for m in s["maps"]) or _related(c["name"], s["heading"])]
            c["secs"] = secs if single else rel
    out = []
    for c in found:
        photos, lines, facts, heads = [], [], {}, []
        for s in c["secs"]:
            if s["heading"] and s["heading"] not in heads:
                heads.append(s["heading"])
            for p in s["photos"]:
                fn = files.get(p)
                if fn and fn not in photos:
                    photos.append(fn)
            for ln in s["lines"]:
                if ln != post.get("title") and len(ln) >= 4 and not _GENERIC.fullmatch(ln):
                    lines.append(ln)
            for k, v in s["facts"].items():
                facts.setdefault(k, v)
        if not photos and len(found) == 1:  # 한 곳짜리 글은 그 글의 사진 모두가 이 곳 사진
            photos = list(dict.fromkeys(files.values()))
        out.append({"name": c["name"], "how": c["how"], "name_state": c["name_state"], "source_id": post["id"],
                    "job_id": post.get("job_id"), "title": post.get("title"), "url": post.get("url"), "headings": heads[:4],
                    "photos": photos, "lines": lines[:12], "facts": facts, "region": region,
                    "address": next((facts[k] for k in _ADDR_KEYS if facts.get(k)), ""),
                    "pool": len(set(files.values()))})
    return out


# ---------------------------------------------------------------- 문장 판정(v0.9.2 REUSE-01)
# 단어가 들어 있다는 이유만으로 사실을 확정하지 않는다. 문장을 절로 나눠 부정·가정·추측·전해 들은 말·일반 안내를
# 걸러 내고, 확실할 때만 known. 애매하면 unknown(사용자 확인), 원본끼리 다르면 conflict.
_CLAUSE = re.compile(r"[,.!?;。…]+|\s+(?:그리고|하지만|그런데|근데|그래도|그러나|다만)\s+|(?<=는데)\s+|(?<=지만)\s+|"
                     r"(?<=[았었였했갔왔봤됐]고)\s+|(?<=않고)\s+|(?<=아니고)\s+|(?<=[아어해와워져])서\s+|(?<=니까)\s+|(?<=[으우])니\s+")
_NEG_AFTER = re.compile(r"않|(?:^|\s)안\s|없(?!이)|아니|(?:^|\s)못|별로|전혀")
_NEG_BEFORE = re.compile(r"(?:^|\s)(?:안|못|별로|전혀|덜)\s*$")
_HYP = re.compile(r"(?:가|오|하|보|먹으|있으|없으|좋으|이|되|타|쓰|사|들르|방문하|와|봐)면(?=\s|$)|다면|[았었였]으면|"
                  r"(?<=[가-힣])(?:이)?라면(?=\s|$)|것 ?같|듯(?:해|하|요|$)|아마|(?<!알)겠|예정|싶(?!었)|다음에|다음엔|"
                  r"대요|래요|다더라|들었는데|들었어|들은|후기(?:로|에서|를|만)|라고 ?(?:하|해|들)|추천받|수도 있|지도 몰|경우")
_CONC = re.compile(r"(?:와|오|내려|내리|와서)도|오더라도|올 때|오는 날(?:엔|에는|이면)|오면")
_PAST_END = re.compile(r"[어었다고는지던음습죠네으요]")
_NEG_SENT = re.compile(r"별로|실망|아쉬|비추|최악|맛없|불친절|후회|다시는|기대 이하|그저 그|짜증|불쾌|더러")
_NO_VISIT = re.compile(r"못 ?갔|안 ?갔|가 ?보지 ?(?:못|않)|가 본 적(?:이|은)? 없|방문하지 (?:못|않)|못 가|아직 (?:못|안) |"
                       r"집에(?:만)? ?있었|집에서 (?:쉬었|보냈)|집콕|숙소에(?:만)? ?있었|(?:안|못) ?나갔|나가지 ?(?:않|못)|"
                       r"외출(?:하지|을 ?안|을 ?못)|취소(?:했|됐)|미뤘|못 ?들렀|안 ?들렀")
# v0.9.3 REUSE-03: 경험의 주체 — 다른 사람이 주어인 절은 사용자 본인 경험으로 확정하지 않는다(주어 생략은 본인으로 봄).
_OTHER_SUBJ = re.compile(r"(?:^|\s)(?:친구|지인|동생|언니|오빠|형|누나|엄마|아빠|어머니|아버지|부모님|남편|아내|와이프|남친|여친|"
                         r"남자 ?친구|여자 ?친구|아이|애들|딸|아들|동료|일행|가족|다른 ?(?:여행객|사람|관광객|손님|분|팀)|"
                         r"여행객|관광객|현지인|외국인|사람들|누군가|어떤 ?(?:사람|분)|블로거|유튜버|기사|뉴스)"
                         r"(?:들)?(?:이|가|은|는|께서|도)(?=\s)")
_FIRST = re.compile(r"(?:^|\s)(?:저|제|나|내|저희|우리)(?:가|는|도|만|들|희|의)?(?=\s|$)")
# 실제 방문을 말하는 단서(비 오는 날 ‘방문’ 판단용) — 방문과 상관없는 과거형(‘집에 있었어요’)으로 방문을 확정하지 않는다.
_VISIT = re.compile(r"갔|가서|다녀|방문|들렀|들러|도착|걸었|걸어|구경|먹었|먹고|마셨|찾았|올라갔|산책|돌아다|머물|묵었|탔|"
                    r"둘러|들어갔|있었는데 ?(?:가게|식당|카페|안)|쓰고 ?(?:다녔|갔|걸)|다녔")
_RAIN = r"(?:^|(?<=\s))비(?:가|는|도|만)?\s?(?:오|왔|와|내리|내렸)|(?:^|(?<=\s))비(?:가|는|도|만)(?=\s)|우천|빗(?:속|길|물|소리)|비를 맞"  # ‘택시비는’·‘경비가’ 제외
_EVENT_DIRECT = re.compile(r"겪었|당했|당할 뻔|당황했|잃어버렸|도난당|털렸|빼앗겼|뺏겼|소매치기당|사기당|바가지(?:를)? ?썼|놀랐|씌웠")
_EVENT_GENERAL = re.compile(r"일반(?:적인)? ?주의|겪은 (?:건|게|일은|적은) 아니|겪지(?:는|도)? 않|겪은 적(?:은|이)? 없|들은 (?:얘기|이야기)|"
                            r"많아요|많다|많으니|많대|흔하|흔해|자주 (?:있|일어|발생)")
_MIXED = re.compile(r"둘 ?다|실내외|실내.?(?:와|과|·|/|,)\s*(?:실외|야외)|(?:실외|야외).?(?:와|과|·|/|,)\s*실내|혼합|반반|섞여")
_INDOOR_NEG = r"(?:는|은|가|이|에서는|쪽은|도)?\s*(?:아니|없|않)"
# 필드별 판정 방식: eval=긍정 평가(부정·가정·부정 평가 줄 제외, 장소는 실제 방문 문장 필요) / plain=부정·가정 아님 /
# advice=일반 안내 허용(뒤따르는 부정만 제외) / actual=실제 겪은 일(과거 시제·가정 아님)
_MODE = {"reason": "eval", "duration": "plain", "experience": "actual", "caution": "advice", "why": "plain", "response": "actual",
         "prevention": "advice", "before": "advice", "method": "actual", "detail": "plain"}


def _clauses(line: str) -> list[str]:
    return [c.strip() for c in _CLAUSE.split(line) if c and c.strip()]


def _cue_state(clause: str, rx: str) -> str | None:
    """절 안 단서 판정: None(단서 없음)·'neg'(뒤따르는 부정 또는 앞선 ‘안·못’)·'hyp'(가정·추측·전해 들음)·'pos'."""
    m = re.search(rx, clause)
    if not m:
        return None
    if _NEG_AFTER.search(clause[m.end():]) or _NEG_BEFORE.search(clause[:m.start()]):
        return "neg"
    if _HYP.search(clause):
        return "hyp"
    return "pos"


def _past(text: str) -> bool:
    """과거 표현: 받침 ㅆ 음절(‘있’·‘겠’ 제외 — 맛있어요·좋겠어요는 과거가 아님) 뒤에 어미가 이어짐. 예) 갔어요·예뻤고·좋았던."""
    for i, ch in enumerate(text[:-1]):
        o = ord(ch) - 0xAC00
        if 0 <= o < 11172 and o % 28 == 20 and ch not in "있겠" and _PAST_END.match(text[i + 1]):
            return True
    return False


def _other(clause: str) -> bool:
    """다른 사람이 주어인 절(‘친구가 …’, ‘다른 여행객이 …’) — 같은 절에 ‘저·제가·저희’가 없을 때."""
    return bool(_OTHER_SUBJ.search(clause)) and not _FIRST.search(clause)


def _actual(line: str) -> bool:
    """실제로 겪은 일을 말하는 줄: 가정·추측·전해 들음이 아니고 다른 사람이 주어가 아닌 절에 과거 표현이 있고,
    방문하지 못했다(‘집에 있었어요’ 포함)는 말이 없다."""
    if _NO_VISIT.search(line):
        return False
    return any(_past(c) and not _HYP.search(c) and not _other(c) for c in _clauses(line))


def _line_cue(rx: str, line: str, mode: str) -> str | None:
    """줄 하나의 판정: 'pos'·'neg'·'hyp'·None."""
    if mode == "eval" and _NEG_SENT.search(line):  # ‘맛없었어요’처럼 긍정 단서가 없어도 부정 평가
        return "neg"
    states = [s for s in (_cue_state(c, rx) for c in _clauses(line)) if s]
    if not states:
        return None
    if "neg" in states and mode != "advice":
        return "neg"
    if mode == "advice":
        return "pos" if any(s in ("pos", "hyp") for s in states) else "neg"
    if "pos" not in states:
        return "hyp"
    if mode == "actual" and not _actual(line):
        return "hyp"
    return "pos"


def _doubt(src: str, ln: str, why: str) -> dict:
    return {"source_id": src, "line": ln[:200], "why": why}


_WHY = {"neg": "부정 표현", "hyp": "가정·추측·전해 들은 말", "conflict": "원본끼리 다름", "neg_eval": "부정적인 평가",
        "other": "다른 사람의 경험일 수 있음 — 본인 경험인지 확인", "no_visit": "방문했다는 말이 없음 — 실제 방문 여부 확인"}


def _rain_line(ln: str) -> str | None:
    """비 오는 날 실제 방문: 'yes'(비 온 날 갔다고 분명히 말함) · 'no'(비가 안 온 날 갔다는 말 — 자동으로 ‘아니오’ 확정은
    하지 않고 충돌 판단에만 씀) · 'doubt'(관련 말은 있으나 가정·일반 안내) · None."""
    cl = _clauses(ln)
    rain = [c for c in cl if re.search(_RAIN, c)]
    if not rain:
        return None
    if any(_cue_state(c, _RAIN) == "neg" for c in rain):
        return "no" if _actual(ln) else "doubt"
    if any(_CONC.search(c) or _HYP.search(c) for c in rain):
        return "doubt"
    if not _actual(ln):
        return "doubt"
    # v0.9.3: 비가 왔다는 말과 함께 ‘간·다닌·먹은’ 같은 실제 방문 단서가 있어야 ‘비 오는 날 방문’(본인·부정·가정 아닌 절)
    if not any(_VISIT.search(c) and not _HYP.search(c) and not _other(c) and _cue_state(c, _VISIT) != "neg" for c in cl):
        return "doubt"
    return "yes"


def _indoor_line(ln: str) -> str | None:
    """실내·실외 판정: '실내'·'실외'·'혼합'·'doubt'(부정·가정만 있거나 애매) · None(언급 없음)."""
    if not re.search(r"실내|실외|야외", ln):
        return None
    pos = set()
    for c in _clauses(ln):
        if _HYP.search(c):
            continue
        for term, val in (("실내", "실내"), ("실외", "실외"), ("야외", "실외")):
            for m in re.finditer(term, c):
                if not re.match(_INDOOR_NEG, c[m.end():]) and not _NEG_BEFORE.search(c[:m.start()]):
                    pos.add(val)
    if pos == {"실내", "실외"}:
        return "혼합" if _MIXED.search(ln) else "doubt"
    if len(pos) == 1:
        return next(iter(pos))
    return "doubt"


def _event_line(ln: str) -> str | None:
    """'직접 겪은 일'·'일반 주의사항'·'doubt'(다른 사람이 겪은 일 — 본인 경험인지 확인)·None."""
    if _EVENT_GENERAL.search(ln):
        return "일반 주의사항"
    found = None
    other_seen = False  # 앞 절의 주어가 다른 사람이면 주어가 생략된 뒤 절도 그 사람일 수 있음(확정하지 않음)
    for c in _clauses(ln):
        if _FIRST.search(c):
            other_seen = False
        elif _OTHER_SUBJ.search(c):
            other_seen = True
        m = _EVENT_DIRECT.search(c)
        if m and not _NEG_AFTER.search(c[m.end():]) and not _NEG_BEFORE.search(c[:m.start()]) and not _HYP.search(c):
            if other_seen or _other(c):
                found = "doubt"
            else:
                return "직접 겪은 일"  # 본인(주어 생략 포함)이 겪었다는 절이 하나라도 있으면
    return found


def _judge_field(rtype: str, fid: str, rx: str | None, opts: list | None, lines: list[tuple[str, str]], visited: bool) -> dict:
    """후보 필드 하나 판정 → {state, value, evidence, values, doubt}. 확실할 때만 known."""
    out = {"state": "unknown", "value": "", "evidence": [], "values": [], "doubt": []}
    if fid in ("rain_visit", "indoor", "event"):
        fn = {"rain_visit": _rain_line, "indoor": _indoor_line, "event": _event_line}[fid]
        found: dict[str, tuple[str, str]] = {}
        no_rain = []
        for src, ln in lines:
            v = fn(ln)
            if v == "doubt":
                why = "부정·가정·애매한 표현"
                if fid == "event" or any(_other(c) for c in _clauses(ln)):
                    why = _WHY["other"] if any(_other(c) for c in _clauses(ln)) else why
                elif fid == "rain_visit" and (_NO_VISIT.search(ln) or not _VISIT.search(ln)):
                    why = _WHY["no_visit"]
                out["doubt"].append(_doubt(src, ln, why))
            elif v == "no":
                no_rain.append((src, ln))
                out["doubt"].append(_doubt(src, ln, "비가 오지 않은 날이라는 말 — 직접 확인"))
            elif v:
                found.setdefault({"yes": "예"}.get(v, v), (src, ln))
        if found and no_rain:  # 비 온 날 갔다는 줄과 비가 안 왔다는 줄이 함께 — 원본끼리 다름
            found.setdefault("아니오", no_rain[0])
        if len(found) == 1:
            (v, (src, ln)), = found.items()
            out.update(state="known", value=v, evidence=[{"source_id": src, "line": ln[:200]}])
        elif len(found) > 1:
            out.update(state="conflict", values=sorted(found),
                       evidence=[{"source_id": s, "line": ln[:200]} for s, ln in found.values()])
        return out
    mode = _MODE.get(fid, "plain")
    if rx is None:  # experience: 실제 겪은 일을 말하는 줄만
        act = [(s, ln) for s, ln in lines if _actual(ln) and not _HYP.search(ln)]
        if act:
            out.update(state="known", value=" / ".join(ln for _, ln in act[:2])[:300],
                       evidence=[{"source_id": act[0][0], "line": act[0][1][:200]}])
        else:
            out["doubt"] = [_doubt(s, ln, "실제로 겪은 일인지 확인되지 않음") for s, ln in lines[:2]]
        return out
    pos, neg = [], []
    for src, ln in lines:
        st = _line_cue(rx, ln, mode)
        if st == "pos":
            pos.append((src, ln))
        elif st == "neg":
            neg.append((src, ln))
        elif st == "hyp":
            out["doubt"].append(_doubt(src, ln, _WHY["hyp"]))
    if mode == "eval" and neg:
        out["doubt"] += [_doubt(s, ln, _WHY["neg_eval"]) for s, ln in neg[:3]]
    if mode == "eval" and pos and neg:  # 좋다는 줄과 나쁘다는 줄이 함께 — 원본끼리 다름
        out.update(state="conflict", values=[pos[0][1][:60], neg[0][1][:60]],
                   evidence=[{"source_id": pos[0][0], "line": pos[0][1][:200]}, {"source_id": neg[0][0], "line": neg[0][1][:200]}])
        return out
    if pos and mode == "eval" and rtype in PLACE_TYPES and not visited:
        out["doubt"].append(_doubt(pos[0][0], pos[0][1], "실제 방문 문장을 찾지 못함(일반 추천일 수 있음)"))
        return out
    if pos:
        out.update(state="known", value=pos[0][1][:200], evidence=[{"source_id": pos[0][0], "line": pos[0][1][:200]}])
    return out


def _merge(rtype: str, raw: list[dict]) -> list[dict]:
    groups: dict[str, list[dict]] = {}
    for r in raw:
        groups.setdefault(norm(r["name"]), []).append(r)
    cands = []
    for key, rs in groups.items():
        addrs = sorted({norm(r["address"]): r["address"] for r in rs if r["address"]}.items())
        # 이름이 같아도 주소가 둘 이상이면 다른 곳일 수 있다 — 주소별로 나누고 서로 ‘충돌’로 표시(임의로 합치지 않음)
        buckets = [(a, [r for r in rs if norm(r["address"]) == a or (not r["address"] and i == 0)]) for i, (a, _) in enumerate(addrs)] \
            if len(addrs) > 1 else [("", rs)]
        for addr_key, members in buckets:
            if not members:
                continue
            addr_vals = sorted({r["address"] for r in members if r["address"]})
            cands.append(_candidate(rtype, key, addr_key, members, addr_vals, split=len(buckets) > 1))
    ids = [c["id"] for c in cands]
    assert len(ids) == len(set(ids))
    # 비슷한 이름(한쪽이 다른 쪽을 포함 — 예: ‘OO국밥’ / ‘OO국밥 해운대점’)은 합치지 않고 서로 알려 준다
    for c in cands:
        c["similar"] = [o["id"] for o in cands if o is not c and o["key"] != c["key"] and len(c["key"]) >= 2 and len(o["key"]) >= 2
                        and (c["key"] in o["key"] or o["key"] in c["key"])]
    return cands


def _candidate(rtype: str, key: str, addr_key: str, rs: list[dict], addr_vals: list[str], split: bool) -> dict:
    names = list(dict.fromkeys(r["name"] for r in rs))
    known_name = next((r["name"] for r in rs if r["name_state"] == "known"), None)
    photos = []
    for r in rs:
        for p in r["photos"]:
            if not any(x["filename"] == p and x["source_id"] == r["source_id"] for x in photos):
                photos.append({"filename": p, "source_id": r["source_id"]})
    lines = [(r["source_id"], ln) for r in rs for ln in r["lines"]]
    regions = sorted({r["region"] for r in rs if r["region"]})
    fields = {
        "name": {"label": "이름", "required": True, "options": None,
                 "state": "known" if known_name else "unknown", "value": known_name or names[0],
                 "evidence": [{"source_id": r["source_id"], "how": r["how"]} for r in rs][:6]},
        "region": {"label": "지역", "required": False, "options": None,
                   "state": "known" if len(regions) == 1 else ("conflict" if regions else "unknown"),
                   "value": regions[0] if len(regions) == 1 else "", "values": regions},
        "address": {"label": "주소", "required": False, "options": None,
                    "state": "conflict" if split else ("known" if len(addr_vals) == 1 else ("conflict" if addr_vals else "unknown")),
                    "value": addr_vals[0] if len(addr_vals) == 1 else "", "values": addr_vals},
        "photo": {"label": "사진", "required": True, "options": None,
                  "state": "known" if photos else "unknown", "value": f"{len(photos)}장" if photos else ""},
    }
    if split or len(addr_vals) > 1:
        fields["address"]["required"] = True  # 같은 이름·다른 주소 — 어느 곳인지 사용자가 확인
    # 실제 겪은 일을 말하는 줄(과거 표현·가정/추측/전해 들음 아님·방문 못 했다는 말 없음)만 ‘실제 경험’
    actual = [(s, ln) for s, ln in lines if _actual(ln) and not _HYP.search(ln)]
    for fid, label, req, opts, rx in FIELDS.get(rtype, []):
        j = _judge_field(rtype, fid, rx, opts, lines, bool(actual))
        fields[fid] = {"label": label, "required": req, "options": opts, "state": j["state"], "value": j["value"],
                       "evidence": j["evidence"], "values": j["values"], "doubt": j["doubt"][:3]}
    sources = []
    for r in rs:
        if not any(s["source_id"] == r["source_id"] for s in sources):
            sources.append({"source_id": r["source_id"], "job_id": r["job_id"], "title": r["title"], "url": r["url"],
                            "headings": r["headings"], "how": r["how"]})
    hows = list(dict.fromkeys(r["how"] for r in rs))
    reason = (f"{' · '.join(hows)}에서 찾음 · 원본 {len(sources)}개" + (" (여러 글에서 같은 곳을 합침)" if len(sources) > 1 else "")
              + f" · 원고 연결 사진 {len(photos)}장" + (f" · 실제 경험 {len(actual)}줄" if actual else
                                             (" · 실제로 겪은 일인지 확인되는 문장 없음" if lines else " · 원고에 경험 문장 없음")))
    notes = []
    if split:
        notes.append("이름이 같은 다른 주소의 곳이 있습니다(다른 지점일 수 있어 나눠 두었습니다).")
    if len(regions) > 1:
        notes.append("원본마다 지역이 다릅니다: " + " / ".join(regions))
    if not photos:
        notes.append("이 곳 사진을 원고에서 찾지 못했습니다" + (" — 후보를 고른 뒤 원본 사진에서 직접 골라 주세요." if any(r["pool"] for r in rs) else "."))
    if any(_NO_VISIT.search(ln) for _, ln in lines):
        notes.append("원본에 ‘가 보지 못했다’는 문장이 있습니다 — 실제 방문 여부를 확인해 주세요.")
    if rtype in PLACE_TYPES and any(_NEG_SENT.search(ln) or _line_cue(_EVAL, ln, "eval") == "neg" for _, ln in lines):
        notes.append("원본에 부정적인 평가가 있습니다 — 추천 이유로 쓰지 않습니다.")
    if rtype in PLACE_TYPES and lines and not actual:
        notes.append("실제 방문 문장을 찾지 못했습니다(일반 추천일 수 있음) — 추천 이유·경험은 직접 확인합니다.")
    return {"id": _cid(rtype, key, addr_key), "key": key, "name": fields["name"]["value"], "aliases": names[1:],
            "sources": sources, "photos": photos[:12], "experience": [{"source_id": s, "text": ln[:200],
                                                              "negative": bool(_NEG_SENT.search(ln) or _line_cue(_EVAL, ln, "eval") == "neg")}
                                                             for s, ln in actual[:6]],
            "facts": {k: v for r in rs for k, v in r["facts"].items()}, "reason": reason, "notes": notes, "fields": fields,
            "blocked": None if (photos or any(r["pool"] for r in rs)) else "원본에 쓸 수 있는 사진이 없어 원고에 넣을 수 없습니다."}


def analyze(job_id: int, force: bool = False) -> dict:
    from .reuse_flow import load_snapshot
    job = _job(job_id)
    snap = load_snapshot(job)
    ex = db.jload(job["extra"] or "{}") or {}
    r = ex.get("reuse") or {}
    sig = hashlib.sha256(f"{ANALYZER}|{r.get('type')}|{snap['sha256']}".encode()).hexdigest()
    old = ex.get("reuse_candidates")
    if old and old.get("sig") == sig and not force:
        return {**old, "reused_analysis": True}
    rcache: dict = {}
    raw = [c for p in snap["posts"] for c in _extract_post(r["type"], p, rcache)]
    cands = _merge(r["type"], raw)
    cands.sort(key=lambda c: (c["blocked"] is not None, -len(c["sources"]), -len(c["photos"]), c["name"]))
    a = {"analyzer": ANALYZER, "sig": sig, "snapshot_sha256": snap["sha256"], "type": r["type"], "created_at": db.now(),
         "candidates": cands[:MAX_CANDIDATES], "truncated": max(0, len(cands) - MAX_CANDIDATES),
         "posts": [{"source_id": p["id"], "title": p["title"], "media_files": list(p.get("media_files") or []),
                    "found": sum(1 for c in raw if c["source_id"] == p["id"])} for p in snap["posts"]]}
    with db.tx() as c:
        row = c.execute("SELECT extra FROM jobs WHERE id=?", (job_id,)).fetchone()
        e2 = db.jload(row[0] or "{}") or {}
        e2["reuse_candidates"] = a
        c.execute("UPDATE jobs SET extra=?, updated_at=? WHERE id=?", (db.jdump(e2), db.now(), job_id))
    return {**a, "reused_analysis": False}


def _job(job_id: int) -> dict:
    row = db.q1("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not row:
        raise CandidateError("작업을 찾을 수 없습니다.", 404)
    job = dict(row)
    if not enabled(job):
        raise CandidateError("후보 선택 방식의 재사용 작업이 아닙니다.", 404)
    return job


# ---------------------------------------------------------------- 선택·질문
def _photos(c: dict, sel: dict) -> list[dict]:
    """후보의 확정 사진(원본 ID + 파일 이름). 사용자가 고른 기록(sel.photos)이 있으면 그 최신 기록, 없으면 원고에서 이 후보
    소제목에 연결된 사진. 같은 게시물의 다른 장소 사진은 사용자가 직접 고르지 않는 한 들어오지 않는다."""
    mine = (sel.get("photos") or {}).get(c["id"])
    return [dict(p) for p in mine] if mine else [dict(p) for p in c.get("photos") or []]


def _effective(c: dict, sel: dict) -> dict:
    """선택·수정·답변을 반영한 후보 필드(사용자 답은 user_confirmed)."""
    f = {k: dict(v) for k, v in c["fields"].items()}
    ph = _photos(c, sel)
    f["photo"].update(state=("user_confirmed" if (sel.get("photos") or {}).get(c["id"]) else ("known" if ph else "unknown")),
                      value=f"{len(ph)}장" if ph else "")
    ed = (sel.get("edits") or {}).get(c["id"]) or {}
    if ed.get("name"):
        f["name"].update(state="user_confirmed", value=ed["name"])
    for k, v in ((sel.get("answers") or {}).get(c["id"]) or {}).items():
        if k in f and v:
            f[k].update(state="user_confirmed", value=v)
    if c["id"] in (sel.get("name_confirmed") or []) and f["name"]["state"] == "unknown":
        f["name"].update(state="user_confirmed")
    if "event" in f and "response" in f:  # 04: 직접 겪은 일일 때만 대처를 꼭 묻는다
        f["response"]["required"] = f["event"]["value"] == "직접 겪은 일"
    return f


def pending(job: dict, a: dict | None = None, sel: dict | None = None) -> list[dict]:
    """고른 후보의 필수 필드 중 unknown·conflict 만(확인된 값은 다시 묻지 않음) + 작업 공통 지역."""
    ex = db.jload(job.get("extra") or "{}") or {}
    a = a if a is not None else ex.get("reuse_candidates")
    sel = sel if sel is not None else ex.get("reuse_selection")
    if not a or not sel:
        return []
    by = {c["id"]: c for c in a["candidates"]}
    out = []
    regions = set()
    for cid in sel.get("ids") or []:
        c = by.get(cid)
        if not c:
            continue
        f = _effective(c, sel)
        if f["region"]["state"] in ("known", "user_confirmed"):
            regions.add(f["region"]["value"])
        for k, v in f.items():
            if k == "region" or not v.get("required") or v["state"] in ("known", "user_confirmed"):
                continue
            if k == "photo":
                out.append({"candidate_id": cid, "name": f["name"]["value"], "field": "photo", "label": "이 곳의 실제 사진",
                            "state": "unknown", "value": "", "options": None, "required": True, "kind": "photo",
                            "reason": "원고에서 이 곳에 연결된 사진을 찾지 못했습니다 — 원본 사진에서 직접 골라 주세요(다른 곳 사진을 자동으로 쓰지 않음)."})
                continue
            dbt = v.get("doubt") or []
            why = (("원본끼리 다릅니다: " + " / ".join(v.get("values") or [])) if v["state"] == "conflict" else
                   (f"원본 문장이 확실하지 않아 확정하지 않았습니다({dbt[0]['why']}): “{dbt[0]['line'][:80]}”" if dbt else "원본에서 찾지 못했습니다."))
            out.append({"candidate_id": cid, "name": f["name"]["value"], "field": k, "label": v["label"], "state": v["state"],
                        "value": v.get("value") or "", "options": v.get("options") or (v.get("values") if v["state"] == "conflict" and k == "address" else None),
                        "required": True, "reason": why})
    jr = (sel.get("job_answers") or {}).get("region")
    if not jr and len(regions) != 1:
        out.append({"candidate_id": None, "name": "공통", "field": "region", "label": "이번 글의 대상 지역",
                    "state": "conflict" if len(regions) > 1 else "unknown", "value": "", "options": sorted(regions) or None,
                    "required": True, "reason": ("고른 곳들의 지역이 다릅니다: " + " / ".join(sorted(regions))) if regions
                    else "원본 질문지에서 지역을 찾지 못했습니다."})
    return out


def _region_value(sel: dict, a: dict) -> tuple[str, str]:
    jr = (sel.get("job_answers") or {}).get("region")
    if jr:
        return jr, "user_confirmed"
    by = {c["id"]: c for c in a["candidates"]}
    vals = {(_effective(by[i], sel)["region"]["value"]) for i in sel.get("ids") or [] if i in by} - {""}
    return (next(iter(vals)), "known") if len(vals) == 1 else ("", "conflict" if vals else "unknown")


def _check_name(name: str, rtype: str) -> str:
    name = " ".join(str(name or "").split())
    if not name:
        raise CandidateError("후보 이름이 비어 있습니다.")
    if len(name) > 60:
        raise CandidateError("후보 이름은 60자 이내로 적어 주세요.")
    if rtype == "01_food_top5" and RANK_RE.search(name):
        raise CandidateError("맛집 TOP5는 순위가 아닙니다 — 이름에 ‘1위’·‘추천 순위’ 같은 표현을 넣을 수 없습니다.")
    return name


def select(job_id: int, body: dict) -> dict:
    """후보 확정: ids(넣을 후보, 목표 개수와 같아야 함)·excluded(제외)·edits({id:{name}})·name_confirmed(이름 그대로 확인)."""
    from .. import cleanup
    job = _job(job_id)
    r = _reuse(job)
    ex = db.jload(job["extra"] or "{}") or {}
    a = ex.get("reuse_candidates")
    if not a:
        raise CandidateError("먼저 원본을 분석해 후보를 만드세요.", 409)
    if "ranks" in body or "ranking" in body or "rank" in body:
        raise CandidateError("맛집 TOP5 등 재사용 목록은 순위를 받지 않습니다.")
    by = {c["id"]: c for c in a["candidates"]}
    ids = [str(x) for x in body.get("ids") or []]
    if len(ids) != len(set(ids)):
        raise CandidateError("같은 후보를 두 번 고를 수 없습니다.")
    unknown = [x for x in ids if x not in by]
    if unknown:
        raise CandidateError("분석 결과에 없는 후보 ID: " + ", ".join(unknown[:5]) + " (다시 분석했다면 새로 고르세요)", 409)
    excluded = [str(x) for x in body.get("excluded") or [] if str(x) in by and str(x) not in ids]
    n = int(r.get("target_count") or 0)
    if len(ids) != n:
        raise CandidateError(f"목표 {n}개 중 {len(ids)}개를 골랐습니다 — 정확히 {n}개를 골라 주세요"
                             + ("(후보가 모자라면 원본을 더 골라 재사용 작업을 새로 만들거나 개수를 바꿔 다시 만듭니다. 부족분을 지어내지 않습니다)."
                                if len(ids) < n else "."))
    blocked = [by[x]["name"] for x in ids if by[x]["blocked"]]
    if blocked:
        raise CandidateError("원고에 넣을 수 없는 후보(원본 사진 없음): " + ", ".join(blocked))
    edits = {}
    for cid, e in (body.get("edits") or {}).items():
        if cid in ids and isinstance(e, dict) and str(e.get("name") or "").strip():
            nm = _check_name(e["name"], r["type"])
            if nm != by[cid]["name"]:
                edits[cid] = {"name": nm}
    for cid in ids:
        _check_name(edits.get(cid, {}).get("name") or by[cid]["name"], r["type"])
    names = [norm(edits.get(cid, {}).get("name") or by[cid]["name"]) for cid in ids]
    if len(set(names)) != len(names):
        raise CandidateError("고른 후보 중 이름이 같은 곳이 있습니다 — 이름을 고쳐 구분하거나 하나만 고르세요.")
    name_ok = [str(x) for x in body.get("name_confirmed") or [] if str(x) in ids]
    with cleanup.exclusive():
        _not_running(job_id)
        with db.tx() as c:
            row = c.execute("SELECT extra FROM jobs WHERE id=?", (job_id,)).fetchone()
            e2 = db.jload(row[0] or "{}") or {}
            if (e2.get("reuse_candidates") or {}).get("sig") != a["sig"]:
                raise CandidateError("그 사이 분석 결과가 바뀌었습니다. 후보를 다시 확인해 주세요.", 409)
            prev = e2.get("reuse_selection") or {}
            sel = {"ids": ids, "excluded": excluded, "edits": edits, "name_confirmed": name_ok,
                   "answers": prev.get("answers") or {}, "job_answers": prev.get("job_answers") or {},
                   "photos": {k: v for k, v in (prev.get("photos") or {}).items() if k in ids},
                   "analysis_sig": a["sig"], "confirmed_at": db.now()}
            e2["reuse_selection"] = sel
            log = (e2.get("reuse_selection_log") or [])[-49:]
            log.append({"at": db.now(), "ids": ids, "edits": edits, "excluded": excluded})
            e2["reuse_selection_log"] = log
            c.execute("UPDATE jobs SET extra=?, updated_at=? WHERE id=?", (db.jdump(e2), db.now(), job_id))
    return status(job_id)


def answer(job_id: int, body: dict) -> dict:
    """부족한 정보 답하기: answers={후보ID:{필드:값}}, job={region:값}. 빈 값은 사용자 답 지우기(원본 값 상태로)."""
    from .. import cleanup
    job = _job(job_id)
    ex = db.jload(job["extra"] or "{}") or {}
    a, sel = ex.get("reuse_candidates"), ex.get("reuse_selection")
    if not a or not sel:
        raise CandidateError("먼저 후보를 확정하세요.", 409)
    by = {c["id"]: c for c in a["candidates"]}
    new = {k: dict(v) for k, v in (sel.get("answers") or {}).items()}
    for cid, vals in (body.get("answers") or {}).items():
        if cid not in sel["ids"]:
            raise CandidateError("고르지 않은 후보에는 답할 수 없습니다.")
        f = by[cid]["fields"]
        for k, v in (vals or {}).items():
            if k not in f or k == "photo":
                raise CandidateError(f"답할 수 없는 항목입니다: {k}")
            v = " ".join(str(v or "").split())[:MAX_ANSWER]
            if k == "name" and v:
                v = _check_name(v, _reuse(job).get("type"))
            opts = f[k].get("options") or (f[k].get("values") if f[k]["state"] == "conflict" and k == "address" else None)
            if v and opts and v not in opts:
                raise CandidateError(f"{f[k]['label']}: 고를 수 있는 값은 {', '.join(opts)} 입니다.")
            if r_rank(v, _reuse(job)):
                raise CandidateError("맛집 TOP5는 순위가 아닙니다 — 순위 표현을 넣을 수 없습니다.")
            if v:
                new.setdefault(cid, {})[k] = v
            else:
                new.get(cid, {}).pop(k, None)
    names = [norm(((new.get(cid) or {}).get("name")) or ((sel.get("edits") or {}).get(cid) or {}).get("name") or by[cid]["name"])
             for cid in sel["ids"]]
    if len(set(names)) != len(names):
        raise CandidateError("고른 후보 중 이름이 같은 곳이 있습니다 — 이름을 고쳐 구분해 주세요.")
    ja = dict(sel.get("job_answers") or {})
    for k, v in (body.get("job") or {}).items():
        if k != "region":
            raise CandidateError(f"답할 수 없는 항목입니다: {k}")
        v = " ".join(str(v or "").split())[:60]
        if v:
            ja[k] = v
        else:
            ja.pop(k, None)
    with cleanup.exclusive():
        _not_running(job_id)
        with db.tx() as c:
            row = c.execute("SELECT extra FROM jobs WHERE id=?", (job_id,)).fetchone()
            e2 = db.jload(row[0] or "{}") or {}
            s2 = e2.get("reuse_selection") or {}
            if s2.get("ids") != sel["ids"]:
                raise CandidateError("그 사이 후보 선택이 바뀌었습니다. 다시 확인해 주세요.", 409)
            s2["answers"], s2["job_answers"] = new, ja
            e2["reuse_selection"] = s2
            c.execute("UPDATE jobs SET extra=?, updated_at=? WHERE id=?", (db.jdump(e2), db.now(), job_id))
    return status(job_id)


MAX_PHOTOS = 12


def set_photos(job_id: int, body: dict) -> dict:
    """후보 사진 직접 고르기: candidate_id + photos=[{source_id, filename}](이 후보 원본 게시물의 사진 중에서, 순서 그대로).
    빈 목록은 사용자 선택을 지우고 원고에서 연결된 사진으로 돌아간다. 원본 사진·원본 게시물은 바꾸지 않는다(이름만 기록)."""
    from .. import cleanup
    job = _job(job_id)
    ex = db.jload(job["extra"] or "{}") or {}
    a, sel = ex.get("reuse_candidates"), ex.get("reuse_selection")
    if not a or not sel:
        raise CandidateError("먼저 후보를 확정하세요.", 409)
    cid = str(body.get("candidate_id") or "")
    if cid not in (sel.get("ids") or []):
        raise CandidateError("고른 후보의 사진만 바꿀 수 있습니다.")
    c = next(x for x in a["candidates"] if x["id"] == cid)
    srcs = {s["source_id"] for s in c["sources"]}
    pool = {(p["source_id"], f) for p in a.get("posts") or [] if p["source_id"] in srcs for f in p.get("media_files") or []}
    pick = []
    for p in body.get("photos") or []:
        if not isinstance(p, dict):
            raise CandidateError("사진은 {source_id, filename} 형식으로 보내 주세요.")
        k = (str(p.get("source_id") or ""), str(p.get("filename") or ""))
        if k[0] not in srcs:
            raise CandidateError(f"이 후보의 원본 게시물이 아닌 사진입니다: {k[1]} ({k[0]})")
        if k not in pool:
            raise CandidateError(f"원본 게시물에 없는 사진입니다: {k[1]} ({k[0]})")
        if k in {(x["source_id"], x["filename"]) for x in pick}:
            raise CandidateError(f"같은 사진을 두 번 고를 수 없습니다: {k[1]}")
        pick.append({"source_id": k[0], "filename": k[1]})
    if len(pick) > MAX_PHOTOS:
        raise CandidateError(f"후보 한 곳에 사진은 {MAX_PHOTOS}장까지 고를 수 있습니다.")
    with cleanup.exclusive():
        _not_running(job_id)
        with db.tx() as tx:
            row = tx.execute("SELECT extra FROM jobs WHERE id=?", (job_id,)).fetchone()
            e2 = db.jload(row[0] or "{}") or {}
            s2 = e2.get("reuse_selection") or {}
            if s2.get("ids") != sel["ids"] or (e2.get("reuse_candidates") or {}).get("sig") != a["sig"]:
                raise CandidateError("그 사이 후보 선택이나 분석 결과가 바뀌었습니다. 다시 확인해 주세요.", 409)
            ph = dict(s2.get("photos") or {})
            if pick:
                ph[cid] = pick
            else:
                ph.pop(cid, None)
            s2["photos"] = ph
            e2["reuse_selection"] = s2
            log = (e2.get("reuse_selection_log") or [])[-49:]
            log.append({"at": db.now(), "photos": {cid: pick}})
            e2["reuse_selection_log"] = log
            tx.execute("UPDATE jobs SET extra=?, updated_at=? WHERE id=?", (db.jdump(e2), db.now(), job_id))
    return status(job_id)


def r_rank(v: str, r: dict) -> bool:
    return r.get("type") == "01_food_top5" and bool(v and RANK_RE.search(v))


def _not_running(job_id: int) -> None:
    g = db.jload((db.q1("SELECT gen_state FROM jobs WHERE id=?", (job_id,)) or {"gen_state": "{}"})["gen_state"] or "{}") or {}
    if g.get("state") in ("starting", "running"):
        raise CandidateError("제작 중에는 후보·답변을 바꿀 수 없습니다(끝난 뒤 바꾸면 다음 제작부터 반영).", 409)


def confirmed(job: dict) -> list[dict]:
    """확정 후보(선택 순서) — 제작 자료·원고 검사용. 이름은 사용자 수정 반영."""
    ex = db.jload(job.get("extra") or "{}") or {}
    a, sel = ex.get("reuse_candidates"), ex.get("reuse_selection")
    if not a or not sel or sel.get("analysis_sig") != a.get("sig"):
        return []
    by = {c["id"]: c for c in a["candidates"]}
    out = []
    for cid in sel.get("ids") or []:
        c = by.get(cid)
        if not c:
            return []
        f = _effective(c, sel)
        out.append({"id": cid, "name": f["name"]["value"], "source_ids": [s["source_id"] for s in c["sources"]],
                    "sources": c["sources"], "photos": _photos(c, sel), "experience": c["experience"], "facts": c["facts"],
                    "fields": {k: {"label": v["label"], "state": v["state"], "value": v.get("value") or ""} for k, v in f.items()}})
    return out


def gate(job: dict) -> None:
    """제작 시작 전: 후보 선택 방식 작업은 확정 후보(목표 개수)·필수 답변이 모두 있어야 한다."""
    if not enabled(job):
        return
    ex = db.jload(job.get("extra") or "{}") or {}
    a, sel = ex.get("reuse_candidates"), ex.get("reuse_selection")
    if not a:
        raise SelectionMissing("원본을 분석해 넣을 후보를 고른 뒤 제작할 수 있습니다(후보 고르기).")
    if not sel:
        raise SelectionMissing("원고에 넣을 후보를 아직 확정하지 않았습니다(후보 고르기).")
    if sel.get("analysis_sig") != a.get("sig") or len(confirmed(job)) != int(_reuse(job).get("target_count") or 0):
        raise SelectionMissing("분석 결과가 바뀌어 후보를 다시 확정해야 합니다.")
    p = pending(job, a, sel)
    if p:
        raise SelectionMissing(f"고른 후보에 꼭 필요한 정보 {len(p)}개가 비어 있습니다(원본에서 찾지 못했거나 서로 다름).", p)


def status(job_id: int) -> dict:
    job = _job(job_id)
    r = _reuse(job)
    ex = db.jload(job["extra"] or "{}") or {}
    a, sel = ex.get("reuse_candidates"), ex.get("reuse_selection")
    stale = bool(a and sel and sel.get("analysis_sig") != a.get("sig"))
    p = pending(job, a, sel) if a and sel and not stale else []
    region = _region_value(sel, a) if a and sel and not stale else ("", "unknown")
    ready = bool(a and sel and not stale and not p and len(confirmed(job)) == int(r.get("target_count") or 0))
    return {"enabled": True, "type": r.get("type"), "type_label": TYPES.get(r.get("type"), r.get("type")),
            "target_count": r.get("target_count"), "period": r.get("period"), "analysis": a, "selection": sel,
            "stale": stale, "pending": p, "region": {"value": region[0], "state": region[1]}, "ready": ready,
            "confirmed": confirmed(job) if ready or (a and sel and not stale) else [],
            # 화면 미리보기용: 이 작업에 사본 등록된 원본 사진 이름 → 사진 ID(원본 파일은 읽기만)
            "media": {m["original_name"]: m["id"] for m in _media_use_rows(job_id)}}


def _media_use_rows(job_id: int) -> list[dict]:
    from .. import media_use
    return media_use.filter_rows(job_id, db.q("SELECT id, original_name, size FROM media WHERE job_id=? AND excluded=0", (job_id,)), "blog")


# ---------------------------------------------------------------- 제작 자료
def package_lines(job: dict) -> list[str]:
    if not enabled(job):
        return []
    cs = confirmed(job)
    ex = db.jload(job.get("extra") or "{}") or {}
    region, rstate = _region_value(ex.get("reuse_selection") or {}, ex.get("reuse_candidates") or {"candidates": []})
    lines = ["", "## 확정 후보(사용자가 고른 것 — 이 후보만, 이 순서와 무관하게 순위 없이)",
             f"- 대상 지역: {region or '(확인 필요)'} [{rstate}]",
             "- items 는 아래 후보와 1:1 입니다: `items[].id` = 후보 ID 그대로, `items[].name` = 확정 이름 그대로(바꾸지 않음), "
             "`source_ids` 는 그 후보의 원본 ID 안에서만, 실제 사진(kind=real)은 그 후보의 ‘사진’ 목록에 있는 (원본 ID, 파일 이름) 그대로만 씁니다 "
             "— 같은 게시물이라도 다른 곳의 사진은 쓰지 않습니다. AI 설명 이미지는 kind=ai_explanation·source_id=null 로만 구분합니다.",
             "- 필드 상태: known=원본에서 확인 · user_confirmed=사용자가 답함 · unknown=확인 안 됨(지어내지 말고 쓰지 않음) · conflict=원본끼리 다름(쓰지 않음).",
             "- 기계용 전체 내용은 `10_확정_후보.json`."]
    for i, c in enumerate(cs, 1):
        lines.append(f"### {c['id']} · {c['name']}")
        lines.append("- 원본: " + ", ".join(f"{s['source_id']} {s['title']}" + (f" ({' / '.join(s['headings'][:2])})" if s['headings'] else "")
                                            for s in c["sources"]))
        lines.append("- 사진(원본 ID/파일 이름 — 이것만 사용): " + (", ".join(f"{p['source_id']}/{p['filename']}" for p in c["photos"][:MAX_PHOTOS])
                                                          or "(없음 — 제작 전에 사진을 골라야 합니다)"))
        for k, v in c["fields"].items():
            if k in ("name", "photo"):
                continue
            if v["value"] or v["state"] != "unknown":
                lines.append(f"- {v['label']}: {v['value'] or '—'} [{v['state']}]")
        for e in c["experience"][:3]:
            tag = " — 부정적 평가: 추천 이유·장점으로 쓰지 않음" if e.get("negative") else ""
            lines.append(f"  - 원본 경험({e['source_id']}{tag}): {e['text']}")
    return lines


def package_json(job: dict) -> dict:
    ex = db.jload(job.get("extra") or "{}") or {}
    sel = ex.get("reuse_selection") or {}
    region, rstate = _region_value(sel, ex.get("reuse_candidates") or {"candidates": []})
    return {"analyzer": ANALYZER, "selection_confirmed_at": sel.get("confirmed_at"), "region": {"value": region, "state": rstate},
            "candidates": confirmed(job)}


def check_items(job: dict, items: list[dict]) -> None:
    """원고 items 와 확정 후보의 정확한 대조(ID·이름·원본·사진). 문자열 포함 비교를 쓰지 않는다."""
    from .kit import SpecError
    cs = confirmed(job)
    if not cs:
        raise SpecError("확정한 후보가 없습니다(후보 고르기에서 넣을 곳을 확정한 뒤 제작합니다).")
    by = {c["id"]: c for c in cs}
    got = [str(it.get("id") or "") for it in items]
    extra = [f"{it.get('id')}({it.get('name')})" for it in items if str(it.get("id") or "") not in by]
    if extra:
        raise SpecError("확정 후보에 없는 항목: " + ", ".join(extra))
    if len(got) != len(set(got)):
        raise SpecError("같은 후보가 원고에 두 번 들어 있습니다.")
    miss = [c["name"] for c in cs if c["id"] not in got]
    if miss:
        raise SpecError("확정 후보가 원고에 없습니다: " + ", ".join(miss))
    for it in items:
        c = by[str(it["id"])]
        if (it.get("name") or "").strip() != c["name"]:
            raise SpecError(f"{c['id']}: 항목 이름 ‘{it.get('name')}’이(가) 확정 이름 ‘{c['name']}’과 다릅니다.")
        bad = [s for s in it.get("source_ids") or [] if s not in c["source_ids"]]
        if bad:
            raise SpecError(f"{c['name']}: 이 후보의 근거가 아닌 원본({', '.join(bad)})을 씁니다.")
        allowed = {(p["source_id"], p["filename"]) for p in c["photos"]}
        for m in it.get("media") or []:
            kind = m.get("kind")
            if kind == "ai_explanation":  # AI 설명 이미지는 실제 사진으로 쓰지 않음 — 원본 ID 를 붙일 수 없다
                if m.get("source_id"):
                    raise SpecError(f"{c['name']}: AI 설명 이미지({m.get('filename')})에 원본 ID 를 붙일 수 없습니다.")
                continue
            if kind != "real":
                raise SpecError(f"{c['name']}: 미디어 종류는 real(실제 사진) 또는 ai_explanation(AI 설명 이미지)이어야 합니다.")
            if m.get("source_id") not in c["source_ids"]:
                raise SpecError(f"{c['name']}: 이 후보 원본이 아닌 사진({m.get('filename')})을 씁니다.")
            if (m.get("source_id"), m.get("filename")) not in allowed:
                raise SpecError(f"{c['name']}: 이 후보에 확정된 사진이 아닙니다({m.get('source_id')}/{m.get('filename')}) — "
                                "같은 게시물의 다른 곳 사진일 수 있습니다. 필요하면 후보 확인에서 사진을 직접 추가하세요.")
