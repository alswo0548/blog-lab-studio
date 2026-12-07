// v0.7.0(BL-07) 사진 단계: ‘업로드 예정’ 폴더 목록에서 글 폴더를 골라 사진을 한 번에 가져온다.
// 원본은 복사·이동하지 않고 위치만 등록한다(PC에서 선택과 같음). 뺄 파일은 가져오기 전에 고르고, 폴더는 이 작업과 연결한다.
import { api } from '../api.js';
import { h, put, toast, modal, fmtSize, confirmDialog } from '../ui.js';

const KIND = { image: '사진', gif: 'GIF', video: '영상' };

export async function openFolder(path) {
  try { await api.post('/api/folders/open', { path }); } catch (e) { toast(e.message, 'error', 7000); }
}

/** 업로드 예정 폴더 고르기 → 가져오기. 가져왔으면 결과(added 등), 취소하면 null */
export async function pickPendingFolder(job) {
  let list;
  try { list = await api.get('/api/folders/pending-list'); } catch (e) { toast(e.message, 'error', 7000); return null; }
  if (!list.enabled) { toast(list.message || '업로드 예정 폴더를 찾지 못했습니다.', 'warn', 8000); return null; }
  let picked = null;
  let files = [];
  const exclude = new Set();
  const listBox = h('div', { class: 'fp-list' });
  const fileBox = h('div', { class: 'fp-files' });
  const q = h('input', { class: 'field', type: 'search', placeholder: '폴더 이름 검색', 'aria-label': '폴더 이름 검색', oninput: () => paintList() });

  function paintList() {
    const k = q.value.trim().toLowerCase();
    const rows = list.items.filter(i => !k || (i.name + ' ' + i.category).toLowerCase().includes(k));
    put(listBox, rows.length ? rows.map(i => h('button', {
      class: `fp-row ${picked?.path === i.path ? 'on' : ''}`, type: 'button', onclick: () => choose(i) },
      h('span', { class: 'fp-name' }, i.name),
      h('span', { class: 'small faint' }, `${i.category} · 파일 ${i.files}개 · ${fmtSize(i.bytes)}`),
      i.job_id ? h('span', { class: `chip ${i.job_id === job.id ? 'teal' : 'warn'}` }, i.job_id === job.id ? '이 작업과 연결됨' : `작업 ${i.job_id}과 연결됨`) : null,
      i.cloud_only ? h('span', { class: 'chip warn', title: 'OneDrive에서 아직 내려받지 않은 파일' }, `클라우드 ${i.cloud_only}`) : null))
      : h('p', { class: 'muted small' }, list.items.length ? '검색 결과가 없습니다.' : '업로드 예정 폴더 안에 글 폴더가 없습니다.'));
  }

  async function choose(i) {
    picked = i;
    exclude.clear();
    paintList();
    put(fileBox, h('div', { class: 'loading' }, h('span', { class: 'spin' }), '파일 목록 확인 중…'));
    try { files = (await api.get('/api/folders/files?path=' + encodeURIComponent(i.path))).items; }
    catch (e) { put(fileBox, h('div', { class: 'callout err' }, e.message)); return; }
    paintFiles();
  }

  function paintFiles() {
    if (!picked) { put(fileBox, h('p', { class: 'muted small' }, '왼쪽에서 글 폴더를 고르세요.')); return; }
    const n = files.length - exclude.size;
    put(fileBox,
      h('div', { class: 'row between' }, h('strong', {}, picked.name),
        h('button', { class: 'btn ghost sm', type: 'button', onclick: () => openFolder(picked.path) }, '탐색기에서 열기')),
      picked.job_id && picked.job_id !== job.id ? h('div', { class: 'callout warn small' }, `이 폴더는 작업 ${picked.job_id}과 연결되어 있습니다. 가져오면 이 작업과의 연결로 바뀝니다.`) : null,
      h('div', { class: 'small muted' }, `가져올 파일 ${n}개 / 전체 ${files.length}개 — 체크를 끄면 그 파일만 빼고 가져옵니다.`),
      h('div', { class: 'fp-filelist' }, files.map(f => h('label', { class: 'check fp-file' },
        h('input', { type: 'checkbox', checked: !exclude.has(f.rel), onchange: (e) => { if (e.target.checked) exclude.delete(f.rel); else exclude.add(f.rel); paintFiles(); } }),
        h('span', { class: 'fp-fname', title: f.rel }, f.rel),
        h('span', { class: 'small faint' }, `${KIND[f.kind] || ''} ${f.size != null ? fmtSize(f.size) : ''}`)))));
  }

  paintList();
  paintFiles();
  const body = h('div', { class: 'stack' },
    h('p', { class: 'small muted', style: { margin: 0 } }, `업로드 예정 폴더(${list.pending_dir})의 글 폴더입니다. 원본은 그대로 두고 위치만 등록합니다(복사·이동 없음).`),
    h('div', { class: 'fp-grid' }, h('div', { class: 'stack tight' }, q, listBox), fileBox));
  const act = await modal('업로드 예정 폴더에서 가져오기', body, [{ label: '취소', value: false }, { label: '가져오기', value: 'go', kind: 'primary' }]);
  if (act !== 'go') return null;
  if (!picked) { toast('가져올 폴더를 고르세요.', 'warn'); return null; }
  const send = (relink) => api.post(`/api/jobs/${job.id}/media/from-folder`, { path: picked.path, exclude: [...exclude], link: true, relink });
  try {
    return await send(false);
  } catch (e) {
    // v0.7.1(BUG-10): 다른 작업에 연결된 폴더 — 사용자가 확인해야 연결을 옮긴다(확인 전에는 사진도 등록하지 않음)
    if (e.data?.code === 'folder_linked_other') {
      const ok = await confirmDialog('다른 작업에 연결된 폴더', `${e.message}

‘연결 옮기기’를 누르면 이 폴더의 사진을 이 작업에 등록하고 폴더 연결을 이 작업으로 바꿉니다. 이전 작업의 사진 기록은 그대로 남습니다.`, '연결 옮기기');
      if (!ok) return null;
      try { return await send(true); } catch (e2) { toast(e2.message, 'error', 8000); return null; }
    }
    toast(e.message, 'error', 8000); return null;
  }
}
