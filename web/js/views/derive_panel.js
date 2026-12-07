// v1.0.0 파생 소재 추천(인스타툰·스레드) — 추천만 한다. 고르거나 고친 후보만 소재 보관함에 저장(나머지는 추천 기록에만).
// 작업 결과 화면 패널(mountJobDerive)과 소재 보관함 ‘기존 원고에서 발굴’(openDeriveDialog)이 같은 결과 표시(runView)를 쓴다.
import { api } from '../api.js';
import { h, put, toast, modal, fmtDate } from '../ui.js';

const TARGET = { instatoon: '인스타툰', thread: '스레드' };
const STATE_CHIP = { queued: 'warn', running: 'warn', done: 'ok', failed: 'err', cancelled: '', skipped: '', dismissed: '' };
const FACT = { real: '실제 경험', fiction: '가상', hypothetical: '가정', unconfirmed: '미확인' };

function err(e) { return e?.data?.detail || e?.message || String(e); }

// 추천 기록 하나: 후보 카드(고르기·제목/대상/내용 고치기) + 저장
export function runView(run, onChange) {
  const box = h('div', { class: 'stack tight' });
  const head = h('div', { class: 'row', style: { gap: '6px', flexWrap: 'wrap' } },
    h('span', { class: `chip ${STATE_CHIP[run.state] || ''}` }, run.state_label),
    h('span', { class: 'small muted' }, `${fmtDate(run.created_at)} · ${run.trigger === 'auto' ? '자동' : run.trigger === 'paste' ? '붙여 넣은 글' : '직접'} · 프롬프트 ${run.prompt_version}`),
    run.message ? h('span', { class: 'small' }, run.message) : null);
  box.append(head);
  if (run.state === 'queued' || run.state === 'running') {
    box.append(h('div', { class: 'row', style: { gap: '6px' } },
      h('span', { class: 'small muted' }, run.state === 'queued' ? 'Codex가 쉬는 동안 시작합니다(다른 작업을 막지 않음).' : `추천 중… ${run.task ? run.task.elapsed + '초' : ''}`),
      h('button', { class: 'btn ghost sm', onclick: async () => { try { await api.post(`/api/derive/${run.id}/cancel`); onChange?.(); } catch (e) { toast(err(e), 'error'); } } }, '취소')));
    return box;
  }
  if (run.state !== 'done') return box;
  if (!run.items.length) {
    box.append(h('div', { class: 'callout small' }, '이 원고에서는 추천할 소재가 없었습니다(0개도 정상 결과입니다).'));
    return box;
  }
  const rows = run.items.map(it => {
    const pick = h('input', { type: 'checkbox', disabled: !!it.saved_material, 'aria-label': `${it.title} 고르기` });
    const title = h('input', { class: 'field', value: it.title, maxlength: 200, 'aria-label': '소재 제목' });
    const tg = Object.fromEntries(Object.keys(TARGET).map(k => [k, h('input', { type: 'checkbox', checked: it.targets.includes(k) })]));
    const text = [it.story_direction, it.hook ? `후킹: ${it.hook}` : '', it.reason ? `추천 이유: ${it.reason}` : ''].filter(Boolean).join('\n');
    const body = h('textarea', { class: 'field', rows: 3, 'aria-label': '소재 내용' }, text);
    const card = h('div', { class: 'panel', style: { padding: '10px 12px' } },
      h('div', { class: 'row nowrap', style: { gap: '8px', alignItems: 'flex-start' } }, pick,
        h('div', { class: 'stack tight grow', style: { minWidth: 0 } },
          h('div', { class: 'row', style: { gap: '6px', flexWrap: 'wrap' } },
            ...it.targets.map(t => h('span', { class: `chip ${t === 'instatoon' ? 'teal' : ''}` }, TARGET[t])),
            h('span', { class: `chip ${it.fact_mode === 'real' ? 'ok' : 'warn'}` }, FACT[it.fact_mode] || it.fact_mode),
            it.duplicate_of ? h('span', { class: 'chip warn' }, '비슷한 소재 있음') : null,
            it.saved_material ? h('a', { class: 'chip ok', href: '#/materials' }, '보관함에 저장됨') : null),
          title, h('div', { class: 'row small', style: { gap: '10px' } }, '대상', ...Object.keys(TARGET).map(k => h('label', { class: 'check' }, tg[k], TARGET[k]))),
          body,
          it.evidence.length ? h('details', { class: 'small' }, h('summary', {}, `원고 근거 ${it.evidence.length}개`), h('ul', {}, it.evidence.map(e => h('li', {}, e)))) : null,
          it.missing_facts.length ? h('div', { class: 'small muted' }, '확인 필요: ', it.missing_facts.join(' · ')) : null,
          it.warnings.length ? h('div', { class: 'callout warn small' }, it.warnings.join(' ')) : null)));
    return { it, pick, title, tg, body, text, card };
  });
  const save = h('button', { class: 'btn primary sm', onclick: async () => {
    const picks = rows.filter(r => r.pick.checked).map(r => {
      const targets = Object.keys(TARGET).filter(k => r.tg[k].checked);
      const p = { idx: r.it.idx, targets };
      if (r.title.value.trim() !== r.it.title) p.title = r.title.value.trim();
      if (r.body.value !== r.text) p.body = r.body.value;
      return p;
    });
    if (!picks.length) { toast('저장할 후보를 고르세요.', 'warn'); return; }
    if (picks.some(p => !p.targets.length)) { toast('대상(인스타툰·스레드)을 하나 이상 고르세요.', 'warn'); return; }
    try {
      const r = await api.post(`/api/derive/${run.id}/select`, { picks });
      toast(`${r.saved.length}개를 소재 보관함에 저장했습니다.`, 'ok');
      onChange?.();
    } catch (e) { toast(err(e), 'error', 7000); }
  } }, '고른 후보 저장');
  box.append(...rows.map(r => r.card),
    h('div', { class: 'row', style: { gap: '6px' } }, save,
      h('span', { class: 'small muted' }, '고르지 않은 후보는 저장하지 않습니다(이 추천 기록에만 남음).'),
      h('span', { class: 'grow' }),
      h('button', { class: 'btn ghost sm', onclick: async () => { try { await api.post(`/api/derive/${run.id}/dismiss`); onChange?.(); } catch (e) { toast(err(e), 'error'); } } }, '닫기')));
  return box;
}

async function startOrReuse(url, body) {
  const r = await api.post(url, body);
  if (r.reused) toast(r.message, 'info', 6000);
  return r.run;
}

// 작업 결과 화면: 이 작업 원고로 추천
export function mountJobDerive(jid) {
  const box = h('div', { class: 'stack' });
  const det = h('details', { class: 'panel', style: { marginTop: '18px' } },
    h('summary', {}, h('strong', {}, '인스타툰·스레드 소재 추천')), box);
  let timer = null;
  async function load() {
    clearTimeout(timer);
    let s;
    try { s = await api.get(`/api/jobs/${jid}/derive`); } catch (e) { put(box, h('div', { class: 'callout err' }, err(e))); return; }
    const visible = s.runs.filter(r => r.state !== 'dismissed');
    const autoBox = h('input', { type: 'checkbox', checked: s.auto, onchange: async (e) => {
      try { await api.put('/api/settings', { derive_auto: e.target.checked }); toast(e.target.checked ? '원고가 완성되면 자동으로 추천합니다.' : '자동 추천을 껐습니다.', 'ok'); } catch (x) { toast(err(x), 'error'); }
    } });
    const ask = async (force) => {
      try { await startOrReuse(`/api/jobs/${jid}/derive`, { force }); load(); } catch (e) { toast(err(e), 'error', 8000); }
    };
    put(box,
      h('p', { class: 'small muted', style: { margin: 0 } }, '완성 원고에서 인스타툰·스레드로 따로 만들 만한 소재를 3~5개(없으면 0개) 추천합니다. 추천만 하고, 고른 것만 소재 보관함에 저장합니다. 같은 원고는 다시 AI를 부르지 않습니다.'),
      h('div', { class: 'row', style: { gap: '8px', flexWrap: 'wrap' } },
        h('button', { class: 'btn sm primary', disabled: !s.has_manuscript, onclick: () => ask(false) }, '소재 추천'),
        h('button', { class: 'btn sm ghost', disabled: !s.has_manuscript, title: '같은 원고라도 새로 추천(Codex 1회)', onclick: () => ask(true) }, '다시 추천'),
        h('label', { class: 'check small' }, autoBox, '원고 완성 후 자동 추천'),
        s.has_manuscript ? null : h('span', { class: 'small muted' }, '원고가 생기면 추천할 수 있습니다.')),
      visible.length ? h('div', { class: 'stack' }, visible.slice(0, 5).map(r => runView(r, load))) : h('div', { class: 'small faint' }, '아직 추천 기록이 없습니다.'));
    if (visible.some(r => r.state === 'queued' || r.state === 'running')) timer = setTimeout(load, 2500);
  }
  det.addEventListener('toggle', () => { if (det.open) load(); else clearTimeout(timer); });
  return det;
}

// 소재 보관함: 기존 원고(작업 선택) 또는 예전 게시 글 붙여 넣기에서 발굴
export async function openDeriveDialog(onSaved) {
  let jobs = [];
  try { jobs = await api.get('/api/jobs'); } catch { /* 목록 없이 */ }
  const mode = h('select', { class: 'field', 'aria-label': '원본' }, h('option', { value: 'job' }, 'BLOG LAB 작업의 원고'), h('option', { value: 'paste' }, '예전 게시 글 붙여 넣기'));
  const job = h('select', { class: 'field', 'aria-label': '작업' }, jobs.map(j => h('option', { value: j.id }, `${j.id} · ${j.title}${j.is_test ? ' (테스트)' : ''}`)));
  const title = h('input', { class: 'field', placeholder: '글 제목', maxlength: 200 });
  const url = h('input', { class: 'field', type: 'url', placeholder: 'https://blog.naver.com/… (선택)' });
  const text = h('textarea', { class: 'field', rows: 8, placeholder: '게시 글 본문을 붙여 넣으세요(앱이 블로그에 로그인하거나 글을 가져오지 않습니다).' });
  const jobPart = h('div', { class: 'stack tight' }, job);
  const pastePart = h('div', { class: 'stack tight', hidden: true }, title, url, text);
  mode.addEventListener('change', () => { jobPart.hidden = mode.value !== 'job'; pastePart.hidden = mode.value !== 'paste'; });
  const ok = await modal('기존 원고에서 소재 발굴', h('div', { class: 'stack' },
    h('p', { class: 'small muted', style: { margin: 0 } }, 'Codex(ChatGPT 로그인)로 한 번 추천합니다. 같은 원고는 다시 부르지 않습니다.'), mode, jobPart, pastePart),
  [{ label: '취소', value: false }, { label: '추천 받기', value: true, kind: 'primary' }]);
  if (!ok) return;
  let run;
  try {
    run = mode.value === 'job' ? await startOrReuse(`/api/jobs/${job.value}/derive`, {})
      : await startOrReuse('/api/derive/paste', { title: title.value, post_url: url.value.trim(), text: text.value });
  } catch (e) { toast(err(e), 'error', 8000); return; }
  const holder = h('div');
  let close = null;
  let timer = null;
  async function paint() {
    try { run = await api.get(`/api/derive/${run.id}`); } catch (e) { put(holder, h('div', { class: 'callout err' }, err(e))); return; }
    put(holder, runView(run, () => { paint(); onSaved?.(); }));
    if (run.state === 'queued' || run.state === 'running') timer = setTimeout(paint, 2000);
  }
  paint();
  await modal('소재 추천 결과', holder, [{ label: '닫기', value: true }], { wide: true, bind: (c) => { close = c; } });
  clearTimeout(timer);
  void close;
  onSaved?.();
}

// 소재 보관함 상단: 최근 추천(저장 안 한 후보가 남은 기록)
export async function recentRuns(box, onSaved) {
  let r;
  try { r = await api.get('/api/derive/runs?limit=10'); } catch { put(box); return; }
  const open = r.runs.filter(x => x.state === 'done' && x.items.some(i => !i.saved_material));
  if (!open.length) { put(box); return; }
  put(box, h('details', { class: 'panel', style: { marginTop: '12px' } },
    h('summary', {}, h('strong', {}, `저장하지 않은 추천 ${open.length}건`), h('span', { class: 'small muted' }, ' — 고르지 않은 후보는 보관함에 들어가지 않습니다.')),
    h('div', { class: 'stack', style: { marginTop: '8px' } }, open.map(x => h('div', { class: 'stack tight' },
      h('div', { class: 'small' }, h('strong', {}, x.source?.title || `작업 ${x.job_id}`)), runView(x, () => { recentRuns(box, onSaved); onSaved?.(); }))))));
}
