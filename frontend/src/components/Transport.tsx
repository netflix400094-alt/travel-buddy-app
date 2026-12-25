import { motion } from 'framer-motion'
import { useState } from 'react'
import { Check, ExternalLink, ShieldCheck, Sofa, Timer } from 'lucide-react'
import { api, inr } from '../api'
import { Button, Card, Chip, Section } from '../ui'
import { AgentFeed } from './AgentFeed'

function Dots({ v, max = 5, color }: { v: number; max?: number; color: string }) {
  return <span className="inline-flex gap-0.5">{Array.from({ length: max }).map((_, i) => <span key={i} className={`h-1.5 w-3 rounded-full ${i < v ? color : 'bg-white/10'}`} />)}</span>
}

const AVAIL_TONE: Record<string, any> = { AVL: 'teal', RAC: 'gold', WL: 'ember', REGRET: 'ember', DEPARTED: 'mist', NA: 'mist', UNKNOWN: 'mist', NOT_RUNNING: 'mist' }

export function AvailChip({ cls, st }: { cls: string; st: any }) {
  if (!st) return null
  const label = st.kind === 'UNKNOWN' ? 'not checked' : st.raw
  const live = st.source === 'irctc live'
  const title = st.kind === 'NOT_RUNNING' ? `IRCTC says this train ${st.reason || 'does not run here on this date'}` : live ? 'Live from the IRCTC reservation system' : st.kind === 'UNKNOWN' ? 'Nobody checked this class recently; open IRCTC to see it' : `From erail's shared cache${st.updated ? ` (updated ${st.updated})` : ''}`
  return <span title={title}><Chip tone={AVAIL_TONE[st.kind] || 'mist'} className="!text-[10px]">{live ? '⚡ ' : ''}{cls}: {label}{st.chance != null ? ` · ${Math.round(st.chance * 100)}%` : ''}</Chip></span>
}

/** Availability chip that can fetch live status on demand when the shared cache has nothing. */
export function LiveChip({ cls, st, train, frm, to, date }: { cls: string; st: any; train: string; frm: string; to: string; date: string }) {
  const [cur, setCur] = useState<any>(st)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  if (cur?.kind !== 'UNKNOWN') return <AvailChip cls={cls} st={cur} />
  return (
    <button disabled={busy} title={msg || 'Check this class live with IRCTC'} onClick={async () => {
      setBusy(true); setMsg('')
      try { const r = await api.trainLive(train, frm, to, cls, date); if (r.kind && r.kind !== 'UNKNOWN') setCur(r); else setMsg(r.error || 'No live answer') } catch (e: any) { setMsg(e.message) } finally { setBusy(false) }
    }}>
      <Chip tone={msg ? 'ember' : 'sun'} className="!text-[10px] cursor-pointer hover:brightness-125">{busy ? `${cls}: checking…` : msg ? `${cls}: ${/a minute/i.test(msg) ? 'wait 1 min, tap again' : /tomorrow/i.test(msg) ? 'limit reached today' : /key/i.test(msg) ? 'no live key' : 'no live data'}` : `⚡ ${cls}: check live`}</Chip>
    </button>
  )
}

export function OptionCard({ op, trip, onChoose, chosen, busy }: { op: any; trip: any; onChoose?: (id: string) => void; chosen?: boolean; busy?: boolean }) {
  const [open, setOpen] = useState(chosen || op.recommended)
  return (
    <motion.div layout initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }}>
      <Card className={`p-0 overflow-hidden ${chosen ? 'ring-glow' : ''} ${op.feasible === false ? 'opacity-80' : ''}`}>
        <div className="p-5 flex flex-col md:flex-row md:items-center gap-4 cursor-pointer" onClick={() => setOpen(!open)}>
          <div className="flex-1 min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              {op.recommended && <Chip tone="sun">Recommended</Chip>}
              {chosen && <Chip tone="teal"><Check className="h-3 w-3" />Chosen</Chip>}
              {op.fits_budget === true && <Chip tone="leaf">fits budget</Chip>}
              {op.fits_budget === false && <Chip tone="ember">{inr(op.budget_gap)} over travel+local budget</Chip>}
              {op.feasible === false && <Chip tone="ember">not advised</Chip>}
              {op.best_for && <Chip>{op.best_for}</Chip>}
            </div>
            <div className="display text-2xl font-medium mt-1.5">{op.title}</div>
            <div className="text-sm text-mist mt-0.5">{op.tagline}</div>
            <div className="flex items-center gap-1.5 mt-3 text-xl flex-wrap">
              {op.legs.map((l: any, i: number) => <span key={i} title={l.title} className="flex items-center gap-1.5">{l.icon}{i < op.legs.length - 1 && <span className="text-mist/40 text-xs">›</span>}</span>)}
            </div>
          </div>
          <div className="grid grid-cols-3 md:grid-cols-1 gap-3 md:text-right shrink-0 md:w-44">
            <div><div className="text-[10px] uppercase tracking-widest text-mist">Total</div><div className="display text-2xl font-semibold">{inr(op.cost_total)}</div><div className="text-[11px] text-mist">{inr(op.cost_per_person)} / person</div></div>
            <div className="flex md:justify-end items-center gap-1.5 text-xs text-mist"><Timer className="h-3.5 w-3.5" />{op.time_label} door-to-door</div>
            {(op.arrive_dest || op.leave_dest) && <div className="text-[11px] text-mist/80 md:text-right">reach {op.arrive_dest} day 1 · leave {op.leave_dest} last day</div>}
            <div className="flex md:justify-end gap-3 text-xs"><span className="flex items-center gap-1" title="comfort"><Sofa className="h-3.5 w-3.5 text-mist" /><Dots v={op.comfort} color="bg-gold" /></span><span className="flex items-center gap-1" title="safety"><ShieldCheck className="h-3.5 w-3.5 text-mist" /><Dots v={op.safety} color="bg-teal" /></span></div>
          </div>
        </div>
        {open && (
          <div className="border-t border-white/10 p-5 grid lg:grid-cols-5 gap-6">
            <div className="lg:col-span-3 relative timeline">
              {op.legs.map((l: any, i: number) => (
                <div key={i} className="relative pl-9 py-2.5">
                  <span className="absolute left-[0.45rem] top-2 grid place-items-center h-6 w-6 rounded-full bg-panel border border-white/15 text-sm">{l.icon}</span>
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="font-semibold">{l.title}</div>
                      <div className="text-xs text-mist">{l.from} → {l.to}{l.depart ? ` · ${l.depart}` : ''}{l.arrive ? ` → ${l.arrive}` : ''}{l.km ? ` · ${Math.round(l.km)} km` : ''}</div>
                      {l.detail && <div className="text-xs text-mist/80 mt-1">{l.detail}</div>}
                      {l.availability && <div className="flex flex-wrap gap-1 mt-1.5">{Object.entries(l.availability).map(([c, st]) => <AvailChip key={c} cls={c} st={st} />)}</div>}
                      {l.links && <div className="flex flex-wrap gap-2 mt-1.5">{Object.entries(l.links).map(([k, u]) => <a key={k} href={String(u)} target="_blank" rel="noreferrer" className="text-[11px] text-teal hover:underline inline-flex items-center gap-1">{k}<ExternalLink className="h-3 w-3" /></a>)}</div>}
                    </div>
                    <div className="text-sm font-semibold tabular-nums shrink-0">{l.cost ? inr(l.cost) : <span className="text-mist/50">—</span>}</div>
                  </div>
                </div>
              ))}
            </div>
            <div className="lg:col-span-2 space-y-3 text-sm">
              {op.safety_notes?.length > 0 && <div className="rounded-2xl border border-ember/30 bg-ember/8 p-4"><div className="text-[11px] uppercase tracking-widest text-ember font-semibold mb-2">Safety & timing</div><ul className="space-y-1.5 text-xs">{op.safety_notes.map((s: string, i: number) => <li key={i}>• {s}</li>)}</ul></div>}
              <div className="grid grid-cols-2 gap-3 text-xs">
                <div className="rounded-2xl bg-teal/8 border border-teal/20 p-3"><div className="font-semibold text-teal mb-1">Pros</div>{op.pros.map((p: string) => <div key={p}>+ {p}</div>)}</div>
                <div className="rounded-2xl bg-white/4 border border-white/10 p-3"><div className="font-semibold text-mist mb-1">Cons</div>{op.cons.map((p: string) => <div key={p}>− {p}</div>)}</div>
              </div>
              {op.pro_tip && <div className="rounded-2xl bg-gold/10 border border-gold/20 p-3 text-xs">💡 {op.pro_tip}</div>}
              {onChoose && <Button onClick={() => onChoose(op.id)} disabled={busy} className="w-full">{chosen ? 'Re-finalize with this' : 'Choose this route'}</Button>}
            </div>
          </div>
        )}
      </Card>
    </motion.div>
  )
}

export function TransportView({ trip, refresh }: { trip: any; refresh: () => void }) {
  const t = trip.transport
  const running = trip.status === 'running' && (trip.stage === 'transport' || trip.stage === 'finalize')
  const [busy, setBusy] = useState(false)
  const choose = async (id: string) => {
    setBusy(true)
    try { await api.choose(trip.id, id); setTimeout(refresh, 400) } finally { setBusy(false) }
  }
  return (
    <div>
      {running && <div className="mt-6"><AgentFeed trip={trip} /></div>}
      {t?.options && (
        <Section kicker={`From ${trip.home_text || trip.home?.name || 'home'} · ${trip.travellers} traveller(s)`} title="Door-to-door options" icon={<span>🚦</span>}
          right={<div className="text-xs text-mist text-right">Petrol ≈ ₹{t.petrol}/L · hubs: {t.hubs?.bus_terminal}{t.hubs?.origin_station ? ` · ${t.hubs.origin_station}` : ''}{t.hubs?.dest_station ? ` → ${t.hubs.dest_station}` : ''}</div>}>
          {t.home_note && <div className="mb-4 rounded-xl border border-amber-400/30 bg-amber-400/10 px-4 py-3 text-sm text-amber-100">📍 {t.home_note}</div>}
          <div className="space-y-4">
            {t.options.map((op: any) => <OptionCard key={op.id} op={op} trip={trip} onChoose={choose} chosen={t.chosen_id === op.id} busy={busy} />)}
          </div>
          <p className="text-xs text-mist/70 mt-4">Costs are estimates blended from fare models, live train fares and what previous plans observed; train availability is live (⚡) when a seat key is set, otherwise from erail's shared cache. Always confirm on the booking links.</p>
        </Section>
      )}
      {!t?.options && !running && <Card className="p-6 mt-8 text-mist">Routes appear here after you enter your home address and press <b className="text-fog">Find my routes</b> on the Itinerary & budget step.</Card>}
    </div>
  )
}
