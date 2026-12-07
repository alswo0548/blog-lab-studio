// v0.4.0 결과 화면 보조: 검수 승인 · 게시용 원고 · 추천곡 · 완료 확인 · 선택 정리
import { api, jobCategory } from '../api.js';
import { previewHTML } from './preview.js';
import { h, add, put, toast, modal, fmtDate, fmtSize, confirmDialog } from '../ui.js';
import { icon } from '../art.js';

export const REVIEW_STATE = {
  auto_pass: ['✓', '자동 검수 통과', '형식 검사를 모두 통과했습니다. 문체·사실·사진 선택은 직접 확인하세요.'],
  user_approved: ['✓', '직접 승인 완료', '자동 검수가 찾은 형식 항목을 사용자가 확인하고 승인했습니다(자동 통과와 구분해 기록).'],
  needs_review: ['!', '직접 확인 필요', '형식 오류가 남아 있습니다. 고치거나, 직접 확인한 뒤 승인할 수 있습니다.'],
  blocked: ['×', '완료할 수 없음', '필수 항목이 빠져 있어 승인으로 넘길 수 없습니다. 아래 차단 항목을 해결하세요.'],
};

// ───────────── 검수·승인 판
// live: 편집 중인(저장 전) 원고 검수 결과. 저장된 버전과 다르면 승인 버튼 대신 ‘저장 후 승인’ 안내.
export async function paintApproval(box, job, part, { dirty = false, live = null, jumpTo = null, onChange = null } = {}) {
  let st;
  try { st = await api.get(`/api/jobs/${job.id}/review-status`); } catch (e) { put(box, h('p', { class: 'small' }, e.message)); return null; }
  const p = st.parts.find(x => x.part === part);
  const items = (dirty || !p) && live ? live.items : (p?.review.items || []);
  const errs = items.filter(i => i.level === 'error').length;
  const warns = items.filter(i => i.level === 'warn').length;
  const state = !p || dirty ? null : p.state;
  const [mark, title, desc] = state ? REVIEW_STATE[state] : ['…', '저장 전 원고', '저장하면 이 버전을 기준으로 승인 상태를 기록합니다. 원고가 바뀌면 승인은 다시 확인해야 합니다.'];
  const approvable = items.filter(i => i.approvable && !i.approved);
  const doApprove = async (keys, msgs) => {
    const noteIn = h('input', { class: 'field', placeholder: '메모(선택): 왜 괜찮은지' });
    const ok = await modal('직접 승인', h('div', { class: 'stack small' },
      h('p', { style: { margin: 0 } }, `${part}편 v${p.version}의 아래 항목을 직접 확인했고 그대로 두겠습니까?`),
      h('ul', { style: { margin: 0, paddingLeft: '18px' } }, msgs.map(m => h('li', {}, m))),
      h('p', { class: 'muted', style: { margin: 0 } }, '승인은 이 원고 내용에만 적용됩니다. 원고를 고치면 다시 확인해야 합니다. 필수 파일 누락·빈 원고·편 수 부족은 승인할 수 없습니다.'),
      noteIn), [{ label: '취소', value: false }, { label: '승인', value: true, kind: 'primary' }]);
    if (!ok) return;
    try { await api.post(`/api/jobs/${job.id}/approvals`, { part, keys, note: noteIn.value }); toast('승인 기록을 남겼습니다.', 'ok'); onChange?.(); paintApproval(box, job, part, { dirty, live, jumpTo, onChange }); } catch (e) { toast(e.message, 'error', 8000); }
  };
  const revoke = async (key) => {
    try { await api.post(`/api/jobs/${job.id}/approvals/revoke`, { part, key }); onChange?.(); paintApproval(box, job, part, { dirty, live, jumpTo, onChange }); } catch (e) { toast(e.message, 'error'); }
  };
  const groups = {};
  for (const i of items) (groups[i.group || '기타'] = groups[i.group || '기타'] || []).push(i);
  put(box,
    h('div', { class: `state-banner ${state || ''}` }, h('span', { class: 'ic' }, mark),
      h('div', { class: 'grow' }, h('strong', {}, title), h('div', { class: 'small muted' }, desc)),
      h('div', { class: 'row' }, h('span', { class: `chip ${errs ? 'err' : 'ok'}` }, `오류 ${errs}`), h('span', { class: `chip ${warns ? 'warn' : ''}` }, `확인 ${warns}`))),
    p?.stale_approvals && !dirty ? h('div', { class: 'callout warn small' }, '원고가 바뀌어 이전 승인이 적용되지 않습니다. 남은 항목을 다시 확인하세요.') : null,
    ...(!dirty && p ? [...st.global_blocks.map(b => h('div', { class: 'rv block' }, h('span', { class: 'lv', style: { color: 'var(--err)' } }, '차단'), h('span', {}, b), h('span'))),
      ...p.blocks.map(b => h('div', { class: 'rv block' }, h('span', { class: 'lv', style: { color: 'var(--err)' } }, '차단'), h('span', {}, b), h('span')))] : []),
    ...Object.entries(groups).flatMap(([g, list]) => [h('div', { class: 'rv-group' }, g), ...list.map(i => h('div', { class: `rv ${i.level} ${i.approved ? 'approved' : ''} ${i.approvable ? '' : 'block'}` },
      h('span', { class: 'lv' }, i.approved ? '승인됨' : !i.approvable ? '필수' : i.level === 'error' ? '오류' : '확인'),
      h('span', {}, i.message, i.approved && i.approved_at ? h('span', { class: 'faint' }, ` · ${fmtDate(i.approved_at)}`) : null),
      h('span', { class: 'row', style: { gap: '4px', flexWrap: 'nowrap' } },
        i.line && jumpTo ? h('button', { class: 'btn ghost sm', onclick: () => jumpTo(i.line) }, `${i.line}행`) : null,
        !dirty && p && i.approvable && !i.approved ? h('button', { class: 'btn sm', onclick: () => doApprove([i.key], [i.message]) }, '승인') : null,
        !dirty && p && i.approved ? h('button', { class: 'btn ghost sm', onclick: () => revoke(i.key) }, '취소') : null)))]),
    !items.length ? h('div', { class: 'small', style: { color: 'var(--ok)' } }, '자동 검수 항목을 모두 통과했습니다.') : null,
    !dirty && p && approvable.length > 1 ? h('div', { class: 'row' }, h('button', { class: 'btn sm', onclick: () => doApprove(approvable.map(i => i.key), approvable.map(i => i.message)) }, `승인 가능한 항목 ${approvable.length}개 모두 승인`)) : null,
    dirty ? h('p', { class: 'small muted', style: { margin: 0 } }, '수정 중인 원고입니다. 새 버전으로 저장하면 승인할 수 있습니다.') : null,
    st.approval_log.length ? h('details', {}, h('summary', { class: 'small', style: { cursor: 'pointer' } }, `승인 기록 ${st.approval_log.length}건`),
      h('table', { class: 'tbl small' }, h('tbody', {}, st.approval_log.map(l => h('tr', {},
        h('td', { class: 'num' }, fmtDate(l.at)), h('td', {}, `${l.part}편${l.version ? ` v${l.version}` : ''}`),
        h('td', {}, l.action === 'approve' ? '승인' : '승인 취소'), h('td', {}, l.message, l.note ? h('div', { class: 'faint' }, l.note) : null)))))) : null,
    h('p', { class: 'small faint', style: { margin: '4px 0 0' } }, '자동 검수는 순서·형식·파일명·줄 수만 확인합니다. 통과해도 품질 검수가 끝난 것은 아닙니다 — 지어낸 경험·문체·사진 선택·줄바꿈은 직접 확인하세요.'));
  return st;
}

// ───────────── 완료 처리(직접 승인이 있으면 최종 확인 창)
export async function completeJob(job) {
  const st = await api.get(`/api/jobs/${job.id}/review-status`);
  const blocks = [...st.global_blocks, ...st.parts.flatMap(p => p.blocks.map(b => `${p.part}편: ${b}`))];
  const pending = st.parts.filter(p => p.state === 'needs_review');
  if (blocks.length || pending.length) {
    await modal('아직 완료할 수 없습니다', h('div', { class: 'stack small' },
      blocks.length ? h('div', {}, h('strong', {}, '필수 항목(승인으로 넘길 수 없음)'), h('ul', { style: { margin: '4px 0 0', paddingLeft: '18px' } }, blocks.map(b => h('li', {}, b)))) : null,
      pending.length ? h('div', {}, h('strong', {}, '확인이 필요한 형식 오류'), h('ul', { style: { margin: '4px 0 0', paddingLeft: '18px' } }, pending.map(p => h('li', {}, `${p.part}편 ${p.pending}건 — 결과·검수 화면에서 고치거나 직접 승인`)))) : null),
    [{ label: '확인', value: true, kind: 'primary' }]);
    return false;
  }
  let body = {};
  if (st.state === 'user_approved') {
    const approved = st.parts.flatMap(p => p.review.items.filter(i => i.approved).map(i => `${p.part}편: ${i.message}`));
    const chk = h('input', { type: 'checkbox' });
    const ok = await modal('최종 확인', h('div', { class: 'stack small' },
      h('p', { style: { margin: 0 } }, '자동 검수 오류를 직접 승인한 원고가 있습니다. 완료 기록에 ‘직접 승인’으로 남습니다.'),
      h('ul', { style: { margin: 0, paddingLeft: '18px' } }, approved.map(a => h('li', {}, a))),
      h('label', { class: 'check' }, chk, '원고 내용과 썸네일을 미리보기로 직접 확인했습니다')),
    [{ label: '취소', value: false }, { label: '완료 처리', value: true, kind: 'primary' }]);
    if (!ok) return false;
    if (!chk.checked) { toast('직접 확인했다는 항목에 체크해 주세요.', 'warn'); return false; }
    body = { user_review: true };
  }
  const r = await api.post(`/api/jobs/${job.id}/complete`, body);
  toast(r.by === 'user' ? '완료 처리했습니다(직접 승인 포함).' : '완료 처리했습니다(자동 검수 통과).', 'ok', 6000);
  return true;
}

// ───────────── 게시용 원고(v0.6.0: 제목·본문 따로, 사진 자리 표시 선택, TXT 저장 · v0.7.0: 문단별 복사 대신 게시물 미리보기)
export async function clip(text, html = null) {
  try {
    if (html && window.ClipboardItem) {
      await navigator.clipboard.write([new ClipboardItem({ 'text/html': new Blob([html], { type: 'text/html' }), 'text/plain': new Blob([text], { type: 'text/plain' }) })]);
    } else await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const t = h('textarea', { style: { position: 'fixed', left: '-9999px' } }, text);
    document.body.append(t); t.select();
    const ok = document.execCommand('copy');
    t.remove();
    return ok;
  }
}

export async function paintPublish(body, job, part) {
  let withMedia = true;
  const view = h('div');
  put(body, view);
  async function paint() {
    let r;
    try { r = await api.get(`/api/jobs/${job.id}/publish?part=${part}&media=${withMedia ? 1 : 0}`); } catch (e) { put(view, h('div', { class: 'callout warn' }, e.message)); return; }
    const copy = async (text, label, html = null) => toast((await clip(text, html)) ? `${label}을(를) 복사했습니다.` : '복사하지 못했습니다. 글을 직접 선택해 복사하세요.', 'ok');
    const ta = h('textarea', { class: 'ms-editor', readonly: true, 'aria-label': `${part}편 게시용 원고` }, r.text);
    const seg = h('div', { class: 'seg-toggle', role: 'group', 'aria-label': '사진 자리 표시' },
      h('button', { class: `tab ${withMedia ? 'active' : ''}`, onclick: () => { withMedia = true; paint(); } }, '작업용 (사진 자리 표시 포함)'),
      h('button', { class: `tab ${!withMedia ? 'active' : ''}`, onclick: () => { withMedia = false; paint(); } }, '붙여넣기용 (사진 자리 표시 빼기)'));
    // v0.7.0(BL-08): ‘문단별 복사’ 대신 이전 방식의 게시물 미리보기(제목·썸네일·본문·소제목·사진/GIF 위치·줄바꿈·해시태그·PICK·한줄평)
    const phone = h('div', { class: 'phone', 'aria-label': `${part}편 게시물 미리보기` });
    try {
      const fresh = await api.get(`/api/jobs/${job.id}`);   // 편집 뒤 저장한 최신 원고·썸네일·사진으로
      const d = fresh.drafts.find(x => x.part === part);
      const cat = await jobCategory(job.id);
      phone.innerHTML = previewHTML(d?.manuscript || '', fresh, part, cat.review || {});
    } catch (e) { phone.textContent = `미리보기를 만들지 못했습니다: ${e.message}`; }
    const txt = (p) => { location.href = `/api/jobs/${job.id}/publish.txt?part=${p}&media=${withMedia ? 1 : 0}`; };
    // v0.9.0: 제작 기준(스펙) 작업 — 승인 디자인 HTML(A 방식 복사 화면). 원고를 직접 고치면 열지 않음(임의로 다시 그리지 않음)
    let approved = null;
    try {
      const pr = await api.get(`/api/jobs/${job.id}/production`);
      if (pr.spec) {
        const st = pr.parts.find(x => x.part === part) || { state: 'missing', message: '이 편의 구조화 원고가 없습니다.' };
        const ok = st.state === 'ok';
        approved = h('div', { class: `callout small ${ok ? '' : 'warn'}` },
          h('div', { class: 'row between wrap' },
            h('span', {}, h('strong', {}, `승인 디자인 · ${pr.spec.label} v${pr.spec.version}`), ' ',
              ok ? '구조화 원고로 만든 승인 레이아웃입니다. 새 창의 ‘A 복사’ 버튼으로 서식째 복사해 붙여 넣으세요.' : (st.message || '승인 디자인 HTML 을 열 수 없습니다.')),
            ok ? h('span', { class: 'row wrap' },
              h('a', { class: 'btn primary sm', href: `/api/jobs/${job.id}/production/html?part=${part}`, target: '_blank', rel: 'noopener' }, '승인 디자인 HTML 열기 (A 복사)'),
              st.text ? h('a', { class: 'btn sm', href: `/api/jobs/${job.id}/production/html?part=${part}&format=txt`, download: '' }, 'TXT 백업') : null) : null));
      }
    } catch (e) { approved = h('div', { class: 'callout small warn' }, `승인 디자인 상태를 확인하지 못했습니다: ${e.message}`); }
    put(view, h('div', { class: 'ms-layout' },
      h('div', { class: 'stack' },
        approved,
        h('div', { class: 'row between wrap' }, seg,
          h('span', { class: 'small muted' }, `v${r.version} 기준 · ${r.chars.toLocaleString()}자 · 소제목 기호 ${r.removed.headings} · 굵게 ${r.removed.bold} · 링크 ${r.removed.links} 정리`)),
        h('div', { class: 'pub-title' },
          h('div', {}, h('span', { class: 'small muted' }, '제목 칸'), h('b', {}, r.title || '(제목 없음)')),
          h('button', { class: 'btn sm', onclick: () => copy(r.title, '제목') }, icon('copy'), '제목 복사')),
        h('div', { class: 'row wrap' },
          h('button', { class: 'btn primary sm', onclick: () => copy(r.body, '본문(기호 없음)') }, icon('copy'), '본문 복사'),
          h('button', { class: 'btn sm', title: '제목 줄까지 한 번에', onclick: () => copy(r.text, '제목+본문') }, '제목+본문 복사'),
          h('button', { class: 'btn sm', title: '굵게·링크·소제목 글자 크기를 살려 복사(붙여넣기 모양은 편집기에서 확인)', onclick: () => copy(r.body, '서식 포함 본문', r.html) }, '서식 포함 복사'),
          h('button', { class: 'btn sm', onclick: () => txt(part) }, `TXT 저장 (${part}편)`),
          r.parts.length > 1 ? h('button', { class: 'btn sm', onclick: () => txt('all') }, `TXT 저장 (모든 편 ${r.parts.length}개)`) : null),
        ta,
        h('div', { class: 'callout small' },
          h('strong', {}, '네이버 블로그 붙여넣기용입니다. '),
          '## · ** · [글](주소) · --- 같은 Markdown 기호를 빼고, 링크는 글 다음 줄에 주소를 남깁니다. 줄바꿈·빈 줄·이모지·해시태그는 그대로입니다. ',
          withMedia ? '[사진: 파일명]·[네이버 지도 삽입] 표시는 사진·지도를 넣을 자리라서 그대로 둡니다.' : '사진·지도 자리 표시 줄은 뺐습니다(사진 순서는 ‘작업용’ 보기나 사진 삽입 순서 파일에서 확인).',
          ' 내부 원고(편집 화면)는 바뀌지 않습니다.')),
      h('div', { class: 'stack' },
        h('div', { class: 'stack tight' }, h('div', { class: 'row between' }, h('h3', { style: { margin: 0 } }, `${part}편 게시물 미리보기`),
          h('span', { class: 'small faint' }, `v${r.version} 저장본`)),
          h('div', { class: 'phone-wrap' }, phone),
          h('p', { class: 'small faint', style: { margin: 0 } }, '네이버 모바일 화면의 근사치입니다. 실제 글자 크기·간격은 편집기에서 확인하세요.')),
        h('div', { class: 'panel stack small' }, h('h3', {}, '게시 순서'),
          h('ol', { class: 'steps-list' },
            h('li', {}, '네이버 블로그 글쓰기 화면을 직접 엽니다.'),
            h('li', {}, '‘제목 복사’로 제목 칸에, ‘본문 복사’로 본문에 붙여 넣습니다.'),
            h('li', {}, '[썸네일]·[사진: 파일명] 자리에 저장한 썸네일·사진을 넣습니다(사진 삽입 순서 파일 참고).'),
            h('li', {}, '게시 후 작업 보관함에서 블로그 게시 이력을 동기화하거나, 이 작업 위쪽의 ‘게시 완료로 표시’를 누릅니다.')),
          h('p', { class: 'faint', style: { margin: 0 } }, '앱은 네이버에 글을 올리거나 고치지 않습니다.')))));
  }
  await paint();
}

// ───────────── 추천곡
const PICK_LABEL = { manual: '직접 지정', auto: '무작위 배정', questionnaire: '질문지 곡', detected: '원고에서 인식' };

export async function chooseSong(p) {
  const q = h('input', { class: 'field', placeholder: '곡명·가수 검색' });
  const list = h('div', { class: 'stack tight', style: { maxHeight: '320px', overflowY: 'auto' } });
  const t = h('input', { class: 'field', placeholder: '곡명' });
  const a = h('input', { class: 'field', placeholder: '가수' });
  const u = h('input', { class: 'field', placeholder: 'YouTube 링크(선택)' });
  let picked = null;
  const load = async () => {
    const r = await api.get(`/api/music?q=${encodeURIComponent(q.value)}&scope=blog`);  // v0.7.1(BUG-05) 블로그 추천곡에는 블로그 음악만
    put(list, r.items.length ? r.items.map(m => h('label', { class: 'res-row', style: { cursor: 'pointer' } },
      h('input', { type: 'radio', name: 'mpick', onchange: () => { picked = m; } }),
      h('div', { class: 'grow' }, h('div', {}, `${m.artist ? m.artist + ' – ' : ''}${m.title}`), h('div', { class: 'small muted' }, m.url || '링크 없음')),
      h('span', { class: `chip ${m.state === 'unused' ? 'ok' : 'warn'}` }, m.state_label))) : h('p', { class: 'small muted' }, '목록에 곡이 없습니다. 아래에 직접 입력하세요.'));
  };
  q.addEventListener('input', () => load());
  await load();
  const ok = await modal(`${p}편 추천곡 지정`, h('div', { class: 'stack' },
    h('p', { class: 'small muted', style: { margin: 0 } }, '직접 지정한 곡은 무작위 선택보다 우선하며, AI에게 다른 곡으로 바꾸지 말라고 전달합니다.'),
    q, list, h('div', { class: 'small' }, '또는 새 곡 직접 입력(목록에 자동 등록)'), h('div', { class: 'row nowrap' }, a, t), u),
  [{ label: '취소', value: false }, { label: '지정', value: true, kind: 'primary' }]);
  if (!ok) return null;
  if (t.value.trim()) return { new: { title: t.value.trim(), artist: a.value.trim(), url: u.value.trim() } };
  if (picked) return { music_id: picked.id };
  toast('곡을 고르거나 입력하세요.', 'warn');
  return null;
}

export async function sendSong(url, p, sel) {
  try { return await api.post(url, { part: p, ...sel }); }
  catch (e) {
    if (/이미 다른 게시물에 쓰인 곡/.test(e.message)) {
      if (!await confirmDialog('이미 쓴 곡입니다', `${e.message}\n같은 곡을 다시 쓸까요?`, '그래도 사용')) return null;
      try { return await api.post(url, { part: p, ...sel, allow_reuse: true }); } catch (e2) { toast(e2.message, 'error', 8000); return null; }
    }
    toast(e.message, 'error', 8000); return null;
  }
}

// v0.4.1: 자동 음악 관리 중 미사용 곡이 모자랄 때(서버 409 code=music_short) — 사용자가 처리 방법을 고르기 전에는 시작하지 않는다.
// 반환 true = 처리했으니 다시 시도, false = 시작하지 않음
export async function resolveMusicShort(e, jobId) {
  const d = e?.data;
  if (!d || d.code !== 'music_short') return false;
  const parts = d.parts || [];
  const names = parts.map(p => `${p}편`).join(', ');
  const choice = await modal('추천곡으로 쓸 곡이 모자랍니다', h('div', { class: 'stack' },
    h('p', { style: { margin: 0 } }, d.questionnaire?.length ? `질문지에 직접 적은 곡(${d.questionnaire.map(p => `${p}편`).join(', ')})을 먼저 배정하면 ` : '',
      d.available ? `음악 목록에서 아직 쓰지 않은 곡이 ${d.available}곡뿐이라 ` : '음악 목록에 아직 쓰지 않은 곡이 없어 ', h('b', {}, names), '에 배정할 곡이 없습니다.'),
    h('ul', { class: 'info-list small' },
      h('li', {}, icon('pen'), h('span', {}, h('b', {}, '곡 직접 지정'), ' — 지금 편마다 곡을 고르거나 입력합니다(이미 쓴 곡은 확인 후 사용).')),
      h('li', {}, icon('music'), h('span', {}, h('b', {}, '음악 목록에 추가'), ' — 음악 관리 화면에서 새 곡을 등록한 뒤 다시 시작합니다.')),
      h('li', {}, icon('spark'), h('span', {}, h('b', {}, '기존 추천 방식'), ` — ${names}은 AI가 제작 기준대로 곡을 고릅니다(이미 쓴 곡·지어낸 곡은 피하도록 지시).`))),
    h('p', { class: 'small muted', style: { margin: 0 } }, '아무것도 고르지 않으면 제작을 시작하지 않습니다. 앱이 임의로 기존 추천 방식으로 바꾸지 않습니다.')),
  // AI 추천(기존 방식)은 사용자가 직접 고를 때만 — 기본으로 강조하지 않는다
  [{ label: '취소', value: null }, { label: '기존 추천 방식 사용', value: 'fallback' }, { label: '음악 목록에 추가', value: 'library' },
    { label: '곡 직접 지정', value: 'assign', kind: 'primary' }]);
  if (choice === 'library') { location.hash = '#/music'; return false; }
  if (choice === 'assign') {
    for (const p of parts) {
      const sel = await chooseSong(p);
      if (!sel) { toast('곡 지정을 멈췄습니다. 제작을 시작하지 않았습니다.', 'info'); return false; }
      if (!await sendSong(`/api/jobs/${jobId}/music/assign`, p, sel)) return false;
    }
    toast(`${names} 추천곡을 지정했습니다.`, 'ok');
    return true;
  }
  if (choice === 'fallback') {
    try { await api.post(`/api/jobs/${jobId}/music/fallback`, { parts }); } catch (e2) { toast(e2.message, 'error'); return false; }
    toast(`${names}은 기존 추천 방식으로 고르도록 기록했습니다.`, 'ok');
    return true;
  }
  toast('제작을 시작하지 않았습니다.', 'info');
  return false;
}

export async function paintMusic(body, ctx, part, onDraftChange) {
  const job = ctx.job;
  let st;
  try { st = await api.get(`/api/jobs/${job.id}/music`); } catch (e) { put(body, h('div', { class: 'callout warn' }, e.message)); return; }
  const rows = st.parts;
  const hasDraft = (p) => job.drafts.some(d => d.part === p && d.version);
  const chooser = chooseSong;
  const send = (url, p, sel) => sendSong(url, p, sel);
  const fb = new Set(st.fallback || []);
  const row = (r) => {
    const m = r.music;
    const mm = st.mismatches.find(x => x.part === r.part);
    return h('div', { class: 'panel flat stack', style: { gap: '8px' } },
      h('div', { class: 'row between' },
        h('div', { class: 'row' }, h('strong', {}, `${r.part}편`),
          m ? h('span', {}, `${m.artist ? m.artist + ' – ' : ''}${m.title}`) : h('span', { class: 'muted' }, r.questionnaire ? `질문지 답변: ${r.questionnaire.slice(0, 60)}` : fb.has(r.part) ? '기존 추천 방식(사용자 선택)' : '지정된 곡 없음'),
          m ? h('span', { class: `chip ${m.state === 'published' ? 'ok' : m.state === 'produced' ? 'teal' : 'warn'}` }, m.state_label) : null,
          m ? h('span', { class: 'chip' }, PICK_LABEL[m.pick] || m.pick) : null,
          !m && fb.has(r.part) ? h('button', { class: 'btn ghost sm', title: '이 편도 음악 목록에서 배정하도록 되돌립니다', onclick: async () => {
            try { await api.post(`/api/jobs/${job.id}/music/fallback`, { parts: [r.part], on: false }); paintMusic(body, ctx, part, onDraftChange); } catch (e) { toast(e.message, 'error'); }
          } }, '선택 취소') : null),
        h('div', { class: 'row' },
          h('button', { class: 'btn sm', onclick: async () => {
            const sel = await chooser(r.part); if (!sel) return;
            const res = await send(`/api/jobs/${job.id}/music/assign`, r.part, sel);
            if (res) { toast(`${r.part}편 추천곡을 지정했습니다.`, 'ok'); paintMusic(body, ctx, part, onDraftChange); }
          } }, m ? '다른 곡 지정' : '곡 지정'),
          hasDraft(r.part) ? h('button', { class: 'btn sm primary', title: 'AI 전체 재생성 없이 원고의 곡 줄·링크만 바꿉니다', onclick: async () => {
            const sel = await chooser(r.part); if (!sel) return;
            const res = await send(`/api/jobs/${job.id}/music/swap`, r.part, sel);
            if (res) {
              toast(`${r.part}편 원고 v${res.version}: 곡 줄·링크만 바꿨습니다.`, 'ok', 6000);
              for (const n of res.notes || []) toast(n, /이전 곡/.test(n) ? 'warn' : 'info', 12000);
              await onDraftChange?.(); paintMusic(body, ctx, part, onDraftChange);
            }
          } }, '곡만 바꾸기') : null,
          m && m.state !== 'published' ? h('button', { class: 'btn ghost sm', onclick: async () => {
            await api.post(`/api/jobs/${job.id}/music/release`, { part: r.part }); toast('배정을 해제했습니다(곡은 미사용으로 돌아감).', 'ok'); paintMusic(body, ctx, part, onDraftChange);
          } }, '배정 해제') : null)),
      mm ? h('div', { class: 'callout warn small stack', style: { gap: '6px' } },
        h('span', {}, `지정한 곡(${mm.assigned})과 실제 원고의 곡(${mm.found})이 다릅니다. 확인 전까지 지정한 곡은 ‘사용 예정’으로 두고 게시 완료로 기록하지 않습니다.`),
        h('div', { class: 'row' },
          !/찾지 못함/.test(mm.found) ? h('button', { class: 'btn sm', onclick: async () => {
            if (!await confirmDialog('원고의 곡으로 기록할까요?', `${r.part}편 사용 기록을 원고에 실제로 쓰인 곡(${mm.found})으로 바꿉니다. 지정했던 곡(${mm.assigned})은 미사용으로 돌아갑니다. 원고는 바꾸지 않습니다.`, '원고 곡으로 기록')) return;
            try { await api.post(`/api/jobs/${job.id}/music/accept`, { part: r.part }); toast('원고의 곡으로 기록했습니다.', 'ok'); paintMusic(body, ctx, part, onDraftChange); } catch (e) { toast(e.message, 'error', 8000); }
          } }, '원고 곡으로 기록') : null,
          h('span', { class: 'small muted' }, '또는 ‘곡만 바꾸기’로 원고를 지정한 곡에 맞춥니다.'))) : null,
      m?.url ? h('div', { class: 'small muted' }, m.url) : null);
  };
  put(body, h('div', { class: 'split' },
    h('div', { class: 'stack' },
      h('div', { class: 'row between' }, h('h2', { style: { margin: 0 } }, '추천곡 (🎧 오늘의 아래 PICK)'),
        h('button', { class: 'btn sm', disabled: !st.available, onclick: async () => {
          const r = await api.post(`/api/jobs/${job.id}/music/auto`);
          const res = r.result;
          toast(res.assigned.length ? `${res.assigned.length}편에 미사용 곡을 무작위로 배정했습니다.` : '새로 배정할 편이 없습니다.', 'ok');
          if (res.short.length) toast(`미사용 곡이 부족해 ${res.short.join(', ')}편은 배정하지 못했습니다. 음악 관리에서 곡을 추가하세요. (곡을 지어내지 않습니다)`, 'warn', 9000);
          paintMusic(body, ctx, part, onDraftChange);
        } }, '빈 편에 무작위 배정')),
      st.shortage?.parts?.length ? h('div', { class: 'callout warn small stack', style: { gap: '6px' } },
        h('span', {}, `음악 목록에 미사용 곡이 모자라 ${st.shortage.parts.map(p => p + '편').join(', ')}에 배정할 곡이 없습니다. 제작을 시작하기 전에 곡을 지정하거나, 음악 목록에 추가하거나, 기존 추천 방식을 고르세요.`),
        h('div', { class: 'row' },
          h('a', { class: 'btn sm', href: '#/music' }, '음악 목록에 추가'),
          h('button', { class: 'btn sm', onclick: async () => {
            try { await api.post(`/api/jobs/${job.id}/music/fallback`, { parts: st.shortage.parts }); paintMusic(body, ctx, part, onDraftChange); } catch (e) { toast(e.message, 'error'); }
          } }, '해당 편은 기존 추천 방식'))) : null,
      ...rows.map(row)),
    h('div', { class: 'panel stack small' }, h('h3', {}, '추천곡 규칙'),
      h('ul', { class: 'info-list' },
        h('li', {}, icon('music'), h('span', {}, '음악 목록 ', h('b', {}, st.library), '곡 · 미사용 ', h('b', {}, st.available), '곡')),
        h('li', {}, icon('check'), h('span', {}, '직접 지정 > 질문지 답변 > 무작위 배정 순서로 정합니다. 편마다 다른 곡을 씁니다.')),
        h('li', {}, icon('shield'), h('span', {}, 'AI 제작 성공은 ‘원고 제작 완료’까지만입니다. ‘게시 완료’는 게시 상태를 바꿀 때만 기록됩니다.')),
        h('li', {}, icon('info'), h('span', {}, '취소·실패·작업 삭제 시 예약한 곡은 미사용으로 돌아갑니다.'))),
      h('a', { class: 'btn sm', href: '#/music' }, '음악 관리 열기'))));
}

// ───────────── 선택 정리(작업 화면·저장공간 화면 공용)
export async function openCleanup(jobId, onDone) {
  let plan;
  try { plan = await api.get(`/api/jobs/${jobId}/cleanup`); } catch (e) { toast(e.message, 'error'); return; }
  if (!plan.items.length) { toast('정리할 임시 자료가 없습니다.', 'info'); return; }
  if (plan.blockers?.length) { toast(plan.blockers.join(' / '), 'error', 8000); return; }
  const checks = {};
  const sum = h('strong');
  const recalc = () => {
    const sel = plan.items.filter(i => checks[i.key]?.checked);
    sum.textContent = `선택 ${sel.length}개 · 실제로 비는 공간 약 ${fmtSize(sel.reduce((a, i) => a + (i.freeable ?? i.bytes), 0))}`;
  };
  const rows = plan.items.map(i => {
    const c = h('input', { type: 'checkbox', checked: !i.protected, disabled: !!i.protected || i.key === 'other', onchange: recalc });
    if (i.key === 'other') c.checked = false;
    checks[i.key] = c;
    return h('tr', {},
      h('td', {}, h('label', { class: 'check' }, c, i.label)),
      h('td', { class: 'r num' }, i.files ? `${i.files}개` : '-'),
      h('td', { class: 'r num' }, fmtSize(i.bytes)),
      h('td', { class: 'r num' }, fmtSize(i.freeable ?? i.bytes),
        i.linked ? h('div', { class: 'faint small' }, `하드 링크 ${fmtSize(i.linked)}는 원본·결과와 공유`) : null,
        i.protected ? h('div', { class: 'small', style: { color: 'var(--err)' } }, i.protected) : null));
  });
  const workDone = h('input', { type: 'checkbox' });
  recalc();
  const ok = await modal('임시 자료 정리', h('div', { class: 'stack small' },
    h('table', { class: 'tbl' }, h('thead', {}, h('tr', {}, h('th', {}, '정리 대상'), h('th', { class: 'r' }, '파일'), h('th', { class: 'r' }, '크기'), h('th', { class: 'r' }, '실제 확보'))), h('tbody', {}, rows)),
    sum,
    plan.warnings.length ? h('div', { class: 'callout warn' }, h('strong', {}, '주의'), h('ul', { style: { margin: '4px 0 0', paddingLeft: '18px' } }, plan.warnings.map(w => h('li', {}, w)))) : null,
    plan.has_runs ? h('label', { class: 'check' }, workDone, 'ChatGPT Work·Claude Code에서 이 작업이 모두 끝났음을 확인했습니다 (앱은 외부 실행 상태를 알 수 없습니다)') : null,
    h('div', { class: 'callout small' }, h('strong', {}, '지우지 않는 것: '), `PC 원본 사진·영상 ${plan.kept.pc_originals}개, 최종 결과 폴더 ${plan.kept.results_files}개(${fmtSize(plan.kept.results_bytes)}), ${plan.kept.db}. ChatGPT 라이브러리·서버의 파일은 이 앱이 지울 수 없습니다.`),
    h('div', { class: 'muted' }, '삭제한 임시 자료는 되돌릴 수 없습니다. 하드 링크로 연결된 파일은 원본·결과 쪽에 그대로 남아 공간이 비지 않으므로 ‘실제 확보’에서 뺐습니다.')),
  [{ label: '취소', value: false }, { label: '선택한 항목 정리', value: true, kind: 'danger' }]);
  if (!ok) return;
  const keys = plan.items.filter(i => checks[i.key]?.checked).map(i => i.key);
  if (!keys.length) { toast('정리할 항목을 고르세요.', 'warn'); return; }
  if (plan.has_runs && !workDone.checked) { toast('외부 작업이 끝났는지 확인한 뒤 체크해 주세요.', 'warn', 6000); return; }
  const all = plan.items.every(i => i.key === 'other' ? true : keys.includes(i.key)) && !plan.items.some(i => i.key === 'other');
  try {
    const qs = `confirm=true${plan.has_runs ? '&work_done=true' : ''}${plan.warnings.length ? '&ack_unsaved=true' : ''}${all ? '' : `&keys=${keys.join(',')}`}`;
    const r = await api.post(`/api/jobs/${jobId}/cleanup?${qs}`);
    toast(`정리했습니다: 예상 확보 ${fmtSize(r.freed)}` + (r.measured != null ? ` · 디스크 남은 공간 변화 ${fmtSize(r.measured)}` : ''), 'ok', 8000);
    onDone?.(r);
  } catch (e) { toast(e.message, 'error', 8000); }
}
