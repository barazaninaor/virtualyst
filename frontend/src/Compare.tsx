import { useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { request, type Portfolio } from './api'
import { useDesk } from './App'
import { Trades } from './Trades'
import { gain, money, percent, RULES, Stat, Title, tone } from './ui'

const RECENT = 20

const NewPortfolio = ({ done }: { done: () => Promise<void> }) => {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setBusy(true)
    try {
      await request('/portfolios', { name: form.get('name'), goal: form.get('goal'), rules: form.get('rules'), starting_cash: Number(form.get('cash')) })
      await done()
    } catch (reason) {
      setError((reason as Error).message)
      setBusy(false)
    }
  }
  return (
    <form className="card" onSubmit={submit}>
      <h2>New Portfolio</h2>
      <div className="fields">
        <label>Name<input name="name" maxLength={60} required /></label>
        <label>Rules<select name="rules">{Object.entries(RULES).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select></label>
        <label>Starting Cash<input name="cash" type="number" min={1000} step="any" defaultValue={100000} required /></label>
        <label className="wide">Strategy<input name="goal" maxLength={400} placeholder="What is bought or sold, and when" /></label>
      </div>
      {error && <p className="down" role="alert">{error}</p>}
      <div className="actions left"><button className="button" disabled={busy}>Create Portfolio</button></div>
    </form>
  )
}

export const Compare = () => {
  const { data, reload } = useDesk()
  const [adding, setAdding] = useState(false)
  const [all, setAll] = useState(false)
  const active = data.portfolios.filter((p) => !p.archived)
  const old = data.portfolios.filter((p) => p.archived)
  const sum = (pick: (p: Portfolio) => number) => active.reduce((total, p) => total + pick(p), 0)
  const equity = sum((p) => p.equity), start = sum((p) => p.starting_cash)
  const alerts = active.flatMap((p) => p.open.filter((t) => t.alerts.length).map((t) => ({ p, t })))
  const rows = [...active.sort((a, b) => b.return_percent - a.return_percent), ...old]
  const homes = new Map(data.portfolios.flatMap((p) => p.closed.map((t) => [t.id, p] as const)))
  const closed = data.portfolios.flatMap((p) => p.closed).sort((a, b) => (b.closed_at ?? '').localeCompare(a.closed_at ?? ''))
  return (
    <>
      <Title text={`${data.market_open ? 'The market is open.' : 'The market is closed.'} Prices can be 15 minutes late. Checked at ${new Date(data.updated).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}.`}>Portfolios</Title>
      <div className="grid four">
        <Stat name="Total Value" value={money(equity)} note={`Started with ${money(start)}`} />
        <Stat name="Total Return" value={start ? percent(100 * (equity / start - 1), 2) : '–'} color={tone(equity - start)} note={gain(equity - start)} />
        <Stat name="Change Today" value={gain(sum((p) => p.day_change))} color={tone(sum((p) => p.day_change))} />
        <Stat name="Open Trades" value={sum((p) => p.open.length)} note={`${sum((p) => p.stats.closed)} closed`} />
      </div>
      {alerts.length > 0 && <section className="card notice"><h2>Needs Your Attention</h2>
        <ul>{alerts.map(({ p, t }) => <li key={t.id}><Link to={`/portfolios/${p.id}`}>{t.symbol}, {p.name}</Link>: {t.alerts.join(' ')}</li>)}</ul></section>}
      <section className="card">
        <div className="head"><h2>Compare Strategies</h2><button className="button plain" onClick={() => setAdding(!adding)}>{adding ? 'Cancel' : 'New Portfolio'}</button></div>
        <div className="table-wrap"><table>
          <thead><tr><th>Portfolio</th><th>Rules</th><th>Value</th><th>Return</th><th>{data.benchmark}</th><th>Today</th><th>Open</th><th>Closed</th><th>Win Rate</th><th>Average Trade</th><th>Largest Fall</th></tr></thead>
          <tbody>{rows.map((p) => <tr key={p.id} className={p.archived ? 'faded' : ''}>
            <th><Link to={`/portfolios/${p.id}`}>{p.name}</Link>{p.archived && ' (Archived)'}</th><td>{RULES[p.rules]}</td><td>{money(p.equity)}</td>
            <td className={tone(p.return_percent)}>{percent(p.return_percent, 2)}</td><td>{percent(p.benchmark_percent, 2)}</td>
            <td className={tone(p.day_change)}>{gain(p.day_change)}</td><td>{p.open.length}</td><td>{p.stats.closed}</td>
            <td>{p.stats.win_rate === null ? '–' : `${p.stats.win_rate}%`}</td><td className={tone(p.stats.expectancy)}>{gain(p.stats.expectancy)}</td>
            <td>{p.drawdown ? `−${p.drawdown.toFixed(1)}%` : '0%'}</td></tr>)}</tbody>
        </table></div>
        <p className="muted">A few trades prove nothing. Compare strategies after dozens of closed trades.</p>
      </section>
      <section className="card">
        <div className="head"><h2>Closed Trades</h2>{closed.length > RECENT && <button className="button plain" onClick={() => setAll(!all)}>{all ? 'Show Latest' : `Show All ${closed.length}`}</button>}</div>
        {closed.length ? <Trades trades={all ? closed : closed.slice(0, RECENT)} reload={reload} homes={homes} closed /> : <p className="muted">No closed trades yet.</p>}
      </section>
      {adding && <NewPortfolio done={async () => { await reload(); setAdding(false) }} />}
    </>
  )
}
