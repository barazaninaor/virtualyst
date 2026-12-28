import { useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'
import { request, type Portfolio } from './api'
import { useDesk } from './App'
import { Chart } from './Chart'
import { TradeForm } from './TradeForm'
import { Trades } from './Trades'
import { gain, money, percent, RULES, Stat, Title, tone } from './ui'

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
