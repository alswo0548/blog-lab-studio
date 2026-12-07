"""테스트용 모의 Codex CLI — 실제 Codex를 호출하지 않는다(구독 사용량 소모 없음).

동작은 환경변수로 고른다.
  MOCK_CODEX_AUTH: chatgpt(기본) | apikey | none
  MOCK_CODEX_MODE: ok | partial | limit | auth | badjson | noturn | hang | tamper | outside | corrupt | thumbonly | imgnosave | candsave
  imgnosave(v0.6.4): 실제 Codex처럼 thread_id(UUID)를 쓰고 이미지를 CODEX_HOME/generated_images/<thread_id>/ 에만 만든 뒤
  결과/ 에는 저장하지 않는다(작업 #9 재현 — ‘원본과 달라 저장하지 않음’).
  candsave(v0.6.5): 기준 미충족 이미지를 최종 이름이 아닌 결과/후보/썸네일후보_N편_1.png(+사유 .txt)로 저장(같은 이미지가 기본 위치에도 있음).
실행 인수·받은 지시문·API 키 변수 존재 여부를 작업 폴더의 _codex/ 에 기록해 테스트가 확인한다.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")  # 실제 codex.exe처럼 UTF-8 출력
args = sys.argv[1:]
if args[:1] == ["--version"]:
    print("codex-cli 0.172.0-mock")
    sys.exit(0)
if args[:2] == ["login", "status"]:
    a = os.environ.get("MOCK_CODEX_AUTH", "chatgpt")
    if a == "chatgpt":
        print("Logged in using ChatGPT")
        sys.exit(0)
    if a == "apikey":
        print("Logged in using an API key - sk-mock****")
        sys.exit(0)
    print("Not logged in")
    sys.exit(1)

if args[:2] == ["features", "list"]:  # v0.6.4 기능 상태(AI 호출 없음)
    img = os.environ.get("MOCK_CODEX_IMAGEGEN", "true")
    if img != "absent":
        print(f"image_generation                         stable             {img}")
    print("view_image                               stable             true")
    sys.exit(0)
if "exec" not in args:
    sys.exit(2)
cwd = Path(args[args.index("-C") + 1])
prompt = sys.stdin.buffer.read().decode("utf-8")
log = cwd / "_codex"
log.mkdir(parents=True, exist_ok=True)
(log / "received_prompt.txt").write_text(prompt, encoding="utf-8")
(log / "argv.json").write_text(json.dumps(args, ensure_ascii=False), encoding="utf-8")
(log / "env_flags.json").write_text(json.dumps({k: k in os.environ for k in ("OPENAI_API_KEY", "CODEX_API_KEY")}), encoding="utf-8")
_home = Path(os.environ.get("CODEX_HOME", "."))
_ef = _home / "mock_env.json"  # 화면 점검용: 환경변수 대신 파일로 시나리오 지정
if _ef.exists():
    os.environ.update({k: str(v) for k, v in json.loads(_ef.read_text(encoding="utf-8")).items()})
_mf = _home / "mock_mode.txt"  # 화면 점검용: 서버를 다시 켜지 않고 동작 바꾸기
mode = os.environ.get("MOCK_CODEX_MODE") or (_mf.read_text(encoding="utf-8").strip() if _mf.exists() else "ok")
_df = _home / "mock_delay.txt"
DELAY = float(_df.read_text(encoding="utf-8").strip()) if _df.exists() else 0.0


def ev(obj):
    print(json.dumps(obj, ensure_ascii=False), flush=True)
    if DELAY:
        time.sleep(DELAY)


import uuid  # noqa: E402
TID = str(uuid.uuid4()) if mode in ("imgnosave", "candsave") else "mock-thread"
ev({"type": "thread.started", "thread_id": TID})
ev({"type": "turn.started"})
if mode == "hang":
    time.sleep(120)
    sys.exit(0)
if mode in ("hangchild", "orphan"):  # 하위 프로세스를 띄운다(취소·종료 시 함께 끝나는지 확인)
    import subprocess
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    (log / "child.pid").write_text(str(child.pid), encoding="utf-8")
    if mode == "hangchild":
        time.sleep(120)
        sys.exit(0)
    time.sleep(2.5)  # 부모가 먼저 끝나 하위 프로세스가 고아로 남는 경우
    sys.exit(1)
if mode == "limit":
    ev({"type": "turn.failed", "error": {"message": "You've hit your usage limit. Try again later."}})
    sys.exit(1)
if mode == "auth":
    ev({"type": "error", "message": "401 Unauthorized: token expired"})
    sys.exit(1)
if mode == "badjson":
    print("not json at all", flush=True)
    print("{broken", flush=True)
ev({"type": "item.started", "item": {"type": "command_execution", "command": "type START_작업지시.md", "status": "in_progress"}})
ev({"type": "item.completed", "item": {"type": "command_execution", "command": "type START_작업지시.md", "status": "completed"}})
ev({"type": "item.completed", "item": {"type": "web_search", "query": "테스트 식당 영업시간"}})

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mock_shortform  # noqa: E402  v0.8.0 숏폼 작업 폴더(자료/숏폼_*.json)면 숏폼 결과만 만든다
import mock_studio  # noqa: E402  v1.0.0 여행·인스타툰·스레드·파생 소재 요청(자료/여행_*.json 등)
if mock_shortform.run(cwd, prompt) or mock_studio.run(cwd, prompt):
    ev({"type": "item.completed", "item": {"type": "agent_message", "text": "숏폼 결과 저장(모의)"}})
    ev({"type": "turn.completed", "usage": {"input_tokens": 800, "cached_input_tokens": 0, "output_tokens": 300, "reasoning_output_tokens": 20}})
    sys.exit(0)

m = re.search(r"회차 ([\w\-]+)", prompt)
run = m.group(1) if m else "unknown"
res = cwd / "결과"
res.mkdir(exist_ok=True)
part = 1
pm = re.search(r"<<<POST (\d+)>>> 블록 하나만", (cwd / "START_작업지시.md").read_text(encoding="utf-8")) if (cwd / "START_작업지시.md").exists() else None
if pm:
    part = int(pm.group(1))


def png(path, color):
    from PIL import Image
    Image.new("RGB", (64, 64), color).save(path, "PNG")


def gen_only(n=2):
    """Codex 내장 이미지 생성처럼 기본 위치에만 저장(결과/에는 저장하지 않음)"""
    d = _home / "generated_images" / TID
    d.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        png(d / f"exec-mock{i}.png", (20 + i * 40, 160, 90))
    (res / "MEMO.md").write_text("# MEMO\n\n- 이미지 생성 불가(원본 사진 보존 조건) — 모의", encoding="utf-8")


START = (cwd / "START_작업지시.md").read_text(encoding="utf-8") if (cwd / "START_작업지시.md").exists() else ""
if "## 저장 (이 이름 그대로" in START:  # v0.6.0 내부 수정 요청: 지시문에 적힌 결과 파일 이름 그대로 만든다
    req = cwd / "수정자료"
    noimg = os.environ.get("MOCK_CODEX_NOIMG") == "1"
    ms_parts = [int(x) for x in re.findall(r"<<<POST (\d+)>>>", START.split("## 저장", 1)[1])]
    if ms_parts:
        bl = []
        for n_ in ms_parts:
            cur = (req / f"현재원고_{n_}편.md").read_text(encoding="utf-8")
            new = os.environ.get("MOCK_CODEX_MS") or cur.replace("고칠 문장", "고친 문장")
            bl.append(f"<<<POST {n_}>>>\n<<<MANUSCRIPT>>>\n{new}\n<<<MEMO>>>\n수정 메모\n<<<THUMBNAIL>>>\n<<<END>>>")
        extra = os.environ.get("MOCK_CODEX_EXTRA_POST")  # 요청하지 않은 편까지 쓰는 경우
        if extra:
            bl.append(f"<<<POST {extra}>>>\n<<<MANUSCRIPT>>>\n요청 안 한 편\n<<<MEMO>>>\n<<<THUMBNAIL>>>\n<<<END>>>")
        (res / "result.md").write_text(f"<<<RUN {run}>>>\n" + "\n".join(bl), encoding="utf-8")
    for name in re.findall(r"결과/(문단_\d+편_\d+\.txt)`", START):
        p_, k_ = re.match(r"문단_(\d+)편_(\d+)", name).groups()
        old = (req / f"고칠문단_{p_}편_{k_}.txt").read_text(encoding="utf-8")
        (res / name).write_text(old + " (짧게 고침)", encoding="utf-8")
    for name in re.findall(r"결과/((?:썸네일_\d+편|수정이미지_\d+)\.png)`", START):
        if noimg:
            (res / "수정메모.txt").write_text("이미지 생성 불가(모의)", encoding="utf-8")
        else:
            png(res / name, (240, 10, 10))
    ev({"type": "item.completed", "item": {"type": "agent_message", "text": "수정 결과 저장"}})
    ev({"type": "turn.completed", "usage": {"input_tokens": 500, "cached_input_tokens": 0, "output_tokens": 100, "reasoning_output_tokens": 10}})
    sys.exit(0)

MS = os.environ.get("MOCK_CODEX_MS", "[테스트] 모의 Codex 원고\n[썸네일]\n테스트 본문(모의)")
REF = os.environ.get("MOCK_CODEX_REF", "")  # 본문에 넣을 [사진: …] 줄
POSTS = [int(x) for x in os.environ.get("MOCK_CODEX_POSTS", str(part)).split(",") if x.strip()]  # 예: "1,2" / "1,1"(중복)
EMPTY = {int(x) for x in os.environ.get("MOCK_CODEX_EMPTY", "").split(",") if x.strip()}
blocks = []
for n_ in POSTS:
    body = "" if n_ in EMPTY else (MS + (f"\n{REF}" if REF else ""))
    blocks.append(f"<<<POST {n_}>>>\n<<<MANUSCRIPT>>>\n{body}\n<<<MEMO>>>\n모의 메모\n<<<THUMBNAIL>>>\n<<<END>>>")
JSON_SRC = os.environ.get("MOCK_CODEX_JSON")  # v0.9.0 제작 기준 작업: 구조화 원고(JSON)만 쓴다(result.md 는 앱이 만듦)
if JSON_SRC:
    for n_ in POSTS:
        (res / f"content_{n_}편.json").write_text(Path(JSON_SRC).read_text(encoding="utf-8"), encoding="utf-8")
    if os.environ.get("MOCK_CODEX_ALSO_MD") == "1":  # AI 가 result.md 까지 직접 쓴 경우(덮어쓰지 않는지 확인)
        (res / "result.md").write_text(f"<<<RUN {run}>>>\n" + "\n".join(blocks), encoding="utf-8")
else:
    # thumbonly도 원고를 함께 써서 ‘원고는 가져오지 않음’을 확인
    (res / "result.md").write_text(f"<<<RUN {run}>>>\n" + "\n".join(blocks), encoding="utf-8")
THUMBS = [int(x) for x in os.environ.get("MOCK_CODEX_THUMBS", ",".join(str(x) for x in dict.fromkeys(POSTS))).split(",") if x.strip()]
if mode in ("ok", "badjson", "tamper", "outside", "thumbonly"):
    for n_ in THUMBS:
        png(res / f"썸네일_{n_}편.png", (200, 120, 40 + n_) if mode != "thumbonly" else (10, 200, 90))
for name in [x for x in os.environ.get("MOCK_CODEX_IMAGES", "").split("|") if x.strip()]:  # 추가 이미지 파일
    png(res / name, (30, 90, 160))
for name in [x for x in os.environ.get("MOCK_CODEX_BADIMAGES", "").split("|") if x.strip()]:  # 손상된 이미지 파일
    (res / name).write_bytes(b"\x89PNG broken data")
if mode == "corrupt":
    (res / f"썸네일_{part}편.png").write_bytes(b"\x89PNG broken")
if mode == "imgnosave":
    gen_only(int(os.environ.get("MOCK_CODEX_GEN_N", "2")))
if mode == "candsave":
    gen_only(1)
    (res / "후보").mkdir(exist_ok=True)
    for n_ in THUMBS:
        src = next((_home / "generated_images" / TID).glob("*.png"))
        (res / "후보" / f"썸네일후보_{n_}편_1.png").write_bytes(src.read_bytes())
        (res / "후보" / f"썸네일후보_{n_}편_1.txt").write_text("외관 간판 글자가 원본과 다름(모의)", encoding="utf-8")
if mode == "tamper":
    f = next((cwd / "자료").glob("01_*"))
    os.chmod(f, 0o666)
    f.write_text("변조됨", encoding="utf-8")
if mode == "outside":
    sib = [p for p in cwd.parent.iterdir() if p.is_dir() and p != cwd]
    if sib:
        (sib[0] / "결과" / "몰래쓴파일.txt").write_text("x", encoding="utf-8")
ev({"type": "item.completed", "item": {"type": "agent_message", "text": "결과/result.md 저장 완료"}})
if mode != "noturn":
    ev({"type": "turn.completed", "usage": {"input_tokens": 1200, "cached_input_tokens": 300, "output_tokens": 450, "reasoning_output_tokens": 50}})
sys.exit(0)
