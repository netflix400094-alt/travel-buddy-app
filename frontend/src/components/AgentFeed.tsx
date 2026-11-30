import { AnimatePresence, motion } from 'framer-motion'
import { useEffect, useState } from 'react'
import { api, type Trip } from '../api'
import { Card } from '../ui'

export function AgentFeed({ trip, compact = false }: { trip: Trip; compact?: boolean }) {
  const [meta, setMeta] = useState<any[]>([])
  useEffect(() => {
    api.health().then(h => setMeta(h.agents || [])).catch(() => {})
  }, [])
  const states = trip.agents || {}
  const events = (trip.events || []).slice(-(compact ? 6 : 14)).reverse()
  const running = trip.status === 'running'
  return (
    <Card className="p-4 md:p-5 relative overflow-hidden noise">
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-2">
          {running && <span className="h-2 w-2 rounded-full bg-sun pulse-dot" />}
          <div className="text-[11px] uppercase tracking-[0.22em] text-mist font-semibold">{running ? 'Agents working' : 'Agent activity'}</div>
        </div>
        {trip.error && <div className="text-xs text-ember">{trip.error}</div>}
      </div>
      <div className="flex flex-wrap gap-2 mb-4">
        {meta.map(a => {
          const st = states[a.name]?.state
          const ring = st === 'running' ? 'ring-glow border-sun/60' : st === 'done' ? 'border-teal/50' : st === 'failed' ? 'border-ember/60' : 'border-white/10 opacity-60'
          return (
            <div key={a.name} title={a.description} className={`flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs bg-white/4 ${ring}`}>
              <span className={st === 'running' ? 'animate-bounce' : ''}>{a.emoji}</span>
              <span className={st ? 'text-fog' : 'text-mist'}>{a.title}</span>
              {st === 'done' && <span className="text-teal">✓</span>}
              {st === 'failed' && <span className="text-ember">!</span>}
            </div>
          )
        })}
      </div>
      <div className="space-y-1.5 max-h-56 overflow-auto scrollbar-thin pr-1">
        <AnimatePresence initial={false}>
          {events.map((e: any, i: number) => (
            <motion.div key={e.ts + e.msg} initial={{ opacity: 0, x: -8 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0 }} transition={{ duration: 0.25 }}
              className={`flex gap-3 text-sm ${i === 0 ? 'text-fog' : 'text-mist/80'}`}>
              <span className="text-[10px] tabular-nums pt-1 text-mist/50 w-14 shrink-0">{new Date(e.ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}</span>
              <span className={e.level === 'error' ? 'text-ember' : e.level === 'warn' ? 'text-gold' : e.level === 'done' ? 'text-teal/90' : ''}>{e.msg}</span>
            </motion.div>
          ))}
        </AnimatePresence>
      </div>
    </Card>
  )
}
