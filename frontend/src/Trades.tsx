import { Fragment, useState, type FormEvent, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { request, type Portfolio, type Trade } from './api'
import { day, gain, money, percent, tone } from './ui'

const plain = (value: number | null | undefined, digits = 1) => value === null || value === undefined ? '–' : value.toFixed(digits).replace('-', '−')
const share = (value: number | null, digits = 1) => value === null ? '–' : `${value.toFixed(digits).replace('-', '−')}%`
const KINDS = { live: '', last: 'last trade', saved: 'saved today', old: 'old price', cost: 'no price' }

const Details = ({ trade, reload }: { trade: Trade; reload: () => Promise<void> }) => {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [prices, setPrices] = useState<Record<string, string>>({})
  const [reason, setReason] = useState('')
  const [voiding, setVoiding] = useState(false)
  const open = trade.legs.length > 0
  const send = async (path: string, body: unknown) => {
    setBusy(true)
    setError('')
    try {
      await request(`/trades/${trade.id}${path}`, body)
      await reload()
    } catch (problem) { setError((problem as Error).message) }
    setBusy(false)
  }
  const close = (part: number) => send('/close', { percent: part, prices: Object.fromEntries(Object.entries(prices).filter(([, v]) => v !== '').map(([k, v]) => [k, Number(v)])) })
  const save = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const number = (name: string) => (form.get(name) ? Number(form.get(name)) : null)
    void send('', { stop: number('stop'), target: number('target'), thesis: String(form.get('thesis')) })
  }
  return (
    <div className="details">
      {trade.alerts.length > 0 && <ul className="warn">{trade.alerts.map((a) => <li key={a}>{a}</li>)}</ul>}
      {open && <div className="table-wrap"><table>
        <thead><tr><th>Leg</th><th>Quantity</th><th>Average</th><th>Price</th><th>Value</th><th>Result</th><th>IV</th><th>Delta</th><th>Gamma</th><th>Theta</th><th>Vega</th><th>Closing Price</th></tr></thead>
        <tbody>{trade.legs.map((leg) => <tr key={leg.name}><th>{leg.name}</th><td>{plain(leg.quantity, 0)}</td><td>{money(leg.average, 2)}</td>
          <td>{money(leg.price, 2)} <span className="muted">{KINDS[leg.price_kind]}</span></td><td>{money(leg.value)}</td><td className={tone(leg.pnl)}>{gain(leg.pnl)}</td>
          <td>{leg.iv === undefined ? '–' : `${leg.iv}%`}</td><td>{plain(leg.delta, 2)}</td><td>{plain(leg.gamma, 4)}</td><td>{plain(leg.theta, 3)}</td><td>{plain(leg.vega, 3)}</td>
          <td><input type="number" min={0} step="any" placeholder="Market" aria-label={`Closing price of ${leg.name}`} value={prices[leg.name] ?? ''} onChange={(e) => setPrices({ ...prices, [leg.name]: e.target.value })} /></td></tr>)}</tbody>
      </table></div>}
      <p className="muted">Realized {gain(trade.realized, 2)}, of which fees {money(trade.fees, 2)} and dividends {gain(trade.income, 2)}.
        {trade.max_loss !== null && <> Most profit {trade.max_profit === null ? 'without limit' : money(trade.max_profit)}, most loss {money(trade.max_loss)}.</>}
        {open && trade.side === 'Options' && <> The Greeks of a leg are for one share of one contract.</>}</p>
      {Object.values(trade.at_entry).some((v) => v !== null) && <p className="muted">At entry: stock {money(trade.at_entry.spot ?? null, 2)}
        {trade.at_entry.stop ? `, stop ${money(trade.at_entry.stop, 2)}` : ''}{trade.at_entry.earnings ? `, next earnings ${day(trade.at_entry.earnings)}` : ''}
        {trade.at_entry.iv ? `, IV ${trade.at_entry.iv}%, delta ${plain(trade.at_entry.delta)}, gamma ${plain(trade.at_entry.gamma, 2)}, theta ${plain(trade.at_entry.theta)}, vega ${plain(trade.at_entry.vega)}` : ''}.</p>}
      {open ? <form className="fields" onSubmit={save}>
        {trade.side !== 'Options' && <><label>Stop<input name="stop" type="number" min={0} step="any" defaultValue={trade.stop ?? ''} /></label>
          <label>Target<input name="target" type="number" min={0} step="any" defaultValue={trade.target ?? ''} /></label></>}
        <label className="wide">Reason<input name="thesis" maxLength={1000} defaultValue={trade.thesis} /></label>
        <button className="button plain" disabled={busy}>Save</button>
      </form> : <p>{trade.thesis || 'No reason was written.'}</p>}
      <h3>History</h3>
      <ul>{trade.fills.map((f, i) => <li key={i}>{day(f.at)}: {f.quantity > 0 ? 'bought' : 'sold'} {Math.abs(f.quantity)} × {f.name} at {money(f.price, 2)}, fee {money(f.fee, 2)}</li>)}</ul>
      {error && <p className="down" role="alert">{error}</p>}
      <div className="actions left">
        {open && <button className="button" disabled={busy} onClick={() => void close(100)}>Close Trade</button>}
        {open && trade.legs.every((l) => l.quantity % 2 === 0) && <button className="button plain" disabled={busy} onClick={() => void close(50)}>Close Half</button>}
        {!voiding && <button className="button plain" onClick={() => setVoiding(true)}>Entered by Mistake</button>}
        {voiding && <><input aria-label="What was wrong" placeholder="What was wrong?" value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} />
          <button className="button plain" disabled={busy || reason.trim().length < 3} onClick={() => void send('/void', { reason: reason.trim() })}>Remove from Results</button>
          <button className="button plain" onClick={() => setVoiding(false)}>Cancel</button></>}
      </div>
    </div>
  )
}


/** A column: its name, the cell, an explanation, and a number that gives the color of a win or a loss. */
type Column = { name: string; cell: (t: Trade) => ReactNode; hint?: string; color?: (t: Trade) => number | null }

const away = (t: Trade, level: number | null) => t.spot && level ? 100 * (level / t.spot - 1) : null
const rewardRisk = (t: Trade) => {
  const risk = t.entry_price && t.stop ? Math.sign(t.quantity) * (t.entry_price - t.stop) : 0
  return risk > 0 && t.entry_price && t.target ? (Math.sign(t.quantity) * (t.target - t.entry_price) / risk).toFixed(1) : '–'
}
const atStop = (t: Trade) => t.stop && t.entry_price ? t.quantity * (t.stop - t.entry_price) : null

const RESULT: Column[] = [
  { name: 'Result', cell: (t) => gain(t.pnl), color: (t) => t.pnl, hint: 'After fees, with dividends' },
]
const OPENED: Column = { name: 'Opened', cell: (t) => day(t.opened_at) }
const CLOSED: Column = { name: 'Closed', cell: (t) => t.closed_at && day(t.closed_at) }
const HELD: Column = { name: 'Days Held', cell: (t) => t.days_held }
const LAST: Column[] = [
  { name: 'Fees', cell: (t) => money(t.fees, 2) },
  { name: 'Reason', cell: (t) => <span className="reason" title={t.thesis}>{t.thesis || '–'}</span> },
]
const STOCK: Column[] = [
  { name: 'Side', cell: (t) => t.side }, ...RESULT, { name: 'Result %', cell: (t) => percent(t.pnl_percent), color: (t) => t.pnl_percent, hint: 'Of the cost' },
  { name: 'Sector', cell: (t) => t.sector ?? '–' }, OPENED,
]
const STOCK_RESULT: Column[] = [
  { name: 'Result in R', cell: (t) => t.risk_multiple === null ? '–' : `${plain(t.risk_multiple, 2)} R`, color: (t) => t.risk_multiple, hint: 'The result divided by the amount at risk with the first stop' },
  { name: 'Dividends', cell: (t) => gain(t.income, 2) }, ...LAST,
]
const OPEN_STOCKS: Column[] = [
  ...STOCK, HELD, { name: 'Shares', cell: (t) => plain(t.quantity, 0) }, { name: 'Entry Price', cell: (t) => money(t.entry_price, 2), hint: 'Average cost of the shares held' },
  { name: 'Price', cell: (t) => money(t.spot, 2) }, { name: 'Today', cell: (t) => percent(t.day_percent), color: (t) => t.day_percent, hint: 'Change of the stock since the last close' },
  { name: 'Cost', cell: (t) => money(t.cost), hint: 'Of the first order' }, { name: 'Value', cell: (t) => money(t.value) }, { name: 'Weight', cell: (t) => share(t.weight), hint: 'Part of the portfolio' },
  { name: 'Stop', cell: (t) => money(t.stop, 2) }, { name: 'To Stop', cell: (t) => percent(away(t, t.stop)) },
  { name: 'Result at Stop', cell: (t) => gain(atStop(t)), color: atStop, hint: 'Before fees' },
  { name: 'Target', cell: (t) => money(t.target, 2) }, { name: 'To Target', cell: (t) => percent(away(t, t.target)) },
  { name: 'Reward / Risk', cell: rewardRisk, hint: 'From the entry price, with the stop and target of now' }, ...STOCK_RESULT,
]
const CLOSED_STOCKS: Column[] = [
  ...STOCK, CLOSED, HELD, { name: 'Shares', cell: (t) => plain(t.quantity, 0) }, { name: 'Entry Price', cell: (t) => money(t.entry_price, 2) },
  { name: 'Exit Price', cell: (t) => money(t.exit_price, 2) }, { name: 'Cost', cell: (t) => money(t.cost), hint: 'Of the first order' },
  { name: 'Stop', cell: (t) => money(t.stop, 2) }, { name: 'Target', cell: (t) => money(t.target, 2) }, ...STOCK_RESULT,
]
const OPTION: Column[] = [
  { name: 'Strategy', cell: (t) => t.strategy }, ...RESULT, { name: 'Contracts', cell: (t) => t.quantity, hint: 'How many times the whole strategy was traded' },
  { name: 'Strikes', cell: (t) => t.contracts.map((c) => `${c.quantity > 0 ? '+' : '−'}${c.strike} ${c.right === 'C' ? 'Call' : 'Put'}`).join(', '), hint: '+ bought, − sold' },
  { name: 'Expiration', cell: (t) => [...new Set(t.contracts.map((c) => c.expiration))].map(day).join(', ') },
]
const PREMIUM: Column = { name: 'Premium', cell: (t) => gain(t.premium), hint: 'Of the first order: + received, − paid' }
const LIMITS: Column[] = [
  { name: 'Max Profit', cell: (t) => money(t.max_profit), hint: 'At expiration, after fees. – means no limit or not known' },
  { name: 'Max Loss', cell: (t) => money(t.max_loss), hint: 'At expiration, with fees. – means no limit or not known' },
]
const OPTION_RESULT: Column[] = [
  { name: '% of Max Profit', cell: (t) => share(t.of_max_profit, 0), color: (t) => t.of_max_profit },
  { name: 'Return on Risk', cell: (t) => percent(t.return_on_risk), color: (t) => t.return_on_risk, hint: 'The result divided by the maximum loss' },
]
const OPEN_OPTIONS: Column[] = [
  ...OPTION, { name: 'Days Left', cell: (t) => t.days_left ?? '–' }, OPENED, HELD, { name: 'Stock Price', cell: (t) => money(t.spot, 2) },
  { name: 'Break-Even', cell: (t) => t.breakevens.map((b) => money(b, 2)).join(', ') || '–', hint: 'Stock prices with no profit and no loss at expiration' },
  { name: 'To Sold Strike', cell: (t) => share(t.sold_distance), hint: 'From the stock price to the nearest sold strike. Below zero: in the money' },
  PREMIUM, { name: 'Value', cell: (t) => money(t.value), hint: 'What closing now brings (+) or costs (−)' }, ...OPTION_RESULT, ...LIMITS,
  { name: 'Risk Weight', cell: (t) => share(t.risk_weight), hint: 'The maximum loss as part of the portfolio. The course stops at 5%' },
  { name: 'IV', cell: (t) => share(t.iv), hint: 'Average of the legs, worked out from the prices' },
  { name: 'Delta', cell: (t) => plain(t.delta) }, { name: 'Gamma', cell: (t) => plain(t.gamma, 2) },
  { name: 'Theta', cell: (t) => plain(t.theta) }, { name: 'Vega', cell: (t) => plain(t.vega) }, ...LAST,
]
const CLOSED_OPTIONS: Column[] = [
  ...OPTION, OPENED, CLOSED, HELD, { name: 'How it Ended', cell: (t) => t.ended }, PREMIUM, ...OPTION_RESULT, ...LIMITS,
  { name: 'Stock at Entry', cell: (t) => money(t.at_entry.spot ?? null, 2) }, { name: 'IV at Entry', cell: (t) => share(t.at_entry.iv ?? null) },
  { name: 'Delta at Entry', cell: (t) => plain(t.at_entry.delta) }, { name: 'Gamma at Entry', cell: (t) => plain(t.at_entry.gamma, 2) },
  { name: 'Theta at Entry', cell: (t) => plain(t.at_entry.theta) }, { name: 'Vega at Entry', cell: (t) => plain(t.at_entry.vega) }, ...LAST,
]

type Homes = Map<number, Portfolio>

const Table = ({ trades, columns, reload, homes }: { trades: Trade[]; columns: Column[]; reload: () => Promise<void>; homes?: Homes }) => {
  const [shown, setShown] = useState<number>()
  return (
    <div className="table-wrap"><table className="trades">
      <thead><tr><th>Symbol</th>{homes && <th>Portfolio</th>}{columns.map((c) => <th key={c.name} title={c.hint}>{c.name}</th>)}</tr></thead>
      <tbody>{trades.map((t) => <Fragment key={t.id}>
        <tr className={shown === t.id ? 'selected' : ''}>
          <th><button className="link" aria-expanded={shown === t.id} onClick={() => setShown(shown === t.id ? undefined : t.id)}>{t.symbol}</button>{t.alerts.length > 0 && <span className="badge down flag">Look</span>}</th>
          {homes && <td><Link to={`/portfolios/${homes.get(t.id)?.id}`}>{homes.get(t.id)?.name}</Link></td>}
          {columns.map((c) => <td key={c.name} className={c.color && tone(c.color(t))}>{c.cell(t)}</td>)}
        </tr>
        {shown === t.id && <tr className="detail"><td colSpan={columns.length + (homes ? 2 : 1)}><Details trade={t} reload={reload} /></td></tr>}
      </Fragment>)}</tbody>
    </table></div>
  )
}

const Greeks = ({ trades }: { trades: Trade[] }) => {
  const known = trades.filter((t) => t.delta !== null && t.spot !== null)
  const sum = (pick: (t: Trade) => number | null) => known.reduce((total, t) => total + (pick(t) ?? 0), 0)
  return (
    <>
      {known.length > 0 && <p className="muted">Together{known.length < trades.length && ` (${known.length} of ${trades.length} trades have Greeks)`}: like holding {money(sum((t) => (t.delta ?? 0) * (t.spot ?? 0)))} of stock,
        {' '}{gain(sum((t) => t.theta))} for each day that passes, and {gain(sum((t) => t.vega))} when IV rises by one point.</p>}
      <details className="muted"><summary>What the Greeks Mean</summary><ul>
        <li><b>Delta</b>: the dollars that the trade gains when the stock rises by $1. Below zero, it gains when the stock falls.</li>
        <li><b>Gamma</b>: how much delta changes when the stock moves by $1.</li>
        <li><b>Theta</b>: the dollars that one day adds or takes, when nothing else changes. Sold options usually have a positive theta.</li>
        <li><b>Vega</b>: the dollars that the trade gains when IV rises by one point. Sold options usually have a negative vega.</li>
        <li><b>IV</b>: the yearly movement, in percent, that the option prices expect.</li>
      </ul></details>
    </>
  )
}

/** `homes` adds a column with the portfolio of each trade, for a table that joins several portfolios. */
export const Trades = ({ trades, reload, closed, homes }: { trades: Trade[]; reload: () => Promise<void>; closed?: boolean; homes?: Homes }) => {
  const options = trades.filter((t) => t.side === 'Options'), stocks = trades.filter((t) => t.side !== 'Options')
  const both = options.length > 0 && stocks.length > 0
  return (
    <>
      {both && <h3>Stocks</h3>}
      {stocks.length > 0 && <Table trades={stocks} columns={closed ? CLOSED_STOCKS : OPEN_STOCKS} reload={reload} homes={homes} />}
      {both && <h3>Options</h3>}
      {options.length > 0 && <><Table trades={options} columns={closed ? CLOSED_OPTIONS : OPEN_OPTIONS} reload={reload} homes={homes} /><Greeks trades={closed ? [] : options} /></>}
    </>
  )
}
