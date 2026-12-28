import { useState, type PointerEvent } from 'react'
import type { Day } from './api'
import { day, percent } from './ui'

const W = 900, H = 300, LEFT = 54, RIGHT = 16, TOP = 14, BOTTOM = 28

/** The return of a portfolio since it started, beside the return of the market over the same days. */
export const Chart = ({ history, start, name, benchmark }: { history: Day[]; start: number; name: string; benchmark: string }) => {
  const [at, setAt] = useState<number | null>(null)
  if (history.length < 2) return <p className="muted">The chart starts after two trading days.</p>
  const first = history[0].benchmark
  const mine = history.map((d) => 100 * (d.equity / start - 1)), market = history.map((d) => 100 * (d.benchmark / first - 1))
  const all = [...mine, ...market, 0]
  const room = Math.max((Math.max(...all) - Math.min(...all)) * 0.1, 0.2)
  const low = Math.min(...all) - room, high = Math.max(...all) + room
  const x = (i: number) => LEFT + (i / (history.length - 1)) * (W - LEFT - RIGHT)
  const y = (v: number) => TOP + ((high - v) / (high - low)) * (H - TOP - BOTTOM)
  const line = (values: number[]) => values.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)} ${y(v).toFixed(1)}`).join('')
  const step = [0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200].find((s) => (high - low) / s <= 6) ?? 500
  const ticks = Array.from({ length: 9 }, (_, i) => (Math.ceil(low / step) + i) * step).filter((t) => t <= high)
  const move = (event: PointerEvent<SVGSVGElement>) => {
    const box = event.currentTarget.getBoundingClientRect()
    const spot = ((event.clientX - box.left) / box.width) * W
    setAt(Math.min(Math.max(Math.round(((spot - LEFT) / (W - LEFT - RIGHT)) * (history.length - 1)), 0), history.length - 1))
  }
  const shown = at ?? history.length - 1
  return (
    <figure className="equity">
      <figcaption className="legend">
        <span>{day(history[shown].day)}</span>
        <span><i className="mine" /><b>{percent(mine[shown], 2)}</b> {name}</span>
        <span><i className="market" /><b>{percent(market[shown], 2)}</b> {benchmark}</span>
      </figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Return: ${name} ${percent(mine[mine.length - 1], 2)}, ${benchmark} ${percent(market[market.length - 1], 2)}`}
        onPointerMove={move} onPointerDown={move} onPointerLeave={() => setAt(null)}>
        {ticks.map((t) => <g key={t}><line className={Math.abs(t) < 1e-9 ? 'zero' : 'rule'} x1={LEFT} x2={W - RIGHT} y1={y(t)} y2={y(t)} />
          <text x={LEFT - 8} y={y(t) + 4} textAnchor="end">{t.toFixed(step < 1 ? 1 : 0)}%</text></g>)}
        <text x={LEFT} y={H - 6}>{day(history[0].day)}</text>
        <text x={W - RIGHT} y={H - 6} textAnchor="end">{day(history[history.length - 1].day)}</text>
        <path className="market" d={line(market)} /><path className="mine" d={line(mine)} />
        {at !== null && <><line className="cross" x1={x(at)} x2={x(at)} y1={TOP} y2={H - BOTTOM} />
          <circle className="market" cx={x(at)} cy={y(market[at])} r="4" /><circle className="mine" cx={x(at)} cy={y(mine[at])} r="4" /></>}
      </svg>
    </figure>
  )
}
