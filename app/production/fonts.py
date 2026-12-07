"""v0.9.0 썸네일 고정 폰트 관리(앱이 직접 합성하는 카테고리 — 07 일상 등).

- 폰트 파일은 저장소에 넣지 않는다(Git 제외 `fonts/`). 사용자 승인 뒤 공식 배포처에서 받아 이 폴더에 둔다.
- 스펙이 해시를 정해 둔 폰트는 해시가 같을 때만 쓴다. 다르면 ‘확인 필요’(승인 시안과 대조 후 사용자 승인 — 스펙 규칙).
- 없거나 다르면 썸네일을 만들지 않는다(임의 대체 글꼴 금지). 앱은 폰트를 자동으로 내려받지 않는다.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from ..config import ROOT

FONTS = ROOT / "fonts"
APPROVALS = FONTS / "approved.json"  # 해시가 스펙과 다른 파일을 사용자가 대조 후 승인한 기록 {세트/파일: sha256}

# 스펙 04_reference 의 폰트 명세 그대로(배포처·파일·해시). sha256 None = 스펙이 해시를 정하지 않음(처음 승인한 파일로 고정).
FONT_SETS: dict[str, dict] = {
    "daily": {
        "label": "07 일상 썸네일(은 펜·은 펜흘림)",
        "license": "GPLv2(은글꼴 Extra)",
        "source": "https://ctan.org/pkg/unfonts-extra",
        "files": {
            "UnPen.ttf": {"sha256": "0fc0546ea1cbc27c0863b2bf35b995b50402fd93dcff30278144b811e8a87ac2",
                          "url": "https://mirrors.ctan.org/fonts/unfonts-extra/UnPen.ttf"},
            "UnPenheulim.ttf": {"sha256": "ef96f689c51c243842f477c271d8be21a64c3a0c6d46df2ec19aaa1bad23d603",
                                "url": "https://mirrors.ctan.org/fonts/unfonts-extra/UnPenheulim.ttf"},
        },
    },
    "pretendard": {
        "label": "05 숙소·06 제품·여행 영문 라벨 썸네일(Pretendard)",
        "license": "SIL Open Font License 1.1",
        # 2026-12-05 공식 릴리스 v1.3.9(Pretendard-1.3.9.zip, 47,304,526바이트, sha256 04be351a…c428a)의 public/static OTF로 고정
        # — 스펙: ‘실제 버전과 SHA256 기록, 이후 고정 버전 사용, 자동 최신 버전 교체 금지’
        "source": "https://github.com/orioncactus/pretendard/releases/download/v1.3.9/Pretendard-1.3.9.zip",
        "version": "1.3.9",
        "files": {
            "Pretendard-Light.otf": {"sha256": "51418ee96ef96e9059db88d7da82f24fada1f4aca70d5157c878ea6b460dd343", "url": None},
            "Pretendard-Medium.otf": {"sha256": "d39e50e4bb52b4993b6a4eeb821a171254745bd824446af01e1f616b89fface0", "url": None},
            "Pretendard-SemiBold.otf": {"sha256": "c89bc43027dc7cde5726e96223376f8eec09302b2fc1f8147fd5b57cfc376118", "url": None},
            "Pretendard-Bold.otf": {"sha256": "2e91915fab54df71cc9598ebf608b2bdb54c6fe3c066ac61dff0bc44fca71cc7", "url": None},
            "Pretendard-ExtraBold.otf": {"sha256": "c35fe941b7568d52a96010561540e47f9d3948dfde66ba25bc1908233e0a40cd", "url": None},
            "Pretendard-Black.otf": {"sha256": "94628b0bcea8936b6e5c30d98d685eb9bbaffb0fe2ed255542ecc656c248e021", "url": None},
        },
    },
    # v0.9.5 국내여행 분할 썸네일 편수 표시(‘1편’·‘2편’) 글자 — 2026-12-05 사용자 승인 후 공식 배포처(Google Fonts 저장소)에서 받아 고정.
    # v0.9.5 보완: 해외여행 일차 표시(‘N일차’)도 같은 글꼴(2026-12-06 사용자 요청 — 승인 파란 표시를 해외여행 합성에도).
    # 승인 해외여행 ‘1일차’ 손글씨의 원본 글꼴은 없어 같은 글꼴이라고 보장하지 않는다(사용자 비교 승인 항목).
    "nanum_pen": {
        "label": "여행 썸네일 파란 편수·일차 표시(나눔손글씨 펜)",
        "license": "SIL Open Font License 1.1(NHN Corporation)",
        "source": "https://github.com/google/fonts/tree/main/ofl/nanumpenscript",
        # 운영 적용 때 글꼴과 함께 반드시 옮길 문서(tools/font_check.py --require 가 확인 — 앱 동작에는 쓰지 않음)
        "license_files": ["LICENSE_OFL-1.1.txt", "SOURCE.txt"],
        "files": {
            "NanumPenScript-Regular.ttf": {"sha256": "6f0d1ab29c7894010dc88831fb7a0a51edb79136e450344183de5b1a8b52bd43",
                                           "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/nanumpenscript/NanumPenScript-Regular.ttf"},
        },
    },
}
# 07 일상: CTAN 공식 배포본(2026-12-05 내려받음)은 스펙 해시와 다르다(스펙 해시는 승인 시안을 만든 Linux 환경의 파일).
# 승인 시안과 같은 사진·문구로 렌더해 비교한 결과 글자 영역은 픽셀 차이 0(사진 영역만 WEBP 디코딩 차이 최대 10/255).
# 스펙 규칙상 사용자가 이 비교를 보고 승인해야 쓴다 → tools/font_check.py --approve daily (approved.json 에 기록)
CTAN_DAILY = {"UnPen.ttf": "8755b251ae83447387d81900eea114a18e8805abe3d32853eb8702734ad07c05",
              "UnPenheulim.ttf": "65362a6c2a73ae9d3e31399bd356e9bb4309453a64869c463934bc49c2c811aa"}


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _approved() -> dict:
    try:
        return json.loads(APPROVALS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def status(set_id: str, base: Path | None = None) -> dict:
    """{"ok": bool, "dir": 경로, "files": [{name, state: ok|missing|mismatch|unpinned, sha256}], "message"}"""
    fs = FONT_SETS[set_id]
    d = (base or FONTS) / set_id
    appr = _approved() if base is None else {}
    files = []
    for name, meta in fs["files"].items():
        p = d / name
        if not p.is_file():
            files.append({"name": name, "state": "missing"})
            continue
        sha = _sha(p)
        want = meta["sha256"] or appr.get(f"{set_id}/{name}")
        if want is None:
            st = "unpinned"
        elif sha == want or appr.get(f"{set_id}/{name}") == sha:
            st = "ok"
        else:
            st = "mismatch"
        files.append({"name": name, "state": st, "sha256": sha})
    bad = [f for f in files if f["state"] != "ok"]
    msg = "" if not bad else (
        f"{fs['label']} 폰트가 필요합니다: " + ", ".join(f"{f['name']}({ {'missing': '없음', 'mismatch': '해시 다름 — 승인 시안과 대조 후 승인 필요', 'unpinned': '처음 승인 필요'}[f['state']] })" for f in bad)
        + f". 배포처: {fs['source']} · 폴더: {d}")
    return {"ok": not bad, "set": set_id, "dir": str(d), "files": files, "message": msg}


def path(set_id: str, name: str, base: Path | None = None) -> Path:
    return (base or FONTS) / set_id / name


def approve(set_id: str, base: Path | None = None) -> dict:
    """사용자가 대조 결과를 보고 승인할 때만 호출(tools/font_check.py). 지금 파일의 해시를 approved.json 에 기록한다."""
    st = status(set_id, base)
    appr = _approved() if base is None else {}
    added = {}
    for f in st["files"]:
        if f["state"] == "missing":
            raise FileNotFoundError(f"{f['name']} 이(가) 없습니다: {st['dir']}")
        if f["state"] != "ok":
            appr[f"{set_id}/{f['name']}"] = f["sha256"]
            added[f["name"]] = f["sha256"]
    if added:
        path_ = (base or FONTS) / "approved.json"
        path_.parent.mkdir(parents=True, exist_ok=True)
        tmp = path_.with_suffix(".tmp")
        tmp.write_text(json.dumps(appr, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path_)
    return {"set": set_id, "approved": added}
