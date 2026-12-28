import { Fragment, useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'
import { request, type Portfolio, type Trade } from './api'
import { useDesk } from './App'
import { Chart } from './Chart'
import { TradeForm } from './TradeForm'
import { day, gain, money, percent, RULES, Stat, Title, tone } from './ui'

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
        <thead><tr><th>Leg</th><th>Quantity</th><th>Average</th><th>Price</th><th>Value</th><th>Result</th><th>Delta</th><th>IV</th><th>Closing Price</th></tr></thead>
        <tbody>{trade.legs.map((leg) => <tr key={leg.name}><th>{leg.name}</th><td>{leg.quantity}</td><td>{money(leg.average, 2)}</td>
          <td>{money(leg.price, 2)} <span className="muted">{KINDS[leg.price_kind]}</span></td><td>{money(leg.value)}</td><td className={tone(leg.pnl)}>{gain(leg.pnl)}</td>
          <td>{leg.delta?.toFixed(2) ?? '–'}</td><td>{leg.iv === undefined ? '–' : `${leg.iv}%`}</td>
          <td><input type="number" min={0} step="any" placeholder="Market" aria-label={`Closing price of ${leg.name}`} value={prices[leg.name] ?? ''} onChange={(e) => setPrices({ ...prices, [leg.name]: e.target.value })} /></td></tr>)}</tbody>
      </table></div>}
      <p className="muted">Realized {gain(trade.realized, 2)}, of which fees {money(trade.fees, 2)} and dividends {gain(trade.income, 2)}.
        {trade.max_loss !== null && <> Most profit {trade.max_profit === null ? 'without limit' : money(trade.max_profit)}, most loss {money(trade.max_loss)}.</>}
        {trade.theta !== null && <> One day is worth about {gain(trade.theta)}.</>}</p>
      {open ? <form className="fields" onSubmit={save}>
        {trade.side !== 'Options' && <><label>Stop<input name="stop" type="number" min={0} step="any" defaultValue={trade.stop ?? ''} /></label>
          <label>Target<input name="target" type="number" min={0} step="any" defaultValue={trade.target ?? ''} /></label></>}
        <label className="wide">Reason<input name="thesis" maxLength={1000} defaultValue={trade.thesis} /></label>
        <button className="button plain" disabled={busy}>Save</button>
      </form> : <p>{trade.thesis || 'No reason was written.'}</p>}
      <h3>History</h3>
      <ul>{trade.fills.map((f, i) => <li key={i}>{day(f.at)}: {f.quantity > 0 ? 'bought' : 'sold'} {Math.abs(f.quantity)} × {f.name} at {money(f.price, 2)}</li>)}</ul>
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

const Trades = ({ trades, reload, closed }: { trades: Trade[]; reload: () => Promise<void>; closed?: boolean }) => {
  const [shown, setShown] = useState<number>()
  return (
    <div className="table-wrap"><table>
      <thead><tr><th>Symbol</th><th>Trade</th><th>Opened</th>{closed ? <th>Closed</th> : <><th>Price</th><th>Stop</th><th>Target</th><th>Days Left</th><th>Value</th></>}<th>Result</th><th>Percent</th></tr></thead>
      <tbody>{trades.map((t) => <Fragment key={t.id}>
        <tr className={shown === t.id ? 'selected' : ''}>
          <th><button className="link" aria-expanded={shown === t.id} onClick={() => setShown(shown === t.id ? undefined : t.id)}>{t.symbol}</button>{t.alerts.length > 0 && <span className="badge down flag">Look</span>}</th>
          <td>{t.strategy}</td><td>{day(t.opened_at)}</td>
          {closed ? <td>{t.closed_at && day(t.closed_at)}</td> : <><td>{money(t.spot, 2)}</td><td>{money(t.stop, 2)}</td><td>{money(t.target, 2)}</td><td>{t.days_left ?? '–'}</td><td>{money(t.value)}</td></>}
          <td className={tone(t.pnl)}>{gain(t.pnl)}</td><td className={tone(t.pnl_percent)}>{percent(t.pnl_percent)}</td>
        </tr>
        {shown === t.id && <tr className="detail"><td colSpan={closed ? 6 : 10}><Details trade={t} reload={reload} /></td></tr>}
      </Fragment>)}</tbody>
    </table></div>
  )
}

const Settings = ({ home, reload }: { home: Portfolio; reload: () => Promise<void> }) => {
  const [message, setMessage] = useState('')
  const fresh = !home.open.length && !home.closed.length
  const send = async (changes: unknown) => {
    try {
      await request(`/portfolios/${home.id}`, changes)
      await reload()
      setMessage('Saved.')
    } catch (reason) { setMessage((reason as Error).message) }
  }
  const save = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    void send({ name: form.get('name'), goal: form.get('goal'), ...(fresh ? { starting_cash: Number(form.get('cash')) } : {}) })
  }
  return (
    <form className="card" onSubmit={save}>
      <h2>Settings</h2>
      <div className="fields">
        <label>Name<input name="name" defaultValue={home.name} maxLength={60} required /></label>
        <label>Starting Cash<input name="cash" type="number" min={1000} step="any" defaultValue={home.starting_cash} disabled={!fresh} title={fresh ? undefined : 'It cannot change after the first trade'} /></label>
        <label className="wide">Strategy<input name="goal" defaultValue={home.goal} maxLength={400} /></label>
      </div>
      <p role="status" className="muted">{message}</p>
      <div className="actions left"><button className="button plain">Save</button>
        <button type="button" className="button plain" onClick={() => void send({ archived: !home.archived })}>{home.archived ? 'Restore Portfolio' : 'Archive Portfolio'}</button></div>
    </form>
  )
}

export const PortfolioPage = () => {
  const { data, reload } = useDesk()
  const { id } = useParams()
  const [panel, setPanel] = useState<'trade' | 'settings'>()
  const home = data.portfolios.find((p) => p.id === Number(id))
  if (!home) return <Title text={<Link to="/portfolios">All Portfolios</Link>}>Portfolio Not Found</Title>
  const { stats, values } = home
  return (
    <>
      <Title text={home.goal}>{home.name}</Title>
      <div className="actions top"><Link className="button plain" to="/portfolios">All Portfolios</Link>
        {!home.archived && <button className="button" onClick={() => setPanel(panel === 'trade' ? undefined : 'trade')}>{panel === 'trade' ? 'Cancel' : 'New Trade'}</button>}
        <button className="button plain" onClick={() => setPanel(panel === 'settings' ? undefined : 'settings')}>{panel === 'settings' ? 'Hide Settings' : 'Settings'}</button></div>
      {panel === 'trade' && <TradeForm key={home.id} home={home} done={async () => { await reload(); setPanel(undefined) }} />}
      {panel === 'settings' && <Settings key={home.id} home={home} reload={reload} />}
      <div className="grid four">
        <Stat name="Value" value={money(home.equity)} note={`${gain(home.day_change)} today`} />
        <Stat name="Return" value={percent(home.return_percent, 2)} color={tone(home.return_percent)} note={`${data.benchmark}: ${percent(home.benchmark_percent, 2)}`} />
        <Stat name="Free Cash" value={money(home.free)} note={`Cash: ${money(home.cash)}`} />
        <Stat name="Win Rate" value={stats.win_rate === null ? '–' : `${stats.win_rate}%`} note={`${stats.closed} closed trades`} />
      </div>
      <section className="card"><h2>Open Trades</h2>{home.open.length ? <Trades trades={home.open} reload={reload} /> : <p className="muted">No open trades.</p>}</section>
      <section className="card"><h2>Return Against the Market</h2><Chart history={home.history} start={home.starting_cash} name={home.name} benchmark={data.benchmark} /></section>
      <div className="grid two">
        <section className="card"><h2>What is Held</h2><div className="table-wrap"><table><tbody>
          {([['Long Stocks', values.long], ['Short Stocks', values.short], ['Options', values.options], ['Cash', home.cash]] as const).map(([name, v]) => <tr key={name}><th>{name}</th><td>{money(v)}</td><td>{percent(100 * v / home.equity)}</td></tr>)}
        </tbody></table></div></section>
        <section className="card"><h2>Results</h2><div className="table-wrap"><table><tbody>
          <tr><th>Average Win</th><td className="up">{gain(stats.average_win)}</td></tr><tr><th>Average Loss</th><td className="down">{gain(stats.average_loss)}</td></tr>
          <tr><th>Average Trade</th><td className={tone(stats.expectancy)}>{gain(stats.expectancy)}</td></tr><tr><th>Wins Divided by Losses</th><td>{stats.profit_factor ?? '–'}</td></tr>
          <tr><th>Largest Fall</th><td>{home.drawdown ? `−${home.drawdown.toFixed(1)}%` : '0%'}</td></tr><tr><th>Rules</th><td>{RULES[home.rules]}</td></tr>
        </tbody></table></div></section>
      </div>
      {home.closed.length > 0 && <section className="card"><h2>Closed Trades</h2><Trades trades={home.closed} reload={reload} closed /></section>}
    </>
  )
}
