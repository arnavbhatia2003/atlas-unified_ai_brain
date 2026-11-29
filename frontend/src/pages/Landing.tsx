import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'

import { GraphSimulation } from '@/components/GraphSimulation'
import { api } from '@/lib/api'
import { useAsync } from '@/lib/useAsync'
import type { Overview } from '@/lib/types'
import './landing.css'

// ── utilities ported from the reference landing page ───────────────────

function reduced(): boolean {
  return (
    typeof window !== 'undefined' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  )
}

function pad(n: number, l = 2): string {
  let s = String(n)
  while (s.length < l) s = '0' + s
  return s
}
/** UTC clock in the nav. */
function useClock(): string {
  const [t, setT] = useState('00:00:00 UTC')
  useEffect(() => {
    const tick = () => {
      const d = new Date()
      setT(`${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())} UTC`)
    }
    tick()
    const id = setInterval(tick, 250)
    return () => clearInterval(id)
  }, [])
  return t
}

/** Scroll progress bar (0–100). */
function useScrollProgress(): number {
  const [p, setP] = useState(0)
  useEffect(() => {
    let ticking = false
    const onScroll = () => {
      if (ticking) return
      ticking = true
      requestAnimationFrame(() => {
        const h = document.documentElement.scrollHeight - window.innerHeight
        setP(h > 0 ? (window.scrollY / h) * 100 : 0)
        ticking = false
      })
    }
    window.addEventListener('scroll', onScroll, { passive: true })
    onScroll()
    return () => window.removeEventListener('scroll', onScroll)
  }, [])
  return p
}

/** Reveal-on-scroll: adds `.in` to [data-reveal] children when they enter view. */
function useReveal(): React.RefObject<HTMLDivElement | null> {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const els = ref.current?.querySelectorAll('[data-reveal]')
    if (!els || !els.length) return
    if (reduced() || !('IntersectionObserver' in window)) {
      els.forEach((el) => el.classList.add('in'))
      return
    }
    const io = new IntersectionObserver(
      (entries) => {
        for (const e of entries) {
          if (e.isIntersecting) {
            e.target.classList.add('in')
            io.unobserve(e.target)
          }
        }
      },
      { threshold: 0.18, rootMargin: '0px 0px -30px' },
    )
    els.forEach((el) => io.observe(el))
    return () => io.disconnect()
  }, [])
  return ref
}

// ── section components ────────────────────────────────────────────────

const NAV_LINKS = [
  ['CAPABILITIES', '#capabilities'],
  ['SYSTEMS', '#systems'],
  ['GRAPH', '#grid'],
  ['CONNECTORS', '#network'],
] as const

function Nav({ clock }: { clock: string }) {
  const [open, setOpen] = useState(false)
  return (
    <header className={`l-nav${open ? ' l-nav--open' : ''}`}>
      <Link className="brand" to="/" aria-label="Atlas Industrial Brain home">
        <span className="brand__mark" aria-hidden />
        <span>
          <span className="brand__text">
            ATLAS<em>&nbsp;/&nbsp;</em>BRAIN
          </span>
          <br />
          <span className="brand__sub">SOURCE EVIDENCE + HUMAN REVIEW</span>
        </span>
      </Link>
      <nav className="nav__links" aria-label="Primary">
        {NAV_LINKS.map(([label, href]) => (
          <a key={href} href={href} onClick={() => setOpen(false)}>
            {label}
          </a>
        ))}
      </nav>
      <div className="nav__meta">
        <span className="clock" aria-hidden>
          {clock}
        </span>
        <Link className="btn btn--red btn--sm nav-cta" to="/ask">
          LAUNCH COPILOT
        </Link>
        <button
          className="burger"
          aria-expanded={open}
          aria-label="Toggle menu"
          onClick={() => setOpen((o) => !o)}
        >
          <span />
          <span />
          <span />
        </button>
      </div>
    </header>
  )
}

function Hero() {
  const { data } = useAsync<Overview>(s => api.overview(s))
  return (
    <section className="hero" id="top">
      <span className="cross cross--tl" aria-hidden>+</span>
      <span className="cross cross--tr" aria-hidden>+</span>
      <span className="cross cross--ml" aria-hidden>+</span>
      <span className="cross cross--mr" aria-hidden>+</span>
      <span className="cross cross--bl" aria-hidden>+</span>
      <span className="cross cross--br" aria-hidden>+</span>

      <div className="hero__top">
        <p className="tag">
          <b>[ ATLAS-CORE ]</b> /// INDUSTRIAL KNOWLEDGE INTELLIGENCE
        </p>
        <p className="tag">CITED ANSWERS · ASSET GRAPH · HUMAN REVIEW</p>
      </div>

      <h1 className="hero__title">
        <span data-reveal>EVIDENCE</span>
        <span className="stroke" data-reveal style={{ ['--d' as string]: '0.09s' }}>
          AND ASSET CONTEXT<span className="sq" aria-hidden />
        </span>
      </h1>

      <div className="hero__foot">
        <p className="hero__sub" data-reveal style={{ ['--d' as string]: '0.14s' }}>
          ASK QUESTIONS OF YOUR PDFs. CONNECT JSON OR PUBLIC APIs TO BUILD A <b>REVIEWABLE ASSET GRAPH</b>. CITE SOURCES, EXPOSE CONFLICTS, AND KEEP UNCERTAIN MATCHES FOR HUMAN REVIEW.
        </p>
        <div className="hero__ctas" data-reveal style={{ ['--d' as string]: '0.2s' }}>
          <Link className="btn btn--red" to="/graph">
            OPEN 3D GRAPH <span className="arr">&gt;&gt;</span>
          </Link>
          <Link className="btn" to="/workflows/rca">
            RUN MULTI-HOP RCA
          </Link>
        </div>
        <dl className="telemetry" data-reveal style={{ ['--d' as string]: '0.26s' }}>
          <div>
            <dt>SOURCE RECORDS</dt>
            <dd>
              <span>{data?.source_records ?? '—'}</span>
              <small>STORED</small>
            </dd>
          </div>
          <div>
            <dt>UNIFIED ASSETS</dt>
            <dd>{data?.unified_assets ?? '—'}</dd>
          </div>
          <div>
            <dt>OPEN REVIEWS</dt>
            <dd>
              <span>{data?.review_open ?? '—'}</span>
              <small>PENDING</small>
            </dd>
          </div>
          <div>
            <dt>GRAPH EDGES</dt>
            <dd>
              <span>{data?.edges_total ?? '—'}</span>
              <small>STORED</small>
            </dd>
          </div>
        </dl>
      </div>
    </section>
  )
}

const MQ_ITEMS = [
  'ANSWERS CITE THE PAGE',
  'MANUALS, SCANS AND TABLES',
  'ONE GRAPH OF EVERY ASSET',
  'UNCERTAIN MATCHES GO TO REVIEW',
  'ROOT-CAUSE HYPOTHESES',
  'COMPLIANCE AS OF ANY DATE',
  'ORIGINALS KEPT UNCHANGED',
]

function Marquee() {
  const group = (
    <div className="marquee__group" aria-hidden>
      {MQ_ITEMS.map((m) => (
        <span key={m}>
          <span className="mq-item">{m}</span>
          <span className="mq-sep">+++</span>
        </span>
      ))}
    </div>
  )
  return (
    <div className="marquee" aria-hidden>
      <div className="marquee__track">
        {group}
        {group}
      </div>
    </div>
  )
}

const CAPS = [
  { idx: '01', h: '[ READ ]', p: 'Upload manuals, datasheets, procedures and scanned forms. Text, tables and scanned pages are read and kept with their original pages.', stat: 'PDF, PNG AND JPEG' },
  { idx: '02', h: '[ CONNECT ]', p: 'Import equipment lists and work orders from files or an API. Atlas maps their fields for you to confirm.', stat: 'JSON, CSV, EXCEL, API' },
  { idx: '03', h: '[ MATCH ]', p: 'Records that describe the same asset are linked. When Atlas is unsure, the match waits in the review queue.', stat: 'HUMAN REVIEW' },
  { idx: '04', h: '[ GRAPH ]', p: 'Assets, documents, sensors and incidents form one knowledge graph you can explore and query.', stat: 'MULTI-HOP LINKS' },
  { idx: '05', h: '[ ASK ]', p: 'Chat with your documents and records. Answers follow the conversation and cite the pages they used.', stat: 'CITED ANSWERS' },
  { idx: '06', h: '[ CHECK ]', p: 'Root-cause hypotheses for a failed asset, and inspection status worked out from recorded intervals.', stat: 'RCA AND COMPLIANCE' },
]

function Capabilities() {
  return (
    <section className="section" id="capabilities">
      <header className="sec-head">
        <span className="sec-head__tag" data-reveal>
          [ SEC.02 ]
        </span>
        <h2 data-reveal style={{ ['--d' as string]: '0.06s' }}>
          ENGINEERING
          <br />
          PILLARS
        </h2>
        <p data-reveal style={{ ['--d' as string]: '0.12s' }}>
          SIX CONNECTED SUBSYSTEMS. MODEL OUTPUTS AND HEURISTIC MATCHES REQUIRE VALIDATION.
        </p>
      </header>
      <div className="cap-grid gridlines">
        {CAPS.map((c, i) => (
          <article className="cap" data-reveal key={c.idx} style={{ ['--d' as string]: `${(i % 3) * 0.06}s` }}>
            <span className="cap__idx" aria-hidden>
              {c.idx}
            </span>
            <h3>{c.h}</h3>
            <p>{c.p}</p>
            <span className="cap__stat">{c.stat}</span>
          </article>
        ))}
      </div>
    </section>
  )
}

const SYSROWS = [
  {
    num: 'AT-01',
    unit: '[ UNIT / AT-01 ] — REASONING COPILOT',
    h: 'ASK COPILOT',
    desc: 'Bounded LangGraph state-machine router streaming run status over Server-Sent Events (SSE). Answers show only after validation and keep running if the page closes. Bypasses the LLM on structured lookups. Each quote is checked against its cited passage; a valid quote does not prove the answer follows from it.',
    specs: [
      ['ROUTING', 'MODEL TOPIC CHECK + RULES'],
      ['REASONER', 'NEMOTRON-3 SUPER'],
      ['LATENCY', 'DOCUMENT / LOAD DEPENDENT'],
      ['CITATIONS', 'SOURCE HANDLES CHECKED'],
    ],
    to: '/ask',
  },
  {
    num: 'AT-02',
    unit: '[ UNIT / AT-02 ] — MULTI-HOP CAUSAL REASONING',
    h: 'DIAGNOSTIC RCA AGENT',
    desc: '4-stage causal investigation traversing upstream DEPENDS_ON physical links. Returns no diagnosis when no failure evidence is linked. Hypotheses are not verified causes.',
    specs: [
      ['TRAVERSAL', 'UPSTREAM SQL CTE'],
      ['HOPS', 'MAX 6 HOPS'],
      ['ANOMALY GATE', 'STRICT GROUNDING'],
      ['OUTPUT', 'RANKED HYPOTHESES'],
    ],
    to: '/workflows/rca',
  },
  {
    num: 'AT-03',
    unit: '[ UNIT / AT-03 ] — 3D GRAPH VISUALIZER',
    h: 'KNOWLEDGE GRAPHSPHERE',
    desc: 'Custom D3-Force-3D HTML5 canvas visualizer with stereoscopic z-depth shading and Level-of-Detail chip clustering. Integrates prefers-reduced-motion to pause GPU loops in low-power mode.',
    specs: [
      ['ENGINE', 'D3-FORCE-3D CANVAS'],
      ['LAYERS', 'PHYSICAL + OPS'],
      ['FRAME RATE', 'NOT MEASURED'],
      ['POWER UX', 'LOW-POWER PAUSE'],
    ],
    to: '/graph',
  },
]

function Systems() {
  return (
    <section className="section" id="systems">
      <header className="sec-head">
        <span className="sec-head__tag" data-reveal>
          [ SEC.03 ]
        </span>
        <h2 data-reveal style={{ ['--d' as string]: '0.06s' }}>
          FLAGSHIP
          <br />
          MODULES
        </h2>
        <p data-reveal style={{ ['--d' as string]: '0.12s' }}>
          THREE BOUNDED WORKFLOWS OVER THE RECORDED ASSET GRAPH.
        </p>
      </header>
      <div className="sysrows">
        {SYSROWS.map((s, i) => (
          <article className={`sysrow${i % 2 ? ' alt' : ''}`} data-reveal key={s.num}>
            <span className="sysrow__num" aria-hidden>
              {s.num}
            </span>
            <div className="sysrow__body">
              <p className="tag">
                <b>[ {s.unit} ]</b>
              </p>
              <h3>{s.h}</h3>
              <p className="sysrow__desc">{s.desc}</p>
              <dl className="specs">
                {s.specs.map(([k, v]) => (
                  <div key={k}>
                    <dt>{k}</dt>
                    <dd>{v}</dd>
                  </div>
                ))}
              </dl>
            </div>
            <Link className="sysrow__link" to={s.to} aria-label={`Open ${s.h}`}>
              &gt;&gt;&gt;
            </Link>
          </article>
        ))}
      </div>
    </section>
  )
}

function Telemetry() {
  return <section className="section" id="grid">
    <header className="sec-head"><span className="sec-head__tag">[ SEC.04 ]</span><h2>HOW IT<br />CONNECTS</h2><p>EVERY ASSET, MANUAL, WORK ORDER AND INCIDENT BECOMES ONE GRAPH. QUESTIONS FOLLOW ITS LINKS AND CITE WHAT THEY USED.</p></header>
    <div className="term-wrap" style={{ gridTemplateColumns: '1fr' }}><div className="term__bar"><b>ATLAS://GRAPH</b><i>ILLUSTRATIVE EXAMPLE</i></div>
      <div className="term__body" style={{ height: 'auto', overflow: 'visible' }}><GraphSimulation /></div>
    </div>
  </section>
}

// What each connector path does today; no latency figure is claimed.
const REGIONS = [
  { idx: 'C-01', name: 'RECORD FILE IMPORT', nodes: 'JSON, CSV OR XLSX REGISTERS', geo: 'REVIEW, THEN SYNC', status: 'IMPLEMENTED' },
  { idx: 'C-02', name: 'PUBLIC JSON API', nodes: 'HTTP GET, 5 MB RESPONSE CAP', geo: 'NO VENDOR LOGIN', status: 'IMPLEMENTED' },
  { idx: 'C-03', name: 'PDF / IMAGE UPLOAD', nodes: 'MANUALS AND SCANS', geo: 'NATIVE TEXT', status: 'IMPLEMENTED' },
  { idx: 'C-04', name: 'SCANS AND TABLES', nodes: 'HOSTED PAGE READER', geo: 'LABELLED AS MACHINE-READ', status: 'IMPLEMENTED' },
  { idx: 'C-05', name: 'SAP PM, MAXIMO, SCADA', nodes: 'VENDOR SYSTEMS', geo: 'EXPORT TO FILE', status: 'NO ADAPTER' },
]

function Connectors() {
  return (
    <section className="section" id="network">
      <div className="regions-intro">
        <div>
          <p className="tag" data-reveal>
            <b>[ SEC.05 ]</b> /// DATA CONNECTORS
          </p>
          <h3 data-reveal style={{ ['--d' as string]: '0.06s' }}>
            ONE BRAIN.
            <br />
            <em>ALL SILOS.</em>
            <br />
            SOURCE MAPPING.
          </h3>
        </div>
        <div data-reveal style={{ ['--d' as string]: '0.12s' }}>
          <p>
            INCREMENTAL AND ACCUMULATIVE INGESTION. SYNCING ONE SOURCE NEVER WIPES ANOTHER. DATA
            GROWS THE CENTRAL RECURSIVE GRAPH.
          </p>
          <div className="barcode" aria-hidden />
        </div>
      </div>
      <ol className="regions">
        {REGIONS.map((r, i) => (
          <li className="region" data-reveal key={r.idx} style={{ ['--d' as string]: `${i * 0.04}s` }}>
            <span className="region__idx">{r.idx}</span>
            <span className="region__name">{r.name}</span>
            <span className="region__nodes">{r.nodes}</span>
            <span className="region__geo">{r.geo}</span>
            <span className="region__lat">{r.status}</span>
            <span className="region__arrow" aria-hidden>
              &gt;&gt;
            </span>
          </li>
        ))}
      </ol>
    </section>
  )
}

function Manifesto() {
  return (
    <section className="manifesto" id="manifesto">
      <span className="cross cross--tl" aria-hidden>+</span>
      <span className="cross cross--tr" aria-hidden>+</span>
      <span className="cross cross--bl" aria-hidden>+</span>
      <span className="cross cross--br" aria-hidden>+</span>
      <blockquote data-reveal>
        &ldquo;Do not ask an LLM to guess what broke &mdash; <b>traverse the graph and cite the metal.</b>&rdquo;
      </blockquote>
      <cite data-reveal style={{ ['--d' as string]: '0.1s' }}>
        ATLAS ARCHITECTURAL DOCTRINE — SECTION 01 — GROUNDING IS NON-NEGOTIABLE
      </cite>
    </section>
  )
}

function Operate() {
  return (
    <>
      <div className="hazard" aria-hidden />
      <section className="careers" id="careers">
        <p className="tag" data-reveal>
          <b>[ SEC.08 ]</b> /// EXPLORE THE PLATFORM
        </p>
        <h2 data-reveal style={{ ['--d' as string]: '0.06s' }}>
          OPERATE THE
          <br />
          <em>BRAIN</em>
        </h2>
        <p data-reveal style={{ ['--d' as string]: '0.12s' }}>
          UPLOAD A MANUAL, CONNECT YOUR RECORDS AND START ASKING.
          RCA GIVES HYPOTHESES TO INVESTIGATE; COMPLIANCE CHECKS RECORDED OBLIGATIONS AND CERTIFIES NOTHING.
        </p>
        <div data-reveal style={{ ['--d' as string]: '0.18s' }}>
          <Link className="btn btn--red" to="/ask">
            LAUNCH COPILOT WORKSPACE <span className="arr">&gt;&gt;</span>
          </Link>
        </div>
        <p className="careers__note" data-reveal style={{ ['--d' as string]: '0.24s' }}>
          COURSE UCS503P (SOFTWARE ENGINEERING PROJECT) — THAPAR INSTITUTE OF ENGINEERING &amp; TECHNOLOGY
        </p>
      </section>
      <div className="hazard" aria-hidden />
    </>
  )
}

function Footer() {
  return (
    <footer>
      <div className="foot-grid gridlines">
        <div className="foot-col foot-brand">
          <span className="brand" aria-hidden>
            <span className="brand__mark" />
            <span>
              <span className="brand__text">
                ATLAS<em>&nbsp;/&nbsp;</em>BRAIN
              </span>
              <br />
              <span className="brand__sub">SOURCE EVIDENCE + HUMAN REVIEW</span>
            </span>
          </span>
          <p>ATLAS ANSWERS FROM YOUR UPLOADED DOCUMENTS AND SYNCED RECORDS. IT DOES NOT SEARCH THE WEB.</p>
          <div className="barcode" aria-hidden />
        </div>
        <div className="foot-col">
          <h4>// WORKFLOWS</h4>
          <ul>
            <li>
              <Link to="/graph">3D GRAPHSPHERE</Link>
            </li>
            <li>
              <Link to="/ask">ASK COPILOT</Link>
            </li>
            <li>
              <Link to="/workflows/rca">MULTI-HOP RCA</Link>
            </li>
            <li>
              <Link to="/workflows/compliance">COMPLIANCE AUDIT</Link>
            </li>
          </ul>
        </div>
        <div className="foot-col">
          <h4>// MANAGEMENT</h4>
          <ul>
            <li>
              <Link to="/assets">CANONICAL ASSETS</Link>
            </li>
            <li>
              <Link to="/connectors">DATA CONNECTORS</Link>
            </li>
            <li>
              <Link to="/review">REVIEW QUEUE</Link>
            </li>
            <li>
              <Link to="/workflows/documents">DOCUMENT INGEST</Link>
            </li>
          </ul>
        </div>
      </div>
      <div className="foot-bottom">
        <span className="symbols" aria-hidden>
          ©<i>/</i>®<i>/</i>™
        </span>
        <span className="legal">© 2026 ATLAS INDUSTRIAL BRAIN — ALL RIGHTS RESERVED</span>
        <span className="legal">UCS503P SOFTWARE ENGINEERING CAPSTONE — THAPAR INSTITUTE</span>
      </div>
    </footer>
  )
}

export function Landing() {
  const clock = useClock()
  const progress = useScrollProgress()
  const mainRef = useReveal()

  // Hero parallax — main title drifts up as the page scrolls.
  const titleRef = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    const title = titleRef.current
    if (!title || reduced()) return
    const onScroll = () => {
      if (window.scrollY > window.innerHeight * 1.2) return
      title.style.transform = `translateY(${window.scrollY * -0.08}px)`
    }
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => window.removeEventListener('scroll', onScroll)
  }, [])

  return (
    <div className="atlas-landing">
      <div className="noise" aria-hidden />
      <div className="l-progress" style={{ width: `${progress}%` }} />
      <a className="skip" href="#l-main">
        SKIP TO CONTENT
      </a>

      <Nav clock={clock} />

      <main id="l-main" ref={mainRef}>
        <Hero />
        <Marquee />
        <Capabilities />
        <Systems />
        <Telemetry />
        <Connectors />
        <Manifesto />
        <Operate />
      </main>

      <Footer />
    </div>
  )
}
