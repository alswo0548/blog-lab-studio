import { api, invalidateCategory } from '../api.js';
import { h, clear, toast, modal, confirmDialog, fmtSize, put } from '../ui.js';

const FILES = [
  ['prompt.txt', '제작 기준 프롬프트'],
  ['example.txt', '예시 원고'],
  ['questions.json', '질문지 구조'],
  ['category.json', '카테고리 설정·검수·썸네일'],
];

export async function renderStandards(view, cid) {
  const cats = await api.get('/api/categories');
  cid = cid || cats[0]?.id;
  let file = FILES[0][0];
  const editorBox = h('div');
  const refBox = h('div');

  view.append(
    h('div', { class: 'page-head' },
      h('div', {}, h('h1', {}, '제작 기준'), h('p', {}, '카테고리별 프롬프트·질문지·예시·썸네일 설정을 수정하고 이전 버전으로 복구합니다. references 원본은 별도로 보존되며 수정되지 않습니다.')),
      h('button', { class: 'btn', onclick: addCategory }, '새 카테고리 등록')),
    h('div', { class: 'form-sheet-tabs' }, cats.map(c => h('a', { class: `tab ${c.id === cid ? 'active' : ''}`, href: `#/standards/${c.id}`, style: { textDecoration: 'none' } }, c.name))),
    h('div', { class: 'split' }, editorBox, refBox));

  async function paintEditor() {
    const { content } = await api.get(`/api/categories/${cid}/files/${file}`);
    const ta = h('textarea', { class: 'code', spellcheck: 'false' }, content);
    const note = h('input', { class: 'field', placeholder: '변경 메모 (선택)' });
    const versions = await api.get(`/api/categories/${cid}/files/${file}/versions`);
    put(editorBox, h('div', { class: 'panel stack' },
      h('div', { class: 'form-sheet-tabs', style: { margin: 0 } }, FILES.map(([f, l]) => h('button', { class: `tab ${f === file ? 'active' : ''}`, onclick: () => { file = f; paintEditor(); } }, l))),
      ta,
      h('div', { class: 'row' }, note,
        h('button', { class: 'btn primary', onclick: async () => {
          try {
            const r = await api.put(`/api/categories/${cid}/files/${file}`, { content: ta.value, note: note.value });
            invalidateCategory(cid);
            toast(r.saved ? '저장했습니다. 이전 내용은 버전 기록에 보관됩니다.' : r.message, r.saved ? 'ok' : 'info');
            paintEditor();
          } catch (e) { toast(e.message, 'error', 7000); }
        } }, '저장')),
      h('details', {}, h('summary', { style: { cursor: 'pointer' } }, `버전 기록 (${versions.length})`),
        versions.length ? h('div', { class: 'list' }, versions.map(v => h('div', { class: 'row between', style: { padding: '7px 0', borderBottom: '1px solid var(--line-soft)' } },
          h('span', { class: 'small' }, `${v.stamp.slice(0, 4)}.${v.stamp.slice(4, 6)}.${v.stamp.slice(6, 8)} ${v.stamp.slice(9, 11)}:${v.stamp.slice(11, 13)}:${v.stamp.slice(13, 15)} · ${fmtSize(v.size)}${v.note ? ' · ' + v.note : ''}`),
          h('div', { class: 'row' },
            h('button', { class: 'btn ghost sm', onclick: async () => {
              const { content: c } = await api.get(`/api/categories/${cid}/files/${file}/versions/${v.stamp}`);
              modal('이전 버전 내용', h('textarea', { class: 'code', readonly: true }, c), [{ label: '닫기', value: true }]);
            } }, '보기'),
            h('button', { class: 'btn sm', onclick: async () => {
              if (!await confirmDialog('버전 복구', '이 버전으로 되돌릴까요? 현재 내용도 버전 기록에 보관됩니다.', '복구')) return;
              await api.post(`/api/categories/${cid}/files/${file}/restore`, { stamp: v.stamp });
              invalidateCategory(cid);
              toast('복구했습니다.', 'ok'); paintEditor();
            } }, '복구')))))
          : h('p', { class: 'small muted' }, '아직 수정한 기록이 없습니다.'))));
  }

  async function paintRefs() {
    const refs = await api.get(`/api/categories/${cid}/references`);
    put(refBox, h('div', { class: 'panel stack sticky' },
      h('h3', {}, '원본 참고자료 (읽기 전용)'),
      h('div', { class: 'ref-grid' }, refs.filter(r => /\.png$/i.test(r.name)).map(r => h('figure', {},
        h('a', { href: `/api/categories/${cid}/references/${encodeURIComponent(r.name)}`, target: '_blank' }, h('img', { src: `/api/categories/${cid}/references/${encodeURIComponent(r.name)}`, alt: r.name, loading: 'lazy' })),
        h('figcaption', {}, r.name)))),
      h('ul', { class: 'small muted', style: { margin: 0, paddingLeft: '18px' } }, refs.filter(r => !/\.png$/i.test(r.name)).map(r =>
        h('li', {}, h('a', { href: `/api/categories/${cid}/references/${encodeURIComponent(r.name)}`, target: '_blank' }, r.name), ` · ${fmtSize(r.size)}`)))));
  }

  async function addCategory() {
    const f = { cid: h('input', { class: 'field', placeholder: '영문 ID (예: product_review)' }), name: h('input', { class: 'field', placeholder: '표시 이름 (예: 제품리뷰)' }),
      xlsx: h('input', { type: 'file', accept: '.xlsx' }), prompt: h('input', { type: 'file', accept: '.txt' }), example: h('input', { type: 'file', accept: '.txt' }) };
    const ok = await modal('새 카테고리 등록', h('div', { class: 'stack' },
      h('div', { class: 'callout small' }, '실제 샘플 게시물로 확정한 질문지 Excel과 프롬프트가 있을 때만 등록하세요. 등록하면 기존 카테고리와 독립된 폴더가 만들어지며 기존 4개 카테고리는 바뀌지 않습니다. 썸네일은 확정 예시 이미지를 references에 두면 제작 자료에 함께 들어갑니다.'),
      f.cid, f.name, h('label', { class: 'small' }, '질문지 Excel ', f.xlsx), h('label', { class: 'small' }, '프롬프트 TXT ', f.prompt), h('label', { class: 'small' }, '예시 원고 TXT (선택) ', f.example)),
    [{ label: '취소', value: false }, { label: '등록', value: true, kind: 'primary' }]);
    if (!ok) return;
    const fd = new FormData();
    fd.append('cid', f.cid.value.trim()); fd.append('name', f.name.value.trim());
    if (!f.xlsx.files[0] || !f.prompt.files[0]) { toast('질문지 Excel과 프롬프트 TXT가 필요합니다.', 'warn'); return; }
    fd.append('xlsx', f.xlsx.files[0]); fd.append('prompt', f.prompt.files[0]);
    if (f.example.files[0]) fd.append('example', f.example.files[0]);
    try {
      const c = await api.form('/api/categories', fd);
      toast(`‘${c.name}’ 카테고리를 등록했습니다.`, 'ok');
      location.hash = `#/standards/${c.id}`;
    } catch (e) { toast(e.message, 'error', 7000); }
  }

  if (!cid) return;
  await Promise.all([paintEditor(), paintRefs()]);
}
