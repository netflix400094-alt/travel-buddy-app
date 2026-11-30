// Thin API client. The trip object is intentionally loosely typed: it is a growing document
// that every agent adds to, and the UI renders whatever is present.
export type Trip = Record<string, any>

async function j<T>(res: Response): Promise<T> {
  if (res.status === 401) window.dispatchEvent(new Event('tb:locked'))
  if (!res.ok) {
    let msg = res.statusText
    try { msg = (await res.json()).detail ?? msg } catch { /* ignore */ }
    throw new Error(msg)
  }
  return res.json()
}

const post = (url: string, body: unknown, method = 'POST') =>
  fetch(url, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

export const api = {
  health: () => fetch('/api/health').then(j<any>),
  agents: () => fetch('/api/agents').then(j<any>),
  trips: () => fetch('/api/trips').then(j<any[]>),
  trip: (id: string) => fetch(`/api/trip/${id}`).then(j<Trip>),
  create: (body: { origin: string; destination: string; travellers: number; gender: string; style: string; start_date?: string; home?: string }) =>
    post('/api/trip', body).then(j<{ id: string }>),
  remove: (id: string) => fetch(`/api/trip/${id}`, { method: 'DELETE' }).then(j<any>),
  research: (id: string) => post(`/api/trip/${id}/research`, {}).then(j<any>),
  days: (id: string, days: number, start_date: string) => post(`/api/trip/${id}/days`, { days, start_date }).then(j<any>),
  budget: (id: string, budget: number) => post(`/api/trip/${id}/budget`, { budget }).then(j<Trip>),
  allocation: (id: string, allocation: Record<string, number>) => post(`/api/trip/${id}/allocation`, { allocation }, 'PUT').then(j<any>),
  transport: (id: string, home: string, prefs: Record<string, any>) => post(`/api/trip/${id}/transport`, { home, prefs }).then(j<any>),
  choose: (id: string, option_id: string) => post(`/api/trip/${id}/choose`, { option_id }).then(j<any>),
  feedback: (id: string, agent: string, rating: number, comment: string) => post(`/api/trip/${id}/feedback`, { agent, rating, comment }).then(j<any>),
  stations: (q: string) => fetch(`/api/stations?q=${encodeURIComponent(q)}`).then(j<any[]>),
  trains: (frm: string, to: string, date: string, classes?: string) =>
    fetch(`/api/trains/search?connecting=false&frm=${encodeURIComponent(frm)}&to=${encodeURIComponent(to)}&date_=${date}${classes ? `&classes=${classes}` : ''}`).then(j<any>),
  connecting: (frm: string, to: string, date: string, classes?: string, maxTotal?: number | null) =>
    fetch(`/api/trains/connecting?frm=${encodeURIComponent(frm)}&to=${encodeURIComponent(to)}&date_=${date}${classes ? `&classes=${classes}` : ''}${maxTotal ? `&max_total_h=${maxTotal}` : ''}`).then(j<any>),
  llmReload: () => post('/api/llm/reload', {}).then(j<any>),
  session: () => fetch('/api/session').then(j<{ required: boolean; ok: boolean }>),
  trainLive: (train: string, frm: string, to: string, cls: string, date: string) =>
    fetch(`/api/trains/live?train=${train}&frm=${frm}&to=${to}&cls=${cls}&date_=${date}`).then(j<any>),
  login: (passcode: string) => post('/api/login', { passcode }).then(j<any>),
  redate: (id: string, start_date: string) => post(`/api/trip/${id}/redate`, { start_date }).then(j<any>),
  expenses: (id: string) => fetch(`/api/trip/${id}/expenses`).then(j<any>),
  addExpense: (id: string, e: { category: string; amount: number; note: string; day?: number | null }) => post(`/api/trip/${id}/expenses`, e).then(j<any>),
  delExpense: (id: string, eid: string) => fetch(`/api/trip/${id}/expenses/${eid}`, { method: 'DELETE' }).then(j<any>),
  shareText: (id: string) => fetch(`/api/trip/${id}/share`).then(r => { if (r.status === 401) window.dispatchEvent(new Event('tb:locked')); return r.text() }),
}

export const inr = (v: number | null | undefined) => (v == null ? '—' : '₹' + Math.round(v).toLocaleString('en-IN'))
export const hrs = (h: number | null | undefined) => { if (h == null) return ''; const m = Math.round(h * 60); return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m` }
