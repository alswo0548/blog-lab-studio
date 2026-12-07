// 로컬 서버 API 호출
async function req(method, url, body, isForm) {
  const opt = { method, headers: {} };
  if (body !== undefined) {
    if (isForm) opt.body = body;
    else { opt.body = JSON.stringify(body); opt.headers['Content-Type'] = 'application/json'; }
  }
  const r = await fetch(url, opt);
  const ct = r.headers.get('content-type') || '';
  const data = ct.includes('json') ? await r.json() : await r.text();
  if (!r.ok) {
    const msg = (data && data.detail) ? (typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail)) : `요청 실패 (${r.status})`;
    const err = new Error(msg);
    err.status = r.status;
    err.data = data;  // v0.4.1: 화면이 오류 종류(code)에 따라 선택 창을 띄울 수 있게
    throw err;
  }
  return data;
}

export const api = {
  get: (u) => req('GET', u),
  post: (u, b) => req('POST', u, b ?? {}),
  put: (u, b) => req('PUT', u, b),
  patch: (u, b) => req('PATCH', u, b),
  del: (u) => req('DELETE', u),
  form: (u, fd) => req('POST', u, fd, true),
};

const catCache = new Map();
export async function category(cid, fresh = false) {
  if (fresh || !catCache.has(cid)) catCache.set(cid, await api.get(`/api/categories/${cid}`));
  return catCache.get(cid);
}
export function invalidateCategory(cid) { catCache.delete(cid); }
// v0.9.0: 작업이 쓰는 카테고리 정보(제작 기준 버전에 고정된 작업은 그 버전의 질문지·검수 규칙)
export async function jobCategory(jobId) { return api.get(`/api/jobs/${jobId}/category`); }

export function download(url) {
  const a = document.createElement('a');
  a.href = url; a.download = '';
  document.body.append(a); a.click(); a.remove();
}
