# 자유 입력 / 구조화 데이터 명세
정형 질문지 XLSX 없음. UI: 기록 날짜(사용자 확인), 큰 자유 입력란, 미디어 첨부 및 선택, 키워드 직접/AI 추천 선택, 대표사진/썸네일 사진 독립 선택, 필요 시 미디어 설명 및 순서. 예시 문구는 placeholder이며 실제 데이터로 저장 금지. 사용자 원문 보존, 개인정보 공개 여부 확인, 필요시만 추가 질문. 파일명 날짜 추정은 확정 금지. 처리 단계: 입력 검증 → 키워드/제목 추천 → 데이터 생성 → 구조 검사 → 고정 HTML/TXT 및 썸네일 렌더 → 사용자 검수. 추가 비용 0원; 프로그램 기존 저장/작업보관함 정책 준수.

## 입력 객체
- demo: boolean (검수용 true; 실제 제작 false)
- diary_text: 비어 있지 않은 자유 입력 문자열
- diary_date: YYYY-MM-DD 실제 기록 날짜, 미확인 시 확인 후 진행
- keyword_mode: manual | auto; manual이면 keyword 필수, auto면 추천 및 사용자가 변경 가능
- media_files: 고유한 원본 파일명 배열(확장자 포함, 중복 이름 충돌은 UI에서 해결)
- representative, thumbnail_photo: media_files 중 선택한 실제 사진(동일 선택 가능)
- optional_media_notes: 파일명→사용자 설명 문자열 매핑(선택), 순서 배열은 별도 선택 필드로 확장 가능

## 출력 객체
`example_demo.json` 참조. demo(boolean), diary_date, keyword, title_candidates(정확히 5개 title/reason), title(선택 후보), greeting(정확히 2줄), intro(문자열 배열), media_files(원본 이름), representative(원본 이름), stories(가변 배열), closing(문자열 배열), one_line, thumbnail(생성한 썸네일 파일명), thumbnail_selection(photo/date/title/subtitle), song(곡명·아티스트), song_reason(1~2줄), tags(해시태그 배열), sources(출처·확인일 및 근거; 없으면 []), review_notes(검수사항).
- stories 각 객체: heading/label(둘 다 값 있거나 둘 다 빈 문자열), kind: representative | photo | gif | video | text; placeholder는 demo 전용, file: 원본 파일명(text는 빈 값), lines: 1~6줄, highlight: lines 중 정확히 한 번 등장하는 구절. 대표사진 단위는 첫 번째, file=representative, 재삽입 없이 사진 아래 이야기만 출력. 이후 새로운 에피소드 heading/label 필요, 같은 에피소드의 다음 미디어는 빈 heading/label 가능. 실제 파일 없는 text만 허용하되 경험을 확인된 입력에서만 구성. 검수용 placeholder는 실제 파일이 아님을 표시. 실제 생산에서 금지. 제목·도입·본문 키워드 횟수는 별도 검사. 강조 정확히 한 곳, 글자 폭 20~23자는 목표이며 어절/자연스러운 흐름 우선(검수 경고). 반복·허구·사실관계·출처·실제 폰트/네이버 적용은 사람 검수.
- `thumbnail_selection.date`는 diary_date와 일치. 렌더 CLI에는 YYYY. MM. DD. 형식으로 전달. 제목/부제는 한 줄; 긴 문구는 축소 후 실패하면 단축 요청.
- 실제 제작 시 입력 파일명/대표/썸네일 선택을 출력과 교차 비교. 예시는 실제 경험이 없으며 게시 금지.
