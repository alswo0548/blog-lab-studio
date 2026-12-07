// v0.7.0(BL-07) 게시 완료 확인 창의 ‘게시 완료 폴더로 옮기기’ 칸.
// - 옮길 대상(업로드 예정 폴더)과 옮길 위치(게시 완료 폴더 \ 카테고리 \ YYMMDD_이름)를 그대로 보여 준다.
// - 건너뛰기 가능(게시 완료 표시와 폴더 옮기기는 서로 독립). 여러 편 글은 모든 편 게시가 확인된 뒤에만 옮길 수 있다.
// - 실제 옮기기는 게시 완료 저장 뒤 /api/folders/move(같은 드라이브 이름 바꾸기 · 덮어쓰기 없음 · 전후 기록)로만.
// v0.7.1(BUG-10)
// - 게시일·편 확인을 바꿔 계획을 다시 받아도 사용자가 끈(또는 켠) 선택은 그대로 둔다.
// - 옮기기 직전 계획을 승인한 계획과 비교: 폴더 안 파일이 바뀌었거나 옮길 위치가 달라졌으면 다시 확인받는다
//   (게시 완료 저장에 따른 게시 상태·게시물 연결 변화만으로는 다시 묻지 않음).
// - 결과는 실제 파일 위치 기준으로 알리고, 원래 위치에 그대로 남은 항목은 다시 시도할 수 있다.
import { api } from '../api.js';
import { h, put, toast, fmtSize, modal } from '../ui.js';

const WHERE = {
  src: '파일은 원래 위치(업로드 예정 폴더)에 그대로 있습니다.',
  dst: '파일은 옮길 위치(게시 완료 폴더)에 있습니다.',
  both: '원래 위치와 옮길 위치에 모두 폴더가 있습니다 — 앱은 합치거나 지우지 않습니다. 직접 확인하세요.',
  none: '두 위치 모두에서 폴더를 찾지 못했습니다 — 블로그 폴더 화면의 변경 기록을 확인하세요.',
};

function planUrl(jobId, opt = {}) {
  const q = new URLSearchParams();
  if (opt.date) q.set('date', opt.date);
  if (opt.parts) q.set('parts', opt.parts.join(','));
  const s = q.toString();
  return `/api/jobs/${jobId}/folder-plan${s ? `?${s}` : ''}`;
}

/** 작업에 연결된 업로드 예정 폴더가 없으면 null. 있으면 { el, refresh({date, parts}), run() } */
export async function folderMoveSection(jobId, opt = {}) {
  let plan;
  let cur = { date: opt.date, parts: opt.parts };
  try { plan = await api.get(planUrl(jobId, cur)); }
  catch { return null; }
  if (!plan.items?.length && !plan.moved?.length) return null;
  const box = h('fieldset', { class: 'pub-choice pub-folder' });
  const userOn = new Set();   // 사용자가 직접 켠 폴더(src)
  const userOff = new Set();  // 사용자가 직접 끈 폴더 — 계획을 다시 받아도 유지
  const shown = new Map();    // src → 확인 창에 마지막으로 보여 준 계획(승인 기준)

  const defaultOn = opt.defaultOn !== false;  // 게시 정보 수정(이미 게시 완료) 창에서는 기본 선택하지 않음 — 사용자가 켤 때만
  const isOn = (it) => it.ok && (userOn.has(it.src) || (!userOff.has(it.src) && defaultOn && plan.all_posted !== false));

  function paint() {
    shown.clear();
    const multi = plan.parts > 1;
    const rows = plan.items.map(it => {
      shown.set(it.src, it);
      const cb = h('input', { type: 'checkbox', disabled: !it.ok, checked: isOn(it),
        onchange: (e) => {
          if (e.target.checked) { userOn.add(it.src); userOff.delete(it.src); } else { userOff.add(it.src); userOn.delete(it.src); }
        } });
      return h('div', { class: 'pf-item' },
        h('label', { class: 'check' }, cb, h('strong', {}, it.name),
          it.files != null ? h('span', { class: 'small faint' }, ` · 파일 ${it.files}개 · ${fmtSize(it.bytes)}`) : null),
        h('div', { class: 'small' }, h('span', { class: 'muted' }, '지금 위치 '), h('span', { class: 'mono-path' }, it.src)),
        it.dst ? h('div', { class: 'small' }, h('span', { class: 'muted' }, '옮길 위치 '), h('span', { class: 'mono-path' }, it.dst)) : null,
        it.reasons?.length ? h('ul', { class: 'pub-warns small' }, it.reasons.map(x => h('li', {}, x))) : null,
        it.warnings?.length ? h('div', { class: 'small muted' }, it.warnings.join(' ')) : null);
    });
    put(box,
      h('legend', {}, '게시 완료 폴더로 옮기기(선택)'),
      plan.enabled ? null : h('div', { class: 'small muted' }, plan.message || '업로드 예정·게시 완료 폴더를 모두 찾아야 옮길 수 있습니다(설정 확인).'),
      multi && !plan.all_posted ? h('div', { class: 'callout warn small' },
        `${plan.parts}편 글입니다. ${(plan.parts_unconfirmed || []).map(x => `${x}편`).join(', ')} 게시가 확인되지 않아 옮길 수 없습니다. `
        + '위의 ‘게시한 편’에서 실제로 올린 편을 확인하면 옮길 수 있습니다(게시물 주소는 없어도 됨).') : null,
      rows,
      plan.moved?.length ? h('div', { class: 'small muted' }, `이미 게시 완료 폴더에 있는 연결 폴더 ${plan.moved.length}개(다시 옮기지 않음)`) : null,
      h('div', { class: 'small faint' }, '선택을 끄면 폴더는 그대로 두고 게시 정보만 저장합니다. 옮긴 뒤에도 블로그 폴더 화면의 변경 기록에서 되돌릴 수 있습니다.'));
  }
  paint();

  // 승인한 계획(seen)과 지금 계획(fresh)을 비교해 옮길 항목을 정한다. 바뀐 항목은 다시 확인받는다.
  async function decide(pairs) {
    const ready = [];
    const changed = [];
    const blocked = [];
    for (const { seen, fresh: f } of pairs) {
      if (!f || !f.ok) { blocked.push({ seen, why: f?.reasons?.join(' ') || '지금은 옮길 수 없는 상태입니다.' }); continue; }
      const dstChanged = f.dst !== seen.dst;
      const filesChanged = !!seen.files_sig && f.files_sig !== seen.files_sig;
      if (dstChanged || filesChanged) { changed.push({ seen, f, dstChanged, filesChanged }); continue; }
      ready.push({ src: f.src, dst: f.dst, sig: f.sig, files_sig: seen.files_sig });  // 상태·연결 변화만 → 지금 계획으로(파일은 승인한 그대로)
    }
    if (changed.length) {
      const ok = await modal('승인한 뒤 바뀐 폴더가 있습니다', h('div', { class: 'stack' },
        h('p', { style: { margin: 0 } }, '아래 폴더는 확인 창에서 본 내용과 달라졌습니다. 바뀐 내용을 보고 다시 승인해야 옮깁니다.'),
        changed.map(c => h('div', { class: 'pf-item' }, h('strong', {}, c.seen.name),
          c.filesChanged ? h('div', { class: 'small' }, `폴더 안 파일이 바뀌었습니다(승인할 때 ${c.seen.files}개 → 지금 ${c.f.files}개, 크기·수정 시각 포함 비교).`) : null,
          c.dstChanged ? h('div', { class: 'small' }, h('span', { class: 'muted' }, '옮길 위치 '), h('span', { class: 'mono-path' }, `${c.seen.dst} → ${c.f.dst}`)) : null))),
      [{ label: '옮기지 않기', value: false }, { label: '바뀐 내용으로 옮기기', value: true, kind: 'primary' }]);
      if (ok) changed.forEach(c => ready.push({ src: c.f.src, dst: c.f.dst, sig: c.f.sig, files_sig: c.f.files_sig }));
      else toast(`바뀐 폴더 ${changed.length}개는 옮기지 않았습니다(원래 위치 그대로).`, 'warn', 8000);
    }
    if (blocked.length) toast(`옮기지 않은 폴더: ${blocked.map(b => `${b.seen.name}(${b.why})`).join(', ')}`, 'warn', 12000);
    return ready;
  }

  async function moveItems(items) {
    if (!items.length) return;
    let r;
    try { r = await api.post('/api/folders/move', { confirm: true, items }); }
    catch (e) { toast(`폴더를 옮기지 못했습니다: ${e.message} — 아무것도 옮기지 않았습니다(원래 위치 그대로).`, 'error', 10000); return; }
    if (r.done) toast(`게시 완료 폴더로 ${r.done}개 옮겼습니다.`, 'ok');
    const bad = r.results.filter(x => x.state !== 'done');
    if (!bad.length) return;
    const retry = bad.filter(x => x.location === 'src' && x.state !== 'needs_recovery');
    const act = await modal('옮기지 못한 폴더', h('div', { class: 'stack' },
      bad.map(x => h('div', { class: 'pf-item' },
        h('strong', {}, x.state === 'needs_recovery' ? '복구 필요' : (x.state === 'skipped' ? '건너뜀' : '실패')),
        h('div', { class: 'small mono-path' }, x.src),
        h('div', { class: 'small' }, x.message),
        h('div', { class: 'small muted' }, WHERE[x.location] || ''))),
      retry.length ? h('p', { class: 'small muted', style: { margin: 0 } }, '원래 위치에 그대로 있는 폴더는 지금 상태로 계획을 다시 만들어 다시 시도할 수 있습니다(덮어쓰기·삭제 없음).') : null),
    retry.length ? [{ label: '닫기', value: false }, { label: `다시 시도(${retry.length}개)`, value: true, kind: 'primary' }] : [{ label: '닫기', value: false, kind: 'primary' }]);
    if (act && retry.length) await retryMove(retry.map(x => x.src));
  }

  async function retryMove(srcs) {
    let fresh;
    try { fresh = await api.get(planUrl(jobId)); } catch (e) { toast(`계획을 다시 만들지 못했습니다: ${e.message}`, 'error', 9000); return; }
    // 다시 시도는 지금 계획을 새로 보여 주고 승인받는다(이전 승인 그대로 쓰지 않음)
    const items = fresh.items.filter(x => srcs.includes(x.src));
    const ok = items.filter(x => x.ok);
    if (!ok.length) { toast(`지금은 옮길 수 없습니다: ${items.map(x => (x.reasons || []).join(' ')).join(' / ') || '계획을 찾지 못함'}`, 'warn', 10000); return; }
    const go = await modal('다시 시도', h('div', { class: 'stack' }, ok.map(x => h('div', { class: 'pf-item' }, h('strong', {}, x.name),
      h('div', { class: 'small' }, h('span', { class: 'muted' }, '지금 위치 '), h('span', { class: 'mono-path' }, x.src)),
      h('div', { class: 'small' }, h('span', { class: 'muted' }, '옮길 위치 '), h('span', { class: 'mono-path' }, x.dst)),
      h('div', { class: 'small faint' }, `파일 ${x.files}개 · ${fmtSize(x.bytes)}`)))),
    [{ label: '취소', value: false }, { label: '옮기기', value: true, kind: 'primary' }]);
    if (go) await moveItems(ok.map(x => ({ src: x.src, dst: x.dst, sig: x.sig, files_sig: x.files_sig })));
  }

  return {
    el: box,
    async refresh(o = {}) {
      cur = { ...cur, ...o };
      try { plan = await api.get(planUrl(jobId, cur)); paint(); } catch { /* 이전 계획 유지 */ }
    },
    async run() {
      const chosen = plan.items.filter(isOn).map(it => shown.get(it.src) || it);
      if (!chosen.length) return;
      // 게시 정보 저장 뒤의 계획을 다시 받아 승인한 계획과 비교(옮길 위치·폴더 안 파일)
      let fresh;
      try { fresh = await api.get(planUrl(jobId)); } catch (e) { toast(`폴더를 옮기지 못했습니다: ${e.message} — 원래 위치 그대로입니다.`, 'error', 9000); return; }
      const items = await decide(chosen.map(seen => ({ seen, fresh: fresh.items.find(x => x.src === seen.src) })));
      await moveItems(items);
    },
  };
}
