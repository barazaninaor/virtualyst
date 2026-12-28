import { useState } from 'react'
import { request, type Chain, type Contract, type LegOrder, type Order, type Plan, type Portfolio, type Right } from './api'
import { gain, money } from './ui'

type Kind = 'Long Stock' | 'Short Stock' | 'Options'
type Row = { sell: boolean; right: Right; strike: string; price: string }

/** Legs of each structure, from the lowest strike to the highest. */
const SHAPES: Record<string, [sell: boolean, right: Right][]> = {
  'Bull Put Spread': [[false, 'P'], [true, 'P']], 'Bear Call Spread': [[true, 'C'], [false, 'C']],
  'Iron Condor': [[false, 'P'], [true, 'P'], [true, 'C'], [false, 'C']],
  'Iron Butterfly': [[false, 'P'], [true, 'P'], [true, 'C'], [false, 'C']],
  'Short Put': [[true, 'P']], 'Covered Call': [[true, 'C']], 'Long Call': [[false, 'C']], 'Long Put': [[false, 'P']],
  'Bull Call Spread': [[false, 'C'], [true, 'C']], 'Bear Put Spread': [[true, 'P'], [false, 'P']],
}
const value = (text: string) => (text.trim() === '' ? null : Number(text))

export const TradeForm = ({ home, done }: { home: Portfolio; done: () => Promise<void> }) => {
  const [kind, setKind] = useState<Kind>(home.name === 'Swing Shorts' ? 'Short Stock' : home.rules === 'options' || home.name.includes('Puts') ? 'Options' : 'Long Stock')
  const [symbol, setSymbol] = useState('')
  const [size, setSize] = useState('')
  const [price, setPrice] = useState('')
  const [stop, setStop] = useState('')
  const [target, setTarget] = useState('')
  const [thesis, setThesis] = useState('')
  const [chain, setChain] = useState<Chain>()
  const [shape, setShape] = useState(home.name.includes('Puts') ? 'Short Put' : 'Bull Put Spread')
  const [rows, setRows] = useState<Row[]>([])
  const [plan, setPlan] = useState<Plan>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [expiry, setExpiry] = useState('')
  const options = kind === 'Options'
  const typing = chain !== undefined && !chain.expirations.length // the server got no list of options
  const touch = <T,>(set: (v: T) => void) => (v: T) => { set(v); setPlan(undefined); setError('') }

  const run = async (job: () => Promise<void>) => {
    setBusy(true)
    setError('')
    try { await job() } catch (reason) { setError((reason as Error).message) }
    setBusy(false)
  }
  const load = (expiration?: string) => run(async () => {
    const found = await request<Chain>(`/options/${encodeURIComponent(symbol.trim().toUpperCase())}${expiration ? `?expiration=${expiration}` : ''}`)
    setChain(found)
    setPlan(undefined)
    if (!rows.length) choose(shape)
  })
  const choose = (name: string) => {
    setShape(name)
    setPlan(undefined)
    setRows(SHAPES[name].map(([sell, right]) => ({ sell, right, strike: '', price: '' })))
  }
  const change = (index: number, part: Partial<Row>) => {
    setPlan(undefined)
    setRows(rows.map((row, i) => (i === index ? { ...row, ...part } : row)))
  }
  const contract = (row: Row): Contract | undefined => chain?.contracts.find((c) => c.right === row.right && c.strike === Number(row.strike))
  const order = (): Order => {
    const count = Number(size)
    const legs: LegOrder[] = options
      ? rows.map((row) => ({ right: row.right, strike: value(row.strike), expiration: (typing ? expiry : chain?.expiration) || null, quantity: row.sell ? -count : count, price: value(row.price) }))
      : [{ right: null, strike: null, expiration: null, quantity: kind === 'Short Stock' ? -count : count, price: value(price) }]
    return { symbol: symbol.trim().toUpperCase(), legs, thesis: thesis.trim(), stop: options ? null : value(stop), target: options ? null : value(target) }
  }
  const ready = symbol.trim() && Number(size) > 0 && Number.isInteger(Number(size)) && (!options || (rows.length > 0 && rows.every((r) => r.strike && (!typing || r.price)) && (!typing || expiry)))

  return (
    <section className="card">
      <h2>New Trade</h2>
      <div className="fields">
        <label>Type<select value={kind} onChange={(e) => touch(setKind)(e.target.value as Kind)}>{['Long Stock', 'Short Stock', 'Options'].map((k) => <option key={k}>{k}</option>)}</select></label>
        <label>Symbol<input value={symbol} maxLength={10} autoCapitalize="characters" onChange={(e) => { touch(setSymbol)(e.target.value.toUpperCase()); setChain(undefined) }} /></label>
        <label>{options ? 'Contracts' : 'Shares'}<input type="number" min={1} step={1} value={size} onChange={(e) => touch(setSize)(e.target.value)} /></label>
        {!options && <>
          <label>Price<input type="number" min={0} step="any" value={price} placeholder="Market" onChange={(e) => touch(setPrice)(e.target.value)} /></label>
          <label>Stop<input type="number" min={0} step="any" value={stop} onChange={(e) => touch(setStop)(e.target.value)} /></label>
          <label>Target<input type="number" min={0} step="any" value={target} onChange={(e) => touch(setTarget)(e.target.value)} /></label>
        </>}
        {options && !chain && <button className="button plain" disabled={busy || !symbol.trim()} onClick={() => void load()}>{busy ? 'Loading' : 'Load Options'}</button>}
        {options && chain && <>
          <label>Structure<select value={shape} onChange={(e) => choose(e.target.value)}>{Object.keys(SHAPES).map((s) => <option key={s}>{s}</option>)}</select></label>
          {typing ? <label>Expiration<input type="date" value={expiry} onChange={(e) => touch(setExpiry)(e.target.value)} /></label> : <label>Expiration<select value={chain.expiration ?? ''} disabled={busy} onChange={(e) => void load(e.target.value)}>{chain.expirations.map((d) => <option key={d}>{d}</option>)}</select></label>}
        </>}
      </div>
      {options && chain && <>
        <p className="muted">{chain.symbol} is at {money(chain.price, 2)}. {typing
          ? 'Yahoo sends no list of options to the server now. Copy the expiration, strikes and prices from your broker or from Nalpha.'
          : 'An empty price means the ask when you buy and the bid when you sell.'}</p>
        <div className="legs">{rows.map((row, i) => {
          const found = contract(row)
          return (
            <div className="leg" key={i}>
              <b className={row.sell ? 'down' : 'up'}>{row.sell ? 'Sell' : 'Buy'} {row.right === 'C' ? 'Call' : 'Put'}</b>
              {typing ? <label>Strike<input type="number" min={0} step="any" value={row.strike} onChange={(e) => change(i, { strike: e.target.value })} /></label> : <label>Strike<select value={row.strike} onChange={(e) => change(i, { strike: e.target.value })}><option value="">Choose</option>
                {chain.contracts.filter((c) => c.right === row.right).map((c) => <option key={c.strike} value={c.strike}>{c.strike}</option>)}</select></label>}
              <label>Price<input type="number" min={0} step="any" value={row.price} placeholder={typing ? '' : 'Market'} onChange={(e) => change(i, { price: e.target.value })} /></label>
              <span className="muted">{found ? `Bid ${found.bid.toFixed(2)}, ask ${found.ask.toFixed(2)}, last ${found.last?.toFixed(2) ?? '–'}, open interest ${found.interest ?? '–'}` : ''}</span>
            </div>
          )
        })}</div>
      </>}
      <label className="reason">Reason<textarea rows={2} maxLength={1000} value={thesis} placeholder="Which rule does this trade follow, and what would prove it wrong?" onChange={(e) => touch(setThesis)(e.target.value)} /></label>
      {error && <p className="down" role="alert">{error}</p>}
      {plan && <div className="plan">
        <h3>{plan.strategy}: {plan.name ?? plan.symbol}</h3>
        <ul>{plan.legs.map((leg) => <li key={leg.name}>{leg.quantity > 0 ? 'Buy' : 'Sell'} {Math.abs(leg.quantity)} × {leg.name} at {money(leg.price, 2)}</li>)}</ul>
        <p>Cash: <b>{gain(plan.cash, 2)}</b> after {money(plan.fees, 2)} in fees. Free cash after the trade: <b className={plan.enough ? '' : 'down'}>{money(plan.free_after)}</b>.
          {plan.side === 'Options' && <> Most profit: <b>{plan.max_profit === null ? 'no limit' : money(plan.max_profit)}</b>. Most loss: <b>{plan.max_loss === null ? 'not known' : money(plan.max_loss)}</b>.</>}</p>
        {plan.warnings.length > 0 && <><h3>Rules this Trade Does Not Meet</h3><ul className="warn">{plan.warnings.map((w) => <li key={w}>{w}</li>)}</ul></>}
      </div>}
      <div className="actions left">
        <button className="button plain" disabled={busy || !ready} onClick={() => void run(async () => setPlan(await request<Plan>(`/portfolios/${home.id}/preview`, order())))}>Check Trade</button>
        {plan && <button className="button" disabled={busy || !plan.enough} onClick={() => void run(async () => { await request(`/portfolios/${home.id}/trades`, order()); await done() })}>Record Trade</button>}
      </div>
    </section>
  )
}
