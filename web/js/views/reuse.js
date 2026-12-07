// v0.9.0 재사용 콘텐츠 5종 — 작업보관함 전용(새 글 작성 화면의 카테고리가 아님).
// 게시 완료 원본을 고르고(읽기 전용 스냅샷), 유형·시간대(02)·항목 수를 정해 새 독립 작업을 만든다. 원본은 바뀌지 않는다.
import { api } from '../api.js';
import { h, toast, modal, put } from '../ui.js';
import { catIcon } from '../art.js';

export async function reuseDialog() {
  let types, src;
  try { types = await api.get('/api/reuse/types'); } catch (e) { toast(e.message, 'error'); return; }
  const st = { type: types[0].id, period: '', count: types[0].default_count, approve: false, ids: new Set(), q: '', cat: '', region: '' };
  const listBox = h('div', { class: 'reuse-list stack tight' });
  const countIn = h('input', { class: 'field', type: 'number', min: 1, max: 10, value: st.count, style: { width: '80px' },
    'aria-label': '항목 수', oninput: (e) => { st.count = Number(e.target.value); paintOpts(); } });
  const optBox = h('div', { class: 'stack tight' });
  const errBox = h('div');

  function paintOpts() {
    const t = types.find(x => x.id === st.type);
    const food = st.type === '01_food_top5';
    put(optBox, 
      t.period ? h('div', { class: 'row', role: 'radiogroup', 'aria-label': '시간대(하나만)' }, h('span', { class: 'small' }, '시간대(하나만):'),
        ...['오전', '오후'].map(v => h('label', { class: 'row', style: { gap: '4px' } },
          h('input', { type: 'radio', name: 'reuse-period', value: v, checked: st.period === v, onchange: () => { st.period = v; } }), v)),
        h('span', { class: 'small faint' }, '둘 다 원하면 두 번 만듭니다.')) : null,
      h('div', { class: 'row' }, h('span', { class: 'small' }, '항목 수:'), countIn,
        food ? h('span', { class: 'small faint' }, 'TOP5는 순위가 아니라 직접 방문한 맛집 중 개인적으로 맛있었던 곳의 목록입니다.') : null),
      food && st.count !== 5 ? h('label', { class: 'row small', style: { gap: '4px' } },
        h('input', { type: 'checkbox', checked: st.approve, onchange: (e) => { st.approve = e.target.checked; } }),
        `개수 변경 승인(제목·썸네일·안내문 숫자도 TOP${st.count}로 바뀝니다)`) : null,
      t.id === '04_caution' || t.id === '05_tips' ? h('p', { class: 'small faint' },
        '관련 실제 사진을 먼저 쓰고, 맞는 사진이 없을 때만 설명용 AI 이미지(아래에 ‘※ 이 이미지는 AI로 제작되었습니다.’)를 씁니다.') : null);
  }

  async function loadSources() {
    try { src = await api.get(`/api/reuse/sources?type=${encodeURIComponent(st.type)}`); }
    catch (e) { listBox.replaceChildren(h('div', { class: 'callout err' }, e.message)); return; }
    paintList();
  }

  function paintList() {
    const q = st.q.trim().toLowerCase();
    const rg = st.region.trim().toLowerCase();
    const rows = src.filter(s => (!st.cat || s.category_id === st.cat) && (!q || s.title.toLowerCase().includes(q))
        && (!rg || `${s.region || ''} ${s.title}`.toLowerCase().includes(rg)))
      .sort((a, b) => Number(b.suggested) - Number(a.suggested));
    if (!rows.length) {
      listBox.replaceChildren(h('p', { class: 'small muted' }, src.length ? '조건에 맞는 게시 완료 글이 없습니다.' : '게시 완료로 표시한 글이 아직 없습니다. 게시 완료한 글만 재사용할 수 있습니다.'));
      return;
    }
    listBox.replaceChildren(...rows.map(s => h('label', { class: 'reuse-src row' },
      h('input', { type: 'checkbox', checked: st.ids.has(s.id), onchange: (e) => { e.target.checked ? st.ids.add(s.id) : st.ids.delete(s.id); } }),
      h('span', { class: 'cat' }, catIcon(s.category_id), s.category_name),
      h('span', { class: 'grow' }, s.title, s.region ? h('span', { class: 'small faint' }, ` · ${s.region}`) : null),
      h('span', { class: 'small muted' }, [s.has_manuscript ? '원고' : '원고 없음', `사진 ${s.media_present}/${s.media_count}`,
        s.post_url ? '링크 있음' : '링크 없음'].join(' · ')),
      s.suggested ? h('span', { class: 'chip teal' }, '추천') : null)));
  }

  const catSel = h('select', { class: 'field', 'aria-label': '카테고리', onchange: (e) => { st.cat = e.target.value; paintList(); } },
    h('option', { value: '' }, '모든 카테고리'));
  api.get('/api/categories').then(cs => cs.forEach(c => catSel.append(h('option', { value: c.id }, c.name)))).catch(() => {});
  const typeSel = h('div', { class: 'row', style: { flexWrap: 'wrap', gap: '6px 14px' }, role: 'radiogroup', 'aria-label': '재사용 종류' }, ...types.map(t =>
    h('label', { class: 'row', style: { gap: '4px' } }, h('input', { type: 'radio', name: 'reuse-type', value: t.id, checked: t.id === st.type,
      onchange: () => { st.type = t.id; st.count = t.default_count; countIn.value = t.default_count; st.period = ''; st.approve = false; paintOpts(); loadSources(); } }),
      t.name)));
  const body = h('div', { class: 'stack' },
    h('p', { class: 'small muted' }, '게시 완료한 글을 읽기 전용으로 모아 새 글을 만듭니다. 원본 글·사진·게시 상태·링크는 바뀌지 않으며, 새 글은 따로 저장됩니다.'),
    typeSel, optBox,
    h('div', { class: 'row' }, catSel,
      h('input', { class: 'field', type: 'search', placeholder: '지역·국가 (예: 부산, 일본)', 'aria-label': '지역·국가 필터', style: { width: '180px' },
        oninput: (e) => { st.region = e.target.value; paintList(); } }),
      h('input', { class: 'field grow', type: 'search', placeholder: '게시물명 검색', 'aria-label': '게시물명 검색',
        oninput: (e) => { st.q = e.target.value; paintList(); } })),
    listBox, errBox);
  paintOpts();
  loadSources();

  async function submit(confirmDup = false) {
    const t = types.find(x => x.id === st.type);
    if (!st.ids.size) { errBox.replaceChildren(h('div', { class: 'callout warn small' }, '원본 글을 하나 이상 고르세요.')); return false; }
    if (t.period && !st.period) { errBox.replaceChildren(h('div', { class: 'callout warn small' }, '오전·오후 중 하나를 고르세요.')); return false; }
    try {
      const r = await api.post('/api/reuse/start', { type: st.type, source_ids: [...st.ids], period: st.period || null, target_count: st.count,
        count_change_approved: st.approve, confirm_duplicate: confirmDup });
      toast('재사용 작업을 만들었습니다. 원본은 그대로입니다.', 'ok');
      location.hash = `#/job/${r.job_id}/form`;
      return true;
    } catch (e) {
      if (e.status === 409 && e.data?.detail?.duplicates) {
        const names = e.data.detail.duplicates.map(d => `#${d.id} ${d.title}`).join('\n');
        const ok = await modal('같은 재사용 작업이 있습니다', h('div', { class: 'stack tight' },
          h('p', { class: 'modal-text' }, '같은 유형·같은 원본으로 만든 작업이 이미 있습니다. 다른 의도로 새로 만들까요?'),
          h('pre', { class: 'small' }, names)), [{ label: '취소', value: false }, { label: '새로 만들기', value: true, kind: 'primary' }]);
        return ok ? submit(true) : false;
      }
      errBox.replaceChildren(h('div', { class: 'callout err small' }, e.message));
      return false;
    }
  }

  let closeFn = null;
  modal('재사용 콘텐츠 만들기', body, [], { bind: (c) => { closeFn = c; } });
  const foot = h('div', { class: 'modal-foot' },
    h('button', { class: 'btn', onclick: () => closeFn?.(null) }, '취소'),
    h('button', { class: 'btn primary', onclick: async () => { if (await submit()) closeFn?.(true); } }, '새 재사용 작업 만들기'));
  body.closest('.modal')?.append(foot);
}
