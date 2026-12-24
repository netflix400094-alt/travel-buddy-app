import { useState } from 'react'
import { ExternalLink, Printer, Star } from 'lucide-react'
import { api, inr } from '../api'
import { Button, Card, Chip, Section } from '../ui'
import { AgentFeed } from './AgentFeed'
import { ItineraryView } from './Itinerary'
import { OptionCard } from './Transport'
import { TripStats } from './Plan'
import { BestDates, PriceOutlook, RealHotels } from './Pricing'
import { Expenses, ShareBar } from './Extras'

export function FinalView({ trip, refresh }: { trip: any; refresh: () => void }) {
  const running = trip.status === 'running'
  const chosen = (trip.transport?.options || []).find((o: any) => o.id === trip.transport?.chosen_id)
  const d = trip.destination || {}
  if (running && !trip.notes) return <div className="mt-6"><AgentFeed trip={trip} /></div>
  return (
    <div>
      <div className="relative mt-6 rounded-3xl overflow-hidden glass min-h-[260px]">
        {d.image && <img src={d.image} alt="" className="absolute inset-0 h-full w-full object-cover" />}
        <div className="absolute inset-0 bg-gradient-to-t from-ink via-ink/70 to-ink/20" />
        <div className="relative p-6 md:p-10 flex flex-col justify-end min-h-[260px]">
          <div className="flex items-center justify-between gap-4 flex-wrap">
            <div>
              <div className="text-[11px] uppercase tracking-[0.25em] text-sun font-semibold">Your plan</div>
              <h1 className="text-4xl md:text-5xl font-light mt-1">{trip.origin?.city || trip.origin?.name} → {d.name}</h1>
              <div className="text-mist mt-2">{trip.days} days · {trip.start_date} → {trip.end_date} · {trip.travellers} traveller{trip.travellers > 1 ? 's' : ''}{chosen ? ` · ${chosen.title}` : ''}</div>
              {trip.notes?.one_liner && <div className="display italic text-gold mt-3 text-lg">“{trip.notes.one_liner}”</div>}
            </div>
            <Button variant="soft" onClick={() => window.print()} className="no-print"><Printer className="h-4 w-4 inline mr-1" />Print / save PDF</Button>
          </div>
          <div className="mt-4"><ShareBar trip={trip} /></div>
        </div>
      </div>
      <TripStats trip={trip} />
      {running && <div className="mt-5"><AgentFeed trip={trip} compact /></div>}

      {trip.notes && (
        <Section kicker="Read this before you leave" title="Travel notes" icon={<span>📝</span>}>
          <div className="grid lg:grid-cols-3 gap-4">
            <Card className="p-5 lg:col-span-2">
              <ul className="space-y-2.5">
                {trip.notes.notes.map((n: any, i: number) => (
                  <li key={i} className="flex gap-3 text-sm"><Chip tone={n.kind === 'warning' ? 'ember' : n.kind === 'timing' ? 'gold' : n.kind === 'money' ? 'leaf' : 'teal'} className="shrink-0 h-fit">{n.kind}</Chip><span>{n.text}</span></li>
                ))}
              </ul>
            </Card>
            <div className="space-y-4">
              <Card className="p-5"><div className="text-[11px] uppercase tracking-widest text-mist font-semibold mb-2">Booking timeline</div>{trip.notes.timeline.map((t: any) => <div key={t.when} className="text-xs py-1.5 border-b border-white/5 last:border-0"><span className="text-sun font-semibold tabular-nums">{t.when}</span> · {t.what}</div>)}</Card>
              <Card className="p-5"><div className="text-[11px] uppercase tracking-widest text-mist font-semibold mb-2">Documents</div>{trip.notes.documents.map((t: string) => <div key={t} className="text-xs py-1">☐ {t}</div>)}</Card>
            </div>
          </div>
        </Section>
      )}

      {trip.cost_check && <CostCheck cc={trip.cost_check} n={trip.travellers || 1} />}
      <PriceOutlook trip={trip} />
      <BestDates trip={trip} refresh={refresh} />
      {chosen && <Section kicker="Transport" title="How you'll get there and back" icon={<span>🚦</span>}><OptionCard op={chosen} trip={trip} chosen /></Section>}
      <ItineraryView trip={trip} />

      {trip.stay && (
        <Section kicker={`${trip.stay.nights} night(s) · base ${trip.stay.base_area}`} title="Where to stay" icon={<span>🏨</span>}>
          <div className="grid lg:grid-cols-3 gap-4">
            <Card className="p-5 lg:col-span-1 ring-glow">
              <Chip tone="sun" className="mb-2">Recommended for your budget</Chip>
              <div className="display text-2xl">{trip.stay.recommended.label}</div>
              <div className="text-sm text-mist mt-1">{inr(trip.stay.recommended.per_night)} / night × {trip.stay.recommended.units} × {trip.stay.recommended.nights} nights</div>
              <div className="display text-3xl mt-2">{inr(trip.stay.recommended.total)}</div>
              <div className="mt-4 space-y-1.5">{trip.stay.tiers.map((t: any) => <div key={t.tier} className={`flex justify-between text-xs ${t.tier === trip.stay.recommended.tier ? 'text-fog font-semibold' : 'text-mist'}`}><span>{t.label}{t.live ? ' · live' : ''}</span><span>{inr(t.total)}</span></div>)}</div>
              {trip.stay.price_note && <div className="text-[11px] text-gold/90 mt-3">{trip.stay.price_note}</div>}
              <div className="flex flex-wrap gap-2 mt-4">{Object.entries(trip.stay.links).map(([k, u]) => <a key={k} href={String(u)} target="_blank" rel="noreferrer" className="text-xs text-teal hover:underline inline-flex items-center gap-1">{k}<ExternalLink className="h-3 w-3" /></a>)}</div>
            </Card>
            <div className="lg:col-span-2 grid sm:grid-cols-2 gap-3">
              {trip.stay.areas.map((a: any) => <Card key={a.name} className="p-4"><div className="font-semibold">{a.name}</div><div className="text-xs text-mist mt-1">{a.why}</div>{a.good_for && <Chip className="mt-2">{a.good_for}</Chip>}</Card>)}
              <Card className="p-4 sm:col-span-2"><div className="text-[11px] uppercase tracking-widest text-mist font-semibold mb-1">Booking tips</div>{trip.stay.booking_tips.map((t: string) => <div key={t} className="text-xs py-0.5">• {t}</div>)}</Card>
            </div>
          </div>
          <RealHotels stay={trip.stay} />
        </Section>
      )}

      {trip.food && (
        <Section kicker={`${inr(trip.food.recommended.per_person_day)} / person / day`} title="Eat like a local" icon={<span>🍛</span>}>
          <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-3">
            {trip.food.dishes.map((f: any) => <Card key={f.name} className="p-4"><div className="font-semibold">{f.name}</div><div className="text-xs text-mist mt-1">{f.what}</div><div className="text-[11px] text-mist/70 mt-2">📍 {f.where} · {f.price}</div></Card>)}
          </div>
          {trip.food.eateries?.length > 0 && <div className="mt-3 text-xs text-mist"><b className="text-fog">Try:</b> {trip.food.eateries.map((e: any) => `${e.name} (${e.why})`).join(' · ')}</div>}
        </Section>
      )}

      {trip.style?.spots && (
        <Section kicker={`Styled for: ${trip.style.profile}`} title="What to wear & how to pose" icon={<span>📸</span>}>
          <div className="grid md:grid-cols-2 gap-3">
            {trip.style.spots.map((s: any) => (
              <Card key={s.place} className="p-0 overflow-hidden flex">
                {s.image && <img src={s.image} alt="" className="w-28 object-cover hidden sm:block" />}
                <div className="p-4 flex-1">
                  <div className="flex items-center gap-2 flex-wrap"><span className="font-semibold">{s.place}</span><Chip>{s.tag}</Chip><Chip tone="mist">day {s.day}</Chip>{s.golden_hour && <Chip tone="gold">golden hour</Chip>}</div>
                  <div className="text-xs mt-2"><b className="text-sun">Wear:</b> {s.outfit}{s.colours ? ` · ${s.colours}` : ''}</div>
                  <ul className="text-xs text-mist mt-2 space-y-0.5">{s.poses.map((p: string, i: number) => <li key={i}>{i + 1}. {p}</li>)}</ul>
                  {s.camera && <div className="text-[11px] text-teal mt-2">📷 {s.camera}</div>}
                </div>
              </Card>
            ))}
          </div>
          <div className="mt-3 text-xs text-mist">{trip.style.general.map((g: string) => <span key={g} className="mr-3">✦ {g}</span>)}</div>
        </Section>
      )}

      <div className="grid lg:grid-cols-2 gap-4 mt-10">
        {trip.safety && (
          <Card className="p-5">
            <div className="display text-2xl mb-3">🛡️ Safety</div>
            <ul className="space-y-2 text-sm">{trip.safety.items.map((s: any, i: number) => <li key={i} className="flex gap-2"><Chip className="shrink-0 h-fit">{s.category}</Chip><span>{s.text}</span></li>)}</ul>
            <div className="flex flex-wrap gap-2 mt-4">{trip.safety.emergency.map((e: any) => <Chip key={e.name} tone="ember">{e.name}: {e.number}</Chip>)}</div>
          </Card>
        )}
        {trip.packing && <Packing groups={trip.packing.groups} />}
      </div>

      <Expenses trip={trip} />

      {trip.sources?.length > 0 && (
        <div className="mt-10 text-xs text-mist/70">
          <b className="text-mist">Sources read:</b> {trip.sources.slice(0, 12).map((s: any, i: number) => <a key={i} href={s.url} target="_blank" rel="noreferrer" className="hover:text-teal mr-2 underline decoration-white/10 inline-block break-all">{s.host || s.title}</a>)}
        </div>
      )}
      <Feedback trip={trip} refresh={refresh} />
    </div>
  )
}

const LABEL: Record<string, string> = { travel: '🚌 Travel', stay: '🏨 Stay', food: '🍛 Food', local: '🛵 Local & tickets', shopping: '🛍️ Shopping', buffer: '🧯 Buffer' }

function CostCheck({ cc, n }: { cc: any; n: number }) {
  const max = Math.max(...cc.rows.map((r: any) => Math.max(r.planned, r.allocated)), 1)
  const over = cc.over_by > 0
  return (
    <Section kicker="Your budget vs this plan" title="Cost check" icon={<span>🧾</span>}
      right={<div className="text-right"><div className="display text-2xl">{inr(cc.with_extras)}</div><div className={`text-xs ${over ? 'text-ember' : 'text-teal'}`}>{over ? `${inr(cc.over_by)} over your ${inr(cc.budget)}` : `within your ${inr(cc.budget)}`}</div></div>}>
      <Card className="p-5">
        <div className="space-y-3">
          {cc.rows.map((r: any) => (
            <div key={r.key} className="grid grid-cols-[1fr_auto] sm:grid-cols-[8.5rem_1fr_9rem] items-center gap-x-3 gap-y-1 text-sm">
              <span>{LABEL[r.key] || r.key}</span>
              <div className="relative h-3 rounded-full bg-white/5 overflow-hidden col-span-2 sm:col-span-1 order-last sm:order-none">
                <div className="absolute inset-y-0 left-0 rounded-full bg-white/15" style={{ width: `${(r.allocated / max) * 100}%` }} />
                <div className={`absolute inset-y-0 left-0 rounded-full ${r.planned > r.allocated * 1.05 ? 'bg-ember/80' : 'bg-teal/80'}`} style={{ width: `${(r.planned / max) * 100}%`, height: '50%', top: '25%' }} />
              </div>
              <span className="text-right tabular-nums"><b>{inr(r.planned)}</b> <span className="text-mist text-xs">/ {inr(r.allocated)}</span></span>
            </div>
          ))}
        </div>
        <div className="mt-4 text-xs text-mist">Planned spend for transport, stay, food and local is <b className="text-fog">{inr(cc.core_total)}</b> ({inr(cc.per_person)} per person){cc.entry_fees ? `, including ${inr(cc.entry_fees)} of entry tickets${cc.extras ? `, jeeps and permits` : ''}` : ''}. Thin bar = planned, wide bar = your allocation.{over ? ' To close the gap: travel midweek, share a room instead of dorm beds, or drop one paid attraction.' : ''}</div>
      </Card>
    </Section>
  )
}

function Packing({ groups }: { groups: Record<string, string[]> }) {
  const [done, setDone] = useState<Record<string, boolean>>({})
  return (
    <Card className="p-5">
      <div className="display text-2xl mb-3">🎒 Packing</div>
      <div className="grid sm:grid-cols-2 gap-4">
        {Object.entries(groups).map(([g, items]) => (
          <div key={g}><div className="text-[11px] uppercase tracking-widest text-mist font-semibold mb-1.5">{g}</div>{items.map(it => (
            <label key={it} className="flex items-start gap-2 text-sm py-0.5 cursor-pointer"><input type="checkbox" className="mt-1 accent-teal" checked={!!done[it]} onChange={() => setDone({ ...done, [it]: !done[it] })} /><span className={done[it] ? 'line-through text-mist/50' : ''}>{it}</span></label>
          ))}</div>
        ))}
      </div>
    </Card>
  )
}

function Feedback({ trip, refresh }: { trip: any; refresh: () => void }) {
  const [agent, setAgent] = useState('transport')
  const [rating, setRating] = useState(0)
  const [comment, setComment] = useState('')
  const [sent, setSent] = useState(false)
  const agents = ['scout', 'reviews', 'days', 'itinerary', 'budget', 'transport', 'stay', 'food', 'safety', 'style', 'notes']
  return (
    <Card className="p-5 mt-10 no-print">
      <div className="flex flex-wrap items-center gap-3">
        <div className="text-sm font-semibold">Teach the agents:</div>
        <select className="rounded-lg bg-ink-2/80 border border-white/10 px-2 py-1.5 text-sm" value={agent} onChange={e => setAgent(e.target.value)}>{agents.map(a => <option key={a}>{a}</option>)}</select>
        <div className="flex">{[1, 2, 3, 4, 5].map(i => <button key={i} onClick={() => setRating(i)}><Star className={`h-5 w-5 ${i <= rating ? 'text-gold fill-gold' : 'text-white/20'}`} /></button>)}</div>
        <input className="flex-1 min-w-48 rounded-lg bg-ink-2/80 border border-white/10 px-3 py-1.5 text-sm" placeholder="What was off? (e.g. bus actually cost ₹1,300)" value={comment} onChange={e => setComment(e.target.value)} />
        <Button variant="soft" disabled={!rating} onClick={async () => { await api.feedback(trip.id, agent, rating, comment); setSent(true); setComment(''); setRating(0); refresh() }}>{sent ? 'Thanks ✓' : 'Send'}</Button>
      </div>
      <div className="text-[11px] text-mist/70 mt-2">Feedback and your budget edits are stored and change future estimates ({trip.learned?.recorded ?? 0} observations recorded from this trip).</div>
    </Card>
  )
}
