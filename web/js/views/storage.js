// 제작 공간 관리(v0.4.0): 실제 파일 크기만 보여준다(가짜 최대 용량 없음). 하드 링크를 고려해 ‘실제로 비는 공간’을 따로 계산한다.
import { api } from '../api.js';
import { h, put, fmtSize, fmtDate, toast, confirmDialog } from '../ui.js';
import { icon } from '../art.js';
import { openCleanup } from './job_extras.js';

export async function renderStorage(view) {
  const box = h('div', { class: 'stack', style: { gap: '16px' } });
  let filter = 'all';

  async function load() {
    let s;
    try { s = await api.get('/api/storage'); } catch (e) { put(box, h('div', { class: 'callout err' }, e.message)); return; }
    const used = s.work.bytes + s.results.bytes + s.db_bytes + (s.backups?.bytes || 0);
    const pct = (b) => used ? `${Math.max(b ? 1.5 : 0, (b / used) * 100)}%` : '0%';
    const jobs = s.jobs.filter(j => filter === 'all' || (filter === 'recommend' ? j.recommend : filter === 'protect' ? j.protect.length : j.work.bytes > 0));
    put(box,
      h('div', { class: 'stat-row' },
        h('div', { class: 'stat' }, h('div', { class: 'k' }, '임시 작업 자료 (data/work)'), h('div', { class: 'v' }, fmtSize(s.work.bytes)), h('div', { class: 'small faint' }, `${s.work.files.toLocaleString()}개 파일`)),
        h('div', { class: 'stat' }, h('div', { class: 'k' }, '최종 결과 (정리 대상 아님)'), h('div', { class: 'v' }, fmtSize(s.results.bytes)), h('div', { class: 'small faint' }, `${s.results.files.toLocaleString()}개 파일`)),
        h('div', { class: 'stat' }, h('div', { class: 'k' }, '정리하면 실제로 비는 공간'), h('div', { class: 'v', style: { color: 'var(--primary)' } }, fmtSize(s.freeable_total)), h('div', { class: 'small faint' }, '하드 링크·실행 중 폴더 제외')),
        h('div', { class: 'stat' }, h('div', { class: 'k' }, '디스크 남은 공간'), h('div', { class: 'v' }, s.disk?.free != null ? fmtSize(s.disk.free) : '-'), h('div', { class: 'small faint' }, s.disk?.total ? `전체 ${fmtSize(s.disk.total)} (운영체제 값)` : ''))),
      h('div', { class: 'panel stack' },
        h('div', { class: 'panel-title', style: { marginBottom: 0 } }, h('h2', {}, '데이터 폴더 구성'), h('span', { class: 'small muted' }, s.data_dir)),
        h('div', { class: 'meter', role: 'img', 'aria-label': `임시 ${fmtSize(s.work.bytes)}, 결과 ${fmtSize(s.results.bytes)}, 데이터베이스 ${fmtSize(s.db_bytes)}` },
          h('i', { class: 'm-work', style: { width: pct(s.work.bytes) } }), h('i', { class: 'm-res', style: { width: pct(s.results.bytes) } }), h('i', { class: 'm-db', style: { width: pct(s.db_bytes + (s.backups?.bytes || 0)) } })),
        h('div', { class: 'legend' },
          h('span', {}, h('i', { style: { background: 'var(--warn)' } }), `임시 ${fmtSize(s.work.bytes)}`),
          h('span', {}, h('i', { style: { background: 'var(--primary)' } }), `결과 ${fmtSize(s.results.bytes)}`),
          h('span', {}, h('i', { style: { background: '#7BA7E0' } }), `데이터베이스·백업 ${fmtSize(s.db_bytes + (s.backups?.bytes || 0))}`)),
        h('p', { class: 'small muted', style: { margin: 0 } }, '막대는 이 앱 데이터 폴더 안의 비율입니다(디스크 전체 대비 아님). ', s.note)),
      h('div', { class: 'panel stack' },
        h('div', { class: 'panel-title', style: { marginBottom: 0 } }, h('h2', {}, '작업별 사용량'),
          h('div', { class: 'row' }, ...[['all', '전체'], ['has', '임시 자료 있음'], ['recommend', '정리 권장'], ['protect', '보호 중']].map(([k, l]) =>
            h('button', { class: `tab ${filter === k ? 'active' : ''}`, onclick: () => { filter = k; load(); } }, l)))),
        jobs.length ? h('div', { class: 'table-wrap', style: { border: 0 } }, h('table', { class: 'tbl' },
          h('thead', {}, h('tr', {}, h('th', {}, '작업'), h('th', { class: 'r' }, '임시 자료'), h('th', { class: 'r' }, '실제 확보'), h('th', { class: 'r' }, '결과'), h('th', {}, '상태'), h('th', {}))),
          h('tbody', {}, jobs.map(j => h('tr', {},
            h('td', {}, h('a', { href: `#/job/${j.id}/finish`, style: { fontWeight: 650, textDecoration: 'none' } }, j.title), h('div', { class: 'small faint' }, `${fmtDate(j.updated_at)}${j.cleaned_at ? ` · ${fmtDate(j.cleaned_at)} 정리됨` : ''}`)),
            h('td', { class: 'r num' }, j.work.bytes ? fmtSize(j.work.bytes) : '-'),
            h('td', { class: 'r num' }, j.work.bytes ? fmtSize(j.work.freeable) : '-', j.work.linked ? h('div', { class: 'small faint' }, `공유 ${fmtSize(j.work.linked)}`) : null),
            h('td', { class: 'r num' }, j.results.bytes ? fmtSize(j.results.bytes) : '-'),
            h('td', { class: 'small' },
              h('div', { class: 'row', style: { gap: '4px' } },
                h('span', { class: `chip ${j.publish_status === '게시완료' ? 'ok' : ''}` }, j.publish_status),
                h('span', { class: `chip ${j.saved ? 'ok' : 'warn'}` }, j.saved ? '저장됨' : '저장 전'),
                j.recommend ? h('span', { class: 'chip teal' }, '정리 권장') : null),
              j.protect.map(p => h('div', { style: { color: 'var(--err)' } }, `보호: ${p}`)),
              j.notes.map(n => h('div', { class: 'faint' }, n))),
            h('td', { class: 'r' }, j.work.bytes && !j.protect.length ? h('button', { class: `btn sm ${j.recommend ? 'primary' : ''}`, onclick: () => openCleanup(j.id, () => load()) }, '정리') : null)))))) : h('p', { class: 'muted' }, '해당하는 작업이 없습니다.')),
      s.orphans.length ? h('div', { class: 'panel stack' },
        h('h2', { style: { margin: 0 } }, '작업 목록에 없는 임시 폴더'),
        h('p', { class: 'small muted', style: { margin: 0 } }, '지운 작업이 남긴 폴더 등입니다. 결과 폴더·PC 원본과 겹치면 지우지 않습니다.'),
        h('table', { class: 'tbl small' }, h('tbody', {}, s.orphans.map(o => h('tr', {},
          h('td', {}, o.name), h('td', { class: 'r num' }, fmtSize(o.bytes)), h('td', { class: 'r num' }, `실제 확보 ${fmtSize(o.freeable)}`),
          h('td', { class: 'r' }, h('button', { class: 'btn danger sm', onclick: async () => {
            if (!await confirmDialog('임시 폴더 삭제', `${o.name} (${fmtSize(o.bytes)})를 삭제할까요? 되돌릴 수 없습니다.`, '삭제', true)) return;
            try { const r = await api.post(`/api/temp/orphans/${encodeURIComponent(o.name)}/remove?confirm=true`); toast(`${fmtSize(r.freed)}를 정리했습니다.`, 'ok'); load(); } catch (e) { toast(e.message, 'error', 8000); }
          } }, '삭제'))))))) : null,
      h('div', { class: 'panel stack small' },
        h('h3', { style: { margin: 0 } }, 'ChatGPT 라이브러리·서버 파일'),
        h('ul', { class: 'info-list' },
          h('li', {}, icon('info'), h('span', {}, 'Codex·Work가 ChatGPT 라이브러리(클라우드)에 파일을 남기는지는 공식 문서로 확인하지 못했습니다(미확인). 이 앱은 그 파일을 조회·삭제할 수 없습니다.')),
          h('li', {}, icon('shield'), h('span', {}, '이 화면에서 정리하는 것은 이 PC의 data/work 임시 자료뿐입니다. 로컬을 지워도 ChatGPT 쪽 기록은 지워지지 않습니다.')),
          h('li', {}, icon('folder'), h('span', {}, 'ChatGPT 사용량이나 라이브러리 용량은 공식 조회 방법이 없어 표시하지 않습니다. 필요하면 ChatGPT에서 직접 확인하세요.'))),
        h('div', {}, h('a', { class: 'btn sm', href: 'https://chatgpt.com/library', target: '_blank', rel: 'noopener noreferrer' }, 'ChatGPT 라이브러리 열기 (브라우저)'))));
  }

  view.append(h('div', { class: 'page-head' },
    h('div', {}, h('h1', {}, '제작 공간 관리'), h('p', {}, '이 PC에 저장된 실제 사용량입니다. 정리 전에 대상을 확인하고, 필요한 항목만 골라 지울 수 있습니다.')),
    h('button', { class: 'btn', onclick: () => load() }, '다시 계산')), box);
  await load();
}
