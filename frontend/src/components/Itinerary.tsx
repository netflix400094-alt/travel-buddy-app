import { motion } from 'framer-motion'
import { Sunrise, Sunset, CloudRain, Thermometer } from 'lucide-react'
import { Card, Chip, Section } from '../ui'
import { TripMap, DAY_COLORS } from './TripMap'

const ICON: Record<string, string> = { meal: '🍽️', note: '📍', place: '•', night: '🌙' }

export function ItineraryView({ trip, compact = false }: { trip: any; compact?: boolean }) {
  const it = trip.itinerary
  if (!it) return null
  return (
    <Section kicker={`${trip.days} days · ~${it.total_km} km local`} title="Your itinerary" icon={<span>🗺️</span>}
      right={trip.weather?.summary && <Chip tone="teal"><Thermometer className="h-3 w-3" />{trip.weather.summary}</Chip>}>
      {!compact && <div className="mb-4"><TripMap trip={trip} /></div>}
      <div className={`grid gap-4 ${compact ? '' : 'lg:grid-cols-2'}`}>
        {it.days.map((d: any, di: number) => (
          <motion.div key={d.day} initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: di * 0.08 }}>
            <Card className="p-0 overflow-hidden">
              <div className="relative">
                {(() => { const img = d.items.find((i: any) => i.image)?.image; return img ? <img src={img} alt="" className="absolute inset-0 h-full w-full object-cover opacity-35" /> : null })()}
                <div className="absolute inset-0 bg-gradient-to-r from-panel via-panel/85 to-panel/40" />
                <div className="relative p-5 flex items-start justify-between gap-3">
                  <div>
                    <div className="text-[11px] uppercase tracking-[0.22em] font-semibold flex items-center gap-2" style={{ color: DAY_COLORS[(d.day - 1) % DAY_COLORS.length] }}><span className="h-2 w-2 rounded-full" style={{ background: DAY_COLORS[(d.day - 1) % DAY_COLORS.length] }} />Day {d.day} · {d.weekday}, {d.date}</div>
                    <div className="display text-2xl font-medium mt-1">{d.title}</div>
                    {d.story && <div className="text-sm text-mist mt-1">{d.story}</div>}
                  </div>
                  <div className="text-right text-[11px] text-mist shrink-0 space-y-1">
                    <div className="flex items-center gap-1 justify-end"><Sunrise className="h-3 w-3 text-gold" />{d.sunrise}</div>
                    <div className="flex items-center gap-1 justify-end"><Sunset className="h-3 w-3 text-ember" />{d.sunset}</div>
                    {d.weather && <div className="flex items-center gap-1 justify-end"><Thermometer className="h-3 w-3" />{Math.round(d.weather.tmin)}–{Math.round(d.weather.tmax)}°</div>}
                    {d.weather?.rain_prob != null && d.weather.rain_prob > 30 && <div className="flex items-center gap-1 justify-end text-teal"><CloudRain className="h-3 w-3" />{d.weather.rain_prob}%</div>}
                    <div>{d.km} km</div>
                  </div>
                </div>
              </div>
              <div className="relative timeline px-5 pb-5 pt-2">
                {d.items.map((it2: any, i: number) => (
                  <div key={i} className="relative pl-9 py-2.5">
                    <span className={`absolute left-[0.58rem] top-[1.05rem] h-3.5 w-3.5 rounded-full border-2 ${it2.kind === 'place' ? 'bg-sun border-sun shadow-[0_0_12px_rgba(255,138,61,0.7)]' : 'bg-panel border-mist/50'}`} />
                    <div className="flex items-start gap-3">
                      <div className="w-[4.6rem] shrink-0 text-xs tabular-nums text-mist pt-0.5">{it2.time}{it2.end ? <div className="text-[10px] text-mist/50">→ {it2.end}</div> : null}</div>
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className={`font-semibold ${it2.kind === 'place' ? '' : 'text-mist'}`}>{ICON[it2.kind] !== '•' && <span className="mr-1">{ICON[it2.kind]}</span>}{it2.title}</span>
                          {it2.golden_hour && <Chip tone="gold">golden hour</Chip>}
                          {it2.travel_min > 12 && <Chip>{it2.travel_min} min · {it2.km} km</Chip>}
                          {it2.entry_fee_inr ? <Chip tone="teal">₹{it2.entry_fee_inr}</Chip> : null}
                        </div>
                        {(it2.why || it2.detail) && <div className="text-xs text-mist mt-0.5 line-clamp-2">{it2.why || it2.detail}</div>}
                        {it2.timings && <div className="text-[11px] text-mist/60 mt-0.5">⏰ {it2.timings}{it2.best_time ? ` · best ${it2.best_time}` : ''}</div>}
                        {it2.season_note && <div className="text-[11px] text-gold/90 mt-0.5">🗓️ {it2.season_note}</div>}
                        {it2.extra?.label && <div className="text-[11px] text-teal/90 mt-0.5">🎟️ {it2.extra.label}</div>}
                      </div>
                      {it2.image && !compact && <img src={it2.image} alt="" loading="lazy" className="h-14 w-20 rounded-lg object-cover shrink-0 hidden sm:block" />}
                    </div>
                  </div>
                ))}
                {d.rain_plan && (
                  <div className="ml-9 mt-2 rounded-xl bg-teal/10 border border-teal/25 p-3 text-xs">
                    <div className="font-semibold text-teal flex items-center gap-1"><CloudRain className="h-3.5 w-3.5" />{d.rain_plan.snow ? "Snow" : "Rain"} plan B · {d.rain_plan.chance != null ? `${d.rain_plan.chance}% chance` : ''}{d.rain_plan.mm ? ` · ~${d.rain_plan.mm} mm` : ''}</div>
                    <div className="mt-1 text-fog/90">{d.rain_plan.tip}</div>
                    {d.rain_plan.swap_out?.length > 0 && <div className="mt-1 text-mist">Hold for a dry window: {d.rain_plan.swap_out.join(', ')}</div>}
                    {d.rain_plan.indoor?.length > 0 && <div className="mt-0.5 text-mist">Covered swaps: <span className="text-fog">{d.rain_plan.indoor.join(', ')}</span></div>}
                  </div>
                )}
                {(d.photo_moment || d.pro_tip) && (
                  <div className="ml-9 mt-2 grid sm:grid-cols-2 gap-2 text-xs">
                    {d.photo_moment && <div className="rounded-xl bg-gold/10 border border-gold/20 p-2.5">📸 {d.photo_moment}</div>}
                    {d.pro_tip && <div className="rounded-xl bg-teal/10 border border-teal/20 p-2.5">💡 {d.pro_tip}</div>}
                  </div>
                )}
              </div>
            </Card>
          </motion.div>
        ))}
      </div>
      {it.multi_day?.length > 0 && (
        <div className="mt-4 text-sm text-mist">
          <span className="font-semibold text-fog">Multi-day experiences (plan separately):</span> {it.multi_day.map((o: any) => o.name + (o.time_required ? ` (${o.time_required})` : '')).join(' · ')}
        </div>
      )}
      {it.optional?.length > 0 && (
        <div className="mt-4 text-sm text-mist">
          <span className="font-semibold text-fog">If time permits:</span> {it.optional.map((o: any) => o.name).join(' · ')}
        </div>
      )}
    </Section>
  )
}
