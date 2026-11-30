import { motion } from 'framer-motion'
import type { ReactNode } from 'react'

export const Card = ({ children, className = '', strong = false, onClick }: { children: ReactNode; className?: string; strong?: boolean; onClick?: () => void }) => (
  <div onClick={onClick} className={`${strong ? 'glass-strong' : 'glass'} rounded-2xl ${onClick ? 'cursor-pointer card-hover' : ''} ${className}`}>{children}</div>
)

export const Section = ({ title, kicker, icon, children, className = '', right }: { title: string; kicker?: string; icon?: ReactNode; children: ReactNode; className?: string; right?: ReactNode }) => (
  <motion.section initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.45 }} className={`mt-10 ${className}`}>
    <div className="flex items-end justify-between gap-4 mb-4">
      <div>
        {kicker && <div className="text-[11px] uppercase tracking-[0.2em] text-sun/90 font-semibold mb-1">{kicker}</div>}
        <h2 className="text-2xl md:text-3xl font-medium flex items-center gap-2">{icon}{title}</h2>
      </div>
      {right}
    </div>
    {children}
  </motion.section>
)

export const Chip = ({ children, tone = 'mist', className = '' }: { children: ReactNode; tone?: 'mist' | 'sun' | 'teal' | 'ember' | 'gold' | 'leaf'; className?: string }) => {
  const tones: Record<string, string> = {
    mist: 'bg-white/5 text-mist border-white/10',
    sun: 'bg-sun/15 text-sun border-sun/30',
    teal: 'bg-teal/15 text-teal border-teal/30',
    ember: 'bg-ember/15 text-ember border-ember/30',
    gold: 'bg-gold/15 text-gold border-gold/30',
    leaf: 'bg-leaf/15 text-leaf border-leaf/30',
  }
  return <span className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold tracking-wide ${tones[tone]} ${className}`}>{children}</span>
}

export const Button = ({ children, onClick, variant = 'primary', disabled, className = '', type = 'button' }: { children: ReactNode; onClick?: () => void; variant?: 'primary' | 'ghost' | 'soft'; disabled?: boolean; className?: string; type?: 'button' | 'submit' }) => {
  const v = {
    primary: 'bg-gradient-to-r from-sun to-gold text-ink font-bold shadow-[0_10px_30px_rgba(255,138,61,0.35)] hover:brightness-110',
    ghost: 'border border-white/15 text-fog hover:bg-white/5',
    soft: 'bg-white/8 text-fog hover:bg-white/12 border border-white/10',
  }[variant]
  return (
    <button type={type} disabled={disabled} onClick={onClick} className={`rounded-xl px-5 py-2.5 text-sm transition disabled:opacity-40 disabled:cursor-not-allowed ${v} ${className}`}>
      {children}
    </button>
  )
}

export const Field = ({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) => (
  <label className="block">
    <div className="text-[11px] uppercase tracking-[0.18em] text-mist font-semibold mb-1.5">{label}</div>
    {children}
    {hint && <div className="text-xs text-mist/70 mt-1">{hint}</div>}
  </label>
)

export const inputCls = 'w-full rounded-xl bg-ink-2/80 border border-white/10 px-4 py-3 text-fog placeholder:text-mist/50 focus:outline-none focus:border-sun/60 focus:ring-2 focus:ring-sun/20 transition'

export const Stat = ({ label, value, sub, tone = 'fog' }: { label: string; value: ReactNode; sub?: ReactNode; tone?: string }) => (
  <div className="glass rounded-xl px-4 py-3">
    <div className="text-[10px] uppercase tracking-[0.2em] text-mist/80">{label}</div>
    <div className={`text-xl font-semibold text-${tone} display`}>{value}</div>
    {sub && <div className="text-xs text-mist/80 mt-0.5">{sub}</div>}
  </div>
)

export const Skeleton = ({ className = '' }: { className?: string }) => <div className={`skeleton rounded-xl ${className}`} />

export const Stars = ({ v }: { v?: number | null }) => {
  if (v == null) return null
  const full = Math.round(v)
  return <span className="text-gold text-xs tracking-tight" title={`${v}/5`}>{'★'.repeat(full)}<span className="text-white/20">{'★'.repeat(5 - full)}</span></span>
}

export const Score = ({ v }: { v?: number | null }) => {
  if (v == null) return null
  const tone = v >= 8.5 ? 'teal' : v >= 7 ? 'gold' : 'mist'
  return <Chip tone={tone as any}>{v.toFixed(1)}/10</Chip>
}
