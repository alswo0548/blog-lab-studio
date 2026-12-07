// v0.7.0(§25) 쇼츠·인스타툰·스레드 제작 화면 — 화면·기록 기반만(준비 중).
// 실제 자동 제작(Codex·Work 실행, 썸네일 후보 생성, 수정 요청)은 아직 연결하지 않았다 — 버튼은 ‘준비 중’으로 꺼 둔다.
// 게시 링크는 선택이고 자동 게시는 없다. 쇼츠 방향 옵션은 확정이 아니라 기본값으로만 보여 준다.
import { api } from '../api.js';
import { h, put, toast, modal, fmtDate, confirmDialog } from '../ui.js';
import { icon, emptyArt } from '../art.js';

export const STUDIO = {
  shorts: { name: '쇼츠', desc: '실제 촬영 영상·사진 움직임·손글씨 자막으로 만드는 9:16 세로 영상 기록', icon: 'shorts' },
  instatoon: { name: '인스타툰', desc: '아래툰 캐릭터로 블로그 소재를 짧은 만화로 옮기는 기획 기록', icon: 'toon' },
  thread: { name: '스레드', desc: '블로그 소재를 짧은 글 묶음으로 옮기는 기획 기록', icon: 'thread' },
};
const OPT_LABEL = {
  narration: ['AI 내레이션', (v) => (v ? '켬' : '끔')], bgm: ['배경음악', (v) => (v ? '넣음' : '없음')],
  footage: ['영상 소스', (v) => (v === 'real' ? '실제 촬영' : v)], photo_motion: ['사진 움직임', (v) => (v ? '사용' : '안 씀')],
  handwritten: ['손글씨 자막·말풍선·반짝이', (v) => (v ? '사용' : '안 씀')], characters: ['캐릭터', (v) => v || '없음'],
  ratio: ['비율', (v) => v], size: ['크기', (v) => String(v).replace('x', '×')], watermark: ['워터마크', (v) => (v ? '있음' : '없음')],
};
const STATE_CHIP = { draft: '', doing: 'warn', made: 'teal', posted: 'ok' };

function soonBtn(label, why) {
  return h('button', { class: 'btn sm', disabled: true, title: why }, label, h('span', { class: 'chip', style: { marginLeft: '6px' } }, '준비 중'));
}

export async function renderStudio(view, ctype) {
  const meta = STUDIO[ctype];
  const listBox = h('div');
  let info = null;

  async function load() {
    try { info = await api.get(`/api/contents?ctype=${ctype}`); } catch (e) { put(listBox, h('div', { class: 'callout err' }, e.message)); return; }
    if (!info.items.length) {
      put(listBox, h('div', { class: 'empty' }, emptyArt(), h('h3', {}, `아직 ${meta.name} 기획이 없습니다`),
        h('p', {}, '소재 보관함의 소재를 골라 기획을 기록할 수 있습니다. 실제 제작은 아직 앱에서 실행하지 않습니다.'),
        h('button', { class: 'btn primary', onclick: () => edit() }, '새 기획')));
      return;
    }
    put(listBox, h('div', { class: 'mat-list' }, info.items.map(card)));
  }

  function platformsCell(c) {
    if (ctype !== 'shorts') return null;
    return h('div', { class: 'row', style: { gap: '6px' } }, Object.entries(info.platforms).map(([k, l]) => {
      const p = c.platforms[k] || { state: 'none' };
      return h('span', { class: `chip ${p.state === 'posted' ? 'ok' : p.state === 'planned' ? 'warn' : ''}`, title: p.url || '' },
        `${l} · ${info.platform_states[p.state] || p.state}`);
    }));
  }

  function card(c) {
    return h('article', { class: 'mat-card' },
      h('div', { class: 'row between nowrap' },
        h('strong', { class: 'mat-title' }, c.title),
        h('select', { class: `field state-sel st-${c.state === 'draft' ? 'todo' : c.state}`, 'aria-label': '상태', onchange: (e) => patch(c, { state: e.target.value }) },
          Object.entries(info.states).map(([k, l]) => h('option', { value: k, selected: c.state === k }, l)))),
      c.note ? h('div', { class: 'small muted', style: { whiteSpace: 'pre-wrap' } }, c.note) : null,
      platformsCell(c),
      ctype === 'shorts' && Object.keys(c.options || {}).length ? h('div', { class: 'small faint' },
        Object.entries(c.options).filter(([k]) => OPT_LABEL[k]).map(([k, v]) => `${OPT_LABEL[k][0]} ${OPT_LABEL[k][1](v)}`).join(' · ')) : null,
      h('div', { class: 'row mat-meta', style: { gap: '8px' } },
        c.material_id ? h('a', { class: 'btn ghost sm', href: '#/materials' }, icon('bookmark'), '소재') : null,
        ctype === 'shorts' ? soonBtn('썸네일 후보 6개', '쇼츠 썸네일 후보 생성은 아직 연결되지 않았습니다.') : null,
        soonBtn('수정 요청', '콘텐츠 수정 요청은 아직 연결되지 않았습니다.'),
        h('span', { class: 'grow' }),
        h('span', { class: 'small faint num' }, `수정 ${fmtDate(c.updated_at).slice(2, 10)}`),
        h('button', { class: 'btn ghost sm', onclick: () => edit(c) }, '수정'),
        h('button', { class: 'btn ghost sm', onclick: () => del(c) }, '삭제')));
  }

  async function patch(c, body) {
    try { await api.patch(`/api/contents/${c.id}`, body); load(); } catch (e) { toast(e.message, 'error'); }
  }

  async function del(c) {
    if (!await confirmDialog('기획 삭제', `‘${c.title}’ 기록을 지울까요? 연결된 소재는 그대로입니다.`, '삭제', true)) return;
    try { await api.del(`/api/contents/${c.id}`); load(); } catch (e) { toast(e.message, 'error'); }
  }

  async function edit(c = null) {
    let mats = [];
    try { mats = (await api.get(`/api/materials?ctype=${ctype}`)).items; } catch { /* 소재 없이 */ }
    const title = h('input', { class: 'field', value: c?.title || '', maxlength: 200 });
    const mat = h('select', { class: 'field', onchange: () => { if (!title.value.trim()) title.value = mats.find(m => String(m.id) === mat.value)?.title || ''; } },
      h('option', { value: '' }, '소재 없이'), mats.map(m => h('option', { value: m.id, selected: c?.material_id === m.id }, m.title)));
    const note = h('textarea', { class: 'field', rows: 3, placeholder: '기획 메모' }, c?.note || '');
    const opts = { ...(info?.shorts_defaults || {}), ...(c?.options || {}) };
    const optBox = ctype === 'shorts' ? h('fieldset', { class: 'pub-choice' }, h('legend', {}, '쇼츠 방향(확정 아님 · 기본값)'),
      ['narration', 'bgm', 'photo_motion', 'handwritten', 'watermark'].map(k => h('label', { class: 'check small' },
        h('input', { type: 'checkbox', checked: !!opts[k], onchange: (e) => { opts[k] = e.target.checked; } }), OPT_LABEL[k][0])),
      h('div', { class: 'small faint' }, `영상 소스 실제 촬영 · 캐릭터 ${opts.characters || '없음'} · ${opts.ratio} ${String(opts.size).replace('x', '×')}`)) : null;
    const plat = {};
    const platBox = ctype === 'shorts' ? h('fieldset', { class: 'pub-choice' }, h('legend', {}, '플랫폼(링크는 선택 · 자동 게시 없음)'),
      Object.entries(info.platforms).map(([k, l]) => {
        const cur = c?.platforms?.[k] || { state: 'none', url: '' };
        plat[k] = { ...cur };
        return h('div', { class: 'row', style: { gap: '8px' } }, h('span', { class: 'small', style: { width: '90px' } }, l),
          h('select', { class: 'field', style: { width: 'auto' }, onchange: (e) => { plat[k].state = e.target.value; } },
            Object.entries(info.platform_states).map(([sk, sl]) => h('option', { value: sk, selected: cur.state === sk }, sl))),
          h('input', { class: 'field grow', type: 'url', value: cur.url || '', placeholder: 'https://… (선택)', onchange: (e) => { plat[k].url = e.target.value.trim(); } }));
      })) : null;
    const lbl = (t, el) => h('label', { class: 'stack tight' }, h('span', { class: 'small muted' }, t), el);
    const ok = await modal(c ? '기획 수정' : `새 ${meta.name} 기획`, h('div', { class: 'stack' },
      lbl('소재', mat), lbl('제목', title), lbl('메모', note), optBox, platBox),
    [{ label: '취소', value: false }, { label: '저장', value: true, kind: 'primary' }]);
    if (!ok) return;
    const body = { title: title.value, note: note.value, material_id: mat.value ? Number(mat.value) : null };
    if (ctype === 'shorts') { body.options = opts; body.platforms = plat; }
    try {
      if (c) await api.patch(`/api/contents/${c.id}`, body);
      else await api.post('/api/contents', { ...body, ctype });
      toast('저장했습니다.', 'ok');
      load();
    } catch (e) { toast(e.message, 'error', 7000); }
  }

  view.append(
    h('div', { class: 'page-head' },
      h('div', {}, h('h1', {}, meta.name, h('span', { class: 'chip', style: { marginLeft: '10px', verticalAlign: 'middle' } }, '준비 중')), h('p', {}, meta.desc)),
      h('button', { class: 'btn primary', onclick: () => edit() }, '새 기획')),
    h('div', { class: 'callout', style: { marginBottom: '12px' } },
      h('strong', {}, '아직 자동 제작은 연결되지 않았습니다. '),
      '이 화면은 기획·진행 상태·게시 기록을 남기는 기반입니다. 제작 자료 만들기·AI 실행·썸네일 후보·수정 요청 버튼은 준비 중이라 눌리지 않습니다.',
      h('div', { class: 'row', style: { marginTop: '8px', gap: '6px' } },
        soonBtn('제작 자료 만들기', 'Codex·Work 회차 폴더 방식 재사용은 기술 확인만 마쳤고 아직 연결하지 않았습니다.'),
        h('a', { class: 'btn ghost sm', href: '#/materials' }, icon('bookmark'), '소재 보관함'),
        h('a', { class: 'btn ghost sm', href: '#/prompts' }, icon('library'), '프롬프트 라이브러리'),
        ctype !== 'thread' ? h('a', { class: 'btn ghost sm', href: '#/characters' }, icon('smile'), '캐릭터 에셋') : null)),
    listBox);
  await load();
}
