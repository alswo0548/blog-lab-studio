import { api } from '../api.js';
import { h, clear, toast, debounce, fmtDate, put } from '../ui.js';
import { mountReusePanel } from './reuse_picker.js';

// Excel 질문지를 그대로 옮긴 입력 폼. 키 = "시트!셀" (Excel 가져오기/내보내기와 동일)
export async function renderForm(root, ctx) {
  const job = ctx.job;
  const schema = ctx.cat.questions;
  const answers = { ...(job.answers || {}) };
  const extra = { active_days: 1, extra_rows: {}, ...(job.extra || {}) };
  const hasDays = schema.sheets.some(s => s.repeat_group);
  const maxDays = schema.sheets.filter(s => s.repeat_group).length;
  let sheetName = schema.sheets[0].name;
  let dirty = false;

  const saveState = h('span', { class: 'small muted' }, job.updated_at ? `저장됨 ${fmtDate(job.updated_at)}` : '');
  const save = debounce(async () => {
    if (!dirty) return;
    dirty = false;
    saveState.textContent = '저장 중…';
    try {
      const r = await api.put(`/api/jobs/${job.id}/answers`, { answers, extra });
      saveState.textContent = `자동 저장됨 ${fmtDate(r.updated_at)}`;
    } catch (e) { dirty = true; saveState.textContent = '저장 실패'; toast('답변 저장 실패: ' + e.message, 'error'); }
  }, 700);
  const set = (key, v) => {
    if (v && String(v).trim()) answers[key] = v; else delete answers[key];
    dirty = true; save(); paintStatus(); refreshComputed();
  };
  const refreshComputed = () => {
    const sh = schema.sheets.find(s => s.name === sheetName);
    for (const b of sh.blocks) {
      if (b.input !== 'computed') continue;
      const el = sheetBox.querySelector(`[data-computed="${CSS.escape(`${sh.name}!${b.cell}`)}"]`);
      if (el) el.textContent = computed(sh, b) || '—';
    }
  };

  const visibleSheets = () => schema.sheets.filter(s => !s.repeat_group || s.repeat_index <= extra.active_days);
  const reqOf = (sh) => sh.blocks.filter(b => b.type === 'question' && b.kind === '필수');
  const filledReq = (sh) => reqOf(sh).filter(b => (answers[`${sh.name}!${b.cell}`] || '').trim()).length;

  const tabs = h('div', { class: 'form-sheet-tabs', role: 'tablist' });
  const sheetBox = h('div');
  const statusBox = h('div', { class: 'stack' });

  function paintTabs() {
    put(tabs, ...visibleSheets().map(sh => {
      const r = reqOf(sh).length;
      return h('button', { class: `tab ${sh.name === sheetName ? 'active' : ''}`, role: 'tab', 'aria-selected': sh.name === sheetName,
        onclick: () => { sheetName = sh.name; paintTabs(); paintSheet(); } },
        sh.name, r ? h('span', { class: 'cnt' }, `${filledReq(sh)}/${r}`) : null);
    }));
    if (hasDays && extra.active_days < maxDays) {
      tabs.append(h('button', { class: 'tab', onclick: () => { extra.active_days++; dirty = true; save(); sheetName = `${extra.active_days}일차`; paintTabs(); paintSheet(); paintStatus(); } }, '+ 일차 추가'));
    }
    if (hasDays && extra.active_days > 1) {
      tabs.append(h('button', { class: 'tab', title: '마지막 일차 탭 숨기기(입력한 답변은 보존)', onclick: () => {
        extra.active_days--; dirty = true; save();
        if (!visibleSheets().some(s => s.name === sheetName)) sheetName = visibleSheets()[0].name;
        paintTabs(); paintSheet(); paintStatus();
      } }, '− 일차 숨기기'));
    }
  }

  function paintStatus() {
    const sheets = visibleSheets().filter(s => reqOf(s).length);
    const tot = sheets.reduce((a, s) => a + reqOf(s).length, 0);
    const got = sheets.reduce((a, s) => a + filledReq(s), 0);
    put(statusBox, 
      h('div', {}, h('div', { class: 'row between' }, h('strong', {}, '필수 입력 현황'), h('span', {}, `${got} / ${tot}`)),
        h('div', { class: 'progress', style: { marginTop: '6px' } }, h('i', { style: { width: tot ? `${(got / tot) * 100}%` : '0' } }))),
      h('p', { class: 'small muted', style: { margin: 0 } }, '빈칸 확인용 개수입니다. 사실 검증이나 글의 완성도를 뜻하지 않습니다. 비워 둔 칸은 원고에서 임의로 채우지 않습니다.'),
      ...sheets.map(s => {
        const miss = reqOf(s).filter(b => !(answers[`${s.name}!${b.cell}`] || '').trim());
        return h('div', { class: 'small' }, h('div', { class: 'row between' }, h('span', {}, s.name), h('span', { class: miss.length ? 'muted' : '' }, miss.length ? `${miss.length}개 남음` : '완료')),
          miss.length ? h('div', { class: 'faint' }, miss.map(b => `${b.no}. ${b.question}`).join(' / ')) : null);
      }));
    tabs.querySelectorAll('.tab .cnt').forEach((el, i) => {
      const sh = visibleSheets()[i];
      if (sh) el.textContent = `${filledReq(sh)}/${reqOf(sh).length}`;
    });
  }

  function inputFor(b, key) {
    const v = answers[key] || '';
    const on = (e) => { set(key, e.target.value); e.target.closest('.q')?.classList.toggle('filled', !!e.target.value.trim()); };
    if (b.input === 'select') {
      return h('select', { id: key, onchange: on },
        h('option', { value: '' }, '선택 안 함'), (b.options || []).map(o => h('option', { value: o, selected: v === o }, o)),
        v && !(b.options || []).includes(v) ? h('option', { value: v, selected: true }, v) : null);
    }
    if (b.input === 'number') return h('input', { id: key, type: 'text', inputmode: 'decimal', value: v, oninput: on, placeholder: b.input_label || '숫자' });
    if (b.input === 'date') return h('input', { id: key, type: 'date', value: /^\d{4}-\d{2}-\d{2}$/.test(v) ? v : '', oninput: on });
    if (b.input === 'url') return h('input', { id: key, type: 'url', value: v, oninput: on, placeholder: 'https://' });
    if (b.input === 'text') return h('input', { id: key, type: 'text', value: v, oninput: on });
    const ta = h('textarea', { id: key, rows: Math.min(8, Math.max(2, v.split('\n').length)), oninput: (e) => { on(e); autosize(e.target); } }, v);
    return ta;
  }
  function autosize(ta) { ta.style.height = 'auto'; ta.style.height = Math.min(320, ta.scrollHeight + 2) + 'px'; }

  function computed(sh, b) {
    const num = (c) => { const x = parseFloat(String(answers[`${sh.name}!${c}`] || '').replace(/[,%\s]/g, '')); return Number.isFinite(x) ? x : null; };
    const m = (b.formula || '').match(/COUNT\(([A-Z]+)(\d+):([A-Z]+)(\d+)\)/);
    if (!m) return '';
    const vals = [];
    for (let r = +m[2]; r <= +m[4]; r++) vals.push(num(`${m[1]}${r}`));
    if (vals.some(v => v === null)) return /100%/.test(b.formula) ? `${vals.length}개 비중 입력 필요` : '';
    const sum = vals.reduce((a, v) => a + v, 0);
    if (/SUM\(/.test(b.formula) && !/100%/.test(b.formula)) return String(sum);
    return Math.abs(sum - 100) > 0.001 ? '합계 100%로 조정' : '100% 입력 완료';
  }

  function tableFor(sh, b) {
    const tkey = `${sh.name}|${b.id}`;
    const rowsExtra = extra.extra_rows[tkey] || [];
    const cell = (key, col, valueGet, valueSet) => {
      if (col.options) {
        return h('select', { 'aria-label': col.label, onchange: (e) => valueSet(e.target.value) },
          h('option', { value: '' }, ''), col.options.map(o => h('option', { value: o, selected: valueGet() === o }, o)));
      }
      return h('textarea', { rows: 1, 'aria-label': col.label, oninput: (e) => { valueSet(e.target.value); autosize(e.target); } }, valueGet());
    };
    const body = h('tbody',
      b.rows.map((r, i) => h('tr', {}, h('td', { class: 'idx' }, i + 1), b.columns.map(c => {
        const key = `${sh.name}!${c.col}${r}`;
        return h('td', {}, cell(key, c, () => answers[key] || '', (v) => set(key, v)));
      }))),
      rowsExtra.map((er, j) => h('tr', {}, h('td', { class: 'idx' }, b.rows.length + j + 1), b.columns.map(c =>
        h('td', {}, cell(null, c, () => er.values[c.col] || '', (v) => { er.values[c.col] = v; dirty = true; save(); }))),
      h('td', {}, h('button', { class: 'icon-btn', 'aria-label': '행 삭제', onclick: () => { rowsExtra.splice(j, 1); extra.extra_rows[tkey] = rowsExtra; dirty = true; save(); paintSheet(); } }, '✕')))));
    return h('div', {},
      b.title ? h('div', { class: 'section-title' }, b.title) : null,
      b.desc ? h('div', { class: 'note' }, b.desc) : null,
      h('div', { class: 'table-wrap' }, h('table', { class: 'grid' },
        h('thead', {}, h('tr', {}, h('th', {}, '#'), b.columns.map(c => h('th', {}, c.label)))), body)),
      h('button', { class: 'btn ghost sm', onclick: () => { rowsExtra.push({ values: {} }); extra.extra_rows[tkey] = rowsExtra; dirty = true; save(); paintSheet(); } }, '+ 행 추가'));
  }

  function paintSheet() {
    const sh = schema.sheets.find(s => s.name === sheetName);
    clear(sheetBox);
    for (const b of sh.blocks) {
      if (b.type === 'section') sheetBox.append(h('div', { class: 'section-title' }, b.title));
      else if (b.type === 'note') sheetBox.append(h('div', { class: 'note' }, b.text));
      else if (b.type === 'table') sheetBox.append(tableFor(sh, b));
      else if (b.type === 'question') {
        const key = `${sh.name}!${b.cell}`;
        const filled = !!(answers[key] || '').trim();
        sheetBox.append(h('div', { class: `q ${filled ? 'filled' : ''}` },
          h('div', { class: 'q-no' }, b.no),
          h('label', { class: 'q-label', for: key }, b.question,
            h('span', { class: `req ${b.kind === '필수' ? '' : 'opt'}` }, b.kind),
            b.input_label && b.input !== 'textarea' ? h('span', { class: 'faint small' }, b.input_label) : null),
          b.help ? h('div', { class: 'q-help', style: { gridColumn: 2 } }, b.help) : null,
          h('div', { class: 'q-input' }, b.input === 'computed'
            ? h('div', { class: 'note', 'data-computed': key }, computed(sh, b) || '—')
            : inputFor(b, key))));
      }
    }
    sheetBox.querySelectorAll('textarea').forEach(autosize);
  }

  // Excel 가져오기/내보내기
  const fileIn = h('input', { type: 'file', accept: '.xlsx', class: 'hidden', onchange: async (e) => {
    const f = e.target.files[0]; if (!f) return;
    const fd = new FormData(); fd.append('file', f);
    try {
      await save.flush();
      const r = await api.form(`/api/jobs/${job.id}/excel/import`, fd);
      toast(`Excel에서 답변 ${r.imported}개를 가져왔습니다.`, 'ok');
      r.warnings.forEach(w => toast(w, 'warn', 6000));
      const j = await ctx.reload();
      Object.keys(answers).forEach(k => delete answers[k]);
      Object.assign(answers, j.answers);
      Object.assign(extra, j.extra);
      paintTabs(); paintSheet(); paintStatus();
    } catch (er) { toast(er.message, 'error'); }
    e.target.value = '';
  } });

  const guide = schema.guide?.length ? h('details', { class: 'panel', style: { marginBottom: '14px' } },
    h('summary', { style: { cursor: 'pointer', fontWeight: 600 } }, '질문지 사용안내 (원본 Excel ‘사용안내’ 시트)'),
    h('div', { class: 'small muted', style: { marginTop: '10px', whiteSpace: 'pre-line' } }, schema.guide.join('\n'))) : null;

  // v0.9.1 FIX-03: 재사용 작업은 질문지 위에서 원본 후보를 먼저 고른다(후보별 질문은 그 화면에서 부족한 것만)
  const reuseBox = h('div', { class: 'panel stack hidden', style: { marginBottom: '14px' } });
  if (ctx.cat.id === 'reuse') mountReusePanel(reuseBox, job.id);
  root.append(h('div', { class: 'split' },
    h('div', {}, reuseBox, guide, h('div', { class: 'panel' },
      h('div', { class: 'row between', style: { marginBottom: '12px' } }, tabs, saveState),
      sheetBox)),
    h('div', { class: 'sticky stack' },
      h('div', { class: 'panel stack' }, statusBox),
      h('div', { class: 'panel stack' },
        h('h3', {}, 'Excel 질문지'),
        h('p', { class: 'small muted', style: { margin: 0 } }, '원본 질문지 양식 그대로 주고받습니다. 원본 파일은 수정하지 않고 사본에 답변을 채웁니다.'),
        h('div', { class: 'row' },
          h('button', { class: 'btn sm', onclick: () => fileIn.click() }, 'Excel 가져오기'),
          h('a', { class: 'btn sm', href: `/api/jobs/${job.id}/excel/export`, onclick: () => save.flush() }, 'Excel 내보내기')), fileIn),
      h('button', { class: 'btn primary', onclick: async () => { await save.flush(); ctx.go('media'); } }, '다음: 사진·영상 등록'))));

  paintTabs(); paintSheet(); paintStatus();
  return () => save.flush();
}
