// A copy of each trip kept on this device. The free cloud server forgets everything when it
// sleeps or redeploys; when a trip is missing there, the app quietly hands this copy back.
import type { Trip } from './api'

export type BackupMeta = { id: string; updated: number; origin?: string; destination?: string; days?: number; budget?: number; stage?: string }

const IDX = 'tb.backup.index'
const MAX = 12
const key = (id: string) => `tb.backup.${id}`
const last: Record<string, string> = {}

export function index(): BackupMeta[] {
  try {
    return JSON.parse(localStorage.getItem(IDX) || '[]')
  } catch {
    return []
  }
}

function setIndex(v: BackupMeta[]) {
  try {
    localStorage.setItem(IDX, JSON.stringify(v))
  } catch {
    /* storage full or blocked: nothing to do */
  }
}

export function save(t: Trip) {
  if (!t?.id || t.status === 'running') return // only settled states are worth restoring
  const s = JSON.stringify({ ...t, events: (t.events || []).slice(-20) })
  if (last[t.id] === s) return
  const meta: BackupMeta = {
    id: t.id, updated: Date.now() / 1000, origin: t.origin?.name, destination: t.destination?.name,
    days: t.days, budget: t.budget, stage: t.stage,
  }
  const idx = [meta, ...index().filter(m => m.id !== t.id)]
  while (idx.length > MAX) localStorage.removeItem(key(idx.pop()!.id))
  for (;;) {
    try {
      localStorage.setItem(key(t.id), s)
      break
    } catch {
      // over quota: make room by dropping the oldest copy, never the one being saved
      if (idx.length <= 1) return
      localStorage.removeItem(key(idx.pop()!.id))
    }
  }
  last[t.id] = s
  setIndex(idx)
}

export function load(id: string): Trip | null {
  try {
    const s = localStorage.getItem(key(id))
    return s ? JSON.parse(s) : null
  } catch {
    return null
  }
}

export function drop(id: string) {
  try {
    localStorage.removeItem(key(id))
  } catch {
    /* ignore */
  }
  delete last[id]
  setIndex(index().filter(m => m.id !== id))
}
