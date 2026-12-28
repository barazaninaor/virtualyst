const BASE = (import.meta.env.VITE_API_URL ?? 'http://localhost:8095').replace(/\/$/, '')
const TOKEN = 'virtualyst_token'

export type Rules = 'swing' | 'options' | 'long_term'
export type Side = 'Long' | 'Short' | 'Options'
export type Right = 'C' | 'P'
export type Leg = {
  name: string; right: Right | null; strike: number | null; expiration: string | null; quantity: number; average: number
  price: number; price_kind: 'live' | 'last' | 'saved' | 'old' | 'cost'; value: number; pnl: number; iv?: number; delta?: number; gamma?: number; theta?: number; vega?: number
}
export type Greeks = { iv: number | null; delta: number | null; gamma: number | null; theta: number | null; vega: number | null }
export type Trade = Greeks & {
  id: number; symbol: string; strategy: string; side: Side; thesis: string; stop: number | null; target: number | null
  sector: string | null; opened_at: string; closed_at: string | null; spot: number | null; legs: Leg[]; value: number
  pnl: number; pnl_percent: number | null; realized: number; unrealized: number; fees: number; income: number
  max_profit: number | null; max_loss: number | null; days_left: number | null
  at_entry: Partial<Greeks & { spot: number | null; stop: number | null; earnings: string | null }>
  days_held: number; day_percent: number | null; quantity: number; entry_price: number | null; exit_price: number | null
  cost: number; weight: number | null; risk_multiple: number | null; premium: number | null; breakevens: number[]
  contracts: { quantity: number; right: Right; strike: number; expiration: string }[]; sold_distance: number | null
  of_max_profit: number | null; return_on_risk: number | null; risk_weight: number | null; ended: string | null
  fills: { name: string; quantity: number; price: number; fee: number; at: string }[]; alerts: string[]
}
export type Day = { day: string; equity: number; benchmark: number }
export type Portfolio = {
  id: number; name: string; goal: string; rules: Rules; starting_cash: number; created_at: string; archived: boolean
  equity: number; cash: number; free: number | null; return_percent: number; benchmark_percent: number | null; day_change: number
  values: { long: number; short: number; options: number }; drawdown: number; history: Day[]; open: Trade[]; closed: Trade[]
  stats: { closed: number; win_rate: number | null; average_win: number | null; average_loss: number | null; profit_factor: number | null; expectancy: number | null }
}
export type Overview = { updated: string; market_open: boolean; prices: boolean; benchmark: string; portfolios: Portfolio[] }
export type Contract = { right: Right; strike: number; bid: number; ask: number; last: number | null; interest: number | null }
export type Chain = { symbol: string; price: number; day: string; market_open: boolean; expirations: string[]; expiration: string | null; contracts: Contract[] }
export type LegOrder = { right: Right | null; strike: number | null; expiration: string | null; quantity: number; price: number | null }
export type Order = { symbol: string; legs: LegOrder[]; thesis: string; stop: number | null; target: number | null }
export type Plan = {
  symbol: string; name: string | null; strategy: string; side: Side; legs: { name: string; quantity: number; price: number }[]
  cash: number; fees: number; max_profit: number | null; max_loss: number | null; free_before: number; free_after: number
  enough: boolean; earnings: string | null; warnings: string[]
}

export const isLoggedIn = () => Boolean(localStorage.getItem(TOKEN))
export const logOut = () => {
  localStorage.removeItem(TOKEN)
  window.location.hash = '#/login'
}

export async function request<T>(path: string, body?: unknown): Promise<T> {
  const token = localStorage.getItem(TOKEN)
  let response: Response
  try {
    response = await fetch(BASE + path, {
      method: body === undefined ? 'GET' : 'POST',
      headers: {
        ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new Error('The server is not reachable. Try again in a minute.')
  }
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    if (response.status === 401 && token) logOut()
    throw new Error(typeof data?.detail === 'string' ? data.detail
      : response.status === 422 ? 'One of the values is not valid.' : `Request failed (${response.status})`)
  }
  return data as T
}

export async function logIn(username: string, password: string) {
  const { token } = await request<{ token: string }>('/auth/login', { username, password })
  localStorage.setItem(TOKEN, token)
}
