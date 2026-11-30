import { useEffect, useState } from 'react'
import { Compass, TrainFront, FolderOpen, Bot, Sparkles, Download } from 'lucide-react'
import { Plan } from './components/Plan'
import { Trains } from './components/Trains'
import { TripsList, Agents } from './components/Misc'
import { useHealth, useLocal } from './hooks'
import { Chip } from './ui'
import { Gate } from './components/Extras'
import { api } from './api'

type Tab = 'plan' | 'trains' | 'trips' | 'agents'

export default function App() {
  const [tab, setTab] = useState<Tab>(() => { const q = new URLSearchParams(location.search).get('tab'); return (['plan', 'trains', 'trips', 'agents'].includes(q || '') ? q : 'plan') as Tab })
  const [installEvt, setInstallEvt] = useState<any>(null)
  const [tripId, setTripId] = useLocal<string | null>('tb.tripId', null)
  const { health, reload } = useHealth()
  const llm = health?.llm
  const [locked, setLocked] = useState(false)
  useEffect(() => {
    api.session().then(s => setLocked(s.required && !s.ok)).catch(() => {})
    const bip = (e: any) => { e.preventDefault(); setInstallEvt(e) }
    window.addEventListener('beforeinstallprompt', bip)
    const on = () => setLocked(true)
    window.addEventListener('tb:locked', on)
    return () => { window.removeEventListener('tb:locked', on); window.removeEventListener('beforeinstallprompt', bip) }
  }, [])
  if (locked) return <Gate onOpen={() => window.location.reload()} />

  const tabs: { id: Tab; label: string; icon: any }[] = [
    { id: 'plan', label: 'Plan a trip', icon: Compass },
    { id: 'trains', label: 'Trains', icon: TrainFront },
    { id: 'trips', label: 'My trips', icon: FolderOpen },
    { id: 'agents', label: 'Agents', icon: Bot },
  ]

  return (
    <div className="min-h-screen">
      <header className="sticky top-0 z-40 no-print">
        <div className="glass-strong border-x-0 border-t-0 rounded-none">
          <div className="mx-auto max-w-7xl px-4 sm:px-6 h-16 flex items-center justify-between gap-4">
            <button onClick={() => { setTab('plan') }} className="flex items-center gap-2.5">
              <span className="grid place-items-center h-9 w-9 rounded-xl bg-gradient-to-br from-sun to-ember shadow-[0_8px_24px_rgba(255,138,61,0.4)]"><Compass className="h-5 w-5 text-ink" /></span>
              <span className="display text-xl font-semibold tracking-tight">Travel<span className="grad-text">Buddy</span></span>
            </button>
            <nav className="hidden md:flex items-center gap-1 rounded-2xl bg-white/5 p-1 border border-white/10">
              {tabs.map(t => (
                <button key={t.id} onClick={() => setTab(t.id)} className={`flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold transition ${tab === t.id ? 'bg-gradient-to-r from-sun/90 to-gold/90 text-ink shadow' : 'text-mist hover:text-fog hover:bg-white/5'}`}>
                  <t.icon className="h-4 w-4" />{t.label}
                </button>
              ))}
            </nav>
            <div className="flex items-center gap-2">
              {installEvt && (
                <button onClick={async () => { installEvt.prompt(); await installEvt.userChoice.catch(() => null); setInstallEvt(null) }}>
                  <Chip tone="sun"><Download className="h-3 w-3" />Install app</Chip>
                </button>
              )}
              {llm && (
                <button onClick={reload} title={llm.available ? `LLM: ${llm.provider} · ${llm.calls} calls` : 'No LLM key — running in heuristic mode. Add GROQ_API_KEY to .env and click to reload.'}>
                  <Chip tone={llm.available ? 'teal' : 'gold'}><Sparkles className="h-3 w-3" />{llm.available ? `AI · ${llm.provider}` : 'heuristic mode'}</Chip>
                </button>
              )}
            </div>
          </div>
          <nav className="md:hidden flex items-center gap-1 px-3 pb-2 overflow-x-auto scrollbar-thin">
            {tabs.map(t => (
              <button key={t.id} onClick={() => setTab(t.id)} className={`flex items-center gap-1.5 rounded-xl px-3 py-1.5 text-xs font-semibold whitespace-nowrap ${tab === t.id ? 'bg-sun text-ink' : 'text-mist bg-white/5'}`}>
                <t.icon className="h-3.5 w-3.5" />{t.label}
              </button>
            ))}
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-4 sm:px-6 pb-24">
        {tab === 'plan' && <Plan tripId={tripId} setTripId={setTripId} />}
        {tab === 'trains' && <Trains />}
        {tab === 'trips' && <TripsList open={id => { setTripId(id); setTab('plan') }} />}
        {tab === 'agents' && <Agents />}
      </main>

      <footer className="no-print text-center text-xs text-mist/60 py-8">
        All costs are careful estimates from live data + learned history; verify before booking. Built with free public sources (OSM, OSRM, Open-Meteo, erail, Holidify, Wikivoyage).
      </footer>
    </div>
  )
}
