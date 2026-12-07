import { api } from './api.js';
import { clear, h, toast, confirmDialog, fmtSize } from './ui.js';
import { icon, brandMark } from './art.js';
import { startNotifier, onRunsChange } from './notify.js';
import { renderHome } from './views/home.js';
import { renderArchive } from './views/archive.js';
import { renderJob } from './views/job.js';
import { renderThumbs } from './views/thumbs.js';
import { renderGifs } from './views/gifs.js';
import { renderStandards } from './views/standards.js';
import { renderSettings } from './views/settings.js';
import { renderMusic } from './views/music.js';
import { renderStorage } from './views/storage.js';
import { renderFolders } from './views/folders.js';
import { renderMaterials } from './views/materials.js';
import { renderStudio } from './views/studio.js';
import { renderToonList, renderToonEditor } from './views/toon_editor.js';
import { renderThreadList, renderThreadEditor } from './views/thread_editor.js';
import { renderPrompts, renderCharacters } from './views/library.js';

const view = document.getElementById('view');
let cleanup = null;

// v0.6.3: 버튼 처리 중 예상하지 못한 오류가 나도 ‘아무 반응 없음’으로 끝나지 않게 화면에 알린다(동작은 바꾸지 않음).
window.addEventListener('unhandledrejection', (e) => {
  const r = e.reason;
  if (r?.quiet || r?.name === 'AbortError') return;
  console.error(r);
  toast(`처리 중 오류가 났습니다: ${r?.message || r}`, 'error', 10000);
});

// 메뉴 아이콘
document.getElementById('brand-mark').append(brandMark());
document.querySelectorAll('#nav a').forEach(a => a.prepend(icon(a.dataset.ic)));
document.getElementById('side-store-t').prepend(icon('drive'));
document.getElementById('quit-btn').prepend(icon('power'));

const routes = [
  [/^#?\/?$/, 'home', () => renderHome(view)],
  [/^#\/archive$/, 'archive', () => renderArchive(view)],
  [/^#\/job\/(\d+)(?:\/(\w+))?$/, 'archive', (m) => renderJob(view, Number(m[1]), m[2] || null)],
  [/^#\/thumbs(?:\/(\d+))?$/, 'thumbs', (m) => renderThumbs(view, m[1] ? Number(m[1]) : null)],
  [/^#\/gifs(?:\/(\d+|job))?$/, 'gifs', (m) => renderGifs(view, m[1] ? (m[1] === 'job' ? 'job' : Number(m[1])) : null)],
  [/^#\/music$/, 'music', () => renderMusic(view)],
  [/^#\/storage$/, 'storage', () => renderStorage(view)],
  [/^#\/folders$/, 'folders', () => renderFolders(view)],
  [/^#\/standards(?:\/(\w+))?$/, 'standards', (m) => renderStandards(view, m[1] || null)],
  [/^#\/settings$/, 'settings', () => renderSettings(view)],
  [/^#\/materials$/, 'materials', () => renderMaterials(view)],
  [/^#\/instatoon\/(\d+)$/, 'instatoon', (m) => renderToonEditor(view, Number(m[1]))],
  [/^#\/instatoon(?:\?material=(\d+))?$/, 'instatoon', (m) => renderToonList(view, { material: m[1] })],
  [/^#\/thread\/(\d+)$/, 'thread', (m) => renderThreadEditor(view, Number(m[1]))],
  [/^#\/thread(?:\?material=(\d+))?$/, 'thread', (m) => renderThreadList(view, { material: m[1] })],
  [/^#\/(shorts|instatoon|thread)$/, null, (m) => renderStudio(view, m[1])],
  [/^#\/prompts$/, 'prompts', () => renderPrompts(view)],
  [/^#\/characters$/, 'characters', () => renderCharacters(view)],
];

async function route() {
  if (typeof cleanup === 'function') {
    try { await cleanup(); } catch { /* 저장 실패는 각 화면에서 알림 */ }
  }
  cleanup = null;
  const hash = location.hash || '#/';
  for (const [re, nav, fn] of routes) {
    const m = hash.match(re);
    if (!m) continue;
    document.querySelectorAll('#nav a, #side-store').forEach(a => {
      const on = a.dataset.nav === (nav || m[1]);
      a.classList.toggle('active', on);
      if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });
    clear(view).append(h('div', { class: 'loading' }, h('span', { class: 'spin' }), '불러오는 중…'));
    try {
      const pending = fn(m);
      const loader = view.firstChild;
      cleanup = await pending;
      if (loader?.classList?.contains('loading') && loader.parentNode === view) loader.remove();
    } catch (e) {
      console.error(e);
      clear(view).append(h('div', { class: 'empty' }, h('h3', {}, '화면을 불러오지 못했습니다.'), h('p', {}, e.message),
        h('button', { class: 'btn', onclick: () => route() }, '다시 시도')));
    }
    view.focus({ preventScroll: true });
    view.scrollTop = 0;
    refreshStore();
    return;
  }
  location.hash = '#/';
}

// 렌더 함수가 view를 비우지 않고 덧붙이므로, 먼저 그려 둔 ‘불러오는 중’ 표시는 첫 내용이 들어올 때 지운다
new MutationObserver(() => {
  const first = view.firstChild;
  if (first?.classList?.contains('loading') && view.childNodes.length > 1) first.remove();
}).observe(view, { childList: true });

// 사이드바: 제작 공간 실제 사용량(가짜 최대 용량 없음)
let storeAt = 0;
async function refreshStore(force = false) {
  if (!force && Date.now() - storeAt < 60000) return;
  storeAt = Date.now();
  const v = document.getElementById('side-store-v');
  try {
    const s = await api.get('/api/storage');
    v.replaceChildren(
      h('div', {}, '임시 ', h('b', {}, fmtSize(s.work.bytes)), ' · 결과 ', h('b', {}, fmtSize(s.results.bytes))),
      h('div', {}, s.freeable_total ? ['정리 가능 약 ', h('b', {}, fmtSize(s.freeable_total))] : '정리할 임시 자료 없음'),
      s.disk?.free != null ? h('div', { class: 'faint' }, `디스크 남은 공간 ${fmtSize(s.disk.free)}`) : null);
  } catch { v.textContent = '사용량을 확인하지 못했습니다'; }
}

window.addEventListener('hashchange', route);
window.addEventListener('beforeunload', () => { if (typeof cleanup === 'function') cleanup(); });

const dot = document.getElementById('side-dot');
const status = document.getElementById('side-status');
let baseStatus = '로컬 실행';
api.get('/api/health').then(hh => { baseStatus = `로컬 실행 · v${hh.version}`; status.textContent = baseStatus; })
  .catch(() => { dot.classList.add('off'); status.textContent = '서버 연결 안 됨'; toast('로컬 서버에 연결할 수 없습니다. 실행 창이 켜져 있는지 확인하세요.', 'error', 8000); });

api.get('/api/settings').then(s => startNotifier(s.settings)).catch(() => startNotifier(null));
onRunsChange((runs) => {
  const n = runs.filter(r => ['preparing', 'running', 'validating', 'importing'].includes(r.state)).length;
  if (!dot.classList.contains('off')) status.textContent = n ? `Codex 실행 중 ${n}건` : baseStatus;
});

// 프로그램 종료: 저장 확인 → 정상 종료 표시 후 서버 종료(다음 실행 때 ‘비정상 종료’ 안내가 뜨지 않음)
document.getElementById('quit-btn')?.addEventListener('click', async () => {
  if (typeof cleanup === 'function') { try { await cleanup(); } catch { /* 각 화면에서 알림 */ } }
  if (!await confirmDialog('프로그램 종료', '입력한 내용은 자동 저장되어 있습니다.\n프로그램을 종료할까요? 다시 쓰려면 start.bat을 실행하세요.', '종료')) return;
  let r = null;
  try { r = await api.post('/api/shutdown'); } catch (e) { if (/확인하지 못해/.test(e.message)) { toast(e.message, 'error', 9000); return; } }
  document.body.replaceChildren(h('div', { class: 'empty', style: { margin: '20vh auto', maxWidth: '420px' } },
    h('h3', {}, 'BLOG LAB STUDIO를 종료했습니다'), h('p', {}, '이 탭을 닫아도 됩니다. 다시 쓰려면 start.bat을 실행하세요.')));
  return r;
});

export { refreshStore };
route();
