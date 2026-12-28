import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { HashRouter, Link, Navigate, NavLink, Outlet, Route, Routes, useLocation, useNavigate, useOutletContext } from 'react-router-dom'
import { isLoggedIn, logIn, logOut, request, type Overview } from './api'
import { Compare } from './Compare'
import { PortfolioPage } from './PortfolioPage'
import { Loading, Title } from './ui'

export type Desk = { data: Overview; reload: () => Promise<void> }
export const useDesk = () => useOutletContext<Desk>()

const Layout = () => {
  const [open, setOpen] = useState(false)
  useLocation() // re-render on navigation, so the login state is current
  return (
    <div className="shell">
      <nav className="navbar">
        <Link to="/" className="brand" onClick={() => setOpen(false)}><img src={`${import.meta.env.BASE_URL}favicon.svg`} alt="" />Virtualyst</Link>
        <button className="menu-toggle" aria-expanded={open} aria-label="Menu" onClick={() => setOpen(!open)}><span /><span /><span /></button>
        <div className={`menu ${open ? 'open' : ''}`} onClick={() => setOpen(false)}>
          {isLoggedIn() && <NavLink to="/portfolios">Portfolios</NavLink>}
          <a href="https://barazaninaor.github.io/proofit/">Proofit</a>
          <a href="https://barazaninaor.github.io/nalpha/">Nalpha</a>
          <a href="https://barazaninaor.github.io/analystick/">Analystick</a>
          {isLoggedIn() ? <button className="pill" onClick={logOut}>Log Out</button> : <Link className="pill" to="/login">Log In</Link>}
        </div>
      </nav>
      <main><Outlet /></main>
      <footer>
        <span><b>Virtualyst</b> © {new Date().getFullYear()}</span>
        <span>Virtual money. A research tool, not investment advice.</span>
        <span>Created by <b>Naor Barazani</b></span>
      </footer>
    </div>
  )
}

const Home = () => (
  <div className="home">
    <h1 className="hero-title">Virtualyst</h1>
    <p className="hero-text">One virtual portfolio for each strategy, so the results can speak for themselves.</p>
    <div className="actions"><Link className="button" to="/portfolios">Open Portfolios</Link></div>
    <div className="grid three">
      <section className="card"><h2>Long, Short and Options</h2><p>Every trade is recorded at market prices, with fees, dividends and expiration.</p></section>
      <section className="card"><h2>Rules from the Courses</h2><p>Swing trades follow Proofit, options follow Nalpha, and long-term holdings follow Analystick.</p></section>
      <section className="card"><h2>Measured Against the Market</h2><p>Each portfolio starts with the same cash and is compared with SPY from its first day.</p></section>
    </div>
  </div>
)

const Login = () => {
  const navigate = useNavigate()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setBusy(true)
    setError('')
    try {
      await logIn(String(form.get('username')), String(form.get('password')))
      navigate('/portfolios')
    } catch (reason) {
      setError((reason as Error).message)
      setBusy(false)
    }
  }
  return (
    <>
      <Title>Log In</Title>
      <form className="login card" onSubmit={submit}>
        <label>Email<input name="username" type="email" autoComplete="username" required /></label>
        <label>Password<input name="password" type="password" autoComplete="current-password" required /></label>
        {error && <p className="down" role="alert">{error}</p>}
        <button className="button" disabled={busy}>{busy ? 'Logging In' : 'Log In'}</button>
        {busy && <p className="muted">The first login after a quiet period can take up to a minute.</p>}
      </form>
    </>
  )
}

/** Loads everything once, and again every minute while the market is open and the page is visible. */
const Data = () => {
  const [data, setData] = useState<Overview>()
  const [error, setError] = useState('')
  const reload = useCallback(async () => {
    try {
      setData(await request<Overview>('/overview'))
      setError('')
    } catch (reason) { setError((reason as Error).message) }
  }, [])
  useEffect(() => { void reload() }, [reload])
  const live = data?.market_open
  useEffect(() => {
    if (!live) return
    const timer = setInterval(() => { if (!document.hidden) void reload() }, 60_000)
    return () => clearInterval(timer)
  }, [live, reload])
  if (!isLoggedIn()) return <Navigate to="/login" replace />
  return (
    <>
      {error && <div className="card notice" role="alert">{error} <button className="link" onClick={() => void reload()}>Try Again</button></div>}
      {data && !data.prices && <div className="card notice">Yahoo gives no prices now, so the values are from the last check.</div>}
      {data ? <Outlet context={{ data, reload } satisfies Desk} /> : !error && <Loading />}
    </>
  )
}

export const App = () => (
  <HashRouter>
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Home />} />
        <Route path="login" element={<Login />} />
        <Route element={<Data />}>
          <Route path="portfolios" element={<Compare />} />
          <Route path="portfolios/:id" element={<PortfolioPage />} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  </HashRouter>
)
