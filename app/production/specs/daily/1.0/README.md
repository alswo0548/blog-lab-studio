# ARAE DAILY 07 v1.0 — Claude 전달용
사용자 승인 B안 스케치북 + 일상 HTML v0.2의 독립 패키지. 10개 카테고리 통합 때 참고하며 현재 프로그램 미수정. 기존 01~06 원본 덮어쓰기 금지. 정형 질문지 XLSX 없음.

- 01_design: 사용자 승인 HTML 원본, 동적 HTML shell/fragments, 기존 A 복사 JavaScript.
- 02_prompt: 일상 제작 프롬프트, 자유 입력 및 데이터 명세, 공통 10개 카테고리 실제 원고 기준(06 원문).
- 03_data: 검수용 입력/출력 JSON, 표준 라이브러리 참조 렌더러, 예시 HTML/TXT(실제 경험 없음, 게시 금지).
- 04_reference: 승인 B안, 빈 레이아웃, 원본 사진, 재현 렌더러, CTAN 다운로드/폰트 명세. 폰트 파일 미포함.
- 05_validation: 자동 테스트, 실제 실행 결과, 통합 검수 명세 및 Notion 기록용 문서.

## 실행 (루트에서)
`python 03_data/render.py 03_data/example_demo.json 03_data/rendered_demo.html 03_data/rendered_demo.txt 03_data/input_demo.json`
`python 05_validation/test_daily.py`
썸네일은 `04_reference/썸네일_및_폰트_설치_명세.md` 참조. 실제 사용자의 일상으로 검수한 모범 원고는 아직 없다. 예시 문단 수는 실제 분량 상한 아님. 실제 발행 금지. 추가 유료 API·외부 비용 금지. 실검증/미검증은 test_results.txt 참조.
