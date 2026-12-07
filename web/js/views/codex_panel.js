// Codex 자동 제작(BETA) 패널: 연결·인증 상태, 모델·추론 강도(확인 상태 표시), 실행 전 확인 창, 실시간 기록·취소,
// 결과 자동 가져오기 상태, 재시도·Work 전환.
// 진행률은 만들지 않는다 — JSONL 이벤트와 실제 결과물에서 확인되는 것만 보여준다. AI의 내부 추론 내용은 표시하지 않는다.
import { api } from '../api.js';
import { h, add, clear, put, toast, fmtDate, copyText, modal, confirmDialog } from '../ui.js';
import { icon } from '../art.js';
import { resolveMusicShort } from './job_extras.js';
import { resolveHeroMissing } from './hero_picker.js';
import { resolveTopicMissing } from './topic_picker.js';
import { resolveReuseMissing } from './reuse_picker.js';

const PICK = '__pick__';  // ‘모델을 고르세요’ 자리(실행 불가)

const STATE_CHIP = { idle: '', preparing: 'teal', running: 'teal', validating: 'teal', importing: 'teal', done: 'ok', partial: 'warn', review: 'warn', failed: 'err', cancelled: '' };
const ACTIVE = ['preparing', 'running', 'validating', 'importing'];
export const fmtSec = (s) => s >= 3600 ? `${Math.floor(s / 3600)}시간 ${Math.floor(s % 3600 / 60)}분` : s >= 60 ? `${Math.floor(s / 60)}분 ${s % 60}초` : `${s}초`;
const clock = (s) => { s = Math.max(0, Math.floor(s)); const p = (n) => String(n).padStart(2, '0'); return s >= 3600 ? `${Math.floor(s / 3600)}:${p(Math.floor(s % 3600 / 60))}:${p(s % 60)}` : `${p(Math.floor(s / 60))}:${p(s % 60)}`; };
const fmtTok = (u) => u ? `입력 ${(u.input_tokens ?? 0).toLocaleString()} (캐시 ${(u.cached_input_tokens ?? 0).toLocaleString()}) · 출력 ${(u.output_tokens ?? 0).toLocaleString()}${u.reasoning_output_tokens ? ` · 추론 ${u.reasoning_output_tokens.toLocaleString()}` : ''}` : '-';
const lvOf = (m) => /^(오류|작업 실패)|실패|error|denied|거부/i.test(m) ? 'err' : /경고|한도|limit|재시도|warn|시간 초과/i.test(m) ? 'warn' : /가져왔|완료했|마쳤다/.test(m) ? 'ok' : '';
const STATUS_ORDER = { recent_ok: 0, cached: 1, failed: 2, unsupported: 3 };
const STATUS_GROUP = { recent_ok: '이 PC에서 최근 실행 성공', cached: 'CLI 캐시 목록에만 있음(사용 가능 여부 미확인)', failed: '최근 실행 실패', unsupported: '사용 불가 응답을 받은 모델' };

export function effortLabel(e) {
  return ({ low: 'Low', medium: 'Medium', high: 'High', xhigh: 'XHigh', max: 'Max', ultra: 'Ultra' })[e] || e;
}

// 모델·추론 강도 선택(계정·CLI의 models_cache.json 목록 + 이 PC 실행 기록으로 확인 상태 표시). 반환: { el, value(), label() }
// 계정별 사용 가능 여부를 공식적으로 확인하는 방법은 없어 ‘확인됨’이라고 표시하지 않는다. 앱이 모델을 자동으로 바꾸지 않는다.
export function modelPicker(st, { model, effort, revision = false, explicit = false } = {}) {
  const ms = st.models?.models || [];
  const rec = st.models?.recommended;
  const ms_st = st.model_status || {};
  const msel = h('select', { class: 'field', style: { width: 'auto', maxWidth: '100%' }, 'aria-label': '모델' });
  const esel = h('select', { class: 'field', style: { width: 'auto' }, 'aria-label': '추론 강도' });
  const note = h('div', { class: 'small muted' });
  const fill = () => {
    const cur = ms.find(m => m.slug === msel.value);
    const keep = esel.value;
    put(esel, h('option', { value: '' }, cur ? `모델 기본(${effortLabel(cur.default_effort)})` : 'CLI 기본'),
      ...(cur?.efforts || []).map(e => h('option', { value: e }, effortLabel(e) + (rec && cur.slug === rec.model && e === rec.effort && !revision ? ' (추천)' : ''))));
    esel.disabled = !cur;
    if (cur && cur.efforts.includes(keep)) esel.value = keep;
    const s = cur ? ms_st[cur.slug] : null;
    put(note,
      msel.value === PICK ? h('span', { class: 'chip warn' }, '모델을 고르기 전에는 실행하지 않습니다') : null,
      !cur && msel.value !== PICK ? 'CLI 기본 모델로 실행합니다(어떤 모델인지는 Codex가 정합니다).' : null,
      s ? h('span', { class: `chip ${s.status === 'recent_ok' ? 'ok' : s.status === 'cached' ? '' : 'err'}` }, s.label) : null,
      s?.last_ok ? ` 마지막 성공 ${fmtDate(new Date(s.last_ok * 1000).toISOString())}` : null,
      cur?.retiring ? h('span', { class: 'chip warn', style: { marginLeft: '6px' } }, `지원 종료 예정 ${cur.retiring.at ? cur.retiring.at.slice(0, 10) : ''}${cur.retiring.replacement ? ` → ${cur.retiring.replacement}` : ''}`) : null);
  };
  const groups = {};
  for (const m of ms) {
    const s = ms_st[m.slug]?.status || 'cached';
    (groups[s] = groups[s] || []).push(m);
  }
  // v0.4.1: 저장된 모델이 목록에 없거나(목록 없음 포함) 아무것도 정해지지 않았으면 CLI 기본으로 바꾸지 않고 직접 고르게 한다
  const missing = model && !ms.some(m => m.slug === model) ? model : null;
  const needPick = !!missing || (!explicit && !model && !rec?.model);  // explicit: 화면에서 이미 고른 값(‘CLI 기본 모델’ 포함)을 다시 그릴 때
  put(msel, needPick ? h('option', { value: PICK, disabled: true }, missing ? `저장된 모델 ‘${missing}’을 확인할 수 없음 — 다시 고르세요` : '— 모델을 고르세요 —') : null,
    h('option', { value: '' }, 'CLI 기본 모델'),
    ...Object.keys(groups).sort((a, b) => (STATUS_ORDER[a] ?? 9) - (STATUS_ORDER[b] ?? 9)).map(g =>
      h('optgroup', { label: STATUS_GROUP[g] || g }, groups[g].map(m => h('option', { value: m.slug },
        m.name + (rec && m.slug === rec.model ? ' (추천)' : '') + (m.retiring ? ' · 종료 예정' : ''))))));
  msel.value = needPick ? PICK : (model ?? (rec?.model || ''));
  if (![...msel.options].some(o => o.value === msel.value)) msel.value = PICK;
  fill();
  esel.value = effort ?? (revision ? 'low' : rec?.effort || '');
  if (![...esel.options].some(o => o.value === esel.value)) esel.value = '';
  msel.addEventListener('change', () => { esel.value = ''; fill(); });
  const el = h('div', { class: 'stack tight' },
    h('div', { class: 'row' }, h('span', { class: 'small' }, '모델'), msel, h('span', { class: 'small' }, '추론 강도'), esel),
    note,
    h('div', { class: 'small faint' }, ms.length ? `목록 출처: 이 PC Codex CLI의 모델 캐시(${st.models.fetched_at ? fmtDate(st.models.fetched_at) : '시각 정보 없음'}). 목록에 있어도 이 계정에서 실행된다는 공식 확인은 아닙니다.` : st.models?.note || ''));
  return {
    el,
    ready: () => msel.value !== PICK,
    value: () => ({ model: msel.value === PICK ? null : (msel.value || null), effort: esel.value || null }),
    label: () => ({ model: msel.value === PICK ? '선택 필요' : msel.value ? (ms.find(m => m.slug === msel.value)?.name || msel.value) : 'CLI 기본 모델', effort: esel.value ? effortLabel(esel.value) : (msel.value ? '모델 기본' : 'CLI 기본'), status: ms_st[msel.value]?.label || (msel.value ? '캐시 목록에만 있음(미확인)' : '') }),
  };
}

export async function startCodex(jobId, body) {
  return api.post(`/api/jobs/${jobId}/codex/start`, body);
}

// 실행 전 확인 창. 취소하면 AI를 호출하지 않는다.
async function buildConfirm(ctx, st, picker, { kind = 'initial', part, scope, summary = '' } = {}) {
  const job = ctx.job;
  if (picker && picker.ready && !picker.ready()) {
    toast('모델을 먼저 고르세요. 저장된 선택을 확인할 수 없을 때 앱이 CLI 기본 모델로 바꿔 실행하지 않습니다.', 'warn', 8000);
    return false;
  }
  let exp = null;
  try { exp = (await api.get(`/api/jobs/${job.id}/review-status`)).expected; } catch { /* 질문지 기준 없음 */ }
  const used = (job.media || []).filter(m => !m.excluded);
  const n = (k) => used.filter(m => m.kind === k).length;
  const lab = picker.label();
  const s = st.settings || {};
  const isRev = kind === 'revision' || kind === 'revise';
  const posts = kind === 'revise' ? summary
    : kind === 'revision' ? `${part}편만 수정(${({ manuscript: '원고', thumbnail: '썸네일', both: '원고+썸네일' })[scope] || ''})`
    : exp?.exact ? `${exp.exact}편` : exp?.min ? `최소 ${exp.min}편` : '질문지 기준(편 수 지정 없음)';
  const cell = (k, v) => h('div', {}, h('dt', {}, k), h('dd', {}, v));
  // v0.8.0: 맛집 처음 제작에서만 ‘아래툰 숏폼 함께 제작’(기본 꺼짐) — 블로그가 끝난 뒤 따로 이어서 실행, 성공·실패는 서로 영향 없음
  let sfWith = null;
  let sfPolicy = '';
  if (kind === 'initial' && ctx.cat.id === 'restaurant') {
    let on = false;
    try { on = !!(await api.get(`/api/jobs/${job.id}/shortform`)).with_blog; } catch { /* 숏폼 상태를 몰라도 블로그 실행에는 영향 없음 */ }
    sfWith = h('input', { type: 'checkbox', checked: on });
    // v0.8.1 AI-02: 숏폼은 블로그 모델을 물려받지 않고 숏폼 정책(이 작업의 지난 선택 → ‘새 숏폼 기획’ 추천)을 따로 적용 — 미리 보여 준다
    try {
      const ch = await api.get(`/api/jobs/${job.id}/ai-choice?task=sf_create_new`);
      const v = ch.saved || { model: ch.recommend.model, effort: ch.recommend.effort };
      const name = v.model ? (st.models?.models || []).find(m => m.slug === v.model)?.name || v.model : 'CLI 기본 모델';
      sfPolicy = `숏폼 모델: ${name} · ${v.effort ? effortLabel(v.effort) : '모델 기본'}(${ch.saved ? '이 작업에서 지난번 고른 값' : `추천 — ${ch.recommend.label}`}) — 블로그 모델과 따로 적용합니다.`;
    } catch { sfPolicy = '숏폼 모델: 숏폼 정책(새 숏폼 기획 High)을 따로 적용합니다.'; }
  }
  const ok = await modal(isRev ? '수정 요청을 실행할까요?' : '콘텐츠 생성을 시작할까요?', h('div', { class: 'stack' },
    h('dl', { class: 'sum-grid' },
      cell('제목', job.title), cell('카테고리', ctx.cat.name),
      cell(kind === 'revise' ? '수정 대상' : '만들 원고', posts), cell('제작 방식', 'Codex 자동 제작 (BETA)'),
      cell('모델', `${lab.model}${lab.status ? ` · ${lab.status}` : ''}`), cell('추론 강도', lab.effort),
      cell('사진 · 영상 · GIF', `${n('image')}장 · ${n('video')}개 · ${n('gif')}개`), cell('웹 검색', s.codex_search && scope !== 'thumbnail' ? '켬 (Codex 내장 검색)' : '끔'),
      cell('실행 제한 시간', `${s.codex_timeout_min || 60}분`), cell('쓰기 범위', '이번 회차 폴더만')),
    h('div', { class: 'callout small' },
      h('strong', {}, 'ChatGPT 구독 사용량을 씁니다. '),
      '추가 결제·API 요금은 없습니다. 남은 사용량은 공식 조회 방법이 없어 표시하지 않습니다. 한도에 걸리면 자동 재시도·결제 없이 멈춥니다.'),
    h('p', { class: 'small muted', style: { margin: 0 } }, '‘취소’를 누르면 AI를 호출하지 않습니다.'),
    // v0.6.3: 이 안내는 본문(stack) 안에 둔다 — v0.6.0~v0.6.2에서 본문 밖(modal의 actions 자리)에 있어 확인 창이 열리지 않았다
    kind === 'revise' ? h('p', { class: 'small muted', style: { margin: 0 } }, '결과는 바로 반영하지 않습니다. 끝나면 결과 화면 ‘수정 요청’ 탭에서 수정 전·후를 비교하고 승인한 항목만 반영합니다.') : null,
    sfWith ? h('label', { class: 'check small' }, sfWith, h('span', {}, h('strong', {}, '아래툰 숏폼 함께 제작'),
      ' — 블로그 제작이 정상 완료되고 이번 원고·사진이 있을 때만 숏폼을 따로 이어서 만듭니다(Codex 1회 추가 · 실패·취소·일부 완성이면 시작하지 않음).',
      sfPolicy ? h('div', { class: 'muted' }, sfPolicy) : null)) : null),
    [{ label: '취소', value: false }, { label: isRev ? '수정 실행' : '콘텐츠 생성 시작', value: true, kind: 'primary' }]);
  if (ok && sfWith) {
    try { await api.post(`/api/jobs/${job.id}/shortform/with-blog`, { on: sfWith.checked }); }
    catch (e) { toast(`숏폼 함께 제작 설정을 저장하지 못했습니다(블로그 제작은 그대로 진행): ${e.message}`, 'warn', 8000); }
  }
  return ok;
}

// v0.6.3: 확인 창을 만들거나 여는 중 오류가 나면 아무 반응 없이 멈추지 않고 알린 뒤 실행하지 않는다(취소와 같음).
// 확인 창이 이미 열려 있거나 여는 중이면 두 번째 확인 창을 띄우지 않는다(연속 클릭 시 중복 실행 방지).
let confirmOpen = false;
export async function confirmRun(ctx, st, picker, opts = {}) {
  if (confirmOpen) return false;
  confirmOpen = true;
  try { return await buildConfirm(ctx, st, picker, opts); }
  catch (e) {
    console.error('확인 창 오류', e);
    toast(`확인 창을 열지 못해 실행하지 않았습니다(AI 호출 없음): ${e?.message || e}`, 'error', 12000);
    return false;
  } finally { confirmOpen = false; }
}

// v0.6.4 Codex CLI 버전·기능 상태(로컬 확인만, AI 호출 없음). 새 버전이라고 막지 않는다.
function featText(f) {
  if (!f || f.error) return `기능 확인 불가${f?.error ? `(${f.error})` : ''}`;
  const g = f.items?.image_generation;
  return g ? `이미지 생성 ${g.enabled ? '켜짐' : '꺼짐'}(${g.stage})` : '이미지 생성 기능 이름을 찾지 못함(이 버전에서 바뀌었을 수 있음)';
}
function compatLine(c) {
  if (!c) return '확인 전';
  if (c.error && !c.current) return c.error;
  const v = c.state === 'first' ? '이 앱에서 정상 실행 기록 없음(첫 실행 결과를 확인하세요)'
    : c.state === 'same' ? `마지막 정상 실행 버전과 같음(${c.verified}${c.verified_model ? ` · ${c.verified_model}` : ''})`
      : c.state === 'changed' ? `버전 바뀜: 마지막 정상 실행 ${c.verified} → 지금 ${c.current}` : '버전 확인 불가';
  return `${v} · ${featText(c.features)}`;
}
function compatNotice(c) {
  if (!c) return null;
  const imgOff = c.features?.items?.image_generation && !c.features.items.image_generation.enabled;
  const imgMissing = c.features && !c.features.error && (c.features.missing || []).includes('image_generation');
  const msgs = [];
  if (c.state === 'changed') msgs.push(`Codex CLI가 ${c.verified}에서 ${c.current}(으)로 바뀌었습니다. 실행은 막지 않습니다. 첫 실행이 끝나면 결과·기록을 확인하세요. 문제가 생기면 docs/업데이트_복구_안내.md의 ‘Codex CLI 업데이트 후 문제’를 보세요(앱은 Codex를 자동으로 업데이트·되돌리지 않습니다).`);
  if (c.failed_after_change) msgs.push(`이 버전(${c.current})에서 마지막 실행이 실패했습니다(사유: ${c.last_failure?.reason || '알 수 없음'}). 실행 기록의 오류 내용을 확인하세요.`);
  if (imgOff || imgMissing) msgs.push('이 Codex에서 이미지 생성 기능이 꺼져 있거나 이름이 바뀌어 확인되지 않습니다. 썸네일이 만들어지지 않을 수 있습니다 — 썸네일은 ‘썸네일만 Work로 이어서 만들기’로 만들 수 있습니다.');
  if (c.record_error) msgs.push(`호환성 기록 파일(data/codex_compat.json)을 읽지 못했습니다(${c.record_error}). 실행은 그대로 되며 기록만 건너뜁니다.`);
  return msgs.length ? h('div', { class: 'callout warn small stack tight' }, ...msgs.map(m => h('div', {}, m))) : null;
}

export function mountCodexPanel(box, ctx) {
  let st = null;
  let timer = null;
  let tickT = null;
  let picker = null;
  let stopped = false;
  let starting = false;
  let confirming = false;
  let follow = true;
  let lastRun = null;
  try { const v = localStorage.getItem('bl_log_follow'); if (v !== null) follow = v === '1'; } catch { /* 없음 */ }
  const statusBox = h('div', { class: 'stack' });
  const controlBox = h('div', { class: 'stack' });
  const runBox = h('div', { class: 'stack' });
  const histBox = h('div', { class: 'stack' });
  put(box, h('div', { class: 'row between' }, h('h2', { style: { margin: 0 } }, 'Codex 자동 제작'), h('span', { class: 'chip teal' }, 'BETA · 실사용 검증 중')),
    statusBox, controlBox, runBox, histBox);

  async function loadStatus(refresh = false) {
    put(statusBox, h('div', { class: 'row small muted' }, h('span', { class: 'spin' }), 'Codex 연결·로그인 상태를 확인하는 중…'));
    try { st = await api.get(`/api/codex/status${refresh ? '?refresh=1' : ''}`); } catch (e) { put(statusBox, h('div', { class: 'callout warn small' }, e.message)); return; }
    paintStatus(); paintControls();
  }

  function paintStatus() {
    put(statusBox, h('dl', { class: 'kv' },
      h('dt', {}, 'Codex CLI'), h('dd', {}, st.installed ? h('span', {}, h('span', { class: 'chip ok' }, '설치됨'), ` ${st.version || ''}`) : h('span', { class: 'chip err' }, '찾을 수 없음')),
      h('dt', {}, 'ChatGPT 인증'), h('dd', {}, h('span', { class: `chip ${st.auth.ok ? 'ok' : 'err'}` }, st.auth.ok ? 'ChatGPT 로그인' : '확인 필요'), ' ', h('span', { class: 'small muted' }, st.auth.detail)),
      h('dt', {}, '호환성'), h('dd', { class: 'small' }, compatLine(st.compat)),
      st.env_removed?.length ? h('dt', {}, 'API 키 변수') : null,
      st.env_removed?.length ? h('dd', { class: 'small' }, `${st.env_removed.join(', ')} → 실행할 때 제거합니다(API 요금 방지)`) : null),
    compatNotice(st.compat),
    !st.installed ? h('div', { class: 'callout err small' }, h('strong', {}, 'Codex CLI를 찾을 수 없습니다. '), '공식 Codex CLI를 설치한 뒤 다시 확인하세요(PowerShell): ', h('code', {}, 'npm.cmd install -g @openai/codex'), ' 그다음 ', h('code', {}, 'codex.cmd login'), '으로 ChatGPT 계정 로그인. 다른 제작 방식으로 자동 전환하지 않습니다.') : null,
    st.installed && !st.auth.ok ? h('div', { class: 'callout err small' }, h('strong', {}, 'ChatGPT 로그인이 필요합니다. '), '터미널에서 ', h('code', {}, 'codex.cmd login'), '으로 ChatGPT 계정에 로그인한 뒤 ‘다시 확인’을 누르세요. API 키 로그인으로는 시작하지 않습니다.') : null,
    st.installed && st.auth.ok && !st.ready ? h('div', { class: 'callout warn small' }, 'Codex 설정에 API 키 로그인 강제·다른 공급자 설정이 있어 시작하지 않습니다: ', (st.config_risks || []).join(', ')) : null,
    // v0.4.2: 보호 기록 손상·읽기 실패 — 원인과 안전한 복구 방법(사용자가 codex 종료를 확인한 뒤에만)
    st.guard_problem ? h('div', { class: 'callout err small stack tight' },
      h('div', {}, h('strong', {}, '프로세스 보호 기록 문제로 새 실행·삭제·정리를 막았습니다. '), st.guard_problem.message),
      h('div', { class: 'row' }, h('button', { class: 'btn sm', onclick: async () => {
        if (!await confirmDialog('보호 기록을 복구할까요?', '작업 관리자에서 codex 프로세스가 모두 끝났는지 먼저 확인하세요.\n파일을 다시 읽을 수 있으면 그 기록으로 계속 보호합니다. 여전히 손상됐으면 실행 중인 codex가 없을 때만 손상 파일을 옆에 보관하고 새 기록을 만듭니다(파일을 지우지 않음).', '복구')) return;
        try { const r = await api.post('/api/codex/guard/recover', { confirm: true }); toast(r.message, 'ok', 8000); }
        catch (e) { toast(e.message, 'error', 10000); }
        loadStatus(true);
      } }, '보호 기록 복구'))) : null,
    h('div', { class: 'row' }, h('button', { class: 'btn ghost sm', onclick: () => loadStatus(true) }, '다시 확인'),
      h('span', { class: 'small muted' }, '구독 잔여량은 공식 조회 방법이 없어 표시하지 않습니다. 토큰 수는 참고용이며 구독 잔여량·요금이 아닙니다.')));
  }

  function paintControls() {
    const s = st.settings || {};
    const job = ctx.job;
    const gs = job.gen_state || {};
    const pendingRevision = gs.mode === 'codex' && (gs.kind === 'revision' || gs.kind === 'revise') && gs.state === 'waiting';
    // v0.4.1: 다시 그릴 때 화면에서 고른 모델을 저장값으로 되돌리지 않는다(고른 모델과 다른 모델로 실행되는 문제 방지)
    const prev = picker && picker.ready() ? picker.value() : null;
    picker = prev
      ? modelPicker(st, { model: prev.model || '', effort: prev.effort || '', revision: pendingRevision, explicit: true })
      : modelPicker(st, { model: s.codex_model || undefined, effort: (pendingRevision ? s.codex_revision_effort : s.codex_effort) || undefined, revision: pendingRevision });
    const busy = lastRun && ACTIVE.includes(lastRun.state);
    const canRecheck = gs.mode === 'codex' && ['initial', 'revision'].includes(gs.kind || 'initial') && !!gs.run
      && (/^codex_(review|failed|partial)$/.test(gs.state || '') || ['review', 'failed', 'partial'].includes(gs.codex?.state));
    put(controlBox, picker.el,
      h('p', { class: 'small muted', style: { margin: 0 } },
        `웹 검색 ${s.codex_search ? '켬(내장 웹 검색 — 샌드박스 네트워크와 별개)' : '끔'} · 실행 제한 ${s.codex_timeout_min}분 · 쓰기 범위: 이번 회차 폴더(workspace-write, 완전 격리는 아님) · 설정에서 바꿀 수 있습니다.`),
      h('div', { class: 'row', style: { flexWrap: 'wrap' } },
        h('button', { class: 'btn primary lg', disabled: !st.ready || busy || starting, onclick: () => run({ which: 'new' }) }, icon('spark'), busy ? '실행 중…' : '콘텐츠 생성'),
        pendingRevision && gs.kind === 'revise' ? h('button', { class: 'btn', disabled: !st.ready || busy || starting, onclick: () => run({ which: 'current' }, { kind: 'revise', summary: `대상 ${gs.targets || '?'}개 (고른 대상만)` }) }, `준비된 수정 요청 실행 (대상 ${gs.targets || '?'}개)`) : null,
        pendingRevision && gs.kind === 'revision' ? h('button', { class: 'btn', disabled: !st.ready || busy || starting, onclick: () => run({ which: 'current' }, { kind: 'revision', part: gs.part, scope: gs.scope }) }, `준비된 수정 요청 실행 (${gs.part}편 ${({ manuscript: '원고', thumbnail: '썸네일', both: '원고+썸네일' })[gs.scope] || ''})`) : null,
        canRecheck ? h('button', { class: 'btn', disabled: busy || starting, title: 'Codex를 다시 실행하지 않고, 끝난 회차의 결과 폴더(원고 JSON·썸네일)를 지금 검수 규칙으로 다시 확인해 아직 가져오지 않은 결과만 가져옵니다.', onclick: recheck }, '결과 다시 검수해 가져오기 (AI 호출 없음)') : null,
        h('span', { class: 'small muted grow' }, '누르면 확인 창이 먼저 뜹니다. 질문지·사진으로 제작 자료를 새로 만들고, 끝나면 결과를 자동으로 가져옵니다.')));
  }

  // v0.9.4 실패 결과 복구: 결과 파일은 그대로 두고 다시 검수만(사용량 0). 새로 가져올 것이 없으면 상태를 바꾸지 않는다.
  async function recheck() {
    if (starting) return;
    starting = true; paintControls();
    try {
      const r = await api.post(`/api/jobs/${ctx.job.id}/codex/recheck`, {});
      toast(`다시 검수했습니다: ${r.message || ''}`, r.state === 'failed' ? 'error' : 'ok', 10000);
      await ctx.reload();
    } catch (e) { toast(e.message, 'error', 9000); }
    starting = false;
    paintControls();
    poll();
  }

  async function run(body, info = {}) {
    if (starting || confirming) return;  // v0.6.3: 확인 창을 여는 중·열려 있는 동안의 추가 클릭은 무시(중복 실행 방지)
    confirming = true;
    let ok = false;
    try { ok = await confirmRun(ctx, st, picker, info); } finally { confirming = false; }
    if (!ok) { toast('취소했습니다. AI를 호출하지 않았습니다.', 'info'); return; }
    const choice = picker.value();  // 확인 창에 보여 준 그 선택 — 화면을 다시 그리기 전에 읽는다
    starting = true; paintControls();
    try {
      try { await startCodex(ctx.job.id, { ...body, ...choice }); }
      catch (e) {
        const code = e.data?.code;
        const handled = code === 'hero_missing' ? await resolveHeroMissing(e, ctx.job.id)
          : code === 'topic_missing' ? await resolveTopicMissing(e, ctx.job.id)
            : code === 'reuse_selection_missing' ? await resolveReuseMissing(e, ctx.job.id) : await resolveMusicShort(e, ctx.job.id);
        if (!handled) throw ['music_short', 'hero_missing', 'topic_missing', 'reuse_selection_missing'].includes(code) ? Object.assign(new Error(''), { quiet: true }) : e;
        await startCodex(ctx.job.id, { ...body, ...choice });  // 사용자가 고른 처리로 다시 시작(모델 선택은 확인 창 그대로)
      }
      toast('Codex 작업을 시작했습니다.', 'ok');
      follow = true;
    } catch (e) { if (!e.quiet) toast(e.message, 'error', 9000); }
    starting = false;
    poll();
  }

  async function poll() {
    clearTimeout(timer);
    if (stopped) return;
    let r;
    try { r = await api.get(`/api/jobs/${ctx.job.id}/codex`); } catch { timer = setTimeout(poll, 4000); return; }
    const was = lastRun?.state;
    lastRun = r.run;
    paintRun(r.run);
    paintHistory(r.history);
    const active = ACTIVE.includes(r.run.state);
    if (st && (active !== ACTIVE.includes(was || 'idle'))) paintControls();
    if (active) timer = setTimeout(poll, 1500);
    else if (r.run.state !== 'idle' && runBox.dataset.last !== r.run.state + r.run.run + (r.run.blocked ? 'b' : '')) {
      runBox.dataset.last = r.run.state + r.run.run + (r.run.blocked ? 'b' : '');
      await ctx.reload();
      if (st) paintControls();
    }
  }

  // 실행 화면: 실행(회차)이 바뀔 때만 뼈대를 새로 만들고, 기록은 새 줄만 덧붙인다(스크롤 위치 유지)
  let ui = null;
  function skeleton(r) {
    const chip = h('span', { class: 'chip' });
    const meta = h('span', { class: 'small muted' });
    const elapsed = h('span', { class: 'elapsed' });
    const live = h('span', { class: 'live-dot', title: '실행 중' });
    const actions = h('div', { class: 'row' });
    const msg = h('div');
    const imp = h('div', { class: 'stack tight' });
    const tok = h('div', { class: 'small muted' });
    const log = h('div', { class: 'codex-log', role: 'log', 'aria-live': 'off', tabindex: '0', 'aria-label': 'Codex 실시간 기록' });
    const jump = h('button', { class: 'btn sm primary log-jump hidden', onclick: () => { setFollow(true); } }, '최신 기록으로');
    const fol = h('input', { type: 'checkbox', checked: follow, onchange: (e) => setFollow(e.target.checked) });
    const count = h('span', { class: 'faint' });
    const raw = h('div');
    const after = h('div', { class: 'row', style: { flexWrap: 'wrap' } });
    let auto = false;
    log.addEventListener('scroll', () => {
      if (auto) { auto = false; return; }
      const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 24;
      if (!atBottom && follow) setFollow(false, true);
      else if (atBottom && !follow) setFollow(true, true);
    }, { passive: true });
    const scrollEnd = () => { auto = true; log.scrollTop = log.scrollHeight; };
    function setFollow(v, fromScroll = false) {
      follow = v; fol.checked = v;
      try { localStorage.setItem('bl_log_follow', v ? '1' : '0'); } catch { /* 없음 */ }
      if (v) { jump.classList.add('hidden'); if (!fromScroll) scrollEnd(); }
    }
    const el = h('div', { class: 'panel flat stack' },
      h('div', { class: 'run-head' },
        h('div', { class: 'row' }, live, chip, meta),
        h('div', { class: 'row' }, h('span', { class: 'small muted' }, '경과'), elapsed, actions)),
      msg, imp, tok,
      h('div', { class: 'log-bar' }, h('span', {}, '실시간 기록 ', count), h('label', { class: 'check' }, fol, '새 기록 따라가기')),
      h('div', { class: 'log-wrap' }, log, jump),
      raw, after);
    put(runBox, el);
    return { key: `${r.run}:${r.started}`, chip, meta, elapsed, live, actions, msg, imp, tok, log, jump, count, raw, after, n: 0, lastT: -1, scrollEnd, el };
  }

  function paintRun(r) {
    if (!r || r.state === 'idle') { put(runBox); ui = null; clearInterval(tickT); return; }
    const key = `${r.run}:${r.started}`;
    if (!ui || ui.key !== key) ui = skeleton(r);
    const active = ACTIVE.includes(r.state);
    const imp = r.import || {};
    const missingThumb = (imp.missing || []).some(x => x.startsWith('썸네일'));
    ui.chip.className = `chip ${STATE_CHIP[r.state] || ''}`;
    ui.chip.textContent = r.label;
    ui.live.classList.toggle('hidden', !active);
    ui.meta.textContent = `회차 ${r.run} · ${r.kind === 'revise' ? '수정 요청(대상 선택)' : r.kind === 'revision' ? '부분 수정' : '처음 제작'} · ${r.model || 'CLI 기본 모델'}${r.effort ? ' ' + effortLabel(r.effort) : ''} · 시작 ${fmtDate(new Date(r.started * 1000).toISOString())}`;
    // 경과 시간: 서버가 알려준 실제 시작 시각 기준(진행률 아님)
    clearInterval(tickT);
    const base = r.elapsed, at = Date.now();
    const paintClock = () => { ui && (ui.elapsed.textContent = clock(active ? base + (Date.now() - at) / 1000 : base)); };
    paintClock();
    if (active) tickT = setInterval(paintClock, 1000);
    put(ui.actions, active && r.state === 'running' ? h('button', { class: 'btn danger sm', onclick: async () => {
      if (!await confirmDialog('Codex 작업 취소', '실행 중인 Codex 작업을 취소할까요?\n이미 만들어진 결과 파일은 지우지 않고 남겨 둡니다.', '작업 취소', true)) return;
      const c = await api.post(`/api/jobs/${ctx.job.id}/codex/cancel`);
      toast(c.kill_confirmed === false ? '프로세스 종료를 확인하지 못했습니다.' : '작업을 취소했습니다(프로세스 종료 확인).', c.kill_confirmed === false ? 'error' : 'ok', 6000); poll();
    } }, '작업 취소') : null);
    put(ui.msg,
      active ? h('div', { class: 'small muted' }, '진행률은 Codex가 알려주지 않아 표시하지 않습니다. 아래 기록은 실제로 확인된 단계만 보여줍니다.') : null,
      r.message ? h('div', { class: `callout small ${r.state === 'failed' || r.blocked ? 'err' : ['partial', 'review'].includes(r.state) ? 'warn' : r.state === 'done' ? 'ok' : ''}` }, r.message) : null,
      r.guard_error ? h('div', { class: 'callout warn small' }, '프로세스 보호 기록을 저장하지 못했습니다. 이 상태에서 프로그램을 강제로 끄면 다음 실행 때 남은 Codex 프로세스를 보호하지 못할 수 있습니다. 작업이 끝날 때까지 프로그램을 켜 두세요.') : null,
      r.blocked ? h('div', { class: 'small', style: { color: 'var(--err)' } }, `종료를 확인하지 못한 프로세스: ${(r.alive_pids || []).join(', ') || '확인 중'} — 이 회차는 정리·삭제할 수 없습니다. 다시 취소하면 종료를 재확인합니다.`) : null);
    put(ui.imp,
      imp.scope_review?.available ? h('details', { open: !!imp.scope_review.outside_lines }, h('summary', { class: 'small', style: { cursor: 'pointer' } }, `수정 전과 비교: 바뀐 줄 ${imp.scope_review.changed_lines}개${imp.scope_review.has_selection ? ` · 고칠 부분 밖 ${imp.scope_review.outside_lines}줄` : ''}`),
        h('pre', { class: 'small codex-raw' }, imp.scope_review.diff || '(차이 없음)')) : null,
      imp.imported?.length || imp.skipped?.length || imp.missing?.length ? h('div', { class: 'small' },
        imp.imported?.length ? h('div', {}, h('span', { style: { color: 'var(--ok)' } }, '가져옴: '), imp.imported.join(', ')) : null,
        imp.missing?.length ? h('div', { style: { color: 'var(--warn)' } }, '없음: ', imp.missing.join(', ')) : null,
        imp.skipped?.length ? h('div', { class: 'muted' }, '가져오지 않음: ', imp.skipped.join(' / ')) : null) : null);
    ui.tok.textContent = `토큰(참고): ${fmtTok(r.usage)}`;
    // 기록: 새 줄만 덧붙임(서버는 최근 300줄 보관)
    const lines = r.log || [];
    const sig = (l) => `${l.t}|${l.msg}`;
    let from = 0;
    if (ui.lastSig) {
      const i = lines.map(sig).lastIndexOf(ui.lastSig);
      from = i >= 0 ? i + 1 : lines.findIndex(l => l.t > ui.lastT);
      if (from < 0) from = lines.length;
    }
    const newOnes = lines.slice(from);
    if (newOnes.length) {
      ui.lastSig = sig(lines[lines.length - 1]);
      const frag = document.createDocumentFragment();
      for (const l of newOnes) {
        const lv = lvOf(l.msg);
        frag.append(h('div', { class: lv ? `lv-${lv}` : '' }, h('span', { class: 't' }, clock(l.t)), l.msg));
      }
      ui.log.append(frag);
      ui.n += newOnes.length;
      ui.lastT = lines[lines.length - 1].t;
      while (ui.log.childElementCount > 600) ui.log.firstElementChild.remove();
      if (follow) ui.scrollEnd(); else ui.jump.classList.remove('hidden');
    }
    ui.count.textContent = lines.length ? `(${lines.length}줄)` : '(아직 기록 없음)';
    put(ui.raw, h('details', {}, h('summary', { class: 'small', style: { cursor: 'pointer' } }, '기술 기록(JSONL 원본·오류 출력)'),
      h('pre', { class: 'small muted codex-raw' }, (r.raw_tail || []).join('\n') || '(없음)'),
      r.stderr_tail?.length ? h('pre', { class: 'small muted codex-raw' }, r.stderr_tail.join('\n')) : null,
      r.parse_errors ? h('div', { class: 'small', style: { color: 'var(--warn)' } }, `해석하지 못한 출력 줄 ${r.parse_errors}개`) : null));
    put(ui.after, !active ? [
      ['done', 'partial', 'review'].includes(r.state) && r.kind === 'revise' ? h('button', { class: 'btn primary sm', onclick: () => { try { sessionStorage.setItem('bl_result_tab', 'revise'); } catch { /* 없음 */ } ctx.go('result'); } }, '수정 전·후 비교하러 가기') : null,
      ['done', 'partial', 'review'].includes(r.state) && r.kind !== 'revise' ? h('button', { class: 'btn primary sm', onclick: () => ctx.go('result') }, '결과·검수로 이동') : null,
      r.blocked ? h('button', { class: 'btn danger sm', onclick: async () => { const c = await api.post(`/api/jobs/${ctx.job.id}/codex/cancel`); toast(c.kill_confirmed ? '프로세스 종료를 확인했습니다.' : '아직 종료를 확인하지 못했습니다.', c.kill_confirmed ? 'ok' : 'error', 6000); poll(); } }, '종료 다시 확인') : null,
      missingThumb && imp.generated_images > 0 ? h('button', { class: 'btn primary sm', onclick: () => { try { sessionStorage.setItem('bl_result_tab', 'thumbnail'); } catch { /* 없음 */ } ctx.go('result'); } }, `썸네일 후보 ${imp.generated_images}장 보기 (AI 호출 없음)`) : null,
      missingThumb ? h('button', { class: 'btn sm', onclick: () => thumbVia('work') }, '썸네일만 Work로 이어서 만들기') : null,
      missingThumb && st?.ready ? h('button', { class: 'btn sm', onclick: () => thumbVia('codex') }, '썸네일만 Codex로 다시 시도') : null,
      ['failed', 'cancelled'].includes(r.state) && st?.ready ? h('button', { class: 'btn sm', onclick: () => run({ which: 'new' }) }, '다시 시도 (새 회차)') : null,
      ['failed', 'cancelled', 'partial', 'review'].includes(r.state) ? h('button', { class: 'btn ghost sm', onclick: switchToWork }, 'ChatGPT Work 방식으로 전환') : null] : null);
  }

  async function thumbVia(mode) {
    const part = (ctx.job.drafts[0]?.part) || 1;
    try {
      if (mode === 'codex' && !await confirmRun(ctx, st, picker, { kind: 'revision', part, scope: 'thumbnail' })) { toast('취소했습니다. AI를 호출하지 않았습니다.'); return; }
      const choice = mode === 'codex' ? picker.value() : null;
      const r = await api.post(`/api/jobs/${ctx.job.id}/revision`, { part, scope: 'thumbnail', mode, request: '본문은 그대로 두고, 확정 썸네일 예시와 같은 디자인으로 이 편의 썸네일을 새로 만들어주세요.', manuscript: ctx.job.drafts[0]?.manuscript || '' });
      if (mode === 'codex') {
        await startCodex(ctx.job.id, { which: 'current', ...choice });
        toast('썸네일만 Codex로 다시 만드는 중입니다.', 'ok'); poll();
      } else {
        await ctx.reload();
        await modal('썸네일 제작 요청 준비 완료 (ChatGPT Work)', h('div', { class: 'stack' },
          h('p', { class: 'small', style: { margin: 0 } }, `회차 ${r.run} · ChatGPT Work에서 제작 폴더를 열고 아래 지시문을 실행하세요. 본문은 바뀌지 않습니다.`),
          h('div', { class: 'cmd' }, h('span', {}, r.instruction), h('button', { class: 'btn sm', onclick: () => copyText(r.instruction) }, '복사'))),
        [{ label: '확인', value: true, kind: 'primary' }]);
      }
    } catch (e) { toast(e.message, 'error', 8000); }
  }

  async function switchToWork() {
    if (!await confirmDialog('ChatGPT Work 방식으로 전환', '이 작업의 제작 방식을 ChatGPT Work(폴더 방식)로 바꿀까요?\n질문지·사진·결과는 그대로이며, 앱이 Work를 대신 실행하지 않습니다.', '전환')) return;
    await api.patch(`/api/jobs/${ctx.job.id}`, { mode: 'work' });
    toast('ChatGPT Work 방식으로 바꿨습니다. 질문지·사진·결과는 그대로입니다.', 'ok', 6000);
    await ctx.reload();
    location.reload();
  }

  function paintHistory(hist) {
    if (!hist?.length) { put(histBox); return; }
    put(histBox, h('details', {}, h('summary', { class: 'small', style: { cursor: 'pointer' } }, `Codex 실행 기록 ${hist.length}건 (모델·추론·시간·토큰)`),
      h('table', { class: 'tbl small' },
        h('thead', {}, h('tr', {}, ['회차', '종류', '모델 · 추론', '시간', '토큰(참고)', '결과'].map(t => h('th', {}, t)))),
        h('tbody', {}, hist.map(x => h('tr', {},
          h('td', {}, x.run), h('td', {}, x.kind === 'revise' ? '수정 요청' : x.kind === 'revision' ? `수정(${x.scope || ''})` : '처음'),
          h('td', {}, `${x.model} · ${effortLabel(x.effort)}`), h('td', {}, fmtSec(x.seconds || 0)),
          h('td', {}, fmtTok(x.usage)), h('td', {}, ({ done: '완료', partial: '부분 완료', review: '검수 필요', failed: '실패', cancelled: '취소' })[x.state] || x.state)))))));
  }

  loadStatus(false);
  poll();
  return () => { stopped = true; clearTimeout(timer); clearInterval(tickT); };
}
