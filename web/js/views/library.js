// v0.7.0(§25) 공통 프롬프트 라이브러리(버전 기록·준비 중 상태, 코드 수정 없이 편집)와
// 캐릭터 에셋 라이브러리(연결한 폴더의 asset_catalog.csv를 읽기만 함 — 확정 에셋을 덮어쓰거나 새로 그리지 않음).
import { api } from '../api.js';
import { h, put, toast, modal, fmtDate, debounce } from '../ui.js';
import { icon, emptyArt } from '../art.js';

const PSTATUS = [['draft', '준비 중'], ['ready', '사용 가능'], ['archived', '보관']];
const CT = { shorts: '쇼츠', instatoon: '인스타툰', thread: '스레드', common: '공통' };

export async function renderPrompts(view) {
  const box = h('div');
  let sel = null;

  async function load() {
    let r;
    try { r = await api.get('/api/prompts'); } catch (e) { put(box, h('div', { class: 'callout err' }, e.message)); return; }
    if (!sel || !r.items.some(x => x.id === sel)) sel = r.items[0]?.id;
    const cur = r.items.find(x => x.id === sel);
    put(box, h('div', { class: 'split pl-split' },
      h('div', { class: 'panel stack tight' },
        r.items.map(it => h('button', { class: `fp-row ${it.id === sel ? 'on' : ''}`, type: 'button', onclick: () => { sel = it.id; load(); } },
          h('span', { class: 'fp-name' }, it.name),
          h('span', { class: 'small faint' }, `${CT[it.ctype] || it.ctype} · ${it.status_label} · 버전 ${it.versions.length}`))),
        h('button', { class: 'btn ghost sm', onclick: add }, '+ 새 프롬프트')),
      cur ? editor(cur) : h('div', { class: 'empty' }, emptyArt(), h('h3', {}, '프롬프트가 없습니다'))));
  }

  function editor(it) {
    const text = h('textarea', { class: 'field mono-area', rows: 18, placeholder: '아직 내용이 없습니다. 확정되면 여기에 적어 저장하세요(저장할 때마다 새 버전으로 남습니다).' }, it.current?.text || '');
    const note = h('input', { class: 'field', placeholder: '이번 버전 메모(선택)', maxlength: 200 });
    const name = h('input', { class: 'field', value: it.name, maxlength: 80 });
    const status = h('select', { class: 'field', style: { width: 'auto' } }, PSTATUS.map(([k, l]) => h('option', { value: k, selected: it.status === k }, l)));
    const save = async () => {
      try {
        await api.put(`/api/prompts/${it.id}`, { name: name.value, status: status.value, text: text.value, note: note.value });
        toast('저장했습니다.', 'ok');
        load();
      } catch (e) { toast(e.message, 'error', 7000); }
    };
    return h('div', { class: 'panel stack' },
      h('div', { class: 'row', style: { gap: '8px' } }, name, status, h('span', { class: 'grow' }), h('button', { class: 'btn primary', onclick: save }, '저장')),
      it.status === 'draft' ? h('div', { class: 'small muted' }, '준비 중인 프롬프트는 어떤 제작에도 쓰이지 않습니다. 블로그 제작 지시문에는 연결되어 있지 않습니다.') : null,
      text, note,
      it.versions.length ? h('details', {}, h('summary', { class: 'small' }, `이전 버전 ${it.versions.length}개`),
        h('div', { class: 'stack tight' }, [...it.versions].reverse().map(v => h('div', { class: 'row small', style: { gap: '8px' } },
          h('b', {}, `v${v.v}`), h('span', { class: 'faint num' }, fmtDate(v.at)), h('span', { class: 'muted grow' }, v.note || ''),
          h('button', { class: 'btn ghost sm', onclick: () => { text.value = v.text; toast(`v${v.v} 내용을 불러왔습니다. 저장하면 새 버전이 됩니다.`, 'info'); } }, '불러오기'))))) : null);
  }

  async function add() {
    const name = h('input', { class: 'field', maxlength: 80 });
    const ct = h('select', { class: 'field' }, Object.entries(CT).map(([k, l]) => h('option', { value: k }, l)));
    const ok = await modal('새 프롬프트', h('div', { class: 'stack' },
      h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, '이름'), name),
      h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, '종류'), ct)),
    [{ label: '취소', value: false }, { label: '만들기', value: true, kind: 'primary' }]);
    if (!ok) return;
    try { const r = await api.put('/api/prompts/new', { name: name.value, ctype: ct.value }); sel = r.id; load(); } catch (e) { toast(e.message, 'error'); }
  }

  const sfBox = h('div');
  view.append(h('div', { class: 'page-head' },
    h('div', {}, h('h1', {}, '프롬프트 라이브러리', h('span', { class: 'chip', style: { marginLeft: '10px', verticalAlign: 'middle' } }, '준비 중')),
      h('p', {}, '쇼츠·인스타툰·스레드에 쓸 공통 지시문을 버전별로 보관합니다. 코드 수정 없이 여기서 고칩니다.'))), box, sfBox);
  await load();
  await renderShortformPrompts(sfBox);
}

// v0.8.1 SF-07 — 아래툰 맛집 숏폼 프롬프트(자동 제작·부분 수정·업로드 정보). 내장 프롬프트는 그대로 두고, 고친 글은 버전별로 쌓는다.
async function renderShortformPrompts(box) {
  let tab = 'auto';
  async function load() {
    let r;
    try { r = await api.get('/api/shortform/prompts'); } catch (e) { put(box, h('div', { class: 'callout err' }, e.message)); return; }
    const it = r.items.find(x => x.name === tab) || r.items[0];
    const cur = it.active ? it.versions[it.versions.length - 1] : null;
    const text = h('textarea', { class: 'field mono-area', rows: 20, 'aria-label': `${it.label} 프롬프트` }, cur ? cur.text : it.builtin.text);
    const note = h('input', { class: 'field', placeholder: '이번 버전 메모(선택)', maxlength: 200 });
    const act = async (fn, okMsg) => { try { await fn(); toast(okMsg, 'ok'); load(); } catch (e) { toast(e.message, 'error', 9000); } };
    put(box, h('div', { class: 'panel stack', style: { marginTop: '20px' } },
      h('div', { class: 'panel-title' }, h('h2', {}, '아래툰 숏폼 프롬프트(맛집)'),
        h('span', { class: 'chip' }, `제작 기준 ${r.standard}`)),
      h('p', { class: 'small muted', style: { margin: 0 } }, '자동 제작·부분 수정·업로드 정보 프롬프트를 따로 관리합니다. 앱에 들어 있는 기본 프롬프트는 바뀌지 않고, 고친 글은 저장할 때마다 새 버전으로 남습니다. ',
        '<<QA>> 같은 채움 자리는 앱이 자료를 넣는 곳이라 빠지거나 새로 생기면 저장하지 않습니다(마지막 정상 프롬프트 그대로). 결과마다 실제로 쓴 프롬프트 버전이 기록됩니다.'),
      r.error ? h('div', { class: 'callout err small' }, r.error, ' — ‘기본값으로 복원’을 누르면 손상된 파일을 보관용 이름으로 바꾸고 기본 프롬프트로 돌아갑니다.') : null,
      h('div', { class: 'form-sheet-tabs', role: 'tablist' }, ...r.items.map(x => h('button', { class: `tab ${x.name === tab ? 'active' : ''}`, role: 'tab', 'aria-selected': x.name === tab,
        onclick: () => { tab = x.name; load(); } }, x.label, x.active ? h('span', { class: 'cnt' }, '사용자 글') : null))),
      h('dl', { class: 'kv' },
        h('dt', {}, '지금 쓰는 버전'), h('dd', {}, it.effective_version),
        h('dt', {}, '기본 프롬프트'), h('dd', {}, `${it.builtin.version} (${it.builtin.file})`),
        h('dt', {}, '채움 자리'), h('dd', { class: 'small' }, it.slots.join(' '))),
      text, note,
      h('div', { class: 'row' },
        h('button', { class: 'btn primary', onclick: () => act(() => api.put(`/api/shortform/prompts/${it.name}`, { text: text.value, note: note.value }), '새 버전으로 저장했습니다. 다음 제작부터 이 글을 씁니다.') }, '저장(새 버전)'),
        h('button', { class: 'btn ghost', disabled: !it.active && !r.error, onclick: async () => {
          const ok = await modal('기본값으로 복원', h('p', {}, `${it.label} 프롬프트를 앱 기본(${it.builtin.version})으로 되돌립니다. 저장한 사용자 버전 기록은 지우지 않습니다.`),
            [{ label: '취소', value: false }, { label: '복원', value: true, kind: 'primary' }]);
          if (ok) act(() => api.post(`/api/shortform/prompts/${it.name}/default`, {}), '기본 프롬프트로 되돌렸습니다.');
        } }, '기본값으로 복원'),
        h('button', { class: 'btn ghost', onclick: () => { text.value = it.builtin.text; toast('기본 프롬프트 내용을 불러왔습니다. 저장해야 반영됩니다.', 'info'); } }, '기본 내용 불러오기')),
      it.versions.length ? h('details', {}, h('summary', { class: 'small' }, `사용자 버전 ${it.versions.length}개`),
        h('div', { class: 'stack tight' }, [...it.versions].reverse().map(v => h('div', { class: 'row small', style: { gap: '8px' } },
          h('b', {}, `사용자 v${v.v}`), h('span', { class: 'faint num' }, fmtDate(v.at)), h('span', { class: 'faint' }, v.sha256.slice(0, 12)), h('span', { class: 'muted grow' }, v.note || ''),
          h('button', { class: 'btn ghost sm', onclick: () => { text.value = v.text; toast(`사용자 v${v.v} 내용을 불러왔습니다.`, 'info'); } }, '불러오기'),
          h('button', { class: 'btn ghost sm', onclick: () => act(() => api.post(`/api/shortform/prompts/${it.name}/use`, { v: v.v }), `사용자 v${v.v}을(를) 다시 씁니다.`) }, '이 버전 다시 사용'))))) : null));
  }
  await load();
}

export async function renderCharacters(view) {
  const box = h('div');
  let r;
  try { r = await api.get('/api/characters'); } catch (e) { view.append(h('div', { class: 'callout err' }, e.message)); return; }
  view.append(h('div', { class: 'page-head' },
    h('div', {}, h('h1', {}, '캐릭터 에셋', h('span', { class: 'chip', style: { marginLeft: '10px', verticalAlign: 'middle' } }, '읽기 전용')),
      h('p', {}, '연결한 폴더의 확정 캐릭터 에셋을 찾아보기만 합니다. 앱이 에셋을 고치거나 새로 그리지 않습니다.'))), box);
  if (!r.enabled) {
    put(box, h('div', { class: 'empty' }, emptyArt(), h('h3', {}, '캐릭터 에셋 폴더가 연결되지 않았습니다'), h('p', {}, r.message),
      h('a', { class: 'btn primary', href: '#/settings' }, '설정에서 연결')));
    return;
  }
  let q = '';
  let group = '';
  const groups = r.group_by ? [...new Set(r.items.map(i => i.row[r.group_by]).filter(Boolean))].sort() : [];
  const grid = h('div', { class: 'ca-grid' });
  const count = h('span', { class: 'small muted' });
  function paint() {
    const k = q.toLowerCase();
    const list = r.items.filter(i => (!group || i.row[r.group_by] === group) && (!k || Object.values(i.row).join(' ').toLowerCase().includes(k)));
    put(count, `${list.length}개 / 전체 ${r.items.length}개`);
    put(grid, list.length ? list.slice(0, 400).map(i => h('figure', { class: 'ca-card' },
      i.file ? h('img', { src: `/api/characters/file?rel=${encodeURIComponent(i.file)}`, alt: i.file, loading: 'lazy' })
        : h('div', { class: 'ca-noimg' }, i.missing ? '파일 없음' : '이미지 없음'),
      h('figcaption', { class: 'small' }, r.columns.slice(0, 4).map(c => i.row[c] ? h('div', { title: c }, h('span', { class: 'faint' }, `${c} `), i.row[c]) : null))))
      : [h('p', { class: 'muted' }, '조건에 맞는 에셋이 없습니다.')]);
  }
  put(box,
    r.problems.length ? h('div', { class: 'callout warn small', style: { marginBottom: '10px' } }, r.problems.join(' ')) : null,
    h('div', { class: 'panel' },
      h('div', { class: 'toolbar' },
        h('div', { class: 'search' }, icon('search'), h('input', { class: 'field', type: 'search', placeholder: '이름·태그 검색', 'aria-label': '에셋 검색', oninput: debounce((e) => { q = e.target.value; paint(); }, 200) })),
        groups.length ? h('select', { class: 'field', 'aria-label': r.group_by, onchange: (e) => { group = e.target.value; paint(); } },
          h('option', { value: '' }, `전체 ${r.group_by}`), groups.map(g => h('option', { value: g }, g))) : null,
        h('span', { class: 'grow' }), count,
        h('button', { class: 'btn ghost sm', onclick: async () => { try { await api.post('/api/characters/open'); } catch (e) { toast(e.message, 'error'); } } }, icon('folder'), '폴더')),
      h('div', { class: 'small faint', style: { marginBottom: '8px' } }, r.catalog ? `asset_catalog.csv · 열: ${r.columns.join(', ')}` : '목록 파일 없이 이미지 파일만 표시'),
      grid));
  paint();
}
