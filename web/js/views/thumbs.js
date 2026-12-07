// 썸네일 메뉴: 썸네일 '검수·관리' 화면(제작 도구 아님).
// 카테고리별 확정 예시·레이아웃 확인, 작업별 ChatGPT Work 썸네일과 예시 비교, 부분 수정 요청, 수정본 가져오기, 개별 저장.
import { api, category } from '../api.js';
import { h, empty, put, fmtDate } from '../ui.js';
import { mountThumbReview, refImage } from './thumb_review.js';

export async function renderThumbs(view, jobId) {
  const [cats, jobs] = await Promise.all([api.get('/api/categories'), api.get('/api/jobs')]);
  const full = await Promise.all(cats.filter(c => c.status === 'active').map(c => category(c.id)));
  const refBox = h('div');
  const jobBox = h('div', { class: 'stack' });
  let curCat = full[0];

  view.append(
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, '썸네일'),
      h('p', {}, '썸네일은 ChatGPT Work가 기존 확정 예시를 보고 만듭니다. 여기서는 예시를 확인하고, 작업별 결과를 예시와 비교·검수합니다.'))),
    h('div', { class: 'panel stack', style: { marginBottom: '16px' } }, h('h2', { style: { margin: 0 } }, '작업별 썸네일 검수'), jobBox),
    h('div', { class: 'panel stack' }, h('h2', { style: { margin: 0 } }, '카테고리별 기존 기준'), refBox));

  function paintRefs() {
    const tabs = h('div', { class: 'form-sheet-tabs', style: { margin: 0 } }, full.map(c =>
      h('button', { class: `tab ${c.id === curCat.id ? 'active' : ''}`, onclick: () => { curCat = c; paintRefs(); } }, c.name)));
    const img = (key, label) => {
      const src = refImage(curCat, key);
      return h('figure', { class: 'grow', style: { margin: 0 } },
        src ? h('img', { class: 'th-big', src, alt: label, onerror: (e) => e.target.replaceWith(h('div', { class: 'th-empty th-big' }, '참고 이미지가 없습니다(references 폴더 확인)')) })
          : h('div', { class: 'th-empty th-big' }, '참고 이미지 없음'),
        h('figcaption', { class: 'small muted' }, label));
    };
    put(refBox, tabs,
      h('div', { class: 'th-compare' }, img('thumbnail_example', '확정 썸네일 예시'), img('thumbnail_layout', '사진 없는 레이아웃')),
      h('p', { class: 'small muted', style: { margin: 0 } },
        (['domestic_travel', 'overseas_travel'].includes(curCat.id) ? '국내여행·해외여행은 같은 여행 썸네일 디자인 체계를 씁니다. ' : '')
        + '이 두 이미지와 제작 기준이 제작 자료 폴더에 자동으로 들어가며, Work는 글꼴 형태·색상·크기·배치·외곽선·그림자·레이아웃을 예시에 최대한 맞추도록 지시받습니다.'));
  }

  async function paintJob(id) {
    const usable = jobs.filter(j => full.some(c => c.id === j.category_id));
    if (!usable.length) { put(jobBox, empty('작업이 없습니다', '새 글을 만든 뒤 ChatGPT Work 썸네일을 가져오면 여기서 비교할 수 있습니다.')); return; }
    const sel = h('select', { class: 'field', style: { width: 'auto' }, 'aria-label': '작업 선택', onchange: (e) => { location.hash = `#/thumbs/${e.target.value}`; } },
      h('option', { value: '', disabled: true, selected: !id }, '작업을 고르세요'),
      usable.map(j => h('option', { value: j.id, selected: j.id === id }, `${j.title} (${j.category_name}, ${fmtDate(j.updated_at)})`)));
    if (!id) { put(jobBox, h('div', { class: 'row' }, h('span', { class: 'small' }, '작업'), sel, h('span', { class: 'small muted' }, '검수할 작업을 고르세요.'))); return; }
    let job = await api.get(`/api/jobs/${id}`);
    const cat = full.find(c => c.id === job.category_id);
    const parts = [...new Set([...job.drafts.map(d => d.part), ...Object.keys(job.thumbnails || {}).map(Number)])].sort((a, b) => a - b);
    let part = parts[0] || 1;
    const area = h('div');
    const partBar = h('div', { class: 'form-sheet-tabs', style: { margin: 0 } });
    const paintPart = () => {
      put(partBar, ...(parts.length ? parts : [1]).map(p => h('button', { class: `tab ${p === part ? 'active' : ''}`, onclick: () => { part = p; paintPart(); } }, `${p}편`)));
      put(area);
      mountThumbReview(area, { job, cat, part, reload: async () => (job = await api.get(`/api/jobs/${id}`)), go: (s) => { location.hash = `#/job/${id}/${s}`; } });
    };
    put(jobBox, h('div', { class: 'row between' }, h('div', { class: 'row' }, h('span', { class: 'small' }, '작업'), sel, partBar),
      h('a', { class: 'btn ghost sm', href: `#/job/${id}/result` }, '작업 화면으로')), area);
    paintPart();
  }

  if (!full.length) { view.append(empty('카테고리가 없습니다', '')); return; }
  paintRefs();
  await paintJob(jobId || null);
}
