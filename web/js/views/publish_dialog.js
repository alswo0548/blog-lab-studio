// v0.7.0(BL-01) 게시 완료 확인 창 — 자동 검수 문제·추천곡 불일치·원고 없음은 막지 않고 경고로 보여 주고, 사용자가 결정한다.
// 게시물 주소는 선택(작업 번호·게시일로 기록). 게시 완료 뒤에도 게시일·주소를 고치거나 ‘미게시’로 되돌릴 수 있다.
import { api } from '../api.js';
import { h, modal, toast, confirmDialog } from '../ui.js';
import { folderMoveSection } from './publish_folder.js';

const today = () => {
  const d = new Date();
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
};

function warnList(warnings) {
  const warn = warnings.filter(w => w.level === 'warn');
  const info = warnings.filter(w => w.level !== 'warn');
  return h('div', { class: 'stack tight' },
    warn.length ? h('div', { class: 'callout warn' },
      h('strong', {}, `확인할 내용 ${warn.length}건`),
      h('ul', { class: 'pub-warns' }, warn.map(w => h('li', {}, w.text))),
      h('div', { class: 'small muted' }, '문제가 없다고 판단하면 그대로 게시 완료할 수 있습니다. 검수 결과는 바뀌지 않고 기록만 남습니다.'))
      : h('div', { class: 'callout' }, '자동 검수에서 확인할 내용이 없습니다.'),
    info.map(w => h('div', { class: 'small muted' }, w.text)));
}

/** 게시 완료로 표시(또는 게시 정보 고치기). 완료되면 바뀐 작업 요약을, 취소하면 null을 돌려준다. */
export async function openPublishDialog(jobId) {
  let chk;
  try { chk = await api.get(`/api/jobs/${jobId}/publish-check`); } catch (e) { toast(e.message, 'error'); return null; }
  const already = chk.publish_status === '게시완료';
  // v0.7.1(BUG-01): 기본 게시일 = 저장된 게시일(사용자가 정한 날짜 우선) → 연결된 게시물 중 가장 이른 날 → 오늘
  const date = h('input', { class: 'field', type: 'date', value: (chk.published_at || chk.post_published_at || '').slice(0, 10) || today(), style: { width: 'auto' } });
  const url = h('input', { class: 'field', type: 'url', value: chk.post_url || '', placeholder: 'https://blog.naver.com/… (선택)' });
  let resolve = 'manuscript';
  const mm = chk.mismatches || [];
  const musicBox = mm.length && !already ? h('fieldset', { class: 'pub-choice' },
    h('legend', {}, '추천곡 기록'),
    h('label', { class: 'check' }, h('input', { type: 'radio', name: 'pub-music', checked: true, onchange: () => { resolve = 'manuscript'; } }),
      '실제 게시한 원고의 곡으로 기록(권장)'),
    h('label', { class: 'check' }, h('input', { type: 'radio', name: 'pub-music', onchange: () => { resolve = 'keep'; } }),
      '지금 기록 그대로 두기(불일치 편의 곡은 게시 완료로 바꾸지 않음)')) : null;
  // v0.7.1(BUG-02) 여러 편 글: 편마다 ‘게시함’을 직접 확인(게시물 연결된 편은 자동 확인). 폴더 옮기기 조건일 뿐 게시 완료 표시와는 독립.
  const need = chk.parts_need || [];
  const linked = new Set(chk.parts_linked || []);
  const partCbs = new Map();
  const partsBox = need.length > 1 ? h('fieldset', { class: 'pub-choice' },
    h('legend', {}, '게시한 편'),
    h('div', { class: 'row', style: { gap: '14px', flexWrap: 'wrap' } }, need.map(n => {
      const cb = h('input', { type: 'checkbox', checked: linked.has(n) || (chk.parts_posted || []).includes(n), disabled: linked.has(n),
        onchange: () => folder?.refresh({ date: date.value, parts: postedParts() }) });
      partCbs.set(n, cb);
      return h('label', { class: 'check' }, cb, `${n}편`, linked.has(n) ? h('span', { class: 'small faint' }, ' (게시물 연결됨)') : null);
    }),
    h('button', { class: 'btn ghost sm', type: 'button', onclick: () => { partCbs.forEach(cb => { cb.checked = true; }); folder?.refresh({ date: date.value, parts: postedParts() }); } }, '모든 편 게시함')),
    h('div', { class: 'small faint' }, '실제로 블로그에 올린 편만 체크하세요. 모든 편이 확인되어야 게시 완료 폴더로 옮길 수 있습니다(게시물 주소는 없어도 됨).')) : null;
  function postedParts() { return [...partCbs].filter(([, cb]) => cb.checked).map(([n]) => n); }
  const folder = await folderMoveSection(jobId, { date: date.value, parts: partsBox ? postedParts() : undefined, defaultOn: !already });
  if (folder) date.addEventListener('change', () => folder.refresh({ date: date.value }));  // 옮길 위치 이름(YYMMDD)이 게시일을 따른다(선택은 유지)
  const hasWarn = chk.warnings.some(w => w.level === 'warn');
  const body = h('div', { class: 'stack' },
    h('p', { style: { margin: 0 } }, already
      ? `‘${chk.title}’ 게시 정보를 고칩니다. 게시 완료 상태는 그대로입니다.`
      : `‘${chk.title}’을 네이버 블로그에 직접 게시했나요? 게시 완료로 표시하면 이 작업에 쓴 추천곡이 ‘게시 완료’로 기록됩니다(자동 게시 없음).`),
    already ? null : warnList(chk.warnings),
    musicBox,
    already && chk.warnings.some(w => w.code === 'date_conflict')  // v0.7.1(BUG-01) 직접 정한 게시일과 게시물 날짜가 다를 때 알림
      ? h('div', { class: 'callout small' }, chk.warnings.find(w => w.code === 'date_conflict').text) : null,
    h('div', { class: 'row', style: { gap: '16px', alignItems: 'flex-end', flexWrap: 'wrap' } },
      h('label', { class: 'stack tight' }, h('span', { class: 'muted small' }, '게시일'), date),
      h('label', { class: 'stack tight grow' }, h('span', { class: 'muted small' }, '게시물 주소(선택)'), url)),
    partsBox,
    folder?.el || null);
  const actions = already
    ? [{ label: '미게시로 되돌리기', value: 'undo', kind: 'ghost' }, { label: '취소', value: false }, { label: '저장', value: 'save', kind: 'primary' }]
    : [{ label: '취소', value: false }, { label: hasWarn ? '그래도 게시 완료' : '게시 완료로 표시', value: 'publish', kind: 'primary' }];
  const act = await modal(already ? '게시 정보' : '게시 완료로 표시', body, actions);
  if (!act) return null;
  try {
    if (act === 'undo') {
      const ok = await confirmDialog('미게시로 되돌리기', '게시 완료 표시를 취소할까요? 이 작업으로 ‘게시 완료’가 된 추천곡 기록도 ‘원고 제작 완료’로 돌아갑니다(게시물에서 직접 확인한 곡 기록은 그대로). 옮긴 폴더는 그대로 둡니다.', '되돌리기');
      if (!ok) return null;
      const r = await api.patch(`/api/jobs/${jobId}`, { publish_status: '미게시' });
      toast('미게시로 되돌렸습니다.', 'ok');
      return r;
    }
    const v = url.value.trim();
    const payload = { publish_status: '게시완료', published_at: date.value, confirm: true, music_resolve: resolve };
    if (partsBox) payload.parts_posted = postedParts();
    if (v) payload.post_url = v;
    else if (already && chk.post_url) { payload.post_url = ''; payload.clear_post_url = true; }
    const r = await api.patch(`/api/jobs/${jobId}`, payload);
    toast(already ? '게시 정보를 저장했습니다.' : '게시 완료로 표시했습니다.', 'ok');
    if (folder?.run) await folder.run();  // 게시 정보 수정 때도(여러 편을 나중에 모두 올린 뒤 옮기기·다시 시도)
    return r;
  } catch (e) { toast(e.message, 'error', 7000); return null; }
}
