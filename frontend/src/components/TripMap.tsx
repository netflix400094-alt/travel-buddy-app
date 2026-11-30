import 'leaflet/dist/leaflet.css'
import L from 'leaflet'
import { Fragment, useMemo, useState } from 'react'
import { MapContainer, Marker, Polyline, Popup, TileLayer, useMap } from 'react-leaflet'
import { useEffect } from 'react'

export const DAY_COLORS = ['#ff8a3d', '#2dd4bf', '#f5c76a', '#ff5c7a', '#7ed49a', '#a78bfa', '#60a5fa', '#f472b6']

function pin(label: string, color: string, size = 26) {
  return L.divIcon({
    className: '',
    iconSize: [size, size],
    iconAnchor: [size / 2, size / 2],
    html: `<div style="width:${size}px;height:${size}px;border-radius:999px;background:${color};color:#0a0e13;font:700 12px Manrope,sans-serif;display:grid;place-items:center;box-shadow:0 0 0 3px rgba(10,14,19,.85),0 6px 18px rgba(0,0,0,.5)">${label}</div>`,
  })
}

function Fit({ points }: { points: [number, number][] }) {
  const map = useMap()
  useEffect(() => {
    if (points.length > 1) map.fitBounds(L.latLngBounds(points), { padding: [36, 36] })
    else if (points.length === 1) map.setView(points[0], 11)
  }, [map, points])
  return null
}

export function TripMap({ trip }: { trip: any }) {
  const days = trip.itinerary?.days || []
  const base = trip.destination?.lat ? ([trip.destination.lat, trip.destination.lon] as [number, number]) : null
  const [only, setOnly] = useState<number | null>(null)
  const stops = useMemo(
    () =>
      days.map((d: any) => ({
        day: d.day,
        title: d.title,
        places: d.items.filter((i: any) => i.kind === 'place' && i.lat && !i.approx_location).map((i: any) => ({ ...i, pos: [i.lat, i.lon] as [number, number] })),
      })),
    [days],
  )
  const points = useMemo(() => {
    const pts: [number, number][] = base ? [base] : []
    stops.forEach((s: any) => { if (only == null || only === s.day) s.places.forEach((p: any) => pts.push(p.pos)) })
    return pts
  }, [stops, base, only])
  if (!base || !stops.some((s: any) => s.places.length)) return null

  return (
    <div className="glass rounded-2xl overflow-hidden">
      <div className="flex flex-wrap items-center gap-2 px-4 py-3 border-b border-white/10">
        <span className="text-[11px] uppercase tracking-[0.2em] text-mist font-semibold mr-1">Route map</span>
        <button onClick={() => setOnly(null)} className={`rounded-full px-3 py-1 text-xs border ${only == null ? 'border-sun bg-sun/15 text-fog' : 'border-white/15 text-mist'}`}>All days</button>
        {stops.map((s: any) => (
          <button key={s.day} onClick={() => setOnly(s.day)} className={`rounded-full px-3 py-1 text-xs border flex items-center gap-1.5 ${only === s.day ? 'border-white/40 bg-white/10 text-fog' : 'border-white/15 text-mist'}`}>
            <span className="h-2.5 w-2.5 rounded-full" style={{ background: DAY_COLORS[(s.day - 1) % DAY_COLORS.length] }} />Day {s.day}
          </button>
        ))}
      </div>
      <div className="h-[340px] md:h-[420px]">
        <MapContainer center={base} zoom={10} scrollWheelZoom={false} style={{ height: '100%', width: '100%', background: '#0f151d' }}>
          <TileLayer
            className="tb-dark-tiles"
            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
            url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
            maxZoom={18}
          />
          <Fit points={points} />
          <Marker position={base} icon={pin('★', '#d6dee8', 30)}><Popup>Your base: {trip.stay?.base_area || trip.destination?.name}</Popup></Marker>
          {stops.map((s: any) => {
            if (only != null && only !== s.day) return null
            const color = DAY_COLORS[(s.day - 1) % DAY_COLORS.length]
            const line = [base, ...s.places.map((p: any) => p.pos), base]
            return (
              <Fragment key={s.day}>
                <Polyline positions={line} pathOptions={{ color, weight: 3, opacity: 0.85, dashArray: '6 8' }} />
                {s.places.map((p: any, i: number) => (
                  <Marker key={p.title} position={p.pos} icon={pin(`${s.day}.${i + 1}`, color)}>
                    <Popup>
                      <b>Day {s.day} · {p.time}</b><br />{p.title}{p.timings ? <><br /><span style={{ fontSize: 11 }}>⏰ {p.timings}</span></> : null}
                    </Popup>
                  </Marker>
                ))}
              </Fragment>
            )
          })}
        </MapContainer>
      </div>
    </div>
  )
}
