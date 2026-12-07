"""v0.9.0 공통 제작 엔진.

AI는 카테고리 스펙의 구조화 원고(JSON)만 만든다. 앱은
- 스펙 팩(specs/<카테고리>/<버전>/ — 승인 fragments·A 복사 shell·제작 프롬프트·질문 스키마)을 읽어
- JSON을 검수(validate)하고 고정 템플릿으로 HTML을 렌더링하며(render)
- 같은 JSON에서 기존 형식의 result.md 원고를 결정적으로 만든다(to_manuscript) — 기존 가져오기·원고 검수·추천곡·게시용 원고가 그대로 동작.

작업은 생성 때 스펙 ID@버전을 jobs.extra.production 에 고정한다. 새 버전이 추가돼도 과거 작업·게시물은 바뀌지 않는다.
"""
