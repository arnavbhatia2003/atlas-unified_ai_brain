import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import {
  ArrowLeft,
  FileText,
  FolderUp,
  Pause,
  Play,
  RefreshCw,
  Square,
  Trash2,
  Upload,
} from 'lucide-react'

import { Badge, StatusDot } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { LIVE_RUN, api, startDocumentUpload, streamRun, type RunSummary } from '@/lib/api'
import { cn } from '@/lib/utils'
import type { DocumentParse } from '@/lib/types'

interface LogLine {
  step: string
  message: string
  tone: 'info' | 'good' | 'warn' | 'bad'
  technical: boolean
}

// Provider, model and admission detail: hidden unless "Technical details" is on (LangSmith keeps the full trace).
const TECHNICAL = /model attempt|application attempt|local admission|transport retry|retry-after|http \d{3}|nvidia\/|gemini-|nemotron|provider|ledger|budget/i

function toneFor(step: string): LogLine['tone'] {
  if (step === 'extracted' || step === 'complete' || step === 'done') return 'good'
  if (step === 'skip' || step === 'waiting' || step === 'paused') return 'warn'
  if (step === 'doc_error' || step === 'error' || step === 'cancelled') return 'bad'
  return 'info'
}

function statusTone(status: string): 'verified' | 'review' | 'critical' | 'neutral' {
  if (status === 'processed' || status === 'done') return 'verified'
  if (status === 'error' || status === 'cancelled') return 'critical'
  if (status === 'parsed' || status === 'waiting' || status === 'paused') return 'review'
  return 'neutral'
}

/** "searchable by keyword; semantic index 312 of 469" from the stored passage counts. */
function availability(d: DocumentParse): string {
  if (d.indexed_passages === undefined) return `Semantic search: ${d.semantic_index ?? 'status unavailable'}`
  if (!d.indexed_passages) return 'Not searchable yet'
  return `Searchable by keyword; semantic index ${d.embedded_passages ?? 0} of ${d.indexed_passages}`
}

export function Documents() {
  const [params, setParams] = useSearchParams()
  const [extractAssets, setExtractAssets] = useState(false)
  const [files, setFiles] = useState<File[]>([])
  const [folder, setFolder] = useState('')
  const [runs, setRuns] = useState<RunSummary[]>([])
  const [log, setLog] = useState<LogLine[]>([])
  const [error, setError] = useState<string | null>(null)
  const [docs, setDocs] = useState<DocumentParse[]>([])
  const [docsLoading, setDocsLoading] = useState(true)
  const [docsError, setDocsError] = useState<string | null>(null)
  const [technical, setTechnical] = useState(false)
  const [allRuns, setAllRuns] = useState(false)
  const abortRef = useRef<AbortController | null>(null)
  const logBoxRef = useRef<HTMLDivElement>(null)
  const logStick = useRef(true)
  const selected = params.get('run')

  async function refreshDocs() {
    setDocsLoading(true)
    setDocsError(null)
    try {
      setDocs(await api.documents())
    } catch (e) {
      setDocsError(e instanceof Error ? e.message : 'Could not load documents')
    } finally {
      setDocsLoading(false)
    }
  }

  async function refreshRuns() {
    try {
      const found = (await api.runs({ lane: 'ingest' })).runs
      setRuns(found)
      return found
    } catch {
      return null
    }
  }

  // Runs continue on the server; this page only polls their status and follows one log.
  useEffect(() => {
    refreshDocs()
    refreshRuns().then(found => {
      // On return, show a live run's log, else the latest run's.
      const shown = found?.find(r => LIVE_RUN.includes(r.status)) ?? found?.[0]
      if (!params.get('run') && shown) setParams({ run: shown.id }, { replace: true })
    })
    const timer = setInterval(refreshRuns, 3000)
    return () => clearInterval(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    if (!selected) return
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller
    setLog([])
    ;(async () => {
      try {
        for await (const ev of streamRun(selected, controller.signal)) {
          const step = String(ev.step || 'status')
          if (step === 'heartbeat') continue
          if (step === '_end') { refreshDocs(); refreshRuns(); break }
          if (step === 'searchable' || step === 'saved') refreshDocs()
          const until = step === 'waiting' && typeof ev.resume_at === 'number' ? ` (resumes at ${new Date(ev.resume_at * 1000).toLocaleTimeString()})` : ''
          const message = `${ev.message || step}${until}`
          setLog(prev => [...prev, { step, message, tone: toneFor(step), technical: TECHNICAL.test(message) }])
        }
      } catch (e) {
        if (!controller.signal.aborted) setError(e instanceof Error ? e.message : 'Lost connection to the run')
      }
    })()
    // Leaving the page detaches the viewer only.
    return () => controller.abort()
  }, [selected])

  // Follow new lines inside the log box only, and only while the reader is at its bottom; never move the page.
  useEffect(() => {
    const box = logBoxRef.current
    if (box && logStick.current) box.scrollTop = box.scrollHeight
  }, [log, technical])

  function started(job: { job_id?: string; error?: string }) {
    if (job.job_id) {
      setParams({ run: job.job_id })
      refreshRuns()
    } else setError(job.error || 'Could not start ingestion')
  }

  async function act(action: () => Promise<unknown>, failure: string) {
    setError(null)
    try {
      await action()
    } catch (e) {
      setError(e instanceof Error ? e.message : failure)
    }
    refreshRuns()
  }

  const runUpload = () => act(async () => { started(await startDocumentUpload(files, extractAssets)); setFiles([]) }, 'Upload failed')
  const runFolder = () => act(async () => started(await api.startIngestPath(folder.trim(), extractAssets)), 'Ingestion failed')
  const reprocess = (id: number) => act(async () => started(await api.reprocessDocument(id, extractAssets)), 'Could not reprocess PDF')
  const startAssetExtraction = (id: number) => act(async () => started(await api.extractAssets(id)), 'Could not start asset extraction')
  const retry = (id: string) => act(async () => started(await api.retryRun(id)), 'Could not retry the saved inputs')
  const control = (id: string, action: 'cancel' | 'pause' | 'resume') => act(() => api.runControl(id, action), `Could not ${action} the run`)
  const remove = (id: number, filename: string) => {
    if (!window.confirm(`Delete ${filename}? Its file, passages and extracted records are removed permanently.`)) return
    act(async () => { await api.deleteDocument(id); refreshDocs() }, 'Could not delete the document')
  }

  return (
    <>
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <Button variant="outline" size="sm" asChild>
          <Link to="/workflows">
            <ArrowLeft />
            Back to Workflows
          </Link>
        </Button>
        <Button variant="outline" size="sm" onClick={() => { refreshDocs(); refreshRuns() }}>
          <RefreshCw />
          Refresh
        </Button>
      </div>

      <div className="mb-6">
        <h1 className="text-2xl font-semibold tracking-tight sm:text-[1.75rem]">Documents</h1>
        <p className="mt-1 text-sm text-muted-foreground">Upload manuals, datasheets and scans. They are read in the background, so you can leave this page.</p>
      </div>

      <Card className="mb-6 gap-4 py-5">
        <div className="px-5">
          <h2 className="text-base font-semibold">Upload</h2>
          <p className="mt-0.5 text-sm text-muted-foreground">Up to eight PDF, PNG or JPEG files, 50 MB each and 100 MB in total.</p>
        </div>
        <div className="flex flex-col gap-3 px-5 sm:flex-row sm:items-center">
          <label
            className={cn(
              'flex flex-1 cursor-pointer items-center gap-3 rounded-xl border border-dashed',
              'border-border px-4 py-3 text-sm transition-colors hover:border-primary/40',
            )}
          >
            <Upload className="size-4 text-muted-foreground" />
            <span className="text-muted-foreground">
              {files.length
                ? `${files.length} file${files.length === 1 ? '' : 's'} selected`
                : 'Choose PDF or image files…'}
            </span>
            <input
              type="file"
              accept="application/pdf,image/png,image/jpeg,.pdf,.png,.jpg,.jpeg"
              multiple
              className="hidden"
              onChange={(e) => setFiles(Array.from(e.target.files ?? []))}
            />
          </label>
          <Button onClick={runUpload} disabled={files.length === 0}>
            <Upload />
            Upload {files.length || ''}
          </Button>
        </div>
        <details className="border-t border-border/60 px-5 pt-3 text-sm">
          <summary className="cursor-pointer select-none text-muted-foreground">More options</summary>
          <label className="mt-3 flex items-start gap-2">
            <input type="checkbox" className="mt-1" checked={extractAssets} onChange={(e) => setExtractAssets(e.target.checked)} />
            <span>Also find equipment in these documents and add it to the knowledge graph <span className="text-muted-foreground">(slower; not needed for asking questions)</span></span>
          </label>
          <div className="mt-4 flex flex-col gap-3 sm:flex-row sm:items-end">
          <label className="flex-1 text-sm">
            <span className="mb-1.5 block text-muted-foreground">Or read a folder on the server</span>
            <Input
              value={folder}
              onChange={(e) => setFolder(e.target.value)}
              placeholder="C:\\path\\to\\pdfs"
              className="font-mono text-xs"
            />
          </label>
          <Button variant="outline" onClick={runFolder} disabled={!folder.trim()}>
            <FolderUp />
            Read folder
          </Button>
          </div>
        </details>
      </Card>

      {error && (
        <Card className="mb-6 py-4">
          <p role="alert" className="px-5 text-sm text-critical">{error}</p>
        </Card>
      )}

      {/* Upload runs: queue, status, wait reasons and controls */}
      <Card className="mb-6 py-5">
        <div className="flex items-center justify-between px-5">
          <h2 className="text-base font-semibold">Recent uploads</h2>
          {runs.length > 5 && <button type="button" className="text-xs text-muted-foreground hover:text-foreground" onClick={() => setAllRuns(a => !a)}>{allRuns ? 'Show fewer' : `Show all ${Math.min(runs.length, 30)}`}</button>}
        </div>
        {runs.length === 0 ? <p className="px-5 pt-3 text-sm text-muted-foreground">No uploads yet.</p> : (
          <div className="mt-3 divide-y divide-border/60">
            {runs.filter((run, i) => allRuns ? i < 30 : LIVE_RUN.includes(run.status) || i < 5).map(run => (
              <div key={run.id} className={cn('flex flex-wrap items-center gap-2 px-5 py-3', run.id === selected && 'bg-secondary')}>
                <div className="min-w-0 flex-1 basis-48">
                  <p className="truncate text-sm font-medium">{run.label}</p>
                  <p className="truncate text-xs text-muted-foreground">
                    {run.status === 'waiting' ? 'Waiting for the reading service' : run.last_message && !TECHNICAL.test(run.last_message) ? run.last_message : LIVE_RUN.includes(run.status) ? 'Working' : 'Finished'}
                    {run.status === 'waiting' && run.resume_at ? ` · resumes at ${new Date(run.resume_at * 1000).toLocaleTimeString()}` : ''}
                  </p>
                </div>
                <Badge variant={statusTone(run.status)}>{run.status}</Badge>
                <Button variant="ghost" size="sm" onClick={() => setParams({ run: run.id })}>Log</Button>
                {['queued', 'running', 'waiting'].includes(run.status) && <Button variant="outline" size="sm" onClick={() => control(run.id, 'pause')}><Pause />Pause</Button>}
                {run.status === 'paused' && <Button variant="outline" size="sm" onClick={() => control(run.id, 'resume')}><Play />Resume</Button>}
                {LIVE_RUN.includes(run.status) && <Button variant="outline" size="sm" onClick={() => control(run.id, 'cancel')}><Square className="fill-current" />Cancel</Button>}
                {run.retryable && <Button variant="outline" size="sm" onClick={() => retry(run.id)}><RefreshCw />Retry</Button>}
              </div>
            ))}
          </div>
        )}
      </Card>

      {/* Selected run log */}
      {selected && (
        <Card className="mb-6 py-5">
          <div className="flex items-center justify-between gap-2 px-5">
            <h2 className="text-base font-semibold">Progress</h2>
            <label className="flex items-center gap-2 text-xs text-muted-foreground">
              <input type="checkbox" checked={technical} onChange={e => setTechnical(e.target.checked)} />
              Technical details
            </label>
          </div>
          <div ref={logBoxRef} onScroll={e => { const el = e.currentTarget; logStick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40 }}
            className="mt-3 max-h-72 overflow-auto overscroll-contain px-5">
            <ul className="space-y-1.5">
              {log.filter(l => technical || !l.technical).map((l, i) => (
                <li key={i} className="flex items-start gap-2 text-sm">
                  <StatusDot
                    tone={
                      l.tone === 'good'
                        ? 'verified'
                        : l.tone === 'bad'
                          ? 'critical'
                          : l.tone === 'warn'
                            ? 'minor'
                            : 'primary'
                    }
                    className={cn('mt-1.5 shrink-0', l.tone === 'info' && 'bg-muted-foreground/40')}
                  />
                  <span
                    className={cn(
                      'leading-relaxed',
                      l.tone === 'bad'
                        ? 'text-critical'
                        : l.tone === 'good'
                          ? 'text-foreground'
                          : 'text-muted-foreground',
                    )}
                  >
                    {l.message}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        </Card>
      )}

      {/* Ingested documents */}
      <Card className="py-5">
        <div className="flex items-center justify-between px-5">
          <h2 className="text-base font-semibold">Ingested documents</h2>
          <span className="text-xs text-muted-foreground">
            {docsLoading ? 'Loading documents…' : `${docs.length} document${docs.length === 1 ? '' : 's'}`}
          </span>
        </div>
        {docsError ? <p className="px-5 pt-3 text-sm text-critical">{docsError} · Refresh to retry.</p> : docsLoading && docs.length===0 ? <p className="px-5 pt-3 text-sm text-muted-foreground">Loading saved documents…</p> : docs.length === 0 ? (
          <p className="px-5 pt-3 text-sm text-muted-foreground">
            No documents ingested yet. Upload PDFs or ingest a folder above.
          </p>
        ) : (
          <div className="mt-3 divide-y divide-border/60">
            {docs.map((d) => (
              <div key={d.id} className="flex flex-wrap items-center gap-3 px-5 py-3">
                <FileText className="size-4 shrink-0 text-muted-foreground" />
                <div className="min-w-0 flex-1 basis-40">
                  <p className="truncate text-sm font-medium">{d.filename}</p>
                  <p className="truncate text-xs text-muted-foreground">
                    {d.page_count} page{d.page_count === 1 ? '' : 's'} · {d.passages} searchable passages
                    {d.doc_type ? ` · ${d.doc_type.replace(/_/g, ' ')}` : ''}
                    {d.error ? ` · ${d.error.slice(0, 80)}` : ''}
                    {d.unreadable_pages?.length ? ` · unreadable pages: ${d.unreadable_pages.join(', ')}` : ''}
                  </p>
                  <p className="text-xs text-muted-foreground">{availability(d)}</p>
                  {(!!d.parse_warnings?.length || !!d.text_quality_pages?.length || d.extraction?.status === 'done') && <details className="mt-1 text-xs text-muted-foreground">
                    <summary className="cursor-pointer select-none">Reading notes</summary>
                    <ul className="mt-1 list-disc space-y-0.5 pl-4">
                      {d.parse_warnings?.map((warning) => <li key={warning}>{warning}</li>)}
                      {!!d.text_quality_pages?.length && <li>Check the text on pages {d.text_quality_pages.join(', ')} against the page image.</li>}
                      {d.extraction && <li>Equipment extraction: {d.extraction.status}</li>}
                    </ul>
                  </details>}
                </div>
                <Button variant="outline" size="sm" asChild><Link to={`/ask?document=${d.id}`}>Ask document</Link></Button>
                <Button variant="outline" size="sm" onClick={() => reprocess(d.id)}>Reprocess</Button>
                <Button variant="outline" size="sm" disabled={d.status !== 'processed'} onClick={() => startAssetExtraction(d.id)}>Extract assets</Button>
                <Badge variant={statusTone(d.status)}>{d.status === 'processed' ? 'ready' : d.status}</Badge>
                <Button variant="ghost" size="icon" aria-label={`Delete ${d.filename}`} onClick={() => remove(d.id, d.filename)}><Trash2 /></Button>
              </div>
            ))}
          </div>
        )}
      </Card>
    </>
  )
}
