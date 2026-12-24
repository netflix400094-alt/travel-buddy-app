import { useEffect, useState } from 'react'
import { RefreshCw, Trash2 } from 'lucide-react'
import { api, inr } from '../api'
import { Button, Card, Chip, Section, Skeleton } from '../ui'

export function TripsList({ open }: { open: (id: string) => void }) {
  const [trips, setTrips] = useState<any[] | null>(null)
  useEffect(() => { api.trips().then(setTrips).catch(() => setTrips([])) }, [])
  const remove = async (id: string) => {
    if (!confirm('Delete this trip? This cannot be undone.')) return
    await api.remove(id).catch(() => {})
    setTrips((trips || []).filter(t => t.id !== id))
  }
  return (
    <Section kicker="Saved locally" title="My trips">
      {!trips && <Skeleton className="h-24" />}
      {trips?.length === 0 && <Card className="p-6 text-mist">No trips yet.</Card>}
      <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-3">
        {trips?.map(t => (
          <Card key={t.id} onClick={() => open(t.id)} className="p-4 relative group">
            <button onClick={e => { e.stopPropagation(); remove(t.id) }} title="Delete trip" className="absolute top-3 right-3 p-1.5 rounded-lg text-mist/60 hover:text-ember hover:bg-white/5 opacity-60 group-hover:opacity-100"><Trash2 className="h-4 w-4" /></button>
            <div className="display text-xl pr-8">{t.origin || '…'} → {t.destination || '…'}</div>
            <div className="text-xs text-mist mt-1">{t.days ? `${t.days} days · ` : ''}{t.budget ? inr(t.budget) + ' · ' : ''}{new Date(t.updated * 1000).toLocaleString()}</div>
            <Chip className="mt-2">{t.stage}</Chip>{t.on_device && <Chip tone="teal" className="mt-2 ml-1">saved on this device</Chip>}
          </Card>
        ))}
      </div>
    </Section>
  )
}

export function Agents() {
  const [data, setData] = useState<any>(null)
  const [health, setHealth] = useState<any>(null)
  const load = () => { api.agents().then(setData); api.health().then(setHealth) }
  useEffect(load, [])
  const stats: Record<string, any> = {}
  for (const s of data?.stats || []) stats[s.agent] = s
  const totals = stats._totals
  return (
    <div>
      <Section kicker="The crew" title="Agents & what they've learned" right={<Button variant="soft" onClick={load} className="!py-1.5 text-xs"><RefreshCw className="h-3.5 w-3.5 inline mr-1" />Refresh</Button>}>
        <div className="grid sm:grid-cols-3 gap-3 mb-4">
          <Card className="p-4"><div className="text-[10px] uppercase tracking-widest text-mist">Observations stored</div><div className="display text-3xl">{totals?.observations ?? '—'}</div><div className="text-xs text-mist">fares, prices, durations, ratings</div></Card>
          <Card className="p-4"><div className="text-[10px] uppercase tracking-widest text-mist">Tips learned</div><div className="display text-3xl">{totals?.tips ?? '—'}</div><div className="text-xs text-mist">from reviews, blogs and you</div></Card>
          <Card className="p-4"><div className="text-[10px] uppercase tracking-widest text-mist">Reasoning engine</div><div className="display text-2xl">{health?.llm?.available ? `LLM · ${health.llm.provider}` : 'Heuristic mode'}</div>
            {!health?.llm?.available && <div className="text-xs text-gold mt-1">Add <code>GROQ_API_KEY=…</code> (or ANTHROPIC_API_KEY / GEMINI_API_KEY) to <code>.env</code> in the project root, then <button className="underline" onClick={() => api.llmReload().then(load)}>reload</button>. Everything works without it; with it, reviews, itineraries and advice get sharper.</div>}
            {health?.llm?.available && <div className="text-xs text-mist mt-1">{health.llm.calls} calls · {health.llm.failures} failures{health.llm.last_model ? ` · using ${health.llm.last_model.replace('groq:', '')}` : ''}</div>}
          </Card>
        </div>
        {health?.sources && (
          <div className="flex flex-wrap gap-2 mb-4">
            {Object.entries(health.sources).map(([k, v]) => <Chip key={k} tone={v ? 'teal' : 'mist'}>{v ? '●' : '○'} {k}{v ? '' : ' (no key)'}</Chip>)}
          </div>
        )}
        <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-3">
          {(data?.agents || []).map((a: any) => {
            const s = stats[a.name]
            return (
              <Card key={a.name} className="p-4">
                <div className="flex items-center gap-2"><span className="text-2xl">{a.emoji}</span><div><div className="font-semibold">{a.title}</div><div className="text-[10px] text-mist uppercase tracking-widest">{a.name}</div></div></div>
                <div className="text-xs text-mist mt-2">{a.description}</div>
                <div className="flex flex-wrap gap-1.5 mt-3">
                  <Chip>{s?.n ?? 0} runs</Chip>
                  {s && <Chip tone={s.ok_rate >= 0.9 ? 'teal' : 'gold'}>{Math.round((s.ok_rate || 0) * 100)}% ok</Chip>}
                  {s && <Chip>{(s.avg_ms / 1000).toFixed(1)}s avg</Chip>}
                  {s?.feedback && <Chip tone="gold">★ {Number(s.feedback.r).toFixed(1)} ({s.feedback.n})</Chip>}
                </div>
              </Card>
            )
          })}
        </div>
      </Section>
    </div>
  )
}
