import { api } from '../api.js';
import { h, toast, copyText, modal, put } from '../ui.js';
import { modelPicker, startCodex, confirmRun } from './codex_panel.js';

// 썸네일 부분 수정 요청 예시(누르면 요청 칸에 추가) — 편집기가 아니라 Work 지시문에 그대로 전달된다
export const THUMB_PRESETS = [
  '타이틀 글꼴만 기존 확정 예시와 같은 스타일로 수정',
  '여행 기간·일차 글꼴만 기존 예시와 같은 스타일로 수정',
  '하단 보조 문구 글꼴만 기존 예시와 같은 스타일로 수정',
  '사진 경계선만 기존 예시처럼 수정',
  '타이틀 위치와 크기만 기존 예시에 맞게 수정',
  '특정 사진만 교체: (칸) → (사진 파일명)',
];

// 부분 수정 요청(원고·썸네일) → 새 회차 지시문. 썸네일은 항상 ChatGPT Work가 만든다.
export async function requestRevision(ctx, job, part, { scope = 'manuscript', manuscript = '', memo = '', selection = '' } = {}) {
  const mode = job.mode || 'work';
  const hasThumb = !!job.thumbnails?.[part]?.exists;
  const scopes = mode === 'claude'
    ? [['manuscript', '원고 (Claude Code)'], ['thumbnail', hasThumb ? '썸네일 (ChatGPT Work)' : '썸네일 제작 (ChatGPT Work)']]
    : [['manuscript', '원고'], ['thumbnail', hasThumb ? '썸네일' : '썸네일 제작'], ['both', '원고 + 썸네일']];
  let cur = scopes.some(([k]) => k === scope) ? scope : 'manuscript';
  const req = h('textarea', { class: 'field', rows: 5, placeholder: '예: 2번째 소제목 아래 문단을 더 짧게 / 타이틀 글꼴만 기존 예시와 같은 스타일로' });
  const sel = h('textarea', { class: 'field', rows: 3, placeholder: '고칠 부분(선택) — 원고에서 선택한 문장이 자동으로 들어갑니다.' }, selection);
  const scopeBox = h('div', { class: 'row' });
  const presetBox = h('div', { class: 'row', style: { flexWrap: 'wrap', gap: '6px' } });
  const paint = () => {
    put(scopeBox, ...scopes.map(([k, l]) => h('button', { class: `btn sm ${k === cur ? 'primary' : ''}`, onclick: () => { cur = k; paint(); } }, l)));
    const thumb = cur !== 'manuscript';
    put(presetBox, ...(thumb ? [h('span', { class: 'small muted' }, '자주 쓰는 썸네일 요청:'), ...THUMB_PRESETS.map(t => h('button', { class: 'btn ghost sm', onclick: () => {
      req.value = (req.value.trim() ? req.value.trim() + '\n' : '') + t; req.focus();
    } }, t))] : []));
    sel.style.display = cur === 'thumbnail' ? 'none' : '';
  };
  paint();
  const ok = await modal(`${part}편 부분 수정 요청`, h('div', { class: 'stack' },
    h('p', { class: 'small muted', style: { margin: 0 } }, '현재 결과물과 요청을 새 회차 지시문으로 만듭니다. 요청 범위 밖은 그대로 두도록 지시하며, 썸네일만 고칠 때는 본문·생성 이미지·GIF를 바꾸지 않도록 지시합니다. 결과를 가져오면 새 기록으로 저장되고 이전 결과는 남습니다.'),
    h('div', { class: 'small' }, '수정할 결과물'), scopeBox, presetBox, req, sel),
  [{ label: '취소', value: false }, { label: '수정 요청 만들기', value: true, kind: 'primary' }]);
  if (!ok) return;
  if (!req.value.trim()) { toast('수정 요청 내용을 적어주세요.', 'warn'); return; }
  try {
    const r = await api.post(`/api/jobs/${job.id}/revision`, { part, manuscript, memo, request: req.value, scope: cur, selection: cur === 'thumbnail' ? '' : sel.value });
    if (r.mode === 'codex') {  // Codex 자동 제작: 낮은 추론 강도로 바로 실행할 수 있게
      const st = await api.get('/api/codex/status').catch(() => null);
      const picker = st ? modelPicker(st, { model: st.settings?.codex_model || undefined, effort: st.settings?.codex_revision_effort || 'low', revision: true }) : null;
      const goNow = await modal('수정 요청 준비 완료 (Codex)', h('div', { class: 'stack' },
        h('p', { class: 'small', style: { margin: 0 } }, `회차 ${r.run} · 요청 범위 밖 결과물은 바꾸지 않도록 지시했습니다. 부분 수정은 낮은 추론 강도로 시작해도 됩니다.`),
        picker ? picker.el : h('p', { class: 'small muted' }, 'Codex 상태를 확인하지 못했습니다.'),
        st && !st.ready ? h('div', { class: 'callout warn small' }, st.auth?.detail || 'Codex를 실행할 수 없습니다.') : null),
      [{ label: '나중에', value: false }, { label: 'Codex로 바로 실행', value: true, kind: 'primary' }]);
      if (goNow && st?.ready) {
        await ctx.reload();
        if (await confirmRun(ctx, st, picker, { kind: 'revision', part, scope: cur })) {
          try { await startCodex(job.id, { which: 'current', ...picker.value() }); toast('Codex 수정 작업을 시작했습니다.', 'ok'); } catch (e) { toast(e.message, 'error', 8000); }
        } else toast('취소했습니다. AI를 호출하지 않았습니다. 준비된 수정 요청은 제작 자료 단계에서 실행할 수 있습니다.');
      }
      ctx.go('generate');
      return r;
    }
    const go = await modal('수정 요청 준비 완료', h('div', { class: 'stack' },
      h('p', { class: 'small', style: { margin: 0 } }, `회차 ${r.run} · ${r.mode === 'work' ? 'ChatGPT Work' : r.mode === 'claude' ? 'Claude Code' : '외부 AI'} · 결과 저장 위치: 회차/${r.run}/결과`),
      r.mode === 'manual' ? h('div', { class: 'stack' }, h('p', { class: 'small muted', style: { margin: 0 } }, '아래 요청문을 대화창에 붙여 넣고, 썸네일 수정이면 현재 썸네일과 확정 예시 이미지를 함께 첨부하세요.'),
        h('button', { class: 'btn sm', onclick: () => copyText(r.combined) }, '수정 요청문 복사'))
        : h('div', { class: 'cmd' }, h('span', {}, r.instruction), h('button', { class: 'btn sm', onclick: () => copyText(r.instruction) }, '복사'))),
    [{ label: '닫기', value: false }, { label: '제작 자료 단계로', value: true, kind: 'primary' }]);
    if (go) ctx.go('generate');
    return r;
  } catch (e) { toast(e.message, 'error'); }
}
