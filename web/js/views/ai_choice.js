// v1.0.0 블로그 회차에 묶이지 않은 제작(인스타툰·스레드)의 AI 확인 창 부품 — 추천 모델·강도 + 직접 고르기 + 추천값 복원.
// 고른 모델로만 실행한다(확인할 수 없는 모델이면 시작하지 않음 — 앱이 다른 모델로 바꾸지 않는다).
import { api } from '../api.js';
import { h, put, toast } from '../ui.js';
import { modelPicker, effortLabel } from './codex_panel.js';

export async function aiPicker(task) {
  const [cx, ch] = await Promise.all([api.get('/api/codex/status').catch(() => null), api.get(`/api/ai/choice?task=${encodeURIComponent(task)}`)]);
  const rec = ch.recommend;
  const st = cx ? { ...cx, models: { ...(cx.models || {}), recommended: rec.model ? { model: rec.model, effort: rec.effort } : cx.models?.recommended } } : { models: { models: [] } };
  let p = modelPicker(st, { model: rec.model || undefined, effort: rec.effort || undefined, explicit: false });
  const holder = h('div', {}, p.el);
  const reset = () => { p = modelPicker(st, { model: rec.model || '', effort: rec.effort || '', explicit: true }); put(holder, p.el); toast('추천값으로 되돌렸습니다.', 'info'); };
  const el = h('div', { class: 'stack tight' },
    h('div', { class: 'callout small stack tight' },
      h('strong', {}, `추천(${rec.label}): ${rec.model_name || 'CLI 기본 모델'} · ${rec.effort ? effortLabel(rec.effort) : '모델 기본'}`),
      h('div', {}, rec.reason), rec.note ? h('div', { class: 'muted' }, rec.note) : null),
    holder, h('div', { class: 'row' }, h('button', { class: 'btn ghost sm', type: 'button', onclick: reset }, '추천값으로 복원')));
  return { el, task: ch.task, ready: () => p.ready(), value: () => p.value() };
}

export function pickerOk(pk) {
  if (pk.ready()) return true;
  toast('모델을 먼저 고르세요. 확인할 수 없는 모델로 바꿔 실행하지 않습니다.', 'warn', 8000);
  return false;
}

export function errText(e) {
  const d = e?.data?.detail;
  if (d && typeof d === 'object') return [d.message, ...(d.problems || []).slice(0, 6)].filter(Boolean).join('\n');
  return e?.message || String(e);
}
