import { useEffect, useState } from 'react'
import { CalendarPlus, Copy, Share2, Trash2, Wallet } from 'lucide-react'
import { api, inr } from '../api'
import { Button, Card, Chip, Section, inputCls } from '../ui'

/** Share the plan: WhatsApp, the phone's share sheet, copy, or add every stop to a calendar. */
export function ShareBar({ trip }: { trip: any }) {
  const [msg, setMsg] = useState('')
  const flash = (m: string) => { setMsg(m); setTimeout(() => setMsg(''), 2200) }
  const text = () => api.shareText(trip.id)
  return (
    <div className="flex flex-wrap gap-2 items-center no-print">
      <Button variant="soft" onClick={async () => { const t = await text(); window.open(`https://wa.me/?text=${encodeURIComponent(t)}`, '_blank') }}>
        <span className="mr-1">💬</span>WhatsApp
      </Button>
      {typeof navigator !== 'undefined' && 'share' in navigator && (
        <Button variant="soft" onClick={async () => { const t = await text(); try { await (navigator as any).share({ title: `Trip to ${trip.destination?.name}`, text: t }) } catch { /* cancelled */ } }}>
          <Share2 className="h-4 w-4 inline mr-1" />Share
        </Button>
      )}
      <Button variant="soft" onClick={async () => { const t = await text(); try { await navigator.clipboard.writeText(t); flash('Copied') } catch { flash('Copy blocked by the browser') } }}>
        <Copy className="h-4 w-4 inline mr-1" />Copy plan
      </Button>
      <a href={`/api/trip/${trip.id}/calendar.ics`} className="rounded-xl px-5 py-2.5 text-sm bg-white/8 text-fog hover:bg-white/12 border border-white/10">
        <CalendarPlus className="h-4 w-4 inline mr-1" />Add to calendar
      </a>
      {msg && <Chip tone="teal">{msg}</Chip>}
    </div>
  )
}

const CATS: [string, string][] = [['food', '🍛 Food'], ['stay', '🏨 Stay'], ['travel', '🚌 Travel'], ['local', '🛵 Local'], ['shopping', '🛍️ Shopping'], ['other', '🧾 Other']]

/** On-trip expense tracker. What you really pay is fed back to the cost models. */
export function Expenses({ trip }: { trip: any }) {
  const [data, setData] = useState<any>(null)
  const [cat, setCat] = useState('food')
  const [amount, setAmount] = useState('')
  const [note, setNote] = useState('')
  const [err, setErr] = useState('')
  useEffect(() => { api.expenses(trip.id).then(setData).catch(() => {}) }, [trip.id])
  const planned: Record<string, number> = Object.fromEntries((trip.cost_check?.rows || []).map((r: any) => [r.key, r.planned]))
  const add = async () => {
    const v = Number(amount)
    if (!v || v <= 0) { setErr('Enter an amount'); return }
    setErr('')
    try { setData(await api.addExpense(trip.id, { category: cat, amount: v, note })); setAmount(''); setNote('') } catch (e: any) { setErr(e.message) }
  }
  return (
    <Section kicker="During the trip" title="Expense tracker" icon={<Wallet className="h-6 w-6 text-sun" />}
      right={data ? <div className="text-right"><div className="display text-2xl">{inr(data.spent)}</div><div className={`text-xs ${data.left < 0 ? 'text-ember' : 'text-teal'}`}>{data.budget ? (data.left < 0 ? `${inr(-data.left)} over budget` : `${inr(data.left)} left of ${inr(data.budget)}`) : 'spent'}</div></div> : null}>
      <Card className="p-5">
        <div className="grid grid-cols-2 sm:grid-cols-[10rem_8rem_1fr_auto] gap-2">
          <select className={inputCls} value={cat} onChange={e => setCat(e.target.value)}>{CATS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
          <input className={inputCls} inputMode="numeric" placeholder="₹ amount" value={amount} onChange={e => setAmount(e.target.value.replace(/[^\d.]/g, ''))} />
          <input className={`${inputCls} col-span-2 sm:col-span-1`} placeholder="What for? e.g. homestay night 1, scooty rent" value={note} maxLength={120} onChange={e => setNote(e.target.value)} onKeyDown={e => e.key === 'Enter' && add()} />
          <Button onClick={add} className="col-span-2 sm:col-span-1">Add</Button>
        </div>
        {err && <div className="text-xs text-ember mt-2">{err}</div>}
        {data && Object.keys(data.by_category).length > 0 && (
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 mt-4">
            {CATS.filter(([k]) => data.by_category[k]).map(([k, l]) => {
              const p = planned[k] || 0
              const s = data.by_category[k]
              return <div key={k} className="rounded-xl bg-white/5 border border-white/10 px-3 py-2"><div className="text-xs text-mist">{l}</div><div className="font-semibold">{inr(s)}{p ? <span className={`text-xs ml-1 ${s > p ? 'text-ember' : 'text-teal'}`}>/ {inr(p)} planned</span> : null}</div></div>
            })}
          </div>
        )}
        {data?.items?.length > 0 && (
          <ul className="mt-4 divide-y divide-white/5">
            {[...data.items].reverse().slice(0, 30).map((e: any) => (
              <li key={e.id} className="flex items-center justify-between py-2 text-sm">
                <span><Chip className="mr-2">{e.category}</Chip>{e.note || '—'}</span>
                <span className="flex items-center gap-3"><b>{inr(e.amount)}</b><button title="Remove" onClick={async () => setData(await api.delExpense(trip.id, e.id))}><Trash2 className="h-4 w-4 text-mist hover:text-ember" /></button></span>
              </li>
            ))}
          </ul>
        )}
        <div className="text-[11px] text-mist/70 mt-3">Real prices you log (a homestay night, a scooty rent, a meal) teach the agents, so the next plan for this place is closer to reality.</div>
      </Card>
    </Section>
  )
}

/** Passcode screen shown when the app is online and protected. */
export function Gate({ onOpen }: { onOpen: () => void }) {
  const [code, setCode] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const go = async () => {
    setBusy(true); setErr('')
    try { await api.login(code); onOpen() } catch (e: any) { setErr(e.message || 'Wrong passcode') } finally { setBusy(false) }
  }
  return (
    <div className="min-h-screen grid place-items-center px-4">
      <Card strong className="p-8 w-full max-w-sm text-center">
        <div className="text-5xl">🧭</div>
        <div className="display text-3xl mt-3">Travel<span className="grad-text">Buddy</span></div>
        <div className="text-sm text-mist mt-2">Private app. Enter your passcode.</div>
        <input autoFocus type="password" className={`${inputCls} mt-5 text-center tracking-widest`} value={code} onChange={e => setCode(e.target.value)} onKeyDown={e => e.key === 'Enter' && go()} />
        {err && <div className="text-xs text-ember mt-2">{err}</div>}
        <Button className="w-full mt-4" disabled={!code || busy} onClick={go}>{busy ? 'Checking…' : 'Open'}</Button>
      </Card>
    </div>
  )
}
