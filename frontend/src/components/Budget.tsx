import { useEffect, useMemo, useState } from 'react'
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts'
import { ArrowRight, Home, RotateCcw } from 'lucide-react'
import { api, inr } from '../api'
import { Button, Card, Chip, Field, Section, inputCls } from '../ui'
import { PriceOutlook } from './Pricing'

const CATS: { k: string; label: string; emoji: string; color: string }[] = [
  { k: 'travel', label: 'Travel', emoji: '🚌', color: '#ff8a3d' },
  { k: 'stay', label: 'Stay', emoji: '🏨', color: '#2dd4bf' },
  { k: 'food', label: 'Food', emoji: '🍛', color: '#f5c76a' },
  { k: 'local', label: 'Local & tickets', emoji: '🛵', color: '#7ed49a' },
  { k: 'shopping', label: 'Shopping', emoji: '🛍️', color: '#ff5c7a' },
  { k: 'buffer', label: 'Buffer', emoji: '🧯', color: '#9fb0c3' },
]

export function BudgetView({ trip, refresh }: { trip: any; refresh: () => void }) {
  const [budget, setBudget] = useState<string>(trip.budget ? String(trip.budget) : '8000')
  const [alloc, setAlloc] = useState<Record<string, number>>(trip.allocation || {})
  const [home, setHome] = useState<string>(trip.home_text || '')
  const [prefs, setPrefs] = useState<Record<string, any>>(trip.prefs || {})
  const [busy, setBusy] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  useEffect(() => { if (trip.allocation) setAlloc(trip.allocation) }, [trip.allocation])
  const total = useMemo(() => Object.values(alloc).reduce((a, b) => a + (Number(b) || 0), 0), [alloc])
  const adv = trip.budget_advice
  const n = trip.travellers || 1

  const setBud = async () => {
    setBusy('budget')
    try { await api.budget(trip.id, Number(budget)); refresh() } finally { setBusy(null) }
  }
  const saveAlloc = async () => {
    setBusy('alloc')
    try { await api.allocation(trip.id, alloc); setSaved(true); setTimeout(() => setSaved(false), 1500); refresh() } finally { setBusy(null) }
  }
  const planTransport = async () => {
    setBusy('transport')
    try {
      if (JSON.stringify(alloc) !== JSON.stringify(trip.allocation)) await api.allocation(trip.id, alloc)
      await api.transport(trip.id, home, prefs)
      setTimeout(refresh, 400)
    } finally { setBusy(null) }
  }
  const rebalance = () => {
    // keep the edited total but rescale to the original budget
    const target = Number(budget) || total
    if (!total) return
    const next: Record<string, number> = {}
    for (const k of Object.keys(alloc)) next[k] = Math.round((alloc[k] / total) * target / 10) * 10
    const diff = target - Object.values(next).reduce((a, b) => a + b, 0)
    next.buffer = (next.buffer || 0) + diff
    setAlloc(next)
  }

  return (
    <Section kicker="Step 3" title="Budget" icon={<span>💰</span>}>
      <Card strong className="p-5 md:p-6">
        <div className="flex flex-col md:flex-row md:items-end gap-3">
          <div className="md:w-64"><Field label={`Total budget for ${n} traveller${n > 1 ? 's' : ''} (₹)`}><input type="number" min={500} step={500} className={inputCls} value={budget} onChange={e => setBudget(e.target.value)} /></Field></div>
          <Button onClick={setBud} disabled={busy === 'budget' || !budget}>{busy === 'budget' ? 'Allocating…' : trip.allocation ? 'Re-allocate' : 'Allocate'}</Button>
          {adv && <div className="text-xs text-mist md:ml-auto">{inr(adv.per_person)} / person · {inr(adv.per_person_day)} / person / day</div>}
        </div>

        {trip.allocation && (
          <div className="mt-6 grid lg:grid-cols-5 gap-6">
            <div className="lg:col-span-3 space-y-3">
              {CATS.filter(c => alloc[c.k] != null).map(c => (
                <div key={c.k} className="grid grid-cols-[1.4rem_7.5rem_1fr_5.5rem] items-center gap-3">
                  <span>{c.emoji}</span>
                  <div><div className="text-sm font-semibold">{c.label}</div><div className="text-[10px] text-mist/70">{total ? Math.round((alloc[c.k] / total) * 100) : 0}%</div></div>
                  <input type="range" min={0} max={Math.max(Number(budget) || 0, total) || 1} step={50} value={alloc[c.k]} onChange={e => setAlloc({ ...alloc, [c.k]: Number(e.target.value) })} style={{ accentColor: c.color }} />
                  <input type="number" className="rounded-lg bg-ink-2/80 border border-white/10 px-2 py-1 text-sm text-right" value={alloc[c.k]} onChange={e => setAlloc({ ...alloc, [c.k]: Number(e.target.value) })} />
                </div>
              ))}
              <div className="flex flex-wrap items-center gap-3 pt-2 text-sm">
                <span className={`font-semibold ${Math.abs(total - Number(budget)) > 5 ? 'text-gold' : 'text-teal'}`}>Total {inr(total)}</span>
                {Math.abs(total - Number(budget)) > 5 && <span className="text-xs text-mist">({total > Number(budget) ? '+' : ''}{inr(total - Number(budget))} vs budget)</span>}
                <Button variant="soft" onClick={rebalance} className="!py-1.5 !px-3 text-xs"><RotateCcw className="h-3.5 w-3.5 inline mr-1" />Rebalance to budget</Button>
                <Button variant="soft" onClick={() => setAlloc(trip.allocation_auto || trip.allocation)} className="!py-1.5 !px-3 text-xs">Reset to suggestion</Button>
                <Button variant="ghost" onClick={saveAlloc} disabled={busy === 'alloc'} className="!py-1.5 !px-3 text-xs">{saved ? 'Saved ✓' : 'Save edits'}</Button>
              </div>
              {adv?.hints && <div className="grid sm:grid-cols-2 gap-2 pt-2">{Object.entries(adv.hints).map(([k, v]) => <div key={k} className="text-[11px] text-mist/80"><b className="text-fog capitalize">{k}:</b> {String(v)}</div>)}</div>}
            </div>
            <div className="lg:col-span-2">
              <div className="h-56">
                <ResponsiveContainer>
                  <PieChart>
                    <Pie data={CATS.filter(c => alloc[c.k]).map(c => ({ name: c.label, value: alloc[c.k], color: c.color }))} dataKey="value" innerRadius={58} outerRadius={90} paddingAngle={2} stroke="none">
                      {CATS.filter(c => alloc[c.k]).map(c => <Cell key={c.k} fill={c.color} />)}
                    </Pie>
                    <Tooltip formatter={(v: any) => inr(Number(v))} contentStyle={{ background: '#141c27', border: '1px solid #233043', borderRadius: 12, fontSize: 12 }} />
                  </PieChart>
                </ResponsiveContainer>
              </div>
              {adv && (
                <div className={`rounded-2xl p-4 border text-sm ${adv.level === 'tight' ? 'border-ember/40 bg-ember/10' : adv.level === 'ok' ? 'border-gold/40 bg-gold/10' : 'border-teal/40 bg-teal/10'}`}>
                  <div className="flex items-center gap-2 mb-1"><Chip tone={adv.level === 'tight' ? 'ember' : adv.level === 'ok' ? 'gold' : 'teal'}>{adv.level}</Chip><span className="text-xs text-mist">bare minimum {inr(adv.min_realistic)} · comfortable {inr(adv.comfortable_at)}</span></div>
                  {adv.notes?.map((t: string, i: number) => <div key={i} className="text-xs text-fog/90 mt-1">{t}</div>)}
                </div>
              )}
              {trip.price_outlook?.headline && <PriceOutlook trip={trip} compact />}
            </div>
          </div>
        )}

        {trip.allocation && (
          <div className="mt-8 pt-6 border-t border-white/10">
            <div className="text-[11px] uppercase tracking-[0.2em] text-sun font-semibold mb-3">Step 4 · plan transport door to door</div>
            <div className="grid md:grid-cols-[1fr_auto] gap-4 items-end">
              <Field label="Exact home / pickup address" hint="Street or locality is enough — used for Rapido/cab distance to the bus stand, station and airport"><div className="relative"><Home className="h-4 w-4 absolute left-3 top-3.5 text-mist" /><input className={`${inputCls} pl-10`} value={home} onChange={e => setHome(e.target.value)} placeholder="e.g. HSR Layout Sector 2, Bengaluru" /></div></Field>
              <div className="flex flex-wrap gap-2 pb-1">
                {[['own_vehicle', 'I have my own bike/car'], ['bike', '350cc bike'], ['car', 'Consider a car']].map(([k, l]) => (
                  <button key={k} onClick={() => setPrefs({ ...prefs, [k]: prefs[k] ? undefined : k === 'bike' ? '350' : true })} className={`rounded-full px-3 py-1.5 text-xs border transition ${prefs[k] ? 'bg-sun/20 border-sun text-fog' : 'border-white/15 text-mist hover:border-white/30'}`}>{l}</button>
                ))}
              </div>
            </div>
            <div className="mt-4 flex justify-end"><Button onClick={planTransport} disabled={busy === 'transport' || !home} className="flex items-center gap-2">{busy === 'transport' ? 'Planning…' : 'Find my routes'} <ArrowRight className="h-4 w-4" /></Button></div>
          </div>
        )}
      </Card>
    </Section>
  )
}
