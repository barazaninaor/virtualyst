import type { ReactNode } from 'react'

export const RULES = { swing: 'Swing', options: 'Options', long_term: 'Long Term' } as const

export const money = (value: number | null, digits = 0) => value === null ? '–'
  : `${value < 0 ? '−' : ''}$${Math.abs(value).toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })}`
export const gain = (value: number | null, digits = 0) => value === null ? '–' : `${value > 0 ? '+' : ''}${money(value, digits)}`
export const percent = (value: number | null, digits = 1) => value === null ? '–'
  : `${value > 0 ? '+' : value < 0 ? '−' : ''}${Math.abs(value).toFixed(digits)}%`
export const tone = (value: number | null) => !value ? '' : value > 0 ? 'up' : 'down'
export const day = (at: string) => new Date(at.length === 10 ? `${at}T12:00:00` : at).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: '2-digit' })

export const Title = ({ children, text }: { children: ReactNode; text?: ReactNode }) => (
  <header className="page-title"><h1>{children}</h1>{text && <p>{text}</p>}</header>
)

export const Stat = ({ name, value, note, color }: { name: string; value: ReactNode; note?: ReactNode; color?: string }) => (
  <div className="card stat"><span className="stat-name">{name}</span><strong className={color}>{value}</strong>{note && <span className="stat-note">{note}</span>}</div>
)

export const Loading = () => (
  <div className="spinner-container" role="status"><div className="spinner-ring" />
    <span>Loading prices. After a quiet period the server needs up to a minute to wake up.</span></div>
)
