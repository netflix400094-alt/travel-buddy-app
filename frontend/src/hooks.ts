import { useCallback, useEffect, useState } from 'react'
import { api, type Trip } from './api'

export function useTrip(id: string | null) {
  const [trip, setTrip] = useState<Trip | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const refresh = useCallback(async () => {
    if (!id) return
    try {
      setTrip(await api.trip(id))
      setErr(null)
    } catch (e: any) {
      setErr(String(e.message || e))
    }
  }, [id])
  useEffect(() => {
    setTrip(null)
    refresh()
  }, [id, refresh])
  useEffect(() => {
    if (!id) return
    const running = trip?.status === 'running'
    const t = setInterval(refresh, running ? 1500 : 10000)
    return () => clearInterval(t)
  }, [id, trip?.status, refresh])
  return { trip, refresh, err, setTrip }
}

export function useHealth() {
  const [health, setHealth] = useState<any>(null)
  const load = useCallback(() => api.health().then(setHealth).catch(() => setHealth({ ok: false })), [])
  useEffect(() => {
    load()
  }, [load])
  return { health, reload: load }
}

export function useLocal<T>(key: string, initial: T): [T, (v: T) => void] {
  const [v, setV] = useState<T>(() => {
    try {
      const s = localStorage.getItem(key)
      return s ? (JSON.parse(s) as T) : initial
    } catch {
      return initial
    }
  })
  const set = (nv: T) => {
    setV(nv)
    try {
      localStorage.setItem(key, JSON.stringify(nv))
    } catch {
      /* ignore */
    }
  }
  return [v, set]
}
