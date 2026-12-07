# 입력·데이터 명세 v1.1
사용자가 제공한 기존 맛집 공용 56문항(필수 8, 선택 48) 및 메뉴별기록을 그대로 유지하고 현재 앱 스키마에 매핑한다. 기존 ID 보존. 57번 미주문 대표 메뉴·가격·근거, 58번 중복되지 않는 독자 Q&A용 추가 팁을 선택 질문으로 추가한다(총 58개, 필수 8, 선택 50). 신규 질문은 답변이 이미 있거나 해당 사항이 없으면 건너뛴다. AI가 확인 가능한 현재 정보는 사용자에게 다시 묻지 않는다. 실제 대표사진은 후보 목록에서 사용자 선택(필수, 원본/파생 파일 연결), 썸네일 후보 선택과 독립. 가로 비율의 수치·크롭 방식은 아직 별도 사용자 승인 필요. 외부 조회 값은 자동 채우되 출처/확인일을 저장하고 사용자 실제 답변과 구분. 주문 메뉴별 이름/수량/방문 당시 가격/맛/추천 여부, 예약/대기/주차 경험은 아는 것만 입력한다. 공란은 모름, 강제 추측 금지. 관련 게시물 링크 및 협찬 고지는 기존 규칙 보존.

## 출력 JSON 필드 (example_demo.json 참조)
- is_demo: bool. 실제 제작 false; 가상 원고 true. 실제 게시 금지 표시.
- title: string, title_candidates: [{title, reason, keywords:[string]}] (약 5개), 검색량 미확인 시 생략. 검색 분석/후보는 본문 외부.
- greeting: string[2], intro: string[], hero_filename: string(최종 선택한 가로 파일). 원본/파생 매핑은 앱 회차 메타데이터에 보관.
- facts: [{label,value,basis,source,checked_at}]. basis=visit/verified/editorial, demo 전용 demo. 방문 정보는 방문 날짜 명시. verified는 URL 및 ISO 날짜 필수. editorial은 제안임을 문구에 표시. null 허용(미확인), 렌더링 값은 설명 가능한 문자열만. 지도 map_name, map_url은 실제 플레이스 확인 시 사용. URL은 편집 메모에서 제공.
- menu: [{name,price,basis,source,checked_at,ordered}]. price 문자열 또는 null. ordered bool 또는 null. 실제 주문과 대표 메뉴 구분을 메뉴명/참고 문구로 표현. menu_note 문자열: 방문 당시 vs 현재 및 확인일/출처 구분.
- recommendation: null 또는 {name,lines:string[]}, 실제 경험 근거가 없으면 생략/별도 제안 표기.
- stories: [{heading,media:[{role,filename}],lines:string[],highlight:string}]. 1~6줄(약 5줄 목표), highlight 정확히 한 번 포함. 한 단위 1회 강조. 복수 미디어 가능. 관련글 연결 필요 시 앱의 기존 링크 기능 보존 및 안전한 http(s) 링크로 렌더링.
- faq: [{question,answer,basis,source,checked_at}], 접두어 Q./A.는 renderer가 추가, 근거 없으면 생략/미확인 안내.
- verdict: string[] (1문장, 모바일 의미 단위), thumbnail_filename: string, music:{track,reason}, tags:string[], editor_notes:string[]. 서명은 템플릿 고정. 태그 마지막.
- 프로그램 통합 시 파일 목록, 원본/가로 파생본 일치, 실제 경로, 가격·출처·날짜·개인정보 및 게시 전 삽입 표시 제거를 별도 검사. 이 참조 renderer는 파일 시스템/외부 정보 사실 검증을 대신하지 않는다.


[2026-12-04 v1.2 변경] 오늘의 아래 PICK 제목 아래 가로 구분선 제거. 다른 영역(한눈에 보기·메뉴·본문 소제목·Q&A 등)의 기존 구분선 및 디자인, 58문항, 기존 썸네일은 그대로 유지. 최종 통합에는 v1.2 우선. 프로그램 수정하지 않음.

## 공통 SEO 데이터 추가 (기존 JSON 확장)
- main_keyword: 비어 있지 않은 문자열 1개(게시물 단위). main_keyword_source: user / ai_delegated (가상 예시는 demo). title_extra: 사용자 지정 제목·썸네일 추가 문구(선택).
- title_candidates: 후보 5개 {title,reason,keywords:[string]}; 실제 제작 시 모두 메인 키워드 포함, 선택 제목은 후보 중 하나. 검색량이 확인되지 않으면 수치 금지.
- intro와 사진 아래 stories.lines(여행은 days[].stories[].lines)는 별도 집계. 공백 정규화 및 대소문자 무시; 이야기 블록 내부에서만 집계, 서로 다른 블록을 연결해 일치시키지 않음. 도입 1회, 실제 이야기 1~2회. 제목·태그·정보표 등은 제외. 참조 renderer에서 검증. 질적 검수(실제 경험·궁금증·자연스러움)는 AI/사용자가 별도로 수행.
- 입력 UI의 기존 제목/썸네일 질문 ID를 유지하고 문구를 메인 키워드 질문으로 확장. 답변 '메인: ... / 추가: ...' 또는 '추천받기'. 앱에서 구조화 필드로 분리 가능하며 기존 답변 데이터 호환성을 보존한다. 키워드 필드는 최종 생성 전 결정, 위임 시 AI가 제안/선정. 임의로 과거 답변을 삭제하거나 질문 ID를 변경하지 않는다.

이번 카테고리: 기존 질문 50번을 메인 키워드 명시 질문으로 변경. 문항 수 및 필수/선택 상태 유지. 맛집은 정확한 상호·지점명 또는 실제 지역+메뉴 검색어를 우선.
