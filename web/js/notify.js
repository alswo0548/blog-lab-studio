// 화면 어디에 있든 Codex 작업이 끝나면 알려주는 창(v0.4.0).
// 서버가 실제로 알려주는 실행 상태만 쓴다(가짜 진행률 없음). 브라우저 알림은 사용자가 설정에서 켠 경우에만.
import { api } from './api.js';
import { h } from './ui.js';

const KEY = 'bl_seen_runs_v1';
const TERMINAL = ['done', 'partial', 'review', 'failed', 'cancelled'];
const ACTIVE = ['preparing', 'running', 'validating', 'importing'];
const TITLE = { done: '콘텐츠 제작이 끝났습니다', partial: '일부만 만들어졌습니다', review: '결과 확인이 필요합니다', failed: '작업이 실패했습니다', cancelled: '작업을 취소했습니다' };
const MARK = { done: '✓', partial: '!', review: '!', failed: '×', cancelled: '–' };
const REVIEW = { auto_pass: '자동 검수 통과', user_approved: '직접 승인 완료', needs_review: '직접 확인 필요', blocked: '완료 차단 항목 있음' };
const fmtSec = (s) => s >= 3600 ? `${Math.floor(s / 3600)}시간 ${Math.floor(s % 3600 / 60)}분` : s >= 60 ? `${Math.floor(s / 60)}분 ${s % 60}초` : `${s}초`;

function seen() { try { return new Set(JSON.parse(localStorage.getItem(KEY) || '[]')); } catch { return new Set(); } }
function remember(set) { try { localStorage.setItem(KEY, JSON.stringify([...set].slice(-200))); } catch { /* 저장소 사용 불가 */ } }

let timer = null;
let active = new Set();
let settingsCache = null;
const hiddenWait = new Map(); // 보이지 않는 탭에서 처음 본 완료 실행 → 시각
const listeners = new Set();
export function onRunsChange(fn) { listeners.add(fn); return () => listeners.delete(fn); }

async function showOne(r) {
  let rs = null;
  try { rs = await api.get(`/api/jobs/${r.job_id}/review-status`); } catch { /* 작업이 지워짐 */ }
  const imp = r.import || {};
  const names = imp.imported || [];
  const ms = names.some(n => /\.(md|txt)$/i.test(n));
  const th = names.filter(n => /썸네일/.test(n)).length;
  const parts = rs ? rs.parts.length : null;
  const rv = r.kind === 'revise' ? (imp.revise || {}) : null;  // v0.6.0 내부 수정 요청: 반영 전 ‘수정 후보’만 알림
  const toRevise = (e) => {
    try { sessionStorage.setItem('bl_result_tab', 'revise'); } catch { /* 없음 */ }
    const want = `#/job/${r.job_id}/result`;
    if (location.hash === want) { e.preventDefault(); window.dispatchEvent(new HashChangeEvent('hashchange')); }
    close();
  };
  const root = document.getElementById('notify-root');
  root.querySelector('.notify')?.remove();
  const close = () => box.remove();
  const box = h('div', { class: `notify ${r.state}`, role: 'alertdialog', 'aria-label': TITLE[r.state] },
    h('div', { class: 'head' },
      h('div', { class: 'badge-ic' }, MARK[r.state]),
      h('div', { class: 'grow' }, h('h3', {}, rv && ['done', 'partial', 'review'].includes(r.state) ? (rv.ready ? '수정 후보가 준비되었습니다' : '확인할 수정 결과가 없습니다') : (TITLE[r.state] || r.label)), h('div', { class: 'small muted', style: { marginTop: '2px' } }, r.title)),
      h('button', { class: 'icon-btn', 'aria-label': '닫기', onclick: close }, '✕')),
    rv ? h('dl', { class: 'kv' },
      h('dt', {}, '종류'), h('dd', {}, '수정 요청 (고른 대상만)'),
      h('dt', {}, '수정 후보'), h('dd', {}, rv.ready != null ? `${rv.ready}개 · 아직 반영하지 않음` : '없음'),
      rv.missing?.length ? h('dt', {}, '결과 없음') : null, rv.missing?.length ? h('dd', { style: { color: 'var(--warn)' } }, rv.missing.join(', ')) : null,
      h('dt', {}, '걸린 시간'), h('dd', {}, fmtSec(r.elapsed || 0)),
      r.state === 'failed' || r.state === 'cancelled' ? h('dt', {}, '안내') : null, r.state === 'failed' || r.state === 'cancelled' ? h('dd', {}, r.message || '') : null)
    : h('dl', { class: 'kv' },
      h('dt', {}, '종류'), h('dd', {}, r.kind === 'revision' ? '부분 수정' : '처음 제작'),
      parts != null ? h('dt', {}, '원고') : null, parts != null ? h('dd', {}, `${parts}편` + (ms ? ' · 이번에 가져옴' : ' · 이번에 가져온 원고 없음')) : null,
      h('dt', {}, '썸네일'), h('dd', {}, th ? `${th}개 가져옴` : '이번에 가져오지 않음'),
      h('dt', {}, '걸린 시간'), h('dd', {}, fmtSec(r.elapsed || 0)),
      rs ? h('dt', {}, '검수') : null, rs ? h('dd', {}, REVIEW[rs.state] || rs.state) : null,
      imp.missing?.length ? h('dt', {}, '없음') : null, imp.missing?.length ? h('dd', { style: { color: 'var(--warn)' } }, imp.missing.join(', ')) : null,
      r.message && r.state !== 'done' ? h('dt', {}, '안내') : null, r.message && r.state !== 'done' ? h('dd', {}, r.message) : null),
    h('div', { class: 'acts' },
      h('button', { class: 'btn ghost sm', onclick: close }, '닫기'),
      rv && ['done', 'partial', 'review'].includes(r.state)
        ? h('a', { class: 'btn primary sm', href: `#/job/${r.job_id}/result`, onclick: toRevise }, '수정 전·후 비교하기')
        : h('a', { class: 'btn primary sm', href: `#/job/${r.job_id}/${['done', 'partial', 'review'].includes(r.state) ? 'result' : 'generate'}`, onclick: close },
          ['done', 'partial', 'review'].includes(r.state) ? '결과 보기' : '작업 화면으로')));
  root.append(box);
  try {
    if (settingsCache?.notify_browser && 'Notification' in window && Notification.permission === 'granted' && document.hidden) {
      new Notification(`BLOG LAB STUDIO · ${TITLE[r.state]}`, { body: r.title, tag: `bl-${r.job_id}-${r.run}` });
    }
  } catch { /* 브라우저가 알림을 지원하지 않음 */ }
}

async function tick() {
  clearTimeout(timer);
  let runs = [];
  try { runs = await api.get('/api/codex/runs'); } catch { timer = setTimeout(tick, 15000); return; }
  const nowActive = new Set(runs.filter(r => ACTIVE.includes(r.state)).map(r => r.job_id));
  for (const r of runs) {
    const key = `${r.job_id}:${r.run}:${r.started}`;
    if (!TERMINAL.includes(r.state) || seen().has(key)) continue;
    // 앱을 여러 탭에 열어 두면 먼저 확인한 탭이 알림을 가져간다. 보이지 않는 탭은 잠시 기다려
    // 사용자가 보고 있는 탭이 먼저 띄우게 하고, 그동안 아무 탭도 띄우지 않았을 때만 띄운다(브라우저 알림 포함).
    if (document.hidden) {
      const t0 = hiddenWait.get(key) ?? Date.now();
      hiddenWait.set(key, t0);
      if (Date.now() - t0 < 12000) continue;
    }
    hiddenWait.delete(key);
    const s = seen();
    if (s.has(key)) continue;
    s.add(key); remember(s);
    try { await showOne(r); } catch (e) { console.warn('완료 알림을 띄우지 못했습니다', e); }
  }
  active = nowActive;
  listeners.forEach(fn => { try { fn(runs); } catch { /* 화면이 바뀜 */ } });
  timer = setTimeout(tick, nowActive.size || hiddenWait.size ? 3000 : 10000);
}

document.addEventListener('visibilitychange', () => { if (!document.hidden) tick(); });

export function startNotifier(settings) {
  settingsCache = settings || null;
  tick();
}
export function refreshNotifier(settings) { if (settings) settingsCache = settings; tick(); }
export function activeJobs() { return active; }
