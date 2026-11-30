import { useMemo, useState } from 'react'
import { CalendarDays, Radio, TrendingDown, TrendingUp } from 'lucide-react'
import { api, inr } from '../api'
import { Button, Card, Chip, Section } from '../ui'

const LEVEL_TONE: Record<string, any> = { peak: 'ember', shoulder: 'gold', off: 'teal' }

/** Why prices look the way they do for these dates: season, weekend, holidays, live web prices. */
export function PriceOutlook({ trip, compact = false }: { trip: any; compact?: boolean }) {
  const po = trip.price_outlook
  if (!po || !po.headline) return null
  const pr = trip.pricing || {}
  const body = (
    <Card className={compact ? 'p-4 mt-4' : 'p-5'}>
      <div className="flex flex-wrap items-center gap-2">
        {po.mode === 'live'
          ? <Chip tone="teal"><Radio className="h-3 w-3" />Live prices</Chip>
          : <Chip tone="gold"><CalendarDays className="h-3 w-3" />Season estimate</Chip>}
        {po.level && <Chip tone={LEVEL_TONE[po.level]}>{pr.label || po.level}</Chip>}
        {(po.holidays || []).map((h: string) => <Chip key={h} tone="ember">🎉 {h}</Chip>)}
        {(po.events || []).map((h: string) => <Chip key={h} tone="ember">🔥 {h}</Chip>)}
        {pr.weekend_nights > 0 && <Chip tone="gold">{pr.weekend_nights} weekend night{pr.weekend_nights > 1 ? 's' : ''}</Chip>}
      </div>
      <div className="text-xs text-mist mt-2">{po.explain}</div>
      <ul className="mt-3 space-y-1.5">
        {(po.reasons || []).map((r: string, i: number) => <li key={i} className="text-sm flex gap-2"><span className="text-sun">•</span><span>{r}</span></li>)}
      </ul>
      {po.live?.length > 0 && (
        <div className="mt-3 text-xs text-mist border-t border-white/5 pt-3">
          <b className="text-fog">Seen on the web today:</b> {po.live.join(' · ')}
        </div>
      )}
      {pr.profile?.source && <div className="text-[11px] text-mist/60 mt-2">Season data: {pr.profile.source}{pr.profile.note ? ` — ${pr.profile.note}` : ''}</div>}
    </Card>
  )
  if (compact) return body
  return <Section kicker="Season · weekday · holidays · live prices" title="Why it costs this much" icon={<span>📈</span>}>{body}</Section>
}

/** 45-day strip of estimated trip cost by start date; tap a cheaper day to re-plan for it. */
export function BestDates({ trip, refresh }: { trip: any; refresh: () => void }) {
  const cal: any[] = trip.price_calendar || []
  const [pick, setPick] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const stats = useMemo(() => {
    if (!cal.length) return null
    const totals = cal.map(c => c.total)
    const lo = Math.min(...totals), hi = Math.max(...totals)
    const current = cal.find(c => c.date === trip.start_date)
    const best = cal.filter(c => c.date !== trip.start_date).reduce((a, b) => (b.total < a.total ? b : a), cal[0])
    return { lo, hi, current, best }
  }, [cal, trip.start_date])
  if (!stats) return null
  const { lo, hi, current, best } = stats
  const save = current ? current.total - best.total : 0
  const sel = cal.find(c => c.date === pick)
  return (
    <Section kicker="Flexible on dates?" title="Cheapest days to go" icon={<span>🗓️</span>}
      right={save > 300 ? <Chip tone="teal"><TrendingDown className="h-3 w-3" />Save up to {inr(save)}</Chip> : <Chip tone="mist">Your dates are already good value</Chip>}>
      <Card className="p-5">
        <div className="flex items-end gap-[3px] h-32 overflow-x-auto scrollbar-thin pb-1">
          {cal.map(c => {
            const h = hi === lo ? 60 : 18 + ((c.total - lo) / (hi - lo)) * 82
            const isCur = c.date === trip.start_date
            const tone = c.total <= lo + (hi - lo) * 0.25 ? 'bg-teal/80' : c.total >= lo + (hi - lo) * 0.75 ? 'bg-ember/80' : 'bg-gold/70'
            return (
              <button key={c.date} onClick={() => setPick(c.date)} title={`${c.dow} ${c.date}: ${inr(c.total)}${c.holiday ? ' · ' + c.holiday : ''}`}
                className="group flex flex-col items-center justify-end min-w-[14px] flex-1 h-full">
                <div className={`w-full rounded-t-md transition ${tone} ${isCur ? 'ring-2 ring-fog' : ''} ${pick === c.date ? 'ring-2 ring-sun' : ''} group-hover:brightness-125`} style={{ height: `${h}%` }} />
                <div className={`text-[9px] mt-1 ${c.dow === 'Sat' || c.dow === 'Sun' ? 'text-sun' : 'text-mist/60'}`}>{c.dow[0]}</div>
              </button>
            )
          })}
        </div>
        <div className="flex justify-between text-[10px] text-mist/70 mt-1"><span>{cal[0].date}</span><span>{cal[cal.length - 1].date}</span></div>
        <div className="mt-4 grid sm:grid-cols-3 gap-3 text-sm">
          <div><div className="text-[10px] uppercase tracking-widest text-mist">Your dates</div><div className="display text-xl">{current ? inr(current.total) : '—'}</div><div className="text-xs text-mist">{trip.start_date}</div></div>
          <div><div className="text-[10px] uppercase tracking-widest text-mist">Cheapest start</div><div className="display text-xl text-teal">{inr(best.total)}</div><div className="text-xs text-mist">{best.dow} {best.date}{best.level === 'off' ? ' · off-season' : ''}</div></div>
          <div className="flex items-end">
            {sel && sel.date !== trip.start_date ? (
              <Button disabled={busy} onClick={async () => { setBusy(true); try { await api.redate(trip.id, sel.date); refresh() } finally { setBusy(false); setPick(null) } }}>
                {busy ? 'Re-planning…' : `Re-plan for ${sel.dow} ${sel.date.slice(5)} (${inr(sel.total)})`}
              </Button>
            ) : <div className="text-xs text-mist">Tap a bar to see that day, then re-plan the whole trip for it (trains, weather and prices are re-checked).</div>}
          </div>
        </div>
        {sel && <div className="mt-3 text-xs text-mist flex flex-wrap gap-2 items-center"><span>{sel.dow} {sel.date}: <b className="text-fog">{inr(sel.total)}</b></span><Chip tone={LEVEL_TONE[sel.level]}>{sel.level}</Chip>{sel.weekend && <Chip tone="gold">includes Fri/Sat night</Chip>}{sel.holiday && <Chip tone="ember">{sel.holiday}</Chip>}{current && sel.total > current.total && <Chip tone="ember"><TrendingUp className="h-3 w-3" />{inr(sel.total - current.total)} more</Chip>}</div>}
        <div className="text-[11px] text-mist/60 mt-3">Estimates: green = cheapest quarter, red = dearest. Train fares are fixed, so bus, flight, stay and rental prices drive the swings.</div>
      </Card>
    </Section>
  )
}

/** Real hotels (from the web) for the recommended stay tier. */
export function RealHotels({ stay }: { stay: any }) {
  const tiers = (stay?.tiers || []).filter((t: any) => t.hotels?.length)
  const [tier, setTier] = useState<string>(stay?.recommended?.hotels?.length ? stay.recommended.tier : tiers[0]?.tier)
  if (!tiers.length) return null
  const cur = tiers.find((t: any) => t.tier === tier) || tiers[0]
  return (
    <Card className="p-5 mt-4">
      <div className="flex flex-wrap items-center gap-2 justify-between">
        <div className="text-sm font-semibold">Real places to stay <span className="text-mist font-normal">· price per room/night for your dates</span></div>
        <div className="flex gap-1">{tiers.map((t: any) => <button key={t.tier} onClick={() => setTier(t.tier)} className={`text-xs rounded-lg px-2.5 py-1 ${t.tier === cur.tier ? 'bg-sun text-ink font-semibold' : 'bg-white/5 text-mist'}`}>{t.tier}</button>)}</div>
      </div>
      <div className="grid sm:grid-cols-2 gap-3 mt-3">
        {cur.hotels.map((h: any) => (
          <div key={h.name} className="rounded-xl bg-white/5 border border-white/10 p-3">
            <div className="flex justify-between gap-2"><div className="font-semibold text-sm">{h.name}</div><div className="display text-lg whitespace-nowrap">{inr(h.price_trip)}</div></div>
            <div className="text-xs text-mist mt-0.5">{h.area}</div>
            <div className="flex gap-2 mt-1.5 items-center">{h.stars > 0 && <span className="text-gold text-xs">{'★'.repeat(h.stars)}</span>}{h.rating && <Chip tone={h.rating >= 8.5 ? 'teal' : 'gold'}>{h.rating}/10{h.reviews ? ` · ${h.reviews} reviews` : ''}</Chip>}{h.price !== h.price_trip && <span className="text-[10px] text-mist/70">today {inr(h.price)}</span>}</div>
          </div>
        ))}
      </div>
      {stay.hotels_source && <a href={stay.hotels_source} target="_blank" rel="noreferrer" className="text-[11px] text-teal hover:underline mt-3 inline-block">Source: Holidify hotel list ↗</a>}
    </Card>
  )
}
