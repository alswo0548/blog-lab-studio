// v0.4.0 아이콘·일러스트(직접 그린 인라인 SVG). v0.5.0: 카테고리 선 아이콘·밝은 작업면용 제작 방식 그림. 외부 이미지·실제 블로그 썸네일을 쓰지 않는다.
// 사용자가 직접 만든 이미지로 바꾸려면 docs/카테고리_이미지_규격.md 참고(web/assets/categories/<id>.png 가 있으면 그 파일을 우선 사용).

const svg = (markup) => {
  const t = document.createElement('template');
  t.innerHTML = markup.trim();
  return t.content.firstElementChild;
};

const I = {
  pen: '<path d="M4 20h4L19 9l-4-4L4 16v4z"/><path d="M14 6l4 4"/>',
  archive: '<rect x="3" y="4" width="18" height="4" rx="1"/><path d="M5 8v11h14V8"/><path d="M10 12h4"/>',
  image: '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="9" cy="10" r="1.8"/><path d="M21 16l-5-5-8 8"/>',
  film: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 5v14M17 5v14M3 9.5h4M3 14.5h4M17 9.5h4M17 14.5h4"/>',
  music: '<path d="M9 18V6l11-2v12"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="17.5" cy="16" r="2.5"/>',
  book: '<path d="M5 4.5A1.5 1.5 0 0 1 6.5 3H19v15H6.5A1.5 1.5 0 0 0 5 19.5z"/><path d="M5 19.5A1.5 1.5 0 0 0 6.5 21H19v-3"/><path d="M9 7.5h6"/>',
  sliders: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
  drive: '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01"/>',
  power: '<path d="M12 3v8"/><path d="M6.3 6.6a8 8 0 1 0 11.4 0"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4-4"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  spark: '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5L18 18M6 18l2.5-2.5M15.5 8.5L18 6"/>',
  shield: '<path d="M12 3l7 3v5c0 4.5-3 8-7 10-4-2-7-5.5-7-10V6z"/><path d="M9 12l2 2 4-4"/>',
  info: '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5M12 8h.01"/>',
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
  bell: '<path d="M6 16V11a6 6 0 1 1 12 0v5l2 2H4z"/><path d="M10 20a2 2 0 0 0 4 0"/>',
  leaf: '<path d="M5 19c0-8 5-14 15-15-1 10-7 15-15 15z"/><path d="M5 19l8-8"/>',
  // v0.5.0 카테고리 선 아이콘(이모지 대신)
  'c-domestic_travel': '<path d="M2.5 19l6.5-10 4.5 6 3-4 5 8z"/><circle cx="17" cy="5.5" r="1.8"/>',
  'c-overseas_travel': '<path d="M21 3L3 10.5l7 2.5 2.5 7z"/><path d="M10 13L21 3"/>',
  'c-restaurant': '<path d="M3.5 12h17a8.5 8.5 0 0 1-17 0z"/><path d="M14 3.5l-2.5 7M18.5 3.5l-3.5 7"/>',
  'c-climbing': '<path d="M7 21c1.5-3 .5-6 4-8.5s2-5.5 6-8"/><circle cx="6.5" cy="7" r="1.7"/><circle cx="17.5" cy="15" r="1.7"/><circle cx="12" cy="19" r="1.2"/>',
  'c-product_review': '<path d="M4 8l8-4 8 4v8l-8 4-8-4z"/><path d="M4 8l8 4 8-4M12 12v8"/>',
  'c-stay_review': '<path d="M4 11l8-6 8 6v9H4z"/><path d="M10 20v-5h4v5"/>',
  // v0.7.0 준비 중 카테고리·새 콘텐츠 메뉴
  'c-daily': '<circle cx="12" cy="12" r="4"/><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M5.6 18.4L7 17M17 7l1.4-1.4"/>',
  'c-ai_study': '<path d="M4 6l8-3 8 3-8 3z"/><path d="M7 7.5v4.5c0 1.5 2.2 3 5 3s5-1.5 5-3V7.5"/><path d="M20 6v6"/>',
  'c-ai_info': '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3"/><path d="M10 10h4v4h-4z"/>',
  'c-dev_log': '<path d="M8 8l-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14"/>',
  shorts: '<rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 9.5l3 2.5-3 2.5z"/>',
  toon: '<rect x="3" y="4" width="8" height="7" rx="1"/><rect x="13" y="4" width="8" height="7" rx="1"/><rect x="3" y="13" width="18" height="7" rx="1"/>',
  thread: '<path d="M5 5h14v10H9l-4 4z"/><path d="M9 9h6M9 12h4"/>',
  bookmark: '<path d="M6 3h12v18l-6-4-6 4z"/>',
  smile: '<circle cx="12" cy="12" r="8.5"/><path d="M8.5 14.5c1 1.2 2.1 1.8 3.5 1.8s2.5-.6 3.5-1.8M9 10h.01M15 10h.01"/>',
  library: '<path d="M5 4v16M9 4v16"/><path d="M13 5l4-1 3 15-4 1z"/>',
  grid: '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
  chevl: '<path d="M14.5 6l-6 6 6 6"/>',
  chevr: '<path d="M9.5 6l6 6-6 6"/>',
  'c-other': '<path d="M6 3.5h8l4 4V20a.5.5 0 0 1-.5.5h-11A.5.5 0 0 1 6 20z"/><path d="M14 3.5v4h4M9 12h6M9 16h4"/>',
};

export function icon(name, cls = '') {
  return svg(`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" class="${cls}">${I[name] || ''}</svg>`);
}
// 카테고리 아이콘: 등록된 선 아이콘이 없으면 문서 모양(새 카테고리 대비)
export function catIcon(cid, cls = '') { return icon(I[`c-${cid}`] ? `c-${cid}` : 'c-other', cls); }
export const iconMarkup = (name) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${I[name] || ''}</svg>`;

// 머리말: 저녁의 작업실 — 창밖 밤하늘, 스탠드 불빛 아래 노트북·커피·화분(숲색 톤, v0.4.1 다듬음)
export function heroArt() {
  return svg(`<svg viewBox="0 0 440 200" aria-hidden="true" preserveAspectRatio="xMaxYMax meet">
  <defs>
    <linearGradient id="hs" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#A8E8C7" stop-opacity=".9"/><stop offset="1" stop-color="#83D9AE" stop-opacity=".55"/></linearGradient>
    <linearGradient id="hd" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2E4F40"/><stop offset="1" stop-color="#162B22"/></linearGradient>
    <linearGradient id="hw" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0C1C18"/><stop offset="1" stop-color="#173A30"/></linearGradient>
    <radialGradient id="hl" cx=".5" cy="0" r="1"><stop offset="0" stop-color="#F2C978" stop-opacity=".34"/><stop offset=".55" stop-color="#F2C978" stop-opacity=".08"/><stop offset="1" stop-color="#F2C978" stop-opacity="0"/></radialGradient>
    <radialGradient id="hg" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#83D9AE" stop-opacity=".18"/><stop offset="1" stop-color="#83D9AE" stop-opacity="0"/></radialGradient>
  </defs>
  <!-- 창 -->
  <rect x="58" y="18" width="128" height="104" rx="8" fill="url(#hw)" stroke="#2F4C40" stroke-width="3"/>
  <path d="M122 18v104M58 70h128" stroke="#2F4C40" stroke-width="3"/>
  <circle cx="160" cy="40" r="9" fill="#EDE3C4" opacity=".9"/><circle cx="164" cy="37" r="8" fill="#0F221C"/>
  <g fill="#EDF4EF"><circle cx="80" cy="34" r="1.2" opacity=".8"/><circle cx="104" cy="48" r="1" opacity=".6"/><circle cx="142" cy="90" r="1.1" opacity=".5"/><circle cx="76" cy="96" r=".9" opacity=".6"/><circle cx="170" cy="104" r="1" opacity=".5"/></g>
  <path d="M58 104c18-8 34-6 50 0s30 6 46-2 24-6 32-2v22H58z" fill="#1E4436" opacity=".9"/>
  <!-- 스탠드 불빛 -->
  <path d="M300 54L210 166h196z" fill="url(#hl)"/>
  <circle cx="260" cy="110" r="96" fill="url(#hg)"/>
  <!-- 책상 -->
  <rect x="0" y="168" width="440" height="32" fill="url(#hd)"/>
  <rect x="0" y="165" width="440" height="4" fill="#41685A"/>
  <ellipse cx="300" cy="167" rx="98" ry="3" fill="#F2C978" opacity=".18"/>
  <!-- 스탠드 -->
  <path d="M392 166h30" stroke="#2B463B" stroke-width="5" stroke-linecap="round"/>
  <path d="M407 164L392 98 334 62" fill="none" stroke="#3A5C4E" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
  <path d="M318 46l30 6-6 20-30-6z" fill="#4F7A68"/><path d="M314 64l28 6" stroke="#F2C978" stroke-width="3" stroke-linecap="round" opacity=".9"/>
  <!-- 노트북 -->
  <path d="M196 166h160l-10-10H206z" fill="#3F5E50"/>
  <rect x="212" y="62" width="124" height="94" rx="7" fill="#24392F" stroke="#56806C" stroke-width="2"/>
  <rect x="220" y="70" width="108" height="78" rx="3" fill="#0F1D18"/>
  <rect x="228" y="78" width="54" height="6" rx="3" fill="url(#hs)"/>
  <rect x="228" y="92" width="40" height="30" rx="3" fill="#2E5544"/>
  <path d="M230 118l10-11 8 7 6-5 12 9z" fill="#5FB98D"/><circle cx="258" cy="100" r="3" fill="#E8B85A"/>
  <rect x="274" y="94" width="44" height="4" rx="2" fill="#4F7564"/><rect x="274" y="103" width="36" height="4" rx="2" fill="#4F7564"/>
  <rect x="274" y="112" width="42" height="4" rx="2" fill="#4F7564"/><rect x="228" y="130" width="90" height="4" rx="2" fill="#35554A"/>
  <rect x="228" y="138" width="62" height="4" rx="2" fill="#35554A"/>
  <!-- 커피 -->
  <rect x="152" y="138" width="28" height="28" rx="5" fill="#EDF4EF"/><path d="M180 145h5a6 6 0 0 1 0 12h-5" fill="none" stroke="#EDF4EF" stroke-width="4"/>
  <rect x="152" y="138" width="28" height="7" rx="3" fill="#B98A62"/>
  <path d="M160 130c-4-6 4-8 0-14M170 130c-4-6 4-8 0-14" fill="none" stroke="#A8E8C7" stroke-opacity=".5" stroke-width="2.4" stroke-linecap="round"/>
  <!-- 노트 -->
  <rect x="80" y="152" width="58" height="14" rx="2" fill="#83D9AE" transform="rotate(-4 109 159)"/>
  <rect x="86" y="146" width="52" height="10" rx="2" fill="#E8B85A" transform="rotate(3 112 151)"/>
  <!-- 화분 -->
  <path d="M24 166l-5-30h34l-5 30z" fill="#C9875A"/><rect x="17" y="132" width="38" height="6" rx="2" fill="#D99A6C"/>
  <path d="M36 132c-2-20-14-27-27-30 4 13 11 25 27 30z" fill="#5FB98D"/>
  <path d="M36 132c0-24 9-36 22-43-1 16-7 32-22 43z" fill="#83D9AE"/>
  <path d="M36 132c-7-13-7-27-2-40 7 11 7 27 2 40z" fill="#4C9F78"/>
</svg>`);
}

const CAT_ART = {
  domestic_travel: `<rect width="320" height="200" fill="#16302A"/>
    <circle cx="238" cy="58" r="22" fill="#E8B85A" opacity=".9"/>
    <path d="M0 132L62 74l40 34 56-58 70 70 40-30 52 42v68H0z" fill="#2F5E4B"/>
    <path d="M0 150l70-42 50 30 64-46 66 52 70-30v86H0z" fill="#3E7A60"/>
    <path d="M0 200v-26c40-10 90-6 130 6s110 18 190-8v28z" fill="#24493B"/>
    <path d="M146 200c10-24 40-38 60-52s30-26 42-30" fill="none" stroke="#EDF4EF" stroke-width="6" stroke-linecap="round" opacity=".85"/>
    <path d="M146 200c10-24 40-38 60-52s30-26 42-30" fill="none" stroke="#24493B" stroke-width="1.5" stroke-dasharray="6 7"/>
    <g fill="#1C3D31"><path d="M40 168l10-26 10 26z"/><path d="M58 172l8-20 8 20z"/><path d="M262 164l9-24 9 24z"/><path d="M280 170l7-18 7 18z"/></g>`,
  overseas_travel: `<rect width="320" height="200" fill="#132C2E"/>
    <circle cx="160" cy="112" r="64" fill="#1F4A45"/>
    <g fill="none" stroke="#83D9AE" stroke-opacity=".55" stroke-width="2"><circle cx="160" cy="112" r="64"/><ellipse cx="160" cy="112" rx="28" ry="64"/><path d="M96 112h128M104 80h112M104 144h112"/></g>
    <path d="M128 92c10-8 24-6 30 2s-2 16 8 22 4 18-8 18c-14 0-24-10-30-22s-6-16 0-20z" fill="#5FB98D" opacity=".85"/>
    <path d="M30 70c40-40 120-52 190-30" fill="none" stroke="#EDF4EF" stroke-opacity=".6" stroke-width="2" stroke-dasharray="5 7"/>
    <g transform="translate(232 36) rotate(18)"><path d="M0 8L36 0l6 4-30 10 8 16-6 2-12-14-14 4-2-4z" fill="#EDF4EF"/></g>
    <g fill="#EDF4EF" opacity=".25"><ellipse cx="60" cy="150" rx="30" ry="9"/><ellipse cx="270" cy="120" rx="26" ry="8"/></g>`,
  restaurant: `<rect width="320" height="200" fill="#2A2A1E"/>
    <rect y="120" width="320" height="80" fill="#3B3426"/>
    <ellipse cx="160" cy="126" rx="96" ry="22" fill="#211E16" opacity=".5"/>
    <path d="M78 104h164c-6 38-40 58-82 58s-76-20-82-58z" fill="#EDF4EF"/>
    <ellipse cx="160" cy="104" rx="82" ry="16" fill="#C9875A"/>
    <ellipse cx="160" cy="102" rx="70" ry="11" fill="#D99A6C"/>
    <g fill="#5FB98D"><circle cx="132" cy="100" r="6"/><circle cx="176" cy="98" r="5"/><circle cx="196" cy="103" r="4"/></g>
    <g fill="#EDF4EF" opacity=".9"><ellipse cx="150" cy="99" rx="10" ry="4"/><ellipse cx="164" cy="104" rx="9" ry="3.5"/></g>
    <path d="M226 44l-40 64M240 48l-44 62" stroke="#B98A62" stroke-width="5" stroke-linecap="round"/>
    <path d="M128 76c-6-10 6-14 0-24M152 72c-6-10 6-14 0-24M176 76c-6-10 6-14 0-24" fill="none" stroke="#EDF4EF" stroke-opacity=".45" stroke-width="3" stroke-linecap="round"/>
    <ellipse cx="52" cy="160" rx="26" ry="9" fill="#EDF4EF"/><ellipse cx="52" cy="157" rx="18" ry="5" fill="#E8B85A"/>
    <ellipse cx="270" cy="164" rx="24" ry="8" fill="#EDF4EF"/><ellipse cx="270" cy="161" rx="16" ry="4.5" fill="#5FB98D"/>`,
  climbing: `<rect width="320" height="200" fill="#1A2D2A"/>
    <path d="M0 0h320v200H0z" fill="#22403A"/>
    <path d="M0 40l320-20M0 110l320-30M0 180l320-40M80 0l-30 200M190 0l-20 200M290 0l-14 200" stroke="#1A332E" stroke-width="2"/>
    <g><path d="M60 150l14-8 8 12-12 8z" fill="#E8B85A"/><path d="M118 112l16-4 4 14-16 4z" fill="#83D9AE"/>
    <circle cx="164" cy="74" r="9" fill="#EE7E70"/><path d="M210 50l14 2-2 14-14-4z" fill="#A8E8C7"/>
    <circle cx="246" cy="120" r="8" fill="#E8B85A"/><path d="M96 70l12 6-6 10-10-6z" fill="#5FB98D"/>
    <path d="M200 150l18-2 2 12-18 4z" fill="#EE7E70" opacity=".85"/><circle cx="276" cy="40" r="7" fill="#83D9AE"/></g>
    <path d="M276 0v40c0 30-60 30-70 50s16 40-10 60-60 10-60 50" fill="none" stroke="#EDF4EF" stroke-opacity=".7" stroke-width="2.5"/>
    <g fill="#EDF4EF" opacity=".18"><circle cx="70" cy="140" r="10"/><circle cx="130" cy="104" r="8"/></g>`,
  product_review: `<rect width="320" height="200" fill="#1E2A26"/>
    <path d="M110 80l50-24 50 24-50 24z" fill="#4F7564"/><path d="M110 80v56l50 24V104z" fill="#3A5A4C"/><path d="M210 80v56l-50 24V104z" fill="#2E4A3E"/>
    <path d="M135 68l50 24v20" fill="none" stroke="#9BAFA4" stroke-width="5"/>
    <g transform="translate(212 52) rotate(14)"><rect width="46" height="26" rx="4" fill="#9BAFA4"/><circle cx="9" cy="13" r="3.5" fill="#1E2A26"/></g>`,
  stay_review: `<rect width="320" height="200" fill="#18242A"/>
    <circle cx="246" cy="52" r="16" fill="#9BAFA4"/><circle cx="254" cy="46" r="14" fill="#18242A"/>
    <path d="M96 100l64-46 64 46v64H96z" fill="#3A5A4C"/><path d="M84 106l76-58 76 58" fill="none" stroke="#4F7564" stroke-width="8" stroke-linejoin="round"/>
    <rect x="146" y="124" width="28" height="40" rx="2" fill="#24392F"/><rect x="112" y="116" width="22" height="20" rx="2" fill="#9BAFA4" opacity=".5"/><rect x="186" y="116" width="22" height="20" rx="2" fill="#9BAFA4" opacity=".5"/>`,
};

export function catArt(cid, name = '') {
  const body = CAT_ART[cid] || `<rect width="320" height="200" fill="#16302A"/><path d="M0 150l80-50 60 36 80-56 100 70v50H0z" fill="#2F5E4B"/>`;
  return svg(`<svg viewBox="0 0 320 200" role="img" aria-label="${name} 카테고리 그림" preserveAspectRatio="xMidYMid slice">${body}</svg>`);
}

const MODE_ART = {
  // v0.5.0 밝은 작업면용: 옅은 그린 타일 + 그린 선 + 호박색 포인트 하나
  // 터미널 프롬프트 + 반짝임: 앱 안에서 Codex가 바로 실행
  codex: `<rect x="12" y="15" width="32" height="26" rx="5" fill="#fff" stroke="#12935F" stroke-width="1.8"/>
    <path d="M18 24l5 4-5 4" fill="none" stroke="#12935F" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/><path d="M26 33h9" stroke="#12935F" stroke-width="2.2" stroke-linecap="round"/>
    <path d="M42 9l2 5 5 2-5 2-2 5-2-5-5-2 5-2z" fill="#D69A2D"/>`,
  // 폴더 + 확인 표시: ChatGPT Work가 제작 폴더를 직접 읽고 씀
  work: `<path d="M11 19a3 3 0 0 1 3-3h8l3 3h17a3 3 0 0 1 3 3v15a3 3 0 0 1-3 3H14a3 3 0 0 1-3-3z" fill="#fff" stroke="#12935F" stroke-width="1.8"/>
    <path d="M17 28h16M17 33h10" stroke="#12935F" stroke-width="2" stroke-linecap="round"/>
    <circle cx="42" cy="38" r="7" fill="#D69A2D"/><path d="M39 38l2 2 4-4" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>`,
  // 코드 괄호: Claude Code에서 같은 폴더로 작업
  claude: `<rect x="11" y="14" width="34" height="28" rx="5" fill="#fff" stroke="#12935F" stroke-width="1.8"/>
    <path d="M22 22l-6 6 6 6M34 22l6 6-6 6M30 20l-4 16" fill="none" stroke="#12935F" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>`,
  // 클립보드 + 화살표: 프롬프트를 복사해 다른 AI에 직접 붙여 넣기
  manual: `<rect x="14" y="13" width="26" height="31" rx="4" fill="#fff" stroke="#12935F" stroke-width="1.8"/><rect x="21" y="10" width="12" height="6" rx="2.5" fill="#12935F"/>
    <path d="M19 24h16M19 30h16M19 36h9" stroke="#12935F" stroke-width="2" stroke-linecap="round"/>
    <path d="M38 34l8 6-4 .8 2.6 4.6-2 1-2.6-4.6-3 2.8z" fill="#D69A2D"/>`,
};
export function modeArt(mode) {
  const k = MODE_ART[mode] ? mode : 'codex';
  return svg(`<svg viewBox="0 0 56 56" class="mc-art" aria-hidden="true"><rect x="1" y="1" width="54" height="54" rx="12" fill="#E8F5EE"/>${MODE_ART[k]}</svg>`);
}

export function emptyArt() {
  return svg(`<svg viewBox="0 0 120 80" class="art" aria-hidden="true"><rect x="18" y="14" width="84" height="56" rx="8" fill="#fff" stroke="#DFE5E2" stroke-width="2"/>
    <path d="M30 30h40M30 40h56M30 50h28" stroke="#E3E8E5" stroke-width="4" stroke-linecap="round"/><circle cx="92" cy="18" r="10" fill="#12935F"/><path d="M88 18l3 3 5-6" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round"/></svg>`);
}

export function brandMark() {
  return svg(`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 19c0-8 5-14 15-15-1 10-7 15-15 15z"/><path d="M5 19l8-8"/></svg>`);
}
