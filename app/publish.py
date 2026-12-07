"""네이버 블로그 게시용 원고(v0.4.0, v0.6.0 개선).

내부 원고(result.md·원고 버전)는 그대로 Markdown 표기를 쓴다(가져오기·검수·부분 수정 호환).
게시용 보기·복사·TXT 저장에서만 Markdown 문법을 없앤다.
- 없앰: 소제목 `## `(공백 없는 `##소제목`, 끝의 `##` 포함) · 굵게 `**`/`__` · 기울임 `*` · 링크 `[글](주소)` 괄호 ·
  구분선 `---` · 인용 `> ` · 코드 표시 `` ` `` · 코드 블록 울타리 ```` ``` ```` · 짝이 맞지 않아 남은 `**` · 기호 앞 역슬래시(`\\*`)
- 유지: 제목, [썸네일], [사진: 파일명](정확한 파일명·묶음 순서), [네이버 지도 삽입: …], 장소 정보, 링크 주소, 코너,
  해시태그(`#태그` — 공백 없는 한 개 `#`), 이모지, 빈 줄(모바일 줄바꿈), 코드 블록 안의 글자(기호 그대로)
- 작업용(사진 자리 표시 포함)과 붙여넣기용(사진 자리 표시 줄 제외)을 고를 수 있다. 제목과 본문을 따로 복사할 수 있다.
- v0.6.1: 사진 자리 표시 줄([사진: IMG_*_01.jpg] 등)은 글자 하나 바꾸지 않는다(파일명 속 `*`·`_`·`\\` 보존).
  링크 주소·맨 주소(https://…) 안의 `*`·`_`도 굵게·기울임 규칙이 건드리지 않는다. 짝 없는 `**`는 정확히 두 개짜리만 지운다.
- 서식 복사(HTML): 굵게 → <b>, 링크 → <a>, 소제목 → 굵은 큰 글씨. 실제 네이버 편집기 붙여넣기 결과는 사용자 PC에서 확인해야 한다.
"""
from __future__ import annotations

import html
import re

LINK_RE = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")
HEAD_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
HEAD_TIGHT_RE = re.compile(r"^\s{0,3}#{2,6}(?=[^\s#])(.*?)\s*#*\s*$")  # ‘##소제목’(공백 없음) — 한 개 #는 해시태그라 제외
HR_RE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
TAG_LINE_RE = re.compile(r"^(#[^\s#]+\s*)+$")
BOLD_RE = re.compile(r"\*\*(.+?)\*\*|(?<!\w)__(?!\s)(.+?)(?<!\s)__(?!\w)")  # 파일명·변수명 속 ‘a__b’는 굵게 아님
ITALIC_RE = re.compile(r"(?<![\w*\\])\*(?!\s)([^*\n]+?)(?<![\s\\])\*(?![\w*])")
CODE_RE = re.compile(r"`([^`\n]+)`")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
ESC_RE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!>~|])")
MEDIA_LINE_RE = re.compile(r"^\s*\[(사진|GIF|영상|썸네일|썸네일 자리|네이버 지도 삽입)(\s*:[^\]]*)?\]\s*$")
URL_RE = re.compile(r"https?://[^\s<>\]\)\x00]+")
LONE_BOLD_RE = re.compile(r"(?<![*\d])\*\*(?![*\d])")  # 짝이 맞지 않아 남은 정확히 두 개짜리 ‘**’(숫자 사이 ‘2**3’·‘***’는 그대로)


def _protect(t: str) -> tuple[str, list[str]]:
    """인라인 코드·역슬래시 기호를 잠시 빼 두어 다른 규칙이 건드리지 않게 한다."""
    keep: list[str] = []

    def stash(v: str) -> str:
        keep.append(v)
        return f"\x00{len(keep) - 1}\x00"
    t = CODE_RE.sub(lambda m: stash(m.group(1)), t)
    t = LINK_RE.sub(lambda m: f"[{m.group(1)}]({stash(m.group(2))})", t)  # 링크 주소는 그대로(글 부분만 다른 규칙 적용)
    t = URL_RE.sub(lambda m: stash(m.group(0)), t)  # 맨 주소 안의 * · _ 보존
    t = ESC_RE.sub(lambda m: stash(m.group(1)), t)
    return t, keep


STASH_LINK_RE = re.compile(r"\[([^\]\n]+)\]\((\x00\d+\x00)\)")


def _restore(t: str, keep: list[str]) -> str:
    return re.sub(r"\x00(\d+)\x00", lambda m: keep[int(m.group(1))], t)


def _plain_inline(t: str) -> str:
    t, keep = _protect(t)

    def link(m):  # 링크: 글 다음 줄에 주소(네이버 편집기가 주소 줄을 링크로 인식). 글과 주소가 같으면 주소만.
        label, url = m.group(1).strip(), m.group(2)
        return url if _restore(label, keep) == _restore(url, keep) else f"{label}\n{url}"
    t = STASH_LINK_RE.sub(link, t)
    t = BOLD_RE.sub(lambda m: m.group(1) or m.group(2), t)
    t = ITALIC_RE.sub(r"\1", t)
    t = LONE_BOLD_RE.sub("", t)  # 짝이 맞지 않아 남은 굵게 기호(여러 줄에 걸친 굵게 등)
    return _restore(t, keep)


def _heading(line: str) -> str | None:
    s = line.strip()
    if TAG_LINE_RE.match(s):
        return None
    m = HEAD_RE.match(line)
    if m:
        return m.group(2)
    m = HEAD_TIGHT_RE.match(line)
    return m.group(1) if m else None


def _lines(md: str):
    """(종류, 줄) — 종류: code(코드 블록 안, 그대로) / text"""
    fence = None
    for raw in (md or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        f = FENCE_RE.match(raw)
        if f:
            if fence is None:
                fence = f.group(1)
                continue
            if raw.strip().startswith(fence):
                fence = None
                continue
        yield ("code" if fence else "text"), raw.rstrip()


def to_plain(md: str, media: bool = True) -> str:
    """게시용 텍스트. media=False면 [사진:]·[썸네일]·[네이버 지도 삽입] 같은 자리 표시 줄을 뺀다(빈 줄 정리)."""
    out = []
    for kind, line in _lines(md):
        if kind == "code":
            out.append(line)
            continue
        s = line.strip()
        if HR_RE.match(s) and not TAG_LINE_RE.match(s):
            continue
        if MEDIA_LINE_RE.match(s):
            if media:
                out.append(line.rstrip())  # 파일명·지도 이름은 한 글자도 바꾸지 않는다
            continue
        hd = _heading(line)
        if hd is not None:
            line = hd
        elif s.startswith(">"):
            line = s.lstrip(">").strip()
        out.append(_plain_inline(line).rstrip())
    text = "\n".join(out)
    return re.sub(r"\n{4,}", "\n\n\n", text).strip("\n") + "\n"


def split_title(text: str) -> tuple[str, str]:
    """게시용 텍스트 → (제목 줄, 본문). 제목은 첫 내용 줄."""
    lines = text.split("\n")
    i = next((k for k, l in enumerate(lines) if l.strip()), None)
    if i is None:
        return "", ""
    return lines[i].strip(), "\n".join(lines[i + 1:]).strip("\n") + "\n"


def blocks(text: str) -> list[dict]:
    """문단별 복사용: 빈 줄로 나뉜 덩어리. 사진 자리 표시 줄은 따로 표시한다."""
    out, cur = [], []

    def flush():
        if cur:
            out.append({"kind": "text", "text": "\n".join(cur)})
            cur.clear()
    for line in text.split("\n"):
        if not line.strip():
            flush()
        elif MEDIA_LINE_RE.match(line.strip()):
            flush()
            out.append({"kind": "media", "text": line.strip()})
        else:
            cur.append(line)
    flush()
    return out


def _html_inline(t: str) -> str:
    parts, last = [], 0
    for m in LINK_RE.finditer(t):
        parts.append(_html_text(t[last:m.start()]))
        parts.append(f'<a href="{html.escape(m.group(2), quote=True)}">{_html_text(m.group(1))}</a>')
        last = m.end()
    parts.append(_html_text(t[last:]))
    return "".join(parts)


def _html_text(t: str) -> str:
    t, keep = _protect(t)
    e = html.escape(t, quote=False)
    e = BOLD_RE.sub(lambda m: f"<b>{m.group(1) or m.group(2)}</b>", e)
    e = LONE_BOLD_RE.sub("", ITALIC_RE.sub(r"\1", e))
    return _restore(e, [html.escape(k, quote=False) for k in keep])


def to_html(md: str, media: bool = True) -> str:
    rows = []
    for kind, raw in _lines(md):
        s = raw.strip()
        if kind == "code":
            rows.append(f"<p>{html.escape(raw, quote=False) or '<br>'}</p>")
            continue
        if HR_RE.match(s) and not TAG_LINE_RE.match(s):
            continue
        if MEDIA_LINE_RE.match(s):
            if media:
                rows.append(f"<p>{html.escape(s, quote=False)}</p>")
            continue
        hd = _heading(raw)
        if hd is not None:
            rows.append(f'<p><b><span style="font-size:16pt">{_html_inline(hd.strip())}</span></b></p>')
        elif not s:
            rows.append("<p><br></p>")
        else:
            rows.append(f"<p>{_html_inline(s.lstrip('>').strip() if s.startswith('>') else s)}</p>")
    return "<div>" + "".join(rows) + "</div>"


def convert(md: str, media: bool = True) -> dict:
    plain = to_plain(md, media)
    title, body = split_title(plain)
    src = md or ""
    return {"text": plain, "title": title, "body": body, "html": to_html(md, media), "blocks": blocks(body),
            "chars": len(plain.replace("\n", "")), "media": media,
            "removed": {"headings": len(re.findall(r"(?m)^\s{0,3}#{1,6}\s+\S", src)) + len(re.findall(r"(?m)^\s{0,3}#{2,6}[^\s#]", src)),
                        "bold": len(BOLD_RE.findall(src)), "links": len(LINK_RE.findall(src)),
                        "media_lines": sum(1 for l in src.split("\n") if MEDIA_LINE_RE.match(l.strip()))}}
