import { useEffect, useRef, useState } from 'react'
import { ArrowLeftRight, ExternalLink, Search, TrainFront } from 'lucide-react'
import { api, inr } from '../api'
import { Button, Card, Chip, Field, Section, Skeleton, inputCls } from '../ui'
import { LiveChip } from './Transport'

const CLASSES = ['SL', '3A', '2A', '1A', 'CC', '2S', '3E', 'EC']

function StationInput({ value, onChange, label }: { value: string; onChange: (v: string) => void; label: string }) {
  const [q, setQ] = useState(value)
  const [opts, setOpts] = useState<any[]>([])
  const [open, setOpen] = useState(false)
  const t = useRef<any>(null)
  useEffect(() => setQ(value), [value])
  const type = (v: string) => {
    setQ(v); onChange(v); setOpen(true)
    clearTimeout(t.current)
    t.current = setTimeout(() => { if (v.length >= 2) api.stations(v).then(setOpts).catch(() => setOpts([])) }, 200)
  }
  return (
    <Field label={label}>
      <div className="relative">
        <input className={inputCls} value={q} onChange={e => type(e.target.value)} onFocus={e => { setOpen(true); e.currentTarget.select() }} onBlur={() => setTimeout(() => setOpen(false), 150)} placeholder="City, station or code"
          onKeyDown={e => {
            if (e.key === 'Escape') setOpen(false)
            if (e.key === 'Enter' && open && opts[0]) { const o = opts[0]; setQ(`${o.name} (${o.code})`); onChange(o.code); setOpen(false) }
          }} />
        {open && opts.length > 0 && (
          <div className="absolute z-20 mt-1 w-full glass-strong rounded-xl overflow-hidden">
            {opts.map(o => <button key={o.code} onMouseDown={() => { setQ(`${o.name} (${o.code})`); onChange(o.code); setOpen(false) }} className="w-full text-left px-3 py-2 text-sm hover:bg-white/5 flex justify-between"><span>{o.name}</span><span className="text-mist text-xs">{o.code}{o.state ? ` · ${o.state}` : ''}</span></button>)}
          </div>
        )}
      </div>
    </Field>
  )
}

export function Trains() {
  const [frm, setFrm] = useState('Bengaluru')
  const [to, setTo] = useState('Mumbai')
  const [date, setDate] = useState(() => { const d = new Date(); d.setDate(d.getDate() + 7); return d.toISOString().slice(0, 10) })
  const [cls, setCls] = useState<string[]>(['SL', '3A'])
  const [res, setRes] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [conn, setConn] = useState<any[] | null>(null)
  const [connBusy, setConnBusy] = useState(false)
  const search = async () => {
    setBusy(true); setErr(null); setConn(null); setRes(null)
    let r: any = null
    try { r = await api.trains(frm, to, date, cls.join(',')); setRes(r) } catch (e: any) { setErr(e.message) } finally { setBusy(false) }
    if (r && !r.error && r.needs_connecting) {
      setConnBusy(true)
      try { setConn((await api.connecting(r.from.code, r.to.code, date, cls.join(','), r.max_total_h)).connecting || []) } catch { setConn([]) } finally { setConnBusy(false) }
    }
  }
  const days = (ds: string) => ds.split('').map((c, i) => <span key={i} className={c === '·' ? 'text-white/15' : 'text-teal'}>{c === '·' ? 'SMTWTFS'[i] : c}</span>)
  return (
    <div>
      <div className="pt-8 md:pt-12 max-w-3xl">
        <Chip tone="teal" className="mb-3"><TrainFront className="h-3 w-3" /> live waitlists · connecting trains when direct is full</Chip>
        <h1 className="text-4xl md:text-5xl font-light">Find a train that will <span className="italic grad-text">actually</span> confirm.</h1>
        <p className="text-mist mt-3">Direct trains with current availability per class and a confirmation chance. If nothing direct looks confirmable, we search two-leg routes via junctions with sane layovers—only legs that show available/RAC/low-waitlist count.</p>
        <LiveNote />
      </div>
      <Card strong className="p-5 mt-6 grid md:grid-cols-[1fr_auto_1fr_10rem_auto] gap-3 items-end">
        <StationInput label="From" value={frm} onChange={setFrm} />
        <button onClick={() => { const a = frm; setFrm(to); setTo(a) }} className="hidden md:grid place-items-center h-12 w-10 rounded-xl bg-white/5 border border-white/10 hover:bg-white/10"><ArrowLeftRight className="h-4 w-4" /></button>
        <StationInput label="To" value={to} onChange={setTo} />
        <Field label="Date"><input type="date" className={inputCls} value={date} onChange={e => setDate(e.target.value)} /></Field>
        <Button onClick={search} disabled={busy} className="h-12 flex items-center gap-2"><Search className="h-4 w-4" />{busy ? 'Searching…' : 'Search'}</Button>
        <div className="md:col-span-5 flex flex-wrap gap-2 items-center"><span className="text-[11px] uppercase tracking-widest text-mist font-semibold mr-1">Classes</span>{CLASSES.map(c => <button key={c} onClick={() => setCls(cls.includes(c) ? cls.filter(x => x !== c) : [...cls, c])} className={`rounded-full px-3 py-1 text-xs border ${cls.includes(c) ? 'bg-teal/20 border-teal text-fog' : 'border-white/15 text-mist'}`}>{c}</button>)}</div>
      </Card>
      {err && <Card className="p-4 mt-4 text-ember text-sm">{err}</Card>}
      {busy && <div className="mt-6 space-y-3"><Skeleton className="h-20" /><Skeleton className="h-20" /><Skeleton className="h-20" /></div>}
      {res && !busy && res.error && <Card className="p-4 mt-4 text-ember text-sm">{res.error}</Card>}
      {res && !busy && !res.error && (
        <>
          <Section kicker={`${res.from.name} (${res.from_codes.join('/')}) → ${res.to.name} (${res.to_codes.join('/')}) · ${res.date}`} title={`${res.direct.length} direct train${res.direct.length === 1 ? '' : 's'}`}
            right={<div className="flex gap-2">{Object.entries(res.links).map(([k, u]) => <a key={k} href={String(u)} target="_blank" rel="noreferrer" className="text-xs text-teal hover:underline inline-flex items-center gap-1">{k}<ExternalLink className="h-3 w-3" /></a>)}</div>}>
            {res.direct.length === 0 && <Card className="p-5 text-mist">No direct trains run on this date between these stations.</Card>}
            <div className="space-y-2">
              {res.direct.map((t: any) => {
                const good = res.confirmable_direct.includes(t.number)
                return (
                  <Card key={t.number + t.from_code} className={`p-4 ${good ? 'border-teal/40' : ''}`}>
                    <div className="grid md:grid-cols-[1fr_auto_auto] gap-3 items-center">
                      <div>
                        <div className="flex items-center gap-2 flex-wrap"><span className="font-mono text-sun">{t.number}</span><span className="font-semibold">{t.name}</span>{good && <Chip tone="teal">likely to confirm</Chip>}{t.type && <Chip>{t.type}</Chip>}</div>
                        <div className="text-xs text-mist mt-1">{t.from} {t.dep} → {t.to} {t.arr}{t.arr_date !== t.dep_date ? ' (+1)' : ''} · {t.duration} · {t.distance_km} km · <span className="font-mono tracking-widest">{days(t.days_str)}</span></div>
                        {t.notes && <div className="text-[11px] text-gold/80 mt-1">{t.notes}</div>}
                        <div className="flex flex-wrap gap-1 mt-1">
                          {t.special && <Chip tone="gold">special train{t.valid_to ? ` · runs till ${t.valid_to}` : ''}</Chip>}
                          {(!t.classes || t.classes.length === 0) && <Chip tone="mist">unreserved only (buy at the station)</Chip>}
                          {t.catered && <Chip>meals included in fare</Chip>}
                          {t.fare_source === 'estimated' && <Chip tone="mist">fares estimated by distance</Chip>}
                          {t.also?.length > 0 && <Chip tone="mist">also {t.also.slice(0, 2).join(', ')}</Chip>}
                        </div>
                        <div className="flex flex-wrap gap-1 mt-2">{Object.entries(t.availability || {}).map(([c, st]) => <LiveChip key={c} cls={c} st={st} train={t.number} frm={t.from_code} to={t.to_code} date={t.dep_date || res.date} />)}</div>
                      </div>
                      <div className="text-xs text-mist grid grid-cols-3 md:grid-cols-2 gap-x-3 gap-y-0.5">{Object.entries(t.fares).map(([c, f]) => <span key={c}><b className="text-fog">{c}</b> {inr(f as number)}</span>)}</div>
                      <div className="flex md:flex-col gap-2">{Object.entries(t.links).slice(0, 2).map(([k, u]) => <a key={k} href={String(u)} target="_blank" rel="noreferrer" className="text-xs rounded-lg border border-white/15 px-3 py-1.5 hover:bg-white/5 text-center">{k}</a>)}</div>
                    </div>
                  </Card>
                )
              })}
            </div>
          </Section>
          {connBusy && (
            <Section kicker="When direct is waitlisted" title="Looking for connecting trains…">
              <div className="text-sm text-mist mb-3">Checking two-leg routes through nearby junctions and their live waitlists. This takes 20–60 s.</div>
              <div className="grid lg:grid-cols-2 gap-3"><Skeleton className="h-40" /><Skeleton className="h-40" /></div>
            </Section>
          )}
          {conn && conn.length > 0 && (
            <Section kicker="When direct is waitlisted" title={`${conn.length} connecting route${conn.length > 1 ? 's' : ''} that can confirm`}>
              <div className="grid lg:grid-cols-2 gap-3">
                {conn.map((c: any, i: number) => (
                  <Card key={i} className="p-4">
                    <div className="flex items-center justify-between flex-wrap gap-2">
                      <div className="font-semibold">via <span className="text-sun">{c.via}</span> <span className="text-mist text-xs">({c.via_code})</span></div>
                      <div className="flex gap-2"><Chip tone={c.chance == null ? 'mist' : c.chance >= 0.5 ? 'teal' : c.chance >= 0.25 ? 'gold' : 'ember'}>{c.chance == null ? 'chance unknown' : `${Math.round(c.chance * 100)}% both legs`}</Chip><Chip>{c.total_duration}</Chip><Chip tone="gold">{inr(c.fare)}</Chip></div>
                    </div>
                    {c.legs.map((l: any, li: number) => (
                      <div key={li} className="mt-3 pl-3 border-l-2 border-white/10">
                        <div className="text-sm"><span className="font-mono text-sun">{l.number}</span> {l.name} <span className="text-mist text-xs">· {l.from} {l.dep} → {l.to} {l.arr} · {l.duration} · {l.dep_date}</span></div>
                        <div className="flex flex-wrap gap-1 mt-1">{Object.entries(l.availability || {}).map(([cc, st]) => <LiveChip key={cc} cls={cc} st={st} train={l.number} frm={l.from_code} to={l.to_code} date={l.dep_date} />)}</div>
                        {li === 0 && <div className="text-[11px] text-mist mt-1">⏱ layover {c.layover_h} h at {c.via}</div>}
                      </div>
                    ))}
                  </Card>
                ))}
              </div>
            </Section>
          )}
          {!res.needs_connecting && <Card className="p-4 mt-6 text-sm text-mist">At least two direct trains look likely to confirm, so connecting routes were not needed.</Card>}
          {conn && conn.length === 0 && <Card className="p-4 mt-6 text-sm text-mist">No two-leg route where both trains show available, RAC or a low waitlist turned up. Try the day before or after, or check tatkal on the booking links.</Card>}
          <p className="text-xs text-mist/70 mt-6">Running days are shown at your boarding station (S M T W T F S = Sun…Sat). Seat status: erail's shared cache (refreshed through the day) or ⚡ live from IRCTC. Fares are IRCTC base fares (verified against official fares); confirm on the booking links before paying.</p>
        </>
      )}
    </div>
  )
}

function LiveNote() {
  const [on, setOn] = useState<boolean | null>(null)
  useEffect(() => { api.health().then(h => setOn(Object.entries(h.sources || {}).some(([k, v]) => k.startsWith('Live train seats') && v))).catch(() => {}) }, [])
  if (on === null) return null
  return on
    ? <div className="text-xs text-teal mt-2">⚡ Live seat status is on: the top trains are checked automatically; tap "⚡ check live" on any other class (free plan: 10 checks a minute).</div>
    : <div className="text-xs text-mist/80 mt-2">Seat status comes from erail's shared cache, so some classes show "not checked". Add a free key from irctc.dev (Google sign-in) as IRCTC_API_KEY in .env to get live status for every class.</div>
}
