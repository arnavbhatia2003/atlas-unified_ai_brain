import { useEffect, useState } from 'react'
import { ArrowLeft, Clock, Loader2 } from 'lucide-react'

import { Badge, StatusDot } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Modal } from '@/components/ui/modal'
import { api } from '@/lib/api'
import { cn } from '@/lib/utils'
import type {
  ComplianceResult,
  Hypothesis,
  HistoryItem,
  RcaResult,
} from '@/lib/types'

function confidenceTone(c: number): 'review' | 'neutral' {
  if (c >= 0.4) return 'review'
  return 'neutral'
}

const POSTURE: Record<string, { label: string; tone: 'verified' | 'critical' | 'minor' }> = {
  compliant: { label: 'Compliant', tone: 'verified' },
  at_risk: { label: 'At risk', tone: 'critical' },
  unknown: { label: 'Unknown', tone: 'minor' },
}

/** Presentational RCA result (shared by the RCA page history + chat overlay). */
export function RcaReportView({ result }: { result: RcaResult }) {
  const report = result?.report
  const hypotheses = report?.hypotheses ?? []
  if (!report) {
    return (
      <p className="text-sm text-muted-foreground">
        {result?.message ?? 'This asset could not be resolved from the index.'}
      </p>
    )
  }
  return (
    <div className="space-y-4">
      <Badge variant="outline">{report.generation_mode === 'llm' ? 'Model hypotheses' : report.generation_mode === 'manual_evidence' ? 'Model unavailable · manual evidence' : report.generation_mode === 'no_evidence' ? 'No failure evidence' : 'Stored analysis · generation mode unrecorded'}</Badge>
      <p className="text-sm leading-relaxed">{report.summary}</p>

      {hypotheses.length > 0 && (
        <div className="space-y-2">
          <p className="text-xs font-medium text-muted-foreground">
            Hypotheses, not a diagnosis
          </p>
          <div className="divide-y divide-border/60 rounded-xl border border-border/60">
            {hypotheses.map((h, i) => (
              <HypothesisRow key={i} h={h} />
            ))}
          </div>
        </div>
      )}

      {report.contradictions.length > 0 && (
        <UncertaintyBlock tone="critical" title="Contradicting evidence" items={report.contradictions} />
      )}
      {report.unresolved.length > 0 && (
        <UncertaintyBlock tone="minor" title="Unresolved — open questions" items={report.unresolved} />
      )}
      {result.evidence_from && (
        <Badge variant="outline">Evidence from {result.evidence_from}</Badge>
      )}
    </div>
  )
}

/** One hypothesis: its cause, heuristic score and claims, each checked against its cited source or labelled inference. */
export function HypothesisRow({ h }: { h: Hypothesis }) {
  const tone = confidenceTone(h.confidence)
  return (
    <div className="px-4 py-3">
      <div className="flex items-start justify-between gap-3">
        <h4 className="text-sm font-semibold">{h.cause}</h4>
        <Badge
          variant={tone === 'neutral' ? 'neutral' : tone}
          className="font-mono"
          title="Heuristic score, not a probability"
        >
          {h.confidence.toFixed(2)} · heuristic score, not a probability
        </Badge>
      </div>
      {h.explanation && <p className="mt-1 text-sm text-muted-foreground">{h.explanation}</p>}
      {h.claims && h.claims.length > 0 && (
        <ul className="mt-2 space-y-1.5">
          {h.claims.map((c, i) => (
            <li key={i} className="text-sm">
              <Badge variant={c.status === 'supported' ? 'verified' : 'review'} className="mr-1.5">
                {c.status === 'supported' ? 'Checked against source' : 'Inference'}
              </Badge>
              {c.text}{' '}
              <span className="font-mono text-xs text-muted-foreground">
                {[...new Set(c.support.map((s) => s.citation))].map((s) => `[${s}]`).join(' ')}
              </span>
              {c.reason && <p className="text-xs text-muted-foreground">{c.reason}</p>}
            </li>
          ))}
        </ul>
      )}
      {h.evidence.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {h.evidence.map((e, i) => (
            <Badge key={i} variant="linked" className="font-mono">
              {e}
            </Badge>
          ))}
        </div>
      )}
    </div>
  )
}

const OBLIGATION_TONE: Record<string, 'verified' | 'critical' | 'minor'> = {
  compliant: 'verified',
  due_soon: 'minor',
  overdue: 'critical',
  never_completed: 'critical',
  unknown: 'minor',
  conflicting: 'critical',
}

/** The deterministic status table: one row per rule and asset as of the stated date. */
export function ObligationTable({ result }: { result: ComplianceResult }) {
  const rows = result.obligations ?? []
  if (rows.length === 0) return null
  return (
    <div className="overflow-x-auto">
      <p className="mb-2 text-xs font-medium text-muted-foreground">
        Status per rule and asset{result.as_of ? ` as of ${result.as_of}` : ''} · {result.certification ?? 'not legal certification'}
      </p>
      <table className="w-full text-left text-sm">
        <thead className="text-xs text-muted-foreground">
          <tr>
            <th className="py-1 pr-3 font-medium">Asset</th>
            <th className="py-1 pr-3 font-medium">Rule</th>
            <th className="py-1 pr-3 font-medium">Status</th>
            <th className="py-1 font-medium">Detail</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border/60">
          {rows.map((r) => (
            <tr key={r.id} className="align-top">
              <td className="py-1.5 pr-3 font-mono text-xs">{r.asset}</td>
              <td className="py-1.5 pr-3 font-mono text-xs">{r.rule}</td>
              <td className="py-1.5 pr-3">
                <span className="flex items-center gap-1.5 whitespace-nowrap">
                  <StatusDot tone={OBLIGATION_TONE[r.status] ?? 'minor'} />
                  {r.status.replace('_', ' ')}
                </span>
              </td>
              <td className="py-1.5 text-xs text-muted-foreground">
                {r.reason}
                {r.interval ? ` · interval ${r.interval}` : ''}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** Presentational Compliance result. */
export function ComplianceReportView({ result }: { result: ComplianceResult }) {
  const narrative = result?.narrative
  const posture = POSTURE[narrative?.posture ?? 'unknown'] ?? POSTURE.unknown
  const atRisk = result?.at_risk_assets ?? []
  return (
    <div className="space-y-4">
      <Badge variant="outline">{narrative?.generation_mode === 'table' ? 'Computed from the status table · no model' : narrative?.generation_mode === 'llm' ? 'Checked model summary · status table from records' : narrative?.generation_mode === 'manual_evidence' ? 'Model unavailable · record-based checks' : narrative?.generation_mode === 'no_evidence' ? 'No linked rule evidence' : 'Stored summary · generation mode unrecorded'}</Badge>
      <div className="flex items-center gap-2">
        <StatusDot tone={posture.tone} />
        <span className="text-sm font-semibold">{posture.label}</span>
      </div>
      {narrative?.summary && <p className="text-sm leading-relaxed">{narrative.summary}</p>}
      {narrative?.model_claims && narrative.model_claims.length > 0 && (
        <ul className="list-disc space-y-1 pl-5 text-sm">
          {narrative.model_claims.map((c, i) => (
            <li key={i}>{c.text}</li>
          ))}
        </ul>
      )}
      <ObligationTable result={result} />

      <div>
        <p className="mb-2 text-xs font-medium text-muted-foreground">
          At-risk assets · computed from records ({atRisk.length})
        </p>
        {atRisk.length === 0 ? (
          <p className="text-sm text-muted-foreground">{result.assessed_rule_links ? 'No unmet linked obligations found in these records. This does not certify compliance.' : 'No recorded obligations were assessed; compliance is unknown.'}</p>
        ) : (
          <ul className="space-y-1.5">
            {atRisk.map((a, i) => (
              <li key={i} className="rounded-lg bg-critical-soft px-3 py-2 text-sm">
                <span className="font-mono text-xs">{a.asset}</span> · {a.rule}
                <p className="text-xs text-muted-foreground">{a.reason}</p>
              </li>
            ))}
          </ul>
        )}
      </div>

      {narrative && narrative.contradictions.length > 0 && (
        <UncertaintyBlock tone="critical" title="Contradicting evidence" items={narrative.contradictions} />
      )}
      {narrative && narrative.unresolved.length > 0 && (
        <UncertaintyBlock tone="minor" title="Unresolved — open questions" items={narrative.unresolved} />
      )}
      {result.evidence_from && (
        <Badge variant="outline">Evidence from {result.evidence_from}</Badge>
      )}
    </div>
  )
}

function UncertaintyBlock({
  tone,
  title,
  items,
}: {
  tone: 'critical' | 'minor'
  title: string
  items: string[]
}) {
  return (
    <div>
      <p
        className={cn(
          'mb-2 flex items-center gap-1.5 text-xs font-medium',
          tone === 'critical' ? 'text-critical' : 'text-minor',
        )}
      >
        <StatusDot tone={tone} />
        {title}
      </p>
      <ul className="space-y-1.5">
        {items.map((it, i) => (
          <li
            key={i}
            className={cn(
              'rounded-lg px-3 py-2 text-sm text-foreground/80',
              tone === 'critical' ? 'bg-critical-soft' : 'bg-minor-soft',
            )}
          >
            {it}
          </li>
        ))}
      </ul>
    </div>
  )
}

/** History dialog: lists past runs of `kind`; opening one shows its result. */
export function HistoryDialog({
  kind,
  open,
  onClose,
}: {
  kind: 'rca' | 'compliance'
  open: boolean
  onClose: () => void
}) {
  const [items, setItems] = useState<HistoryItem[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [selected, setSelected] = useState<{ item: HistoryItem; result: RcaResult | ComplianceResult } | null>(null)
  const [loadingRun, setLoadingRun] = useState(false)

  useEffect(() => {
    if (!open) return
    setItems(null)
    setError(null)
    setSelected(null)
    const controller = new AbortController()
    api
      .history(kind, controller.signal)
      .then(setItems)
      .catch((e) => {
        if (!(e instanceof DOMException && e.name === 'AbortError'))
          setError(e instanceof Error ? e.message : 'Failed to load history')
      })
    return () => controller.abort()
  }, [open, kind])

  async function openRun(item: HistoryItem) {
    setLoadingRun(true)
    try {
      const run = await api.historyRun(item.id)
      setSelected({ item, result: run.result })
    } catch {
      setError('Could not load that run.')
    } finally {
      setLoadingRun(false)
    }
  }

  const title = kind === 'rca' ? 'Root-cause history' : 'Compliance history'

  return (
    <Modal open={open} onClose={onClose} title={selected ? undefined : title}>
      {selected ? (
        <div className="space-y-4">
          <Button variant="outline" size="sm" onClick={() => setSelected(null)}>
            <ArrowLeft />
            Back to history
          </Button>
          <div>
            <p className="text-sm font-medium">
              {selected.item.question || (kind === 'rca' ? 'General analysis' : 'Posture review')}
            </p>
            <p className="text-xs text-muted-foreground">
              {selected.item.created_at?.replace('T', ' ').slice(0, 16)}
              {selected.item.asset ? ` · ${selected.item.asset}` : ''}
              {selected.item.rule ? ` · ${selected.item.rule}` : ''}
            </p>
          </div>
          {kind === 'rca' ? (
            <RcaReportView result={selected.result as RcaResult} />
          ) : (
            <ComplianceReportView result={selected.result as ComplianceResult} />
          )}
        </div>
      ) : error ? (
        <p className="text-sm text-critical">{error}</p>
      ) : !items ? (
        <div className="flex items-center gap-2 py-6 text-sm text-muted-foreground">
          <Loader2 className="size-4 animate-spin" />
          Loading history…
        </div>
      ) : items.length === 0 ? (
        <p className="py-4 text-sm text-muted-foreground">
          No past {kind === 'rca' ? 'analyses' : 'reviews'} yet.
        </p>
      ) : (
        <ul className="divide-y divide-border/60">
          {items.map((it) => (
            <li key={it.id}>
              <button
                onClick={() => openRun(it)}
                disabled={loadingRun}
                className="flex w-full items-start gap-3 py-3 text-left transition-colors hover:bg-secondary/50 disabled:opacity-60"
              >
                <Clock className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium">
                    {it.question || (kind === 'rca' ? 'General analysis' : 'Posture review')}
                  </p>
                  <p className="truncate text-xs text-muted-foreground">
                    {it.created_at?.replace('T', ' ').slice(0, 16)}
                    {it.posture ? ` · ${it.posture}` : ''}
                    {it.asset ? ` · ${it.asset}` : ''}
                    {it.rule ? ` · ${it.rule}` : ''}
                  </p>
                  {it.summary && (
                    <p className="mt-0.5 line-clamp-2 text-xs text-foreground/70">
                      {it.summary}
                    </p>
                  )}
                </div>
              </button>
            </li>
          ))}
        </ul>
      )}
    </Modal>
  )
}
