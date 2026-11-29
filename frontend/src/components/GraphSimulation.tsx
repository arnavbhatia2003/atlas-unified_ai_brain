import { useEffect, useState } from 'react'

/** Landing-page illustration: a hypothetical firm's asset graph. Synthetic data only; never reads real records. */
type Kind = 'site' | 'asset' | 'doc' | 'work' | 'incident' | 'sensor'
const NODES: { id: string; label: string; kind: Kind; x: number; y: number }[] = [
  { id: 'site', label: 'Riverside Plant', kind: 'site', x: 400, y: 60 },
  { id: 'p101', label: 'Pump P-101', kind: 'asset', x: 250, y: 190 },
  { id: 'm101', label: 'Motor M-101', kind: 'asset', x: 400, y: 260 },
  { id: 'vfd', label: 'Drive VFD-12', kind: 'asset', x: 560, y: 190 },
  { id: 't3', label: 'Tank T-3', kind: 'asset', x: 120, y: 320 },
  { id: 'pt7', label: 'Sensor PT-7', kind: 'sensor', x: 250, y: 380 },
  { id: 'man', label: 'Pump manual, p. 42', kind: 'doc', x: 90, y: 150 },
  { id: 'ds', label: 'Motor datasheet', kind: 'doc', x: 600, y: 330 },
  { id: 'wo', label: 'Work order WO-4471', kind: 'work', x: 430, y: 400 },
  { id: 'inc', label: 'Incident: high vibration', kind: 'incident', x: 700, y: 90 },
]
const EDGES: [string, string, string][] = [
  ['site', 'p101', 'contains'], ['site', 'vfd', 'contains'], ['p101', 'm101', 'depends on'], ['m101', 'vfd', 'powered by'],
  ['p101', 't3', 'feeds'], ['p101', 'pt7', 'monitored by'], ['p101', 'man', 'documented by'], ['m101', 'ds', 'documented by'],
  ['m101', 'wo', 'work order'], ['inc', 'vfd', 'reported on'],
]
const STORIES = [
  { q: 'Why did Pump P-101 trip?', path: ['inc', 'vfd', 'm101', 'p101'], a: 'Vibration on VFD-12 → Motor M-101 → Pump P-101' },
  { q: 'What is the pump\u2019s maximum suction pressure?', path: ['p101', 'man'], a: 'Answered from the pump manual, page 42' },
  { q: 'Is Motor M-101 overdue for service?', path: ['m101', 'wo'], a: 'Checked against work order WO-4471' },
]
const COLOR: Record<Kind, string> = { site: '#e5e7eb', asset: '#ef4444', doc: '#60a5fa', work: '#fbbf24', incident: '#f97316', sensor: '#34d399' }
const at = (id: string) => NODES.find(n => n.id === id)!

export function GraphSimulation() {
  const [story, setStory] = useState(0)
  useEffect(() => {
    if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return
    const timer = setInterval(() => setStory(s => (s + 1) % STORIES.length), 4200)
    return () => clearInterval(timer)
  }, [])
  const { q, path, a } = STORIES[story]
  const lit = (x: string, y: string) => path.some((p, i) => i && ((path[i - 1] === x && p === y) || (path[i - 1] === y && p === x)))
  return (
    <figure className="m-0" aria-label="Illustrative knowledge graph of a hypothetical plant">
      <svg viewBox="0 0 800 460" className="h-auto w-full" role="img">
        {EDGES.map(([x, y, rel]) => {
          const [s, t] = [at(x), at(y)]
          const on = lit(x, y)
          return <g key={x + y}>
            <line x1={s.x} y1={s.y} x2={t.x} y2={t.y} stroke={on ? '#ef4444' : '#3f3f46'} strokeWidth={on ? 2.5 : 1} strokeDasharray={on ? '6 6' : undefined}>
              {on && <animate attributeName="stroke-dashoffset" from="24" to="0" dur="0.8s" repeatCount="indefinite" />}
            </line>
            <text x={(s.x + t.x) / 2} y={(s.y + t.y) / 2 - 6} fill={on ? '#fca5a5' : '#71717a'} fontSize="10" textAnchor="middle" fontFamily="monospace">{rel}</text>
          </g>
        })}
        {NODES.map(n => {
          const on = path.includes(n.id)
          return <g key={n.id} style={{ transition: 'opacity .4s' }} opacity={on ? 1 : 0.7}>
            <circle cx={n.x} cy={n.y} r={on ? 11 : 8} fill={COLOR[n.kind]} />
            {on && <circle cx={n.x} cy={n.y} r={11} fill="none" stroke={COLOR[n.kind]}><animate attributeName="r" from="11" to="24" dur="1.6s" repeatCount="indefinite" /><animate attributeName="opacity" from="0.8" to="0" dur="1.6s" repeatCount="indefinite" /></circle>}
            <text x={n.x} y={n.y + 26} fill="#e4e4e7" fontSize="12" textAnchor="middle" fontFamily="monospace">{n.label}</text>
          </g>
        })}
      </svg>
      <figcaption className="mt-3 flex flex-col gap-1 font-mono text-xs sm:flex-row sm:justify-between">
        <span><span className="text-[#ef4444]">Q</span> {q}</span>
        <span className="text-zinc-400">{a}</span>
      </figcaption>
      <p className="mt-2 font-mono text-[10px] uppercase tracking-widest text-zinc-500">Illustrative example · a hypothetical plant, not your data</p>
    </figure>
  )
}
