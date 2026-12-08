<div align="center">

# BLOG LAB STUDIO

**실제 경험 기반 AI 콘텐츠 제작·재사용 워크스테이션**

직접 블로그를 운영하며 발견한 반복 작업을 질의응답 기반으로 반자동화하고, **하나의 블로그 게시물을 재사용 글·쇼츠·인스타툰·스레드로 확장**하는 Windows 로컬 제작 도구입니다.

[실제 기능 화면](https://alswo0548.github.io/minjae-portfolio/blog-lab-studio.html) · [기획·설계·개발 과정 (Notion)](https://app.notion.com/p/423070614e0081088990f7b4bb8a5b31) · [핵심 구현](TECHNICAL.md)

</div>

## 주요 화면 · 기능 시연

| 경험 및 자료 입력 | 블로그 원고·썸네일 |
|:---:|:---:|
| [![경험 및 자료 입력 시연](https://raw.githubusercontent.com/alswo0548/minjae-portfolio/main/studio-portfolio/demo_01_input.jpg)](https://alswo0548.github.io/minjae-portfolio/blog-lab-studio.html#form) | [![블로그 원고·썸네일 시연](https://raw.githubusercontent.com/alswo0548/minjae-portfolio/main/studio-portfolio/demo_02_blog_production.jpg)](https://alswo0548.github.io/minjae-portfolio/blog-lab-studio.html#media) |
| **게시물 재사용·파생 소재 추천** | **인스타툰 제작·부분 편집** |
| [![게시물 재사용 시연](https://raw.githubusercontent.com/alswo0548/minjae-portfolio/main/studio-portfolio/demo_03_reuse.jpg)](https://alswo0548.github.io/minjae-portfolio/blog-lab-studio.html#reuse) | [![인스타툰 부분 편집 시연](https://raw.githubusercontent.com/alswo0548/minjae-portfolio/main/studio-portfolio/demo_05_instatoon.jpg)](https://alswo0548.github.io/minjae-portfolio/blog-lab-studio.html#toon) |

각 화면을 클릭하면 해당 기능의 영상이 자동 재생되는 웹 포트폴리오로 이동합니다.

[맛집·여행 쇼츠 시연](https://alswo0548.github.io/minjae-portfolio/blog-lab-studio.html#shorts) · [스레드 제작·편집 시연](https://alswo0548.github.io/minjae-portfolio/blog-lab-studio.html#threads) · [작업보관함·내보내기 시연](https://alswo0548.github.io/minjae-portfolio/blog-lab-studio.html#archive)

실제 프로그램 화면을 녹화한 데모이며 일부 AI 응답은 시연용 데이터로 대체했습니다.

## 주요 기능

| 기능 | 설명 |
|---|---|
| **질의응답·자료 관리** | 카테고리별 실제 경험 수집 및 사진·영상·문서 연결 |
| **블로그 제작** | 자료 선별, AI 실행, 원고·썸네일 후보 생성 및 검증 |
| **게시물 재사용** | 게시 원본의 스냅샷을 활용한 재사용 글 5종 제작 및 파생 소재 추천 |
| **쇼츠** | 맛집·여행 자료 기반 장면 구성, 자막·캐릭터 합성, 영상 렌더링 |
| **인스타툰** | 캐릭터 에셋 재사용 및 변경된 페이지만 재렌더링 |
| **스레드** | 소재 기반 글 제작과 선택한 문단의 부분 수정 |
| **작업보관함** | 작업 상태·판본 관리, 복구 및 결과물 내보내기 |

## 콘텐츠 제작 파이프라인

```mermaid
flowchart TD
    A["실제 경험 · 질의응답 · 사진/영상/문서"] --> B["자료 선별 · 작업 패키지 구성"]
    B --> C["외부 AI 실행 · 결과 검증"]
    C --> D["원고·썸네일 / 사용자 검토·게시"]
    D --> E["게시 원본 스냅샷"]
    E --> F["재사용 블로그 글"]
    E --> G["파생 소재 추천 · 사용자 선택"]
    G --> H["쇼츠"]
    G --> I["인스타툰"]
    G --> J["스레드"]
```

사용자의 실제 경험과 최종 선택을 유지하는 **반자동화** 방식입니다. 작업 상태와 편집 판본은 SQLite에, 결과물은 로컬 파일에 저장합니다.

## 기술 구성

- **Backend·데이터:** Python · FastAPI · Uvicorn · SQLite
- **Frontend:** JavaScript · HTML · CSS
- **AI 연동:** Codex CLI · JSON 기반 작업 요청 및 결과 검증
- **미디어 처리:** Pillow · OpenCV · NumPy · FFmpeg
- **문서·테스트:** openpyxl · pytest

[시스템 아키텍처](03_Architecture/architecture.svg) · [기능별 Workflow](04_Workflow/) · [ERD 및 DB 설계](05_ERD/) · [UI 흐름](06_UI_Flow/)

## 담당 역할

**이민재 · [@alswo0548](https://github.com/alswo0548) · 1인 개인 프로젝트**

요구사항 정의 / 시스템 설계 / Frontend·Backend 구현 / AI 실행 연동 / 데이터 관리 및 검수

## 로컬 실행

Windows에서 의존성 설치 후 실행합니다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

브라우저에서 `http://127.0.0.1:8765` 접속.

공개용 소스는 운영 데이터·개인 미디어·비공개 글꼴·캐릭터 에셋·참고 원고를 제외했습니다. AI 제작에는 구독 인증된 Codex 환경이, 영상·이미지 렌더링에는 FFmpeg와 해당 에셋 등 추가 환경이 필요합니다. 제외한 참고 자료에 의존하는 일부 테스트는 실패하거나 건너뜁니다.

[의존성](requirements.txt) · [설정 예시](settings.example.json) · [실행 환경](실행환경_예시.md)

```text
app/production/   블로그 제작 및 원본 재사용
app/derive.py      파생 소재 추천·선택
app/shortform/     쇼츠 제작·렌더링
app/toon/          인스타툰·에셋·부분 렌더링
app/threads.py     스레드 제작·편집
app/main.py        FastAPI 및 작업 관리
app/db.py          SQLite 및 데이터 보호
web/               웹 UI
tests/             자동화 테스트
```

상세 기술 구현과 설계 근거는 [**TECHNICAL.md**](TECHNICAL.md)와 [**Notion 프로젝트 문서**](https://app.notion.com/p/423070614e0081088990f7b4bb8a5b31)에 정리했습니다.
