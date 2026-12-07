// v0.6.0 블로그 폴더 관리: 로컬(OneDrive) 블로그 폴더를 읽기 전용으로 확인하고, 승인한 항목만 업로드 예정 → 게시 완료로 옮긴다.
// 삭제·덮어쓰기·폴더 합치기 없음. 게시물과의 관계가 확실하지 않은 폴더는 ‘확인 필요’로만 표시한다.
import { api } from '../api.js';
import { h, put, toast, modal, fmtDate, fmtSize, confirmDialog } from '../ui.js';
import { icon, emptyArt } from '../art.js';
import { postDate } from './blog_sync.js';

const ACTION = { move: '옮기기', undo: '되돌리기', link: '연결', unlink: '연결 해제', export: '결과 저장' };
const STATE = { done: ['ok', '완료'], failed: ['err', '실패'], skipped: ['warn', '건너뜀'], undone: ['', '되돌림'],
  pending: ['warn', '진행 중'], moved: ['warn', '기록 갱신 중'], rolled_back: ['', '원래대로 되돌림'], needs_recovery: ['err', '복구 필요'] };

export async function renderFolders(view) {
  const body = h('div');
  let tab = 'pending';
  let data = null;
  view.append(
    h('div', { class: 'page-head' },
      h('div', {}, h('h1', {}, '블로그 폴더'), h('p', {}, '컴퓨터의 블로그 사진·자료 폴더를 확인합니다. 확인은 읽기 전용이고, 옮기기는 변경 예정 목록을 승인한 것만 합니다.')),
      h('div', { class: 'row' },
        h('button', { class: 'btn ghost', onclick: () => load() }, '다시 확인'),
        h('button', { class: 'btn primary', onclick: bulk }, '일괄 정리 계획 보기'))),
    body);

  async function load() {
    put(body, h('div', { class: 'loading' }, h('span', { class: 'spin' }), '폴더를 읽는 중…(파일 내용은 열지 않습니다)'));
    try { data = await api.get('/api/folders/scan'); }
    catch (e) {
      put(body, h('div', { class: 'empty' }, emptyArt(), h('h3', {}, '블로그 폴더를 확인할 수 없습니다'), h('p', {}, e.message),
        h('a', { class: 'btn primary', href: '#/settings' }, '설정에서 폴더 연결')));
      return;
    }
    paint();
  }

  function paint() {
    const d = data;
    const tabs = [['pending', `업로드 예정 ${d.pending.length}`], ['uploaded', `게시 완료 ${d.uploaded.length}`], ['loose', `따로 있는 파일 ${d.loose.length}`], ['log', '변경 기록']];
    const cloud = d.pending.concat(d.uploaded).reduce((a, e) => a + e.cloud_only, 0);
    put(body,
      h('div', { class: 'fold-roots' },
        h('div', {}, h('span', { class: 'small muted' }, '블로그 관리 폴더'), h('div', { class: 'fold-path' }, d.root)),
        h('div', {}, h('span', { class: 'small muted' }, '업로드 예정'), h('div', { class: 'fold-path' }, d.pending_dir || '찾지 못함')),
        h('div', {}, h('span', { class: 'small muted' }, '게시 완료'), h('div', { class: 'fold-path' }, d.uploaded_dir || '찾지 못함'))),
      d.problems.length ? h('div', { class: 'callout warn', style: { marginTop: '12px' } }, d.problems.join(' ')) : null,
      cloud ? h('div', { class: 'callout warn', style: { marginTop: '12px' } }, `OneDrive에서 아직 내려받지 않은 파일이 ${cloud}개 있습니다. 동기화가 끝난 뒤 옮기는 것이 안전합니다.`) : null,
      h('div', { class: 'panel', style: { marginTop: '14px' } },
        h('div', { class: 'form-sheet-tabs', style: { marginTop: 0 } }, tabs.map(([k, l]) =>
          h('button', { class: `tab ${tab === k ? 'active' : ''}`, onclick: () => { tab = k; paint(); } }, l))),
        tab === 'log' ? logBox() : tab === 'loose' ? looseBox() : folderTable(tab === 'pending' ? d.pending : d.uploaded, tab)));
  }

  function linkChip(e) {
    const lk = e.link;
    if (!lk) return null;
    const t = lk.job_id ? `작업 #${lk.job_id}` : lk.post_id ? '게시물' : '연결됨';
    return h('span', { class: 'chip teal', title: lk.note || '' }, icon('check'), t);
  }

  function folderTable(rows, area) {
    if (!rows.length) return h('p', { class: 'muted' }, area === 'pending' ? '업로드 예정 폴더가 비어 있습니다.' : '게시 완료 폴더가 비어 있습니다.');
    return h('div', { class: 'table-wrap', style: { border: 0, margin: 0 } }, h('table', { class: 'tbl fold' },
      h('thead', {}, h('tr', {}, ['폴더', '파일', '게시물 후보', ''].map((t, i) => h('th', { class: i === 3 ? 'r' : '' }, t)))),
      h('tbody', {}, rows.map(e => h('tr', {},
        h('td', {}, h('div', { class: 'row nowrap', style: { gap: '6px' } }, h('b', { class: 'clip1', title: e.path }, e.name), linkChip(e)),
          h('div', { class: 'small faint' }, e.category, e.date ? ` · ${e.date.replaceAll('-', '.')}` : (area === 'uploaded' ? ' · 날짜 없는 이름' : ''),
            e.jobs.length ? ` · 작업 사진 원본 ${e.jobs.map(j => '#' + j).join(', ')}` : '',
            e.same_in_uploaded?.length ? h('span', { class: 'chip warn', style: { marginLeft: '6px' } }, '게시 완료 쪽에 같은 이름') : null)),
        h('td', { class: 'small num' }, `사진 ${e.images} · 영상 ${e.videos}` + (e.docs ? ` · 문서 ${e.docs}` : ''), h('div', { class: 'faint' }, fmtSize(e.bytes),
          e.cloud_only ? h('span', { class: 'chip warn', style: { marginLeft: '6px' } }, `클라우드 전용 ${e.cloud_only}`) : null)),
        h('td', { class: 'small' }, e.matches.length ? h('div', { class: 'stack tight' }, e.matches.slice(0, 2).map(m => h('div', { class: 'fold-cand' },
          h('a', { href: m.url, target: '_blank', rel: 'noopener noreferrer', class: 'clip1', title: m.title }, m.title),
          h('span', { class: 'faint' }, postDate(m), m.date_match ? ' · 날짜 일치' : '', m.same_category ? '' : ' · 카테고리 다름'),
          e.link?.post_id === m.id ? null : h('button', { class: 'btn ghost sm', onclick: () => linkTo(e, m) }, '이 글과 연결'))))
          : h('span', { class: 'faint' }, '찾지 못함')),
        h('td', { class: 'r' }, h('div', { class: 'row', style: { justifyContent: 'flex-end', gap: '2px', flexWrap: 'nowrap' } },
          h('button', { class: 'btn ghost sm', onclick: () => openPath(e) }, icon('folder'), '열기'),
          h('button', { class: 'btn ghost sm', onclick: () => linkJob(e) }, '작업 연결'),
          e.link?.job_id ? h('button', { class: 'btn ghost sm', onclick: () => exportTo(e) }, '결과 저장') : null,
          area === 'pending' ? h('button', { class: 'btn sm', onclick: () => planOne(e) }, '옮기기 계획') : null)))))));
  }

  function looseBox() {
    const d = data;
    if (!d.loose.length) return h('p', { class: 'muted' }, '카테고리 폴더 밖에 따로 있는 파일이 없습니다.');
    return h('div', { class: 'stack' },
      h('p', { class: 'small muted', style: { margin: 0 } }, '글 폴더 밖에 따로 놓인 파일입니다. 어느 글의 자료인지 앱이 정하지 않으므로 옮기지 않습니다.'),
      h('table', { class: 'tbl' }, h('tbody', {}, d.loose.map(f => h('tr', {},
        h('td', {}, h('b', {}, f.name), h('div', { class: 'small faint' }, `${f.area === 'pending' ? '업로드 예정' : '게시 완료'} · ${f.category || '최상위'}`)),
        h('td', { class: 'small num' }, fmtSize(f.bytes)),
        h('td', { class: 'small' }, f.same_in_uploaded?.length ? h('span', { class: 'chip warn' }, `게시 완료에 같은 이름 폴더: ${f.same_in_uploaded.map(p => p.split('\\').pop()).join(', ')}`) : null))))));
  }

  function logBox() {
    const box = h('div', {}, h('p', { class: 'muted small' }, '불러오는 중…'));
    api.get('/api/folders/log').then(rows => put(box, rows.length ? h('table', { class: 'tbl' },
      h('thead', {}, h('tr', {}, ['시각', '작업', '내용', '상태', ''].map(t => h('th', {}, t)))),
      h('tbody', {}, rows.map(r => h('tr', {},
        h('td', { class: 'small num faint' }, fmtDate(r.created_at)),
        h('td', { class: 'small' }, ACTION[r.action] || r.action, r.job_title ? h('div', { class: 'faint' }, r.job_title) : null),
        h('td', { class: 'small' }, h('div', { class: 'fold-path' }, r.src), r.dst ? h('div', { class: 'fold-path' }, '→ ', r.dst) : null, r.message ? h('div', { class: 'faint' }, r.message) : null),
        h('td', {}, h('span', { class: `chip ${(STATE[r.state] || [''])[0]}` }, (STATE[r.state] || ['', r.state])[1])),
        h('td', { class: 'r' }, r.action === 'move' && r.state === 'done' ? h('button', { class: 'btn ghost sm', onclick: () => undo(r) }, '되돌리기') : null)))))
      : h('p', { class: 'muted' }, '아직 변경 기록이 없습니다.'))).catch(e => put(box, h('div', { class: 'callout err' }, e.message)));
    return box;
  }

  async function openPath(e) {
    try { await api.post('/api/folders/open', e.link ? { link_id: e.link.id } : { path: e.path }); } catch (err) { toast(err.message, 'error', 7000); }
  }

  async function linkTo(e, m) {
    try { await postLink({ path: e.path, post_id: m.id, job_id: m.job_id || null }); toast('폴더를 게시물과 연결했습니다(파일은 그대로).', 'ok'); load(); }
    catch (err) { if (err.message) toast(err.message, 'error', 7000); }
  }

  async function linkJob(e) {
    const jobs = (await api.get('/api/jobs')).filter(j => !j.is_test);
    const sel = h('select', { class: 'field' }, h('option', { value: '' }, '작업 선택'), jobs.map(j => h('option', { value: j.id, selected: e.link?.job_id === j.id }, `${j.title} (${j.category_name})`)));
    const ok = await modal('작업과 폴더 연결', h('div', { class: 'stack small' }, h('p', { style: { margin: 0 } }, e.path), sel,
      h('p', { class: 'faint', style: { margin: 0 } }, '연결은 기록만 남깁니다. 폴더·파일은 바뀌지 않습니다. 연결한 뒤 ‘결과 저장’으로 최종 결과를 이 폴더에 복사할 수 있습니다.')),
    [{ label: '취소', value: false }, { label: '연결', value: true, kind: 'primary' }]);
    if (!ok || !sel.value) return;
    try { await postLink({ path: e.path, job_id: Number(sel.value) }); toast('연결했습니다.', 'ok'); load(); } catch (err) { if (err.message) toast(err.message, 'error', 7000); }
  }

  // v0.7.1(BUG-10): 다른 작업에 연결된 폴더는 사용자가 확인했을 때만 연결을 옮긴다(취소하면 아무것도 바꾸지 않음)
  async function postLink(body) {
    try { return await api.post('/api/folders/link', body); }
    catch (err) {
      if (err.data?.code !== 'folder_linked_other') throw err;
      if (!await confirmDialog('다른 작업에 연결된 폴더', `${err.message}

‘연결 옮기기’를 누르면 이 폴더의 작업 연결만 바뀝니다(폴더·파일은 그대로).`, '연결 옮기기')) throw new Error('');
      return api.post('/api/folders/link', { ...body, relink: true });
    }
  }

  async function exportTo(e) {
    // v0.6.1: 최신 결과만 복사(이전 저장본·수정 후보 제외). 이전 기록은 원할 때만 검토용 폴더에 따로.
    const hist = h('input', { type: 'checkbox' });
    const ok = await modal('최종 결과 저장', h('div', {},
      h('p', { class: 'modal-text' }, `작업의 최신 결과(최신 원고·게시용 원고·최신 썸네일·현재 이미지·GIF·사진 삽입 순서·검수 결과)만 이 폴더의 ‘BLOG LAB 결과’ 안으로 복사합니다.\n${e.path}\n\n이전 저장본·수정 후보는 넣지 않습니다. 같은 파일은 건너뛰고, 이름이 같은데 내용이 다르면 새 이름으로 저장합니다(덮어쓰지 않음).`),
      h('label', { class: 'small' }, hist, ' 이전 저장 기록도 ‘_검토용_이전기록’ 폴더에 따로 복사')),
      [{ label: '취소', value: false }, { label: '복사', value: true, kind: 'primary' }]);
    if (!ok) return;
    try {
      const r = await api.post(`/api/folders/links/${e.link.id}/export${hist.checked ? '?history=1' : ''}`);
      toast(`복사 ${r.copied.length} · 같은 파일 건너뜀 ${r.skipped.length}` + (r.renamed.length ? ` · 새 이름 ${r.renamed.length}` : '') + (r.failed.length ? ` · 실패 ${r.failed.length}: ${r.failed[0]}` : '')
        + (r.index ? ` — 최신 파일 위치는 폴더 안 ‘BLOG LAB 결과_최신파일_안내.txt’` : ''), r.failed.length ? 'warn' : 'ok', 9000);
    } catch (err) { toast(err.message, 'error', 7000); }
  }

  function planRow(i, chk) {
    return h('div', { class: `fold-plan ${i.ok ? '' : 'review'}` },
      chk || null,
      h('div', { class: 'grow', style: { minWidth: 0 } },
        h('b', {}, i.name), i.files != null ? h('span', { class: 'small faint' }, ` · 파일 ${i.files}개 · ${fmtSize(i.bytes)}`) : null,
        i.posts?.length ? h('div', { class: 'small' }, '게시물: ', i.posts.map(p => `${p.part > 1 ? p.part + '편 ' : ''}${p.title}`).join(' / ')) : null,
        i.dst ? h('div', { class: 'small fold-path' }, '→ ', i.dst) : null,
        i.reasons.map(r => h('div', { class: 'small', style: { color: 'var(--warn)' } }, '확인 필요: ', r)),
        i.warnings.map(w => h('div', { class: 'small muted' }, '참고: ', w))));
  }

  async function runMove(items) {
    if (!items.length) return;
    if (!await confirmDialog('폴더 옮기기', `${items.length}개 폴더를 게시 완료 폴더로 옮깁니다.\n같은 드라이브 안에서 폴더 이름만 바꾸며(복사·삭제 없음), 옮긴 뒤 파일 목록을 비교합니다. 다르면 원래 위치로 되돌립니다.\n‘변경 기록’에서 되돌릴 수 있습니다.`, '옮기기')) return;
    try {
      const r = await api.post('/api/folders/move', { confirm: true, items: items.map(i => ({ src: i.src, dst: i.dst, sig: i.sig, post_ids: (i.posts || []).map(p => p.id) })) });
      const bad = r.results.filter(x => x.state !== 'done');
      toast(`옮김 ${r.done}` + (r.failed ? ` · 실패 ${r.failed}` : '') + (r.skipped ? ` · 건너뜀 ${r.skipped}` : '') + (bad.length ? ` — ${bad[0].message}` : ''), bad.length ? 'warn' : 'ok', 10000);
      load();
    } catch (err) { toast(err.message, 'error', 8000); }
  }

  async function planOne(e) {
    let i;
    try { i = await api.post('/api/folders/plan', { path: e.path }); } catch (err) { toast(err.message, 'error'); return; }
    const ok = await modal('옮기기 계획 — 변경 예정', h('div', { class: 'stack' }, planRow(i),
      i.candidates?.length && !i.ok ? h('div', { class: 'small muted' }, '후보 게시물을 ‘이 글과 연결’로 정한 뒤 다시 계획을 만드세요.') : null),
    i.ok ? [{ label: '닫기', value: false }, { label: '이대로 옮기기', value: true, kind: 'primary' }] : [{ label: '닫기', value: false }]);
    if (ok) runMove([i]);
  }

  async function bulk() {
    let p;
    try { p = await api.get('/api/folders/bulk-plan'); } catch (err) { toast(err.message, 'error', 7000); return; }
    const checks = p.move.map(() => h('input', { type: 'checkbox' }));
    const all = h('input', { type: 'checkbox', onchange: (ev) => checks.forEach(c => { c.checked = ev.target.checked; }) });
    let close;
    const go = h('button', { class: 'btn primary', onclick: () => { const sel = p.move.filter((_, k) => checks[k].checked); if (!sel.length) { toast('옮길 폴더를 고르세요.', 'warn'); return; } close(null); runMove(sel); } }, '선택한 폴더 옮기기');
    await modal('일괄 정리 — 변경 예정 목록', h('div', { class: 'stack fold-bulk' },
      h('div', { class: 'callout small' }, `업로드 예정 폴더 ${p.scanned.pending}개를 확인했습니다. 아직 아무것도 옮기지 않았습니다. 옮길 폴더를 직접 골라 승인하세요(기본은 모두 선택 안 함).`),
      h('h3', { style: { margin: '4px 0 0' } }, `옮길 수 있음 ${p.move.length}`),
      p.move.length ? [h('label', { class: 'check small' }, all, '모두 선택'), ...p.move.map((i, k) => planRow(i, checks[k]))] : h('p', { class: 'small muted', style: { margin: 0 } }, '게시물이 확실히 확인된 폴더가 없습니다.'),
      h('h3', { style: { margin: '8px 0 0' } }, `확인 필요(옮기지 않음) ${p.review.length}`),
      p.review.map(i => planRow(i)),
      p.move.length ? h('div', { class: 'row', style: { justifyContent: 'flex-end' } }, go) : null),
    [], { bind: (c) => { close = c; } });
  }

  async function undo(r) {
    if (!await confirmDialog('옮기기 되돌리기', `이 폴더를 원래 위치로 되돌립니다.\n${r.dst}\n→ ${r.src}\n원래 위치에 같은 이름이 있으면 되돌리지 않습니다.`, '되돌리기')) return;
    try { const x = await api.post(`/api/folders/undo/${r.id}`); toast(`되돌렸습니다. ${x.message}`, 'ok', 7000); load(); } catch (err) { toast(err.message, 'error', 8000); }
  }

  await load();
}
