import { motion } from 'framer-motion'
import { useEffect, useMemo, useState } from 'react'
import { ArrowRight, Clock, MapPin, RefreshCw, Ticket, Users, Wand2 } from 'lucide-react'
import { api, inr } from '../api'
import { useTrip } from '../hooks'
import { Button, Card, Chip, Field, Score, Section, Skeleton, Stars, Stat, inputCls } from '../ui'
import { AgentFeed } from './AgentFeed'
import { ItineraryView } from './Itinerary'
import { BudgetView } from './Budget'
import { TransportView } from './Transport'
import { FinalView } from './Final'

const STAGES = [
  { id: 'research', label: 'Research' },
  { id: 'days', label: 'Days' },
  { id: 'itinerary', label: 'Itinerary & budget' },
  { id: 'transport', label: 'Transport' },
  { id: 'final', label: 'Your plan' },
]

function stageIndex(trip: any): number {
  const s = trip?.stage
  if (!s || s === 'research') return 0
  if (s === 'days') return 1
  if (s === 'itinerary' || s === 'budget') return 2
  if (s === 'transport' || s === 'choose' || s === 'finalize') return 3
  return 4
}

export function Plan({ tripId, setTripId }: { tripId: string | null; setTripId: (id: string | null) => void }) {
  const { trip, refresh, err } = useTrip(tripId)
  const [view, setView] = useState<number | null>(null)
  const cur = stageIndex(trip)
  useEffect(() => { setView(null) }, [trip?.stage])
  const shown = view ?? cur

  if (!tripId) return <StartForm onCreated={setTripId} />
  if (err) return <Card className="p-6 mt-8 text-ember">Could not load this trip ({err}). <button className="underline" onClick={() => setTripId(null)}>Start a new one</button></Card>
  if (!trip) return <div className="mt-10 space-y-4"><Skeleton className="h-64" /><Skeleton className="h-24" /></div>

  return (
    <div>
      <Stepper cur={cur} shown={shown} onPick={setView} trip={trip} onNew={() => setTripId(null)} />
      {shown === 0 && <ResearchView trip={trip} refresh={refresh} />}
      {shown === 1 && <DaysView trip={trip} refresh={refresh} />}
      {shown === 2 && (
        <>
          {trip.status === 'running' && (trip.stage === 'itinerary' || trip.stage === 'budget') && <div className="mt-6"><AgentFeed trip={trip} /></div>}
          {trip.itinerary && <ItineraryView trip={trip} />}
          {trip.itinerary && <BudgetView trip={trip} refresh={refresh} />}
          {!trip.itinerary && trip.status !== 'running' && <Card className="p-6 mt-8 text-mist">Pick the number of days first.</Card>}
        </>
      )}
      {shown === 3 && <TransportView trip={trip} refresh={refresh} />}
      {shown === 4 && <FinalView trip={trip} refresh={refresh} />}
    </div>
  )
}

function Stepper({ cur, shown, onPick, trip, onNew }: { cur: number; shown: number; onPick: (i: number) => void; trip: any; onNew: () => void }) {
  return (
    <div className="no-print mt-6 flex flex-wrap items-center gap-2">
      <div className="flex items-center gap-1 rounded-2xl glass p-1 overflow-x-auto scrollbar-thin">
        {STAGES.map((s, i) => {
          const done = i < cur
          const active = i === shown
          const enabled = i <= cur
          return (
            <button key={s.id} disabled={!enabled} onClick={() => onPick(i)} className={`flex items-center gap-2 rounded-xl px-3.5 py-2 text-xs font-semibold whitespace-nowrap transition ${active ? 'bg-white/10 text-fog' : enabled ? 'text-mist hover:text-fog' : 'text-mist/40'}`}>
              <span className={`grid place-items-center h-5 w-5 rounded-full text-[10px] ${done ? 'bg-teal text-ink' : i === cur ? 'bg-sun text-ink' : 'bg-white/10'}`}>{done ? '✓' : i + 1}</span>
              {s.label}
            </button>
          )
        })}
      </div>
      <div className="ml-auto flex items-center gap-2 text-xs text-mist">
        {trip.origin?.name && <span className="hidden sm:inline">{trip.origin.city || trip.origin.name} → <b className="text-fog">{trip.destination?.name}</b></span>}
        <Button variant="ghost" onClick={onNew} className="!px-3 !py-1.5 text-xs">New trip</Button>
      </div>
    </div>
  )
}

/* ---------------- start ---------------- */

function StartForm({ onCreated }: { onCreated: (id: string) => void }) {
  const [f, setF] = useState({ origin: 'Bengaluru', home: '', destination: 'Wayanad', travellers: 2, gender: 'any', style: 'balanced', start_date: '' })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    const d = new Date(); d.setDate(d.getDate() + 14)
    setF(x => ({ ...x, start_date: d.toISOString().slice(0, 10) }))
  }, [])
  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true); setError(null)
    try {
      const r = await api.create({ ...f, travellers: Number(f.travellers) })
      onCreated(r.id)
    } catch (err: any) { setError(err.message) } finally { setBusy(false) }
  }
  return (
    <div className="pt-10 md:pt-16">
      <motion.div initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.6 }} className="max-w-3xl">
        <Chip tone="sun" className="mb-4"><Wand2 className="h-3 w-3" /> 13 agents · live data · learns from every trip</Chip>
        <h1 className="text-4xl md:text-6xl font-light leading-[1.05] tracking-tight">
          Plan the <span className="italic font-medium grad-text">whole</span> trip.<br />Door to door, rupee to rupee.
        </h1>
        <p className="mt-5 text-mist text-lg max-w-2xl">Tell us where you live and where you want to go. Agents read traveller reviews, rate every place, suggest how many days it deserves, split your budget, and build real door-to-door options—bus, train, bike, hybrid or flight—with safety timing, outfits for every viewpoint and a travel-notes sheet.</p>
      </motion.div>
      <motion.form onSubmit={submit} initial={{ opacity: 0, y: 24 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.6, delay: 0.15 }} className="glass-strong rounded-3xl p-5 md:p-7 mt-10 grid grid-cols-1 md:grid-cols-6 gap-4 relative overflow-hidden noise">
        <div className="md:col-span-2"><Field label="From (city)"><input className={inputCls} value={f.origin} onChange={e => setF({ ...f, origin: e.target.value })} placeholder="Bengaluru" required /></Field></div>
        <div className="md:col-span-2"><Field label="Home / pickup point" hint="Used for last-mile cab & Rapido costs"><input className={inputCls} value={f.home} onChange={e => setF({ ...f, home: e.target.value })} placeholder="HSR Layout, Bengaluru" /></Field></div>
        <div className="md:col-span-2"><Field label="To (destination)"><input className={inputCls} value={f.destination} onChange={e => setF({ ...f, destination: e.target.value })} placeholder="Wayanad" required /></Field></div>
        <div className="md:col-span-1"><Field label="Travellers"><input type="number" min={1} max={12} className={inputCls} value={f.travellers} onChange={e => setF({ ...f, travellers: Number(e.target.value) })} /></Field></div>
        <div className="md:col-span-2"><Field label="Who's going" hint="Tunes outfits, poses & safety tips"><select className={inputCls} value={f.gender} onChange={e => setF({ ...f, gender: e.target.value })}><option value="any">Prefer not to say</option><option value="female">Women / girls</option><option value="male">Men / boys</option><option value="mixed">Mixed group</option></select></Field></div>
        <div className="md:col-span-1"><Field label="Style"><select className={inputCls} value={f.style} onChange={e => setF({ ...f, style: e.target.value })}><option value="budget">Shoestring</option><option value="balanced">Balanced</option><option value="comfort">Comfort</option></select></Field></div>
        <div className="md:col-span-2"><Field label="Start date"><input type="date" className={inputCls + ' min-w-0'} value={f.start_date} onChange={e => setF({ ...f, start_date: e.target.value })} /></Field></div>
        <div className="md:col-span-6 flex items-center justify-between gap-4 pt-2">
          <div className="text-xs text-mist">{error ? <span className="text-ember">{error}</span> : 'Research takes ~20–40 s. You can watch the agents work.'}</div>
          <Button type="submit" disabled={busy} className="flex items-center gap-2">{busy ? 'Starting…' : 'Start planning'} <ArrowRight className="h-4 w-4" /></Button>
        </div>
      </motion.form>
      <div className="mt-10 grid grid-cols-2 md:grid-cols-4 gap-3 text-sm">
        {[
          ['🧭', 'Scout + Review Analyst', 'Rates every place from what travellers actually wrote.'],
          ['🗺️', 'Itinerary Architect', 'Geographic clusters, opening hours, daylight, meals.'],
          ['🚦', 'Transport Planner', 'Bus, train (live waitlists), bike, hybrid, flight—door to door.'],
          ['🧠', 'Learning Agent', 'Every price seen and every edit you make sharpens the next plan.'],
        ].map(([e, t, d]) => (
          <Card key={t} className="p-4"><div className="text-2xl">{e}</div><div className="font-semibold mt-2">{t}</div><div className="text-mist text-xs mt-1">{d}</div></Card>
        ))}
      </div>
    </div>
  )
}

/* ---------------- research ---------------- */

function Hero({ trip }: { trip: any }) {
  const d = trip.destination || {}
  const o = trip.origin || {}
  return (
    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="relative mt-6 rounded-3xl overflow-hidden min-h-[320px] md:min-h-[400px] glass">
      {d.image ? <img src={d.image} alt="" className="absolute inset-0 h-full w-full object-cover" /> : <div className="absolute inset-0 skeleton" />}
      <div className="absolute inset-0 bg-gradient-to-t from-ink via-ink/60 to-ink/10" />
      <div className="absolute inset-0 bg-gradient-to-r from-ink/70 to-transparent" />
      <div className="relative p-6 md:p-10 flex flex-col justify-end min-h-[320px] md:min-h-[400px]">
        <div className="flex flex-wrap gap-2 mb-3">
          {d.state && <Chip tone="sun"><MapPin className="h-3 w-3" />{d.state}</Chip>}
          {trip.crow_km && <Chip>{Math.round(trip.crow_km)} km from {o.city || o.name}</Chip>}
          {trip.travel_month && <Chip tone="teal">{trip.travel_month}</Chip>}
          <Chip><Users className="h-3 w-3" />{trip.travellers} traveller{trip.travellers > 1 ? 's' : ''}</Chip>
        </div>
        <h1 className="text-4xl md:text-6xl font-light tracking-tight">{d.name || trip.destination_text}</h1>
        {trip.vibe && <p className="mt-2 text-gold italic display text-lg">{trip.vibe}</p>}
        {d.summary && <p className="mt-3 text-mist max-w-3xl text-sm md:text-base line-clamp-3">{d.summary}</p>}
      </div>
    </motion.div>
  )
}

export function PlaceCard({ p, i }: { p: any; i: number }) {
  return (
    <motion.div initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: Math.min(i * 0.04, 0.5) }} className="glass rounded-2xl overflow-hidden card-hover flex flex-col">
      <div className="relative h-36">
        {p.image ? <img src={p.image} alt="" className="h-full w-full object-cover" loading="lazy" /> : <div className="h-full w-full bg-panel-2" />}
        <div className="absolute inset-0 bg-gradient-to-t from-ink/80 to-transparent" />
        <div className="absolute top-2 left-2 flex gap-1"><Score v={p.score} />{p.closed_season && <Chip tone="ember">closed this month</Chip>}</div>
        {p.rating && <div className="absolute bottom-2 left-3 flex items-center gap-1.5 text-xs"><Stars v={p.rating} /><span className="text-mist">{p.rating} · {p.votes} votes</span></div>}
      </div>
      <div className="p-3.5 flex-1 flex flex-col">
        <div className="font-semibold leading-tight">{p.name}</div>
        <div className="text-xs text-mist mt-1 line-clamp-2">{p.closed_season ? `Skipped: ${p.closed_season}` : (p.why || p.description)}</div>
        {p.season_note && !p.closed_season && <div className="text-[11px] text-gold/90 mt-1">🗓️ {p.season_note}</div>}
        <div className="mt-auto pt-2 flex flex-wrap gap-1">
          {(p.tags || []).slice(0, 3).map((t: string) => <Chip key={t}>{t}</Chip>)}
          {p.hours && <Chip tone="teal"><Clock className="h-3 w-3" />{p.hours}h</Chip>}
          {p.entry_fee_inr != null && <Chip tone="gold"><Ticket className="h-3 w-3" />{p.entry_fee_inr ? `₹${p.entry_fee_inr}` : 'free'}</Chip>}
          {p.km_from_center != null && <Chip>{p.km_from_center} km</Chip>}
        </div>
        {p.timings && <div className="text-[11px] text-mist/70 mt-2 line-clamp-1">⏰ {p.timings}</div>}
      </div>
    </motion.div>
  )
}

function ResearchView({ trip, refresh }: { trip: any; refresh: () => void }) {
  const places = trip.places || []
  const running = trip.status === 'running' && trip.stage === 'research'
  const [rerun, setRerun] = useState(false)
  return (
    <div>
      <Hero trip={trip} />
      <div className="mt-5"><AgentFeed trip={trip} compact={!running} /></div>
      {trip.status === 'error' && (
        <Card className="p-5 mt-5 flex items-center justify-between gap-4">
          <div className="text-ember text-sm">{trip.error}</div>
          <Button variant="soft" onClick={async () => { setRerun(true); await api.research(trip.id); setTimeout(refresh, 500); setRerun(false) }}><RefreshCw className="h-4 w-4 inline mr-1" />{rerun ? 'Retrying…' : 'Retry research'}</Button>
        </Card>
      )}
      {trip.thin_places && !running && trip.status !== 'error' && (
        <Card className="p-5 mt-5 flex items-center justify-between gap-4 border-l-2 border-l-gold/70">
          <div className="text-sm"><span className="text-gold font-semibold">Short list of places.</span> <span className="text-mist">The AI is busy (free-tier limit) and the main listing site isn't reachable from the server, so only a few attractions were found. Retry in about 15 minutes for a fuller plan.</span></div>
          <Button variant="soft" onClick={async () => { setRerun(true); await api.research(trip.id); setTimeout(refresh, 500); setRerun(false) }}><RefreshCw className="h-4 w-4 inline mr-1" />{rerun ? 'Retrying…' : 'Retry research'}</Button>
        </Card>
      )}
      {places.length > 0 && (
        <Section kicker="Rated from traveller feedback" title="Places worth your time" right={<span className="text-xs text-mist">{places.filter((p: any) => p.rating).length} with ratings · {trip.sources?.length || 0} sources read</span>}>
          <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-3">
            {places.slice(0, 12).map((p: any, i: number) => <PlaceCard key={p.name} p={p} i={i} />)}
          </div>
        </Section>
      )}
      {(trip.warnings?.length > 0 || trip.tips?.length > 0) && !running && (
        <Section kicker="What people wish they knew" title="Heads-up">
          <div className="grid md:grid-cols-2 gap-3">
            {(trip.warnings || []).slice(0, 4).map((w: string, i: number) => <Card key={i} className="p-4 border-l-2 border-l-ember/60 text-sm">⚠️ {w}</Card>)}
            {(trip.tips || []).filter((t: any) => !['warning', 'safety'].includes(t.category)).slice(0, 4).map((t: any, i: number) => <Card key={i} className="p-4 text-sm"><Chip tone="teal" className="mr-2">{t.category}</Chip>{t.text}</Card>)}
          </div>
        </Section>
      )}
      {!running && trip.days_advice && <DaysPicker trip={trip} refresh={refresh} />}
    </div>
  )
}

function DaysView({ trip, refresh }: { trip: any; refresh: () => void }) {
  return <div><Hero trip={trip} /><DaysPicker trip={trip} refresh={refresh} /></div>
}

function DaysPicker({ trip, refresh }: { trip: any; refresh: () => void }) {
  const adv = trip.days_advice || {}
  const [days, setDays] = useState<number>(trip.days || adv.suggested || 3)
  const [date, setDate] = useState<string>(trip.start_date || '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const opts = useMemo(() => adv.options || [], [adv])
  const go = async () => {
    setBusy(true); setError(null)
    try { await api.days(trip.id, days, date); setTimeout(refresh, 400) } catch (e: any) { setError(e.message) } finally { setBusy(false) }
  }
  return (
    <Section kicker="Step 2" title="How many days?" icon={<span>📅</span>}>
      <Card strong className="p-5 md:p-6">
        <div className="flex flex-col lg:flex-row gap-6">
          <div className="flex-1">
            <div className="text-sm text-mist mb-4">{adv.reason}</div>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              {opts.map((o: any) => (
                <button key={o.days} onClick={() => setDays(o.days)} className={`rounded-2xl p-4 text-left border transition ${days === o.days ? 'border-sun bg-sun/10 ring-glow' : 'border-white/10 bg-white/4 hover:border-white/25'}`}>
                  <div className="text-3xl display font-medium">{o.days}<span className="text-sm text-mist font-sans ml-1">day{o.days > 1 ? 's' : ''}</span></div>
                  <div className={`text-xs mt-1 font-semibold ${o.label === 'Recommended' ? 'text-sun' : 'text-mist'}`}>{o.label}</div>
                  <div className="text-[11px] text-mist/70 mt-1">~{o.covers} places · {o.pace} pace</div>
                </button>
              ))}
            </div>
            <div className="mt-4 flex flex-wrap gap-3 text-xs text-mist">
              {adv.signals && Object.entries(adv.signals).filter(([, v]) => v).map(([k, v]) => <Chip key={k}>{k}: {String(v)}</Chip>)}
            </div>
          </div>
          <div className="lg:w-72 space-y-3">
            <Field label="Custom days"><input type="number" min={1} max={14} className={inputCls} value={days} onChange={e => setDays(Number(e.target.value))} /></Field>
            <Field label="Start date"><input type="date" className={inputCls} value={date} onChange={e => setDate(e.target.value)} /></Field>
            <Button onClick={go} disabled={busy || !date} className="w-full">{busy ? 'Building…' : `Build ${days}-day itinerary`}</Button>
            {error && <div className="text-xs text-ember">{error}</div>}
          </div>
        </div>
      </Card>
    </Section>
  )
}

export function TripStats({ trip }: { trip: any }) {
  return (
    <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mt-4">
      <Stat label="Days" value={trip.days ?? '—'} sub={trip.start_date ? `${trip.start_date} → ${trip.end_date || ''}` : ''} />
      <Stat label="Budget" value={trip.budget ? inr(trip.budget) : '—'} sub={trip.budget_advice ? `${trip.budget_advice.level} · min ${inr(trip.budget_advice.min_realistic)}` : ''} />
      <Stat label="Estimate" value={trip.estimate_total ? inr(trip.estimate_total) : '—'} sub="transport + stay + food" tone={trip.estimate_total && trip.budget && trip.estimate_total > trip.budget ? 'ember' : 'teal'} />
      <Stat label="Weather" value={trip.weather?.summary || '—'} sub={trip.weather?.source} />
    </div>
  )
}
