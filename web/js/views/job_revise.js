import { api } from '../api.js';
import { h, toast, copyText, modal, fmtDate, confirmDialog, put } from '../ui.js';
import { THUMB_PRESETS } from './revision.js';
import { modelPicker, startCodex, confirmRun, fmtSec } from './codex_panel.js';

// v0.6.0 프로그램 내부 수정 요청:
// 대상 고르기 → 요청 쓰기 → 참고 파일 → 모델·추론 강도 확인 → 실행 → 진행 상태 → 수정 전·후 비교 → 승인한 항목만 반영 → 되돌리기
// 결과는 바로 반영하지 않는다. 고르지 않은 원고·이미지·회차는 서버가 바꾸지 않는다.

const REV_STATE = {
  waiting: ['실행 대기', ''], running: ['실행 중', 'info'], review: ['비교·승인 대기', 'warn'], partial: ['일부 결과', 'warn'],
  done: ['끝남', 'ok'], failed: ['결과 없음', 'err'], cancelled: ['취소함', ''],
};
const ITEM_STATE = {
  pending: ['결과 기다림', ''], ready: ['수정 후보', 'warn'], missing: ['결과 없음', 'err'], invalid: ['형식 오류', 'err'],
  applied: ['반영함', 'ok'], rejected: ['버림', ''], restored: ['되돌림', ''],
};
const TEXT_PRESETS = ['더 짧고 읽기 쉽게', '맞춤법·띄어쓰기만 고치기', '말투를 기존 예시 원고와 같게', '사실 내용은 그대로 두고 문장만 다듬기'];
const ACTIVE = ['preparing', 'running', 'validating', 'importing'];
const chip = (pair, extra = '') => h('span', { class: `chip ${pair[1]}` }, pair[0] + extra);

// 이전 화면(원고 탭 등)에서 넘긴 선택: { part, selection }
export function mountRevise(body, ctx, { job, part, preset = null, reload }) {
  let cat = null;
  let st = null;
  let picker = null;
  let revs = [];
  let timer = null;
  let lastRunState = null;
  const sel = new Set();          // 고른 대상 id: m1, p1-3, t1, i42
  const refs = [];                // 참고 파일(File)
  let mode = job.mode === 'work' ? 'work' : 'codex';
  const openParts = new Set([part]);

  const pickBox = h('div', { class: 'stack' });
  const selSum = h('div', { class: 'rv-sum small' });
  const req = h('textarea', { class: 'field', rows: 4, placeholder: '예: 두 번째 문단을 절반 길이로 / 썸네일 타이틀 위치만 확정 예시처럼 / 이 이미지의 밝기만 조금 밝게' });
  const presetBox = h('div', { class: 'row', style: { flexWrap: 'wrap', gap: '6px' } });
  const refList = h('div', { class: 'row', style: { flexWrap: 'wrap', gap: '6px' } });
  const fileIn = h('input', { type: 'file', multiple: true, class: 'hidden', onchange: (e) => { for (const f of e.target.files) refs.push(f); e.target.value = ''; paintRefs(); } });
  const modeBox = h('div', { class: 'row' });
  const pickerBox = h('div');
  const goBox = h('div', { class: 'row', style: { flexWrap: 'wrap' } });
  const listBox = h('div', { class: 'stack' });

  const wrap = h('div', { class: 'rv' },
    h('section', { class: 'panel stack' },
      h('div', { class: 'panel-title', style: { marginBottom: 0 } }, h('h3', {}, '새 수정 요청'),
        h('span', { class: 'small muted' }, '고른 대상만 고칩니다. 결과는 비교한 뒤 승인한 항목만 반영됩니다.')),
      h('div', { class: 'rv-step' }, h('div', { class: 'rv-n' }, '1'), h('div', { class: 'grow stack tight' }, h('strong', {}, '수정할 대상'), pickBox, selSum)),
      h('div', { class: 'rv-step' }, h('div', { class: 'rv-n' }, '2'), h('div', { class: 'grow stack tight' }, h('strong', {}, '수정 요청'), req, presetBox)),
      h('div', { class: 'rv-step' }, h('div', { class: 'rv-n' }, '3'), h('div', { class: 'grow stack tight' },
        h('div', { class: 'row' }, h('strong', {}, '참고 파일'), h('span', { class: 'small muted' }, '선택 · 최대 10개 · 파일당 20MB · 이미지·txt·md·pdf·csv·xlsx'),
          h('button', { class: 'btn ghost sm', onclick: () => fileIn.click() }, '파일 추가'), fileIn),
        refList)),
      h('div', { class: 'rv-step' }, h('div', { class: 'rv-n' }, '4'), h('div', { class: 'grow stack tight' }, h('strong', {}, '실행 방식'), modeBox, pickerBox, goBox)))
    ,
    h('section', { class: 'stack' }, h('h3', { style: { margin: '8px 0 0' } }, '수정 요청 기록'), listBox));
  body.append(wrap);

  // ───── 1. 대상
  function paintPick() {
    if (!cat) { put(pickBox, h('p', { class: 'small muted' }, '불러오는 중…')); return; }
    const parts = [...new Set([...cat.manuscripts.map(m => m.part), ...cat.thumbnails.map(t => t.part)])].sort((a, b) => a - b);
    if (!parts.length && !cat.images.length) { put(pickBox, h('div', { class: 'callout small' }, '고칠 결과물이 아직 없습니다. 원고·썸네일을 먼저 만들거나 가져오세요.')); return; }
    const cb = (id, label, extra = {}) => h('label', { class: `check rv-cb ${sel.has(id) ? 'on' : ''}`, ...extra },
      h('input', { type: 'checkbox', checked: sel.has(id), onchange: (e) => toggle(id, e.target.checked) }), label);
    const groups = parts.map(p => {
      const ms = cat.manuscripts.find(m => m.part === p);
      const paras = cat.paragraphs[p] || cat.paragraphs[String(p)] || [];
      const th = cat.thumbnails.find(t => t.part === p);
      const imgs = cat.images.filter(i => i.part === p);
      const nSel = [...sel].filter(id => id === `m${p}` || id === `t${p}` || id.startsWith(`p${p}-`) || imgs.some(i => id === `i${i.id}`)).length;
      const d = h('details', { class: 'rv-part', open: openParts.has(p) },
        h('summary', {}, h('strong', {}, `${p}편`), ms ? h('span', { class: 'small muted' }, ms.title || '(제목 없음)') : h('span', { class: 'small muted' }, '원고 없음'),
          nSel ? h('span', { class: 'chip ok' }, `${nSel}개 선택`) : null),
        h('div', { class: 'stack tight', style: { paddingTop: '8px' } },
          ms ? cb(`m${p}`, h('span', {}, h('b', {}, '원고 전체'), h('span', { class: 'small muted' }, ` · v${ms.version} · ${ms.chars.toLocaleString()}자`))) : null,
          paras.length ? h('div', { class: 'rv-paras' }, paras.map(x => {
            const id = `p${p}-${x.idx}`;
            return cb(id, h('span', { class: 'rv-para' }, h('span', { class: 'rv-idx' }, `${x.idx}`), x.preview + (x.text.length > 90 ? '…' : '')),
              { title: x.text.slice(0, 600), class: `check rv-cb rv-pcb ${sel.has(id) ? 'on' : ''} ${sel.has(`m${p}`) ? 'dim' : ''}` });
          })) : null,
          h('div', { class: 'rv-tiles' },
            th ? tile(`t${p}`, th.exists ? `/api/thumbnails/${th.id}/file` : null, `${p}편 썸네일`) : tile(`t${p}`, null, `${p}편 썸네일 (새로 제작)`),
            ...imgs.map(i => i.kind === 'gif' ? h('div', { class: 'rv-tile off', title: 'GIF는 이 기능으로 수정하지 않습니다(GIF 화면 사용)' },
              h('img', { src: `/api/result-files/${i.id}/file`, alt: '', loading: 'lazy' }), h('div', { class: 'cap' }, i.name, ' · GIF 제외'))
              : tile(`i${i.id}`, i.exists ? `/api/result-files/${i.id}/file` : null, i.name, !i.exists)))));
      d.addEventListener('toggle', () => { d.open ? openParts.add(p) : openParts.delete(p); });
      return d;
    });
    // 편과 상관없는 이미지(편 번호 없음)
    const loose = cat.images.filter(i => !parts.includes(i.part));
    put(pickBox,
      h('div', { class: 'row', style: { flexWrap: 'wrap', gap: '6px' } },
        h('span', { class: 'small muted' }, '빠른 선택:'),
        cat.manuscripts.length > 1 ? h('button', { class: 'btn ghost sm', onclick: () => { cat.manuscripts.forEach(m => { dropParas(m.part); sel.add(`m${m.part}`); }); repaint(); } }, '원고 전체 (모든 편)') : null,
        parts.length > 1 ? h('button', { class: 'btn ghost sm', onclick: () => { parts.forEach(p => sel.add(`t${p}`)); repaint(); } }, '썸네일 전체') : null,
        sel.size ? h('button', { class: 'btn ghost sm', onclick: () => { sel.clear(); repaint(); } }, '선택 비우기') : null),
      ...groups,
      loose.length ? h('div', { class: 'rv-tiles' }, loose.map(i => tile(`i${i.id}`, `/api/result-files/${i.id}/file`, i.name, !i.exists))) : null);
  }
  function tile(id, src, cap, broken = false) {
    return h('label', { class: `rv-tile ${sel.has(id) ? 'on' : ''} ${broken ? 'off' : ''}`, title: cap },
      h('input', { type: 'checkbox', checked: sel.has(id), disabled: broken, onchange: (e) => toggle(id, e.target.checked) }),
      src ? h('img', { src, alt: '', loading: 'lazy' }) : h('div', { class: 'rv-noimg' }, broken ? '파일 없음' : '아직 없음'),
      h('div', { class: 'cap' }, cap));
  }
  function dropParas(p) { [...sel].filter(x => x.startsWith(`p${p}-`)).forEach(x => sel.delete(x)); }
  function toggle(id, on) {
    if (on) {
      sel.add(id);
      const m = id.match(/^m(\d+)$/);  // 같은 편의 원고 전체와 문단은 함께 고를 수 없음 → 원고 전체가 우선
      if (m) dropParas(m[1]);
      const pm = id.match(/^p(\d+)-/);
      if (pm && sel.has(`m${pm[1]}`)) { sel.delete(`m${pm[1]}`); toast(`${pm[1]}편 ‘원고 전체’ 선택을 풀고 문단만 고릅니다.`); }
    } else sel.delete(id);
    repaint();
  }
  function targets() {
    return [...sel].map(id => {
      let m;
      if ((m = id.match(/^m(\d+)$/))) return { type: 'manuscript', part: +m[1] };
      if ((m = id.match(/^p(\d+)-(\d+)$/))) return { type: 'paragraph', part: +m[1], idx: +m[2] };
      if ((m = id.match(/^t(\d+)$/))) return { type: 'thumbnail', part: +m[1] };
      if ((m = id.match(/^i(\d+)$/))) return { type: 'image', id: +m[1] };
      return null;
    }).filter(Boolean);
  }
  function summary() {
    const n = { m: 0, p: 0, t: 0, i: 0 };
    sel.forEach(id => { n[id[0]]++; });
    return [n.m && `원고 ${n.m}`, n.p && `문단 ${n.p}`, n.t && `썸네일 ${n.t}`, n.i && `이미지 ${n.i}`].filter(Boolean).join(' · ');
  }
  function repaint() { paintPick(); paintSum(); paintPresets(); paintGo(); }
  function paintSum() {
    put(selSum, sel.size ? [h('span', { class: 'chip ok' }, `대상 ${sel.size}개`), ' ', summary(), h('span', { class: 'muted' }, ' — 이 밖의 원고·사진·썸네일은 바뀌지 않습니다.')]
      : h('span', { class: 'muted' }, '아직 고른 대상이 없습니다. 여러 편·여러 종류를 함께 고를 수 있습니다.'));
  }

  // ───── 2. 요청
  function paintPresets() {
    const img = [...sel].some(id => /^[ti]/.test(id));
    const txt = [...sel].some(id => /^[mp]/.test(id));
    const add = (t) => { req.value = (req.value.trim() ? req.value.trim() + '\n' : '') + t; req.focus(); };
    put(presetBox,
      txt ? [h('span', { class: 'small muted' }, '원고:'), ...TEXT_PRESETS.map(t => h('button', { class: 'btn ghost sm', onclick: () => add(t) }, t))] : null,
      img ? [h('span', { class: 'small muted', style: { marginLeft: txt ? '8px' : 0 } }, '썸네일:'), ...THUMB_PRESETS.map(t => h('button', { class: 'btn ghost sm', onclick: () => add(t) }, t))] : null);
  }

  // ───── 3. 참고 파일
  function paintRefs() {
    if (refs.length > 10) { refs.length = 10; toast('참고 파일은 10개까지입니다.', 'warn'); }
    put(refList, refs.length ? refs.map((f, i) => h('span', { class: 'chip rv-ref' }, `${f.name} · ${(f.size / 1024 / 1024).toFixed(1)}MB`,
      h('button', { class: 'rv-x', 'aria-label': `${f.name} 빼기`, onclick: () => { refs.splice(i, 1); paintRefs(); } }, '×')))
      : h('span', { class: 'small muted' }, '없음 — 바꿀 사진·예시 이미지·메모가 있으면 추가하세요.'));
  }

  // ───── 4. 실행 방식
  function paintMode() {
    const opt = (k, l, d) => h('label', { class: `rv-mode ${mode === k ? 'on' : ''}` },
      h('input', { type: 'radio', name: 'rv-mode', checked: mode === k, onchange: () => { mode = k; paintMode(); paintGo(); } }),
      h('span', {}, h('b', {}, l), h('span', { class: 'small muted' }, d)));
    put(modeBox,
      opt('codex', 'Codex로 실행', ' · 앱이 실행하고 결과를 모아 둡니다 (ChatGPT 구독 사용량)'),
      opt('work', 'ChatGPT Work', ' · 지시문만 만들고 직접 실행 (대체 방식)'));
    if (mode === 'codex') {
      if (!st) put(pickerBox, h('p', { class: 'small muted' }, 'Codex 상태 확인 중…'));
      else {
        const s = st.settings || {};
        const prev = picker && picker.ready() ? picker.value() : null;
        picker = prev ? modelPicker(st, { model: prev.model || '', effort: prev.effort || '', revision: true, explicit: true })
          : modelPicker(st, { model: s.codex_model || undefined, effort: s.codex_revision_effort || 'low', revision: true });
        put(pickerBox, picker.el, !st.ready ? h('div', { class: 'callout warn small' }, st.auth?.detail || 'Codex를 실행할 수 없습니다. ChatGPT Work 방식을 쓰세요.') : null);
      }
    } else put(pickerBox, h('p', { class: 'small muted', style: { margin: 0 } }, '수정 지시문과 현재 결과물·참고 파일을 회차 폴더에 묶습니다. Work에서 실행한 뒤 아래 기록의 ‘결과 확인’을 누르면 비교 화면이 열립니다.'));
  }
  function busyRun() { return lastRunState && ACTIVE.includes(lastRunState); }
  function paintGo() {
    const ok = sel.size && req.value.trim();
    const label = mode === 'codex' ? '수정 실행' : 'Work 지시문 만들기';
    put(goBox,
      h('button', { class: 'btn primary', disabled: !sel.size || busyRun() || (mode === 'codex' && st && !st.ready), onclick: submit }, label),
      h('span', { class: 'small muted grow' }, !sel.size ? '대상을 먼저 고르세요.' : !ok ? '요청 내용을 적어주세요.'
        : busyRun() ? 'AI 작업이 실행 중입니다. 끝난 뒤 새 요청을 만들 수 있습니다.'
          : mode === 'codex' ? '누르면 확인 창이 먼저 뜹니다. 취소하면 AI를 호출하지 않습니다.' : 'AI를 호출하지 않습니다.'));
  }
  req.addEventListener('input', () => paintGo());

  async function submit() {
    if (!sel.size) { toast('수정할 대상을 고르세요.', 'warn'); return; }
    if (!req.value.trim()) { toast('수정 요청 내용을 적어주세요.', 'warn'); req.focus(); return; }
    const big = refs.find(f => f.size > 20 * 1024 * 1024);
    if (big) { toast(`${big.name}: 20MB를 넘는 파일은 첨부할 수 없습니다.`, 'warn'); return; }
    let choice = null;
    if (mode === 'codex') {
      if (!st?.ready) { toast('Codex를 실행할 수 없습니다. ChatGPT Work 방식을 쓰세요.', 'warn'); return; }
      if (!await confirmRun(ctx, st, picker, { kind: 'revise', summary: `${summary()} (고른 대상만)`, scope: [...sel].every(id => /^[ti]/.test(id)) ? 'thumbnail' : 'revise' })) {
        toast('취소했습니다. AI를 호출하지 않았습니다.'); return;
      }
      choice = picker.value();  // 확인 창에 보인 선택 그대로
    }
    const fd = new FormData();
    fd.append('payload', JSON.stringify({ targets: targets(), request: req.value.trim(), mode }));
    refs.forEach(f => fd.append('files', f, f.name));
    let r;
    try { r = await api.form(`/api/jobs/${job.id}/revisions`, fd); } catch (e) { toast(e.message, 'error', 8000); return; }
    sel.clear(); refs.length = 0; req.value = '';
    await reload();
    if (mode === 'codex') {
      try { await startCodex(job.id, { which: 'current', ...choice }); toast(`수정 요청 #${r.id}을 Codex로 시작했습니다.`, 'ok'); }
      catch (e) { toast(`수정 요청은 만들었지만 실행하지 못했습니다: ${e.message}`, 'error', 9000); }
    } else toast(`수정 요청 #${r.id} 지시문을 만들었습니다. 아래에서 복사해 Work에 붙여 넣으세요.`, 'ok', 6000);
    repaint(); paintRefs();
    await loadList();
  }

  // ───── 기록·진행·비교
  async function loadList() {
    try { revs = await api.get(`/api/jobs/${job.id}/revisions`); } catch (e) { put(listBox, h('p', { class: 'small' }, e.message)); return; }
    paintList();
    schedule();
  }
  function schedule() {
    clearTimeout(timer);
    if (!wrap.isConnected) return;
    if (revs.some(r => r.state === 'running' || (r.state === 'waiting' && r.mode === 'codex')) || busyRun()) timer = setTimeout(pollRun, 2500);
  }
  async function pollRun() {
    if (!wrap.isConnected) return;
    let run;
    try { run = (await api.get(`/api/jobs/${job.id}/codex`)).run || {}; } catch { schedule(); return; }
    const was = lastRunState;
    lastRunState = run.state;
    const live = listBox.querySelector('[data-live]');
    if (live) paintLive(live, run);
    if (was && ACTIVE.includes(was) && !ACTIVE.includes(run.state)) { await reload(); await loadList(); paintGo(); return; }
    if (!ACTIVE.includes(was || '') && ACTIVE.includes(run.state)) paintGo();
    schedule();
  }
  function paintLive(box, run) {
    const r = revs.find(x => String(x.id) === box.dataset.live);
    if (!r) return;
    const mine = run.run === r.run;
    const lines = mine ? (run.log || []).slice(-4) : [];
    put(box,
      h('div', { class: 'row' }, mine ? h('span', { class: `chip ${ACTIVE.includes(run.state) ? 'info' : ''}` }, run.label || run.state) : h('span', { class: 'chip' }, '실행 정보 없음'),
        mine && run.elapsed != null ? h('span', { class: 'small muted' }, `경과 ${fmtSec(Math.round(run.elapsed))}`) : null,
        mine && run.model ? h('span', { class: 'small muted' }, `${run.model}${run.effort ? ' · ' + run.effort : ''}`) : null,
        h('span', { class: 'grow' }),
        h('button', { class: 'btn ghost sm', onclick: () => ctx.go('generate') }, '전체 실행 기록'),
        mine && run.state === 'running' ? h('button', { class: 'btn danger sm', onclick: async () => {
          if (!await confirmDialog('Codex 작업 취소', '실행 중인 수정 요청을 취소할까요?\n이미 반영된 내용은 없으며, 만들어진 결과 파일은 지우지 않습니다.', '작업 취소', true)) return;
          try { const c = await api.post(`/api/jobs/${job.id}/codex/cancel`); toast(c.kill_confirmed === false ? '프로세스 종료를 확인하지 못했습니다.' : '작업을 취소했습니다.', c.kill_confirmed === false ? 'error' : 'ok'); }
          catch (e) { toast(e.message, 'error'); }
          pollRun();
        } }, '작업 취소') : null),
      lines.length ? h('div', { class: 'rv-log' }, lines.map(l => h('div', {}, l.msg))) : h('div', { class: 'small muted' }, mine ? '진행률은 Codex가 알려주지 않아 표시하지 않습니다.' : '이 요청의 Codex 실행 정보를 찾지 못했습니다. 실행 화면에서 확인하세요.'));
  }

  function paintList() {
    if (!revs.length) { put(listBox, h('p', { class: 'small muted' }, '아직 수정 요청이 없습니다.')); return; }
    const gs = ctx.job.gen_state || {};
    put(listBox, revs.map(r => card(r, gs)));
    const live = listBox.querySelector('[data-live]');
    if (live) pollRun();
  }

  function card(r, gs) {
    const isCur = gs.kind === 'revise' && gs.revision_id === r.id;
    const ready = r.items.filter(it => it.state === 'ready');
    const pick = new Set();
    const applyBtn = h('button', { class: 'btn primary sm', disabled: true }, '선택한 항목 반영');
    const syncBtn = () => { applyBtn.disabled = !pick.size; applyBtn.textContent = pick.size ? `선택한 ${pick.size}개 반영` : '선택한 항목 반영'; };
    applyBtn.onclick = () => approve(r, [...pick], []);
    const rs = REV_STATE[r.state] || [r.state, ''];
    const head = h('div', { class: 'row between', style: { flexWrap: 'wrap' } },
      h('div', { class: 'row', style: { flexWrap: 'wrap' } }, h('strong', {}, `#${r.id}`), chip(rs),
        h('span', { class: 'small muted' }, `${r.mode === 'codex' ? 'Codex' : 'ChatGPT Work'} · 회차 ${r.run} · ${fmtDate(r.created_at)}`),
        h('span', { class: 'small muted' }, `대상 ${r.items.length}개`)),
      h('div', { class: 'row' },
        ['waiting', 'review', 'partial', 'failed'].includes(r.state) ? h('button', { class: 'btn ghost sm', title: '반영하지 않은 후보를 모두 버립니다(이미 반영한 항목은 그대로).', onclick: () => cancelRev(r) }, '요청 취소') : null,
        ['failed', 'cancelled', 'done'].includes(r.state) ? h('button', { class: 'btn ghost sm', title: '같은 대상·요청으로 새 수정 요청을 채웁니다.', onclick: () => refill(r) }, '같은 내용으로 다시') : null));
    const reqText = h('div', { class: 'rv-req' }, r.request);
    const msg = r.message ? h('div', { class: `callout small ${r.state === 'failed' ? 'err' : r.state === 'done' ? 'ok' : ''}` }, r.message) : null;
    let action = null;
    if (r.state === 'waiting' && r.mode === 'codex') {
      action = isCur && !busyRun() ? h('div', { class: 'row' }, h('button', { class: 'btn sm', disabled: !st?.ready, onclick: () => runPending(r) }, '이 수정 요청 실행'),
        h('span', { class: 'small muted' }, '만들었지만 아직 실행하지 않았습니다.'))
        : h('div', { class: 'small muted' }, isCur ? 'AI 작업이 끝나면 실행할 수 있습니다.' : '그 뒤에 다른 회차가 준비되어 이 요청은 실행할 수 없습니다. ‘요청 취소’ 후 같은 내용으로 다시 만드세요.');
    } else if (r.state === 'waiting' && r.mode === 'work') {
      action = h('div', { class: 'stack tight' },
        h('ol', { class: 'steps-list small' },
          h('li', {}, 'ChatGPT 앱의 Work에서 제작 자료 폴더를 엽니다. ', h('button', { class: 'btn ghost sm', onclick: () => api.post(`/api/jobs/${job.id}/open-folder`, { which: 'work' }).catch(e => toast(e.message, 'error')) }, '폴더 열기')),
          h('li', {}, '아래 지시문을 붙여 넣어 실행합니다.', h('div', { class: 'cmd' }, h('span', {}, r.instruction || ''), h('button', { class: 'btn sm', onclick: () => copyText(r.instruction || '') }, '복사'))),
          h('li', {}, `Work가 회차/${r.run}/결과 에 저장을 마치면 ‘결과 확인’을 누릅니다.`)),
        h('div', { class: 'row' }, h('button', { class: 'btn sm primary', onclick: () => collect(r) }, '결과 확인'),
          h('span', { class: 'small muted' }, '결과를 모아 비교 화면만 만듭니다. 아직 아무것도 반영하지 않습니다.')));
    } else if (r.state === 'running') {
      action = h('div', { class: 'rv-live', 'data-live': String(r.id) }, h('span', { class: 'small muted' }, '진행 상태 확인 중…'));
    }
    const items = h('div', { class: 'rv-items' }, r.items.map(it => itemRow(r, it, pick, syncBtn)));
    const foot = ready.length ? h('div', { class: 'row rv-foot', style: { flexWrap: 'wrap' } },
      h('button', { class: 'btn ghost sm', onclick: () => { ready.forEach(it => pick.add(it.id)); items.querySelectorAll('input[data-pick]').forEach(x => { x.checked = true; }); syncBtn(); } }, '후보 모두 선택'),
      applyBtn,
      h('span', { class: 'small muted grow' }, '고르지 않은 후보는 반영되지 않고 남습니다. 반영하면 새 버전으로 저장되고 이전 버전은 ‘되돌리기’로 복원할 수 있습니다.')) : null;
    return h('article', { class: `panel stack rv-card ${['review', 'partial'].includes(r.state) ? 'hot' : ''}` }, head, reqText, msg, action,
      r.refs?.length ? h('div', { class: 'small muted' }, '참고 파일: ' + r.refs.join(', ')) : null,
      items, foot);
  }

  function itemRow(r, it, pick, syncBtn) {
    const s = ITEM_STATE[it.state] || [it.state, ''];
    const extra = it.state === 'applied' && it.applied?.version ? ` v${it.applied.version}` : '';
    const ctl = it.state === 'ready'
      ? h('label', { class: 'check rv-pick' }, h('input', { type: 'checkbox', 'data-pick': it.id, onchange: (e) => { e.target.checked ? pick.add(it.id) : pick.delete(it.id); syncBtn(); } }), '반영')
      : null;
    const btns = h('div', { class: 'row' },
      it.state === 'ready' ? h('button', { class: 'btn ghost sm', onclick: () => approve(r, [], [it.id]) }, '버리기') : null,
      it.state === 'applied' ? h('button', { class: 'btn sm', onclick: () => restoreItem(r, it) }, '되돌리기') : null);
    let view = null;
    if (['manuscript', 'paragraph'].includes(it.type) && it.diff && !it.diff.same) view = diffView(it);
    else if (['thumbnail', 'image'].includes(it.type) && (it.cand_file || it.base_file)) view = imgCompare(r, it);
    return h('div', { class: `rv-item st-${it.state}` },
      h('div', { class: 'row between', style: { flexWrap: 'wrap' } },
        h('div', { class: 'row' }, ctl, h('span', { class: 'chip' }, it.type_label), h('strong', {}, it.label), chip(s, extra)),
        btns),
      it.message ? h('div', { class: `small ${['missing', 'invalid'].includes(it.state) ? 'rv-bad' : 'muted'}` }, it.message) : null,
      it.state === 'restored' ? h('div', { class: 'small muted' }, '이전 내용으로 되돌렸습니다(새 버전으로 저장 — 기록은 남아 있음).') : null,
      view);
  }

  function diffView(it) {
    const d = it.diff;
    const rows = d.rows.map(x => h('div', { class: `df df-${x.t}` }, h('span', { class: 'df-m' }, { add: '+', del: '−', eq: ' ', skip: '' }[x.t]), x.s || ' '));
    return h('details', { class: 'rv-diff', open: it.state === 'ready' },
      h('summary', { class: 'small' }, `수정 전·후 비교 · 추가 ${d.added}줄 · 삭제 ${d.removed}줄`),
      h('div', { class: 'df-box' }, rows));
  }

  function imgCompare(r, it) {
    const t = encodeURIComponent(r.updated_at || '');
    const url = (w) => `/api/jobs/${job.id}/revisions/${r.id}/file?item=${it.id}&which=${w}&t=${t}`;
    const hasBefore = !!(it.base_file || it.applied?.prev_path);
    const fig = (w, label, ok) => h('figure', { class: 'rv-fig' },
      ok ? h('img', { src: url(w), alt: label, loading: 'lazy', onclick: () => zoom(url(w), `${it.label} · ${label}`) }) : h('div', { class: 'rv-noimg' }, w === 'before' ? '이전 이미지 없음 (새로 제작)' : '결과 이미지 없음'),
      h('figcaption', {}, label));
    return h('div', { class: 'rv-cmp' }, fig('before', '수정 전', hasBefore), fig('after', '수정 후 (후보)', !!it.cand_file));
  }
  function zoom(src, title) {
    modal(title, h('div', { class: 'rv-zoom' }, h('img', { src, alt: title })), [{ label: '닫기', value: true, kind: 'primary' }]);
  }

  async function approve(r, ids, rejects) {
    if (ids.length) {
      const labels = r.items.filter(it => ids.includes(it.id)).map(it => it.label);
      if (!await confirmDialog('선택한 항목 반영', `다음 ${ids.length}개를 반영할까요?\n\n${labels.join('\n')}\n\n새 버전으로 저장되고 이전 버전은 남습니다. 고르지 않은 항목은 바뀌지 않습니다.`, '반영')) return;
    }
    try {
      const o = await api.post(`/api/jobs/${job.id}/revisions/${r.id}/approve`, { approve: ids, reject: rejects });
      const parts = [o.applied.length && `반영 ${o.applied.length}개`, o.rejected.length && `버림 ${o.rejected.length}개`].filter(Boolean).join(' · ');
      if (o.conflict.length) toast(`${parts ? parts + ' · ' : ''}반영 못함: ${o.conflict.join(' / ')}`, 'warn', 10000);
      else toast(parts || '변경 없음', 'ok');
    } catch (e) { toast(e.message, 'error', 8000); }
    await reload(); await loadCatalog(); await loadList();
  }
  async function restoreItem(r, it) {
    if (!await confirmDialog('되돌리기', `‘${it.label}’을(를) 반영 전 내용으로 되돌릴까요?\n이전 내용이 새 버전으로 저장되며 기록은 지우지 않습니다.`, '되돌리기')) return;
    try { await api.post(`/api/jobs/${job.id}/revisions/${r.id}/restore`, { item: it.id }); toast('되돌렸습니다.', 'ok'); }
    catch (e) { toast(e.message, 'error', 9000); }
    await reload(); await loadCatalog(); await loadList();
  }
  async function cancelRev(r) {
    if (!await confirmDialog('수정 요청 취소', `수정 요청 #${r.id}을 취소할까요?\n반영하지 않은 후보는 모두 버립니다. 이미 반영한 항목은 그대로이며 ‘되돌리기’로 복원할 수 있습니다.`, '요청 취소', true)) return;
    try { await api.post(`/api/jobs/${job.id}/revisions/${r.id}/cancel`); toast('수정 요청을 취소했습니다.', 'ok'); }
    catch (e) { toast(e.message, 'error', 8000); }
    await reload(); await loadList();
  }
  async function collect(r) {
    try {
      const o = await api.post(`/api/jobs/${job.id}/revisions/${r.id}/collect`);
      toast(o.state === 'review' ? '수정 후보를 모았습니다. 비교한 뒤 반영할 항목을 고르세요.' : (o.message || '확인할 결과가 없습니다.'), o.state === 'review' ? 'ok' : 'warn', 8000);
    } catch (e) { toast(e.message, 'error', 8000); }
    await loadList();
  }
  async function runPending(r) {
    if (!st?.ready) { toast('Codex를 실행할 수 없습니다.', 'warn'); return; }
    if (!picker || mode !== 'codex') { mode = 'codex'; paintMode(); paintGo(); }
    if (!await confirmRun(ctx, st, picker, { kind: 'revise', summary: `대상 ${r.items.length}개 (고른 대상만)` })) { toast('취소했습니다. AI를 호출하지 않았습니다.'); return; }
    try { await startCodex(job.id, { which: 'current', ...picker.value() }); toast('Codex 수정 작업을 시작했습니다.', 'ok'); }
    catch (e) { toast(e.message, 'error', 9000); }
    await loadList();
  }
  function refill(r) {
    let t = [];
    try { t = JSON.parse(r.targets || '[]'); } catch { /* 없음 */ }
    sel.clear();
    for (const x of t) {
      if (x.type === 'manuscript' && x.part !== 'all' && x.part != null) sel.add(`m${x.part}`);
      else if (x.type === 'paragraph') sel.add(`p${x.part}-${x.idx}`);
      else if (x.type === 'thumbnail' && x.part !== 'all' && x.part != null) sel.add(`t${x.part}`);
      else if (x.type === 'image') sel.add(`i${x.id}`);
    }
    req.value = r.request || '';
    repaint();
    wrap.scrollIntoView({ behavior: 'smooth', block: 'start' });
    toast('같은 대상·요청을 채웠습니다. 원고가 바뀌었다면 문단 번호를 확인하세요. 참고 파일은 다시 추가해야 합니다.', 'info', 7000);
  }

  async function loadCatalog() {
    try { cat = await api.get(`/api/jobs/${job.id}/revise/catalog`); } catch (e) { put(pickBox, h('p', { class: 'small' }, e.message)); return; }
    // 존재하지 않는 대상은 선택에서 뺀다
    const ok = new Set([...cat.manuscripts.map(m => `m${m.part}`), ...cat.thumbnails.map(t => `t${t.part}`), ...cat.manuscripts.map(m => `t${m.part}`),
      ...Object.entries(cat.paragraphs).flatMap(([p, xs]) => xs.map(x => `p${p}-${x.idx}`)), ...cat.images.map(i => `i${i.id}`)]);
    [...sel].forEach(id => { if (!ok.has(id)) sel.delete(id); });
    repaint();
  }

  // 원고 탭에서 고른 문장 → 그 문장이 든 문단을 대상으로
  function applyPreset() {
    if (!preset || !cat) return;
    const p = preset.part || part;
    const s = (preset.selection || '').trim();
    const paras = cat.paragraphs[p] || cat.paragraphs[String(p)] || [];
    const key = s.split('\n').map(x => x.trim()).find(x => x.length >= 4) || '';
    const hit = key ? paras.filter(x => x.text.includes(key)) : [];
    if (hit.length === 1) { sel.add(`p${p}-${hit[0].idx}`); toast(`고른 문장이 든 ${p}편 ${hit[0].idx}번째 문단을 대상으로 골랐습니다.`, 'info', 6000); }
    else if (cat.manuscripts.some(m => m.part === p)) sel.add(`m${p}`);
    if (s) req.value = `고칠 부분: “${s.slice(0, 500)}”\n요청: `;
    openParts.add(p);
    repaint();
    req.focus();
    req.setSelectionRange(req.value.length, req.value.length);
  }

  (async () => {
    paintPick(); paintSum(); paintPresets(); paintRefs(); paintMode(); paintGo();
    const [c, s, run] = await Promise.all([
      api.get(`/api/jobs/${job.id}/revise/catalog`).catch(e => ({ error: e.message })),
      api.get('/api/codex/status').catch(() => null),
      api.get(`/api/jobs/${job.id}/codex`).catch(() => null)]);
    if (!wrap.isConnected) return;
    st = s; lastRunState = run?.run?.state || null;
    if (c.error) put(pickBox, h('p', { class: 'small' }, c.error)); else { cat = c; repaint(); }
    paintMode(); paintGo();
    applyPreset();
    await loadList();
  })();

  return () => { clearTimeout(timer); };
}
