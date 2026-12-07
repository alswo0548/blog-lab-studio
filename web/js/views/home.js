import { api } from '../api.js';
import { h, fmtDate, fmtSize, toast, modal } from '../ui.js';
import { icon, catIcon, emptyArt } from '../art.js';

// v0.5.0 D안 메인: 흰 상단 줄(인사·상태) → 새 글 시작(카테고리 실행 버튼) → 진행 중인 작업 표 → 제작 공간·작업 요약·작업 팁
const MODE_LABEL = { codex: 'Codex 자동 제작', work: 'ChatGPT Work', claude: 'Claude Code', manual: '외부 AI 수동' };

// 작업 상태 → 다섯 칸 진행 막대(채운 칸 수, 현재 칸). 작성 중은 사진이 있으면 3번째 칸, 없으면 2번째 칸.
function stageOf(j) {
  if (j.status === 'done') return { on: 5, now: 0 };
  if (j.status === 'generated') return { on: 4, now: 5 };
  if (j.status === 'packaged') return { on: 3, now: 4 };
  return j.media_count > 0 ? { on: 2, now: 3 } : { on: 1, now: 2 };
}
function segs(j) {
  const { on, now } = stageOf(j);
  return h('span', { class: 'segs', 'aria-hidden': 'true' },
    [1, 2, 3, 4, 5].map(i => h('i', { class: i <= on ? 'on' : i === now ? 'now' : '' })));
}

// 오늘·어제는 시각만, 그 밖은 날짜(올해가 아니면 연도 포함)
function fmtWhen(s) {
  if (!s) return '';
  const d = new Date(s);
  if (Number.isNaN(d.getTime())) return fmtDate(s);
  const p = (n) => String(n).padStart(2, '0');
  const t = `${p(d.getHours())}:${p(d.getMinutes())}`;
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(new Date()) - day(d)) / 86400000);
  if (diff === 0) return `오늘 ${t}`;
  if (diff === 1) return `어제 ${t}`;
  return d.getFullYear() === new Date().getFullYear() ? `${d.getMonth() + 1}월 ${d.getDate()}일` : `${d.getFullYear()}.${p(d.getMonth() + 1)}.${p(d.getDate())}`;
}

function jobSub(j) {
  const bits = [];
  if (j.media_count) bits.push(`사진 ${j.media_count}개`);
  if (j.parts) bits.push(`원고 ${j.parts}편`);
  if (j.cleaned_at) bits.push('임시 자료 정리됨');
  return bits.join(', ') || '아직 사진·원고 없음';
}

export async function renderHome(view) {
  const [cats, planned, jobs, temp, settings, store, art] = await Promise.all([
    api.get('/api/categories'), api.get('/api/categories-planned').catch(() => []), api.get('/api/jobs'),
    api.get('/api/temp/summary').catch(() => null), api.get('/api/settings').catch(() => null),
    api.get('/api/storage').catch(() => null), api.get('/api/ui/category-art').catch(() => [])]);
  const active = cats.filter(c => c.status === 'active');
  const s = settings?.settings || {};
  const name = (s.user_name || '').trim() || '아래';

  const startJob = async (c) => {
    if (c.weekly || c.id === 'ai_info') return startWeekly();  // v0.9.0: 주간 AI 뉴스는 주차 게이트를 거쳐서만
    try {
      const j = await api.post('/api/jobs', { category_id: c.id });
      location.hash = `#/job/${j.id}/form`;
    } catch (e) { toast(e.message, 'error'); }
  };

  // v0.9.0: 주간 AI 뉴스 — 토요일 09:00(한국 시간)부터 이번 주차 1회. 기간·다음 활성 시각·실패 사유를 보여 준다
  async function startWeekly() {
    let st;
    try { st = await api.get('/api/weekly/ai_info'); } catch (e) { toast(e.message, 'error'); return; }
    const d = (iso) => (iso || '').replace('T', ' ').slice(0, 16);
    const lines = [
      h('p', { class: 'modal-text' }, `이번 주차: ${st.week_id} (기간 ${d(st.period_start)} ~ ${d(st.period_end)} 직전, 한국 시간)`),
      h('p', { class: 'modal-text' }, `상태: ${st.state_label}${st.attempts > 1 ? ` · 시도 ${st.attempts}회` : ''}`),
      st.message ? h('div', { class: 'callout small warn' }, st.message) : null,
      st.state === 'reserved' ? h('div', { class: 'callout small' }, '이번 주 작업을 만들어 두었고 아직 제작을 시작하지 않았습니다. ‘작업 열기’에서 Codex 제작을 시작하세요. 쓰지 않을 작업이면 삭제하면 이번 주차를 다시 만들 수 있습니다.') : null,
      st.available || st.state === 'reserved' ? null : h('p', { class: 'small muted' }, `다음 주차는 ${d(st.next_at)}부터 만들 수 있습니다.`),
      h('p', { class: 'small faint' }, '기존 ChatGPT Work 주간 예약은 그대로 둡니다(이 앱은 예약을 바꾸지 않습니다).')];
    const acts = [{ label: '닫기', value: null }];
    if (st.job_id) acts.push({ label: '작업 열기', value: 'open' });
    if (st.state === 'recovery_required') acts.push({ label: '복구(다시 만들 수 있게)', value: 'recover' }, { label: '이번 주 완료로 확정', value: 'confirm', kind: 'primary' });
    if (st.available) acts.push({ label: st.state ? '이번 주차 다시 만들기' : '이번 주 AI 뉴스 만들기', value: 'start', kind: 'primary' });
    const v = await modal('주간 AI 뉴스', h('div', { class: 'stack tight' }, lines), acts);
    try {
      if (v === 'open') location.hash = `#/job/${st.job_id}`;
      else if (v === 'start') { const r = await api.post('/api/weekly/ai_info/start', {}); location.hash = `#/job/${r.job_id}/form`; }
      else if (v === 'recover') { await api.post('/api/weekly/ai_info/recover', { week_id: st.week_id }); toast('복구했습니다. 같은 주차를 다시 만들 수 있습니다.', 'ok'); }
      else if (v === 'confirm') { await api.post('/api/weekly/ai_info/confirm', { week_id: st.week_id }); toast('이번 주 완료로 확정했습니다.', 'ok'); }
    } catch (e) { toast(e.message, 'error'); }
  }

  // 상단 줄: Codex 연결 상태는 화면을 그린 뒤 따로 확인(로그인 상태 조회만, AI 호출 없음)
  const codexPill = h('span', { class: 'pill' }, h('span', { class: 'spin', style: { width: '10px', height: '10px', borderWidth: '1.5px' } }), 'Codex 상태 확인 중');
  api.get('/api/codex/status').then(st => {
    const ok = st.installed && st.auth?.ok;
    codexPill.className = `pill ${ok ? 'on' : 'off'}`;
    codexPill.replaceChildren(h('span', { class: 'dot' }), !st.installed ? 'Codex CLI 없음' : ok ? 'ChatGPT 로그인 확인됨' : 'Codex 로그인 필요');
    codexPill.title = ok ? 'Codex 자동 제작을 쓸 수 있습니다' : '설정 또는 AI 제작 단계에서 Codex 상태를 확인하세요';
  }).catch(() => { codexPill.className = 'pill'; codexPill.replaceChildren('Codex 상태를 확인하지 못함'); });
  const head = h('div', { class: 'page-head' },
    h('div', {}, h('h1', {}, '새 글 작성'), h('p', {}, `${name}님, 오늘은 어떤 글을 쓸까요?`)),
    h('div', { class: 'row', style: { gap: '8px' } }, codexPill,
      h('a', { class: 'pill', href: '#/settings', style: { textDecoration: 'none' }, title: '설정에서 바꿀 수 있습니다' },
        '새 글 기본 제작 방식 ', h('b', {}, MODE_LABEL[s.production_mode] || 'Codex 자동 제작'))));

  // 지난 실행이 비정상 종료됐을 때 안내
  let notice = null;
  if (temp && temp.prev_unclean) {
    const open = temp.jobs.filter(j => j.status !== 'done');
    notice = h('div', { class: 'callout warn notice' },
      h('div', { class: 'grow' },
        h('strong', {}, '지난번에 프로그램이 정상 종료되지 않았습니다. '),
        h('span', { class: 'small' }, '입력한 답변·원고는 자동 저장되어 있습니다.'),
        open.length ? h('div', { class: 'small muted' }, `이어서 작성: ${open.slice(0, 3).map(j => j.title).join(', ')}${open.length > 3 ? ' …' : ''}`) : null),
      open[0] ? h('a', { class: 'btn sm primary', href: `#/job/${open[0].id}` }, '이어서 작성') : null);
  }

  // 새 글 시작: 카테고리 실행 버튼(준비 중은 점선)
  const perCat = {};
  jobs.forEach(j => { perCat[j.category_id] = (perCat[j.category_id] || 0) + 1; });
  const launchBtn = (c) => h('button', { type: 'button', class: 'lc', onclick: () => startJob(c), 'aria-label': `${c.name} 새 글 시작`, title: c.description || '' },
    h('span', { class: 'lc-ic' }, art.includes(c.id) ? h('img', { src: `/assets/categories/${c.id}.png`, alt: '' }) : catIcon(c.id)),
    h('span', { class: 'lc-t' }, h('b', {}, c.name), h('small', {}, c.description || '')),
    perCat[c.id] ? h('span', { class: 'lc-n' }, `${perCat[c.id]}편`) : null);
  const plannedBtn = (c) => h('button', { type: 'button', class: 'lc off', disabled: true, 'aria-disabled': 'true', title: '질문지·제작 기준을 준비하고 있습니다. 아직 선택할 수 없습니다.' },
    h('span', { class: 'lc-ic' }, catIcon(c.id)),
    h('span', { class: 'lc-t' }, h('b', {}, c.name), h('small', {}, '준비 중')));
  // v0.7.0(BL-05): 카테고리를 한 줄로 두고 좌우로 넘긴다(사용 가능한 4개가 먼저, 준비 중은 점선 — 선택 불가)
  const track = h('div', { class: 'launch slide', role: 'list' }, active.map(launchBtn), planned.map(plannedBtn));
  const slideBy = (dir) => track.scrollBy({ left: dir * Math.max(track.clientWidth * 0.75, 200), behavior: 'smooth' });
  const prev = h('button', { type: 'button', class: 'slide-btn', 'aria-label': '이전 카테고리', onclick: () => slideBy(-1) }, icon('chevl'));
  const next = h('button', { type: 'button', class: 'slide-btn', 'aria-label': '다음 카테고리', onclick: () => slideBy(1) }, icon('chevr'));
  const paintArrows = () => {
    prev.disabled = track.scrollLeft <= 2;
    next.disabled = track.scrollLeft + track.clientWidth >= track.scrollWidth - 2;
  };
  track.addEventListener('scroll', paintArrows, { passive: true });
  requestAnimationFrame(paintArrows);
  const launch = h('section', {},
    h('div', { class: 'sec-head' }, h('h2', {}, '새 글 시작'), h('span', { class: 'sec-note' }, `사용 가능 ${active.length}개 · 준비 중 ${planned.length}개 — 좌우로 넘겨 보세요`)),
    h('div', { class: 'slide-wrap' }, prev, track, next));

  // 진행 중인 작업 표
  const open = jobs.filter(j => j.status !== 'done');
  const shown = open.slice(0, 8);
  const row = (j) => h('tr', { onclick: (e) => { if (!e.target.closest('a')) location.hash = `#/job/${j.id}`; } },
    h('td', {}, h('a', { class: 'title', href: `#/job/${j.id}` }, j.title,
      j.is_test ? h('span', { class: 'chip test', style: { marginLeft: '8px', verticalAlign: '1px' } }, '테스트') : null),
      h('span', { class: 'sub' }, jobSub(j))),
    h('td', { class: 'c-cat' }, h('span', { class: 'cat' }, catIcon(j.category_id), j.category_name)),
    h('td', { class: 'c-stage' }, h('span', { class: 'stage' }, segs(j), h('b', {}, j.status_label))),
    h('td', { class: 'r num c-media' }, j.media_count),
    h('td', { class: 'r num' }, fmtWhen(j.updated_at)));
  const table = h('section', { class: 'panel' },
    h('div', { class: 'panel-title' },
      h('h2', {}, '진행 중인 작업', h('span', { class: 'count' }, open.length)),
      h('a', { class: 'link', href: '#/archive' }, open.length > shown.length ? `작업 보관함에서 ${open.length}개 모두 보기` : '작업 보관함')),
    shown.length
      ? h('table', { class: 'jt' },
          h('colgroup', {}, h('col', { style: { width: '40%' } }), h('col', { class: 'c-cat', style: { width: '14%' } }), h('col', { class: 'c-stage', style: { width: '22%' } }),
            h('col', { class: 'c-media', style: { width: '8%' } }), h('col', { style: { width: '16%' } })),
          h('thead', {}, h('tr', {}, h('th', {}, '작업'), h('th', { class: 'c-cat' }, '카테고리'), h('th', { class: 'c-stage' }, '진행'),
            h('th', { class: 'r c-media' }, '사진'), h('th', { class: 'r' }, '마지막 수정'))),
          h('tbody', {}, shown.map(row)))
      : h('div', { class: 'empty', style: { padding: '28px 10px' } }, emptyArt(),
          h('p', { style: { margin: 0 } }, '진행 중인 작업이 없습니다. 위에서 카테고리를 골라 새 글을 시작하세요.')));

  // 아래 3칸: 실제 값만
  let storePanel = null;
  if (store) {
    const work = store.work?.bytes || 0, res = store.results?.bytes || 0, free = Math.min(store.freeable_total || 0, work);
    const total = work + res;
    const pct = (n) => total ? `${Math.max((n / total) * 100, n ? 1 : 0).toFixed(1)}%` : '0';
    storePanel = h('section', { class: 'panel' },
      h('div', { class: 'panel-title' }, h('h3', {}, icon('drive'), '제작 공간'), h('a', { class: 'link', href: '#/storage' }, '관리')),
      total ? h('div', { class: 'usage', 'aria-hidden': 'true' },
        h('span', { class: 'u1', style: { width: pct(work - free) } }), free ? h('span', { class: 'u2', style: { width: pct(free) } }) : null,
        res ? h('span', { class: 'u3', style: { width: pct(res) } }) : null) : null,
      h('dl', { class: 'dl' },
        h('div', {}, h('dt', {}, h('i', { class: 'u1' }), '임시 자료(전체)'), h('dd', {}, fmtSize(work))),
        h('div', {}, h('dt', {}, h('i', { class: 'u2' }), '그중 지금 정리 가능'), h('dd', {}, free ? `약 ${fmtSize(free)}` : '없음')),
        h('div', {}, h('dt', {}, h('i', { class: 'u3' }), '결과물'), h('dd', {}, fmtSize(res))),
        store.disk?.free != null ? h('div', {}, h('dt', {}, '디스크 남은 공간'), h('dd', {}, fmtSize(store.disk.free))) : null));
  }
  const last = jobs[0];
  const published = jobs.filter(j => j.publish_status === '게시완료').length;
  const summary = h('section', { class: 'panel' },
    h('div', { class: 'panel-title' }, h('h3', {}, icon('archive'), '작업 요약')),
    h('dl', { class: 'dl' },
      h('div', {}, h('dt', {}, '전체 작업'), h('dd', {}, `${jobs.length}개`)),
      h('div', {}, h('dt', {}, '진행 중'), h('dd', {}, `${open.length}개`)),
      h('div', {}, h('dt', {}, '게시 완료로 표시'), h('dd', {}, `${published}개`)),
      h('div', {}, h('dt', {}, '최근 수정'), h('dd', { title: last?.title || '' }, last ? h('a', { href: `#/job/${last.id}`, style: { textDecoration: 'none' } }, last.title) : '없음'))));
  // v0.7.0(BL-05): ‘작업 팁’ 대신 새 콘텐츠 제작 바로가기(쇼츠·인스타툰·스레드 — 화면·기반만, 자동 제작은 준비 중)
  const studio = [['#/shorts', 'shorts', '쇼츠 제작', '9:16 실사 영상 · 블로그 작업에서 시작'],
    ['#/instatoon', 'toon', '인스타툰 제작', '아래툰 캐릭터 · 소재 보관함에서 시작'],
    ['#/thread', 'thread', '스레드 제작', '짧은 글 · 소재 보관함에서 시작']];
  const tips = h('section', { class: 'panel studio-links' },
    h('div', { class: 'panel-title' }, h('h3', {}, icon('grid'), '다른 콘텐츠 만들기'), h('a', { class: 'link', href: '#/materials' }, '소재 보관함')),
    h('div', { class: 'stack tight' }, studio.map(([href, ic, t, d]) => h('a', { class: 'studio-card', href },
      h('span', { class: 'lc-ic' }, icon(ic)), h('span', { class: 'lc-t' }, h('b', {}, t), h('small', {}, d)),
      h('span', { class: 'chip' }, '준비 중')))));

  view.append(head, notice || '', launch, table, h('div', { class: 'lower' }, storePanel || '', summary, tips));
}

// 작업 보관함 목록 한 줄(보관함 화면에서도 사용)
export function jobRow(j) {
  const cls = { done: 'ok', generated: 'teal', packaged: 'warn' }[j.status] || '';
  return h('a', { class: 'list-item', href: `#/job/${j.id}` },
    h('span', { class: 'li-ic', title: j.category_name }, catIcon(j.category_id)),
    h('div', { style: { minWidth: 0 } }, h('div', { class: 't' }, j.title, j.is_test ? h('span', { class: 'chip test', style: { marginLeft: '8px' } }, '테스트') : null),
      h('div', { class: 'small muted' }, `${j.category_name}, ${jobSub(j)}`)),
    h('span', { class: `chip ${cls}` }, j.status_label),
    h('span', { class: `chip ${j.publish_status === '게시완료' ? 'ok' : ''}` }, j.publish_status),
    h('span', { class: 'small faint num' }, fmtDate(j.updated_at)));
}
