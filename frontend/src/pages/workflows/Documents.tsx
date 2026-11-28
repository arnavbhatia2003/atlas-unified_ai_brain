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
}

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
  const [ocr, setOcr] = useState<Awaited<ReturnType<typeof api.health>>['checks']['docling'] | null>(null)
  const abortRef = useRef<AbortController | null>(null)
  const logEndRef = useRef<HTMLDivElement>(null)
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

  useEffect(() => {
    const controller = new AbortController()
    const refresh = () => api.health(controller.signal).then(h => setOcr(h.checks.docling)).catch(() => setOcr(null))
    refresh()
    const timer = setInterval(refresh, 10000)
    return () => { clearInterval(timer); controller.abort() }
  }, [])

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
          setLog(prev => [...prev, { step, message: `${ev.message || step}${until}`, tone: toneFor(step) }])
        }
      } catch (e) {
        if (!controller.signal.aborted) setError(e instanceof Error ? e.message : 'Lost connection to the run')
      }
    })()
    // Leaving the page detaches the viewer only.
    return () => controller.abort()
  }, [selected])

  useEffect(() => {
    logEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [log])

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
        <h1 className="text-2xl font-semibold tracking-tight sm:text-[1.75rem]">
          Ingest documents & scans
        </h1>
      </div>

      {/* Upload */}
      <Card className="mb-4 px-5 py-4" role="status">
        <p className="text-sm font-medium">Local Docling OCR: {ocr?.state ?? 'status unavailable'}</p>
        <p className="mt-1 text-xs text-muted-foreground">
          {ocr?.ok ? `Layout, table and OCR models loaded · ${ocr.device.toUpperCase()} · ${ocr.threads} threads · up to ${ocr.stage_batch_pages} page${ocr.stage_batch_pages === 1 ? '' : 's'} per stage batch` :
            'Selectable text can be indexed independently. For scans or diagrams, select original physical pages in Ask Copilot with a supported Gemini profile. Remote OCR integration is pending.'}
        </p>
      </Card>
      <Card className="mb-4 gap-4 py-5">
        <div className="px-5">
          <h2 className="text-base font-semibold">Upload PDFs or images</h2>
          <p className="mt-0.5 text-sm text-muted-foreground">
            Up to eight PDF, PNG or JPEG files: 50 MB each, 100 MB total. Uploads queue and run one at a time in the background; you can leave this page. Original-page visual questions are experimental; handwriting is unvalidated. Image upload limit: 20 megapixels; visual input limit: 16 megapixels.
          </p>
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
            Ingest {files.length || ''} document{files.length === 1 ? '' : 's'}
          </Button>
        </div>
      </Card>

      <label className="mb-6 flex items-center gap-2 text-sm">
        <input type="checkbox" checked={extractAssets} onChange={(e) => setExtractAssets(e.target.checked)} />
        Extract installed assets and build the graph after upload, as a separate background run that reads every passage (one model call each). Manuals and reference PDFs work for questions without asset extraction.
      </label>
      {/* Folder path (local dev) */}
      <Card className="mb-6 gap-4 py-5">
        <div className="px-5">
          <h2 className="text-base font-semibold">Ingest a server folder</h2>
          <p className="mt-0.5 text-sm text-muted-foreground">
            Reads PDFs from a path on the machine running the backend. Handy for a
            local dataset inside this project. Limit: eight PDFs per batch, 50 MB each, 100 MB total.
          </p>
        </div>
        <div className="flex flex-col gap-3 px-5 sm:flex-row sm:items-end">
          <label className="flex-1 text-sm">
            <span className="mb-1.5 block font-medium">Folder or file path</span>
            <Input
              value={folder}
              onChange={(e) => setFolder(e.target.value)}
              placeholder="C:\\path\\to\\pdfs"
              className="font-mono text-xs"
            />
          </label>
          <Button variant="outline" onClick={runFolder} disabled={!folder.trim()}>
            <FolderUp />
            Ingest folder
          </Button>
        </div>
      </Card>

      {error && (
        <Card className="mb-6 py-4">
          <p role="alert" className="px-5 text-sm text-critical">{error}</p>
        </Card>
      )}

      {/* Upload runs: queue, status, wait reasons and controls */}
      <Card className="mb-6 py-5">
        <h2 className="px-5 text-base font-semibold">Upload runs</h2>
        {runs.length === 0 ? <p className="px-5 pt-3 text-sm text-muted-foreground">No upload runs yet.</p> : (
          <div className="mt-3 divide-y divide-border/60">
            {runs.slice(0, 10).map(run => (
              <div key={run.id} className={cn('flex flex-wrap items-center gap-2 px-5 py-3', run.id === selected && 'bg-secondary')}>
                <div className="min-w-0 flex-1 basis-48">
                  <p className="truncate text-sm font-medium">{run.label}</p>
                  <p className="truncate text-xs text-muted-foreground">
                    {run.last_message || 'Queued'}
                    {run.status === 'waiting' && run.wait_reason ? ` · waiting: ${run.wait_reason}` : ''}
                    {run.status === 'waiting' && run.resume_at ? ` until ${new Date(run.resume_at * 1000).toLocaleTimeString()}` : ''}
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
          <div className="flex items-center gap-2 px-5">
            <h2 className="text-base font-semibold">Run log</h2>
            <span className="font-mono text-xs text-muted-foreground">{selected}</span>
          </div>
          <div className="mt-3 max-h-72 overflow-auto px-5">
            <ul className="space-y-1.5">
              {log.map((l, i) => (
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
            <div ref={logEndRef} />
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
                  <p className="text-xs text-muted-foreground">{d.extraction ? `Asset extraction: ${d.extraction.status}${d.extraction.read_passages !== undefined ? ` (${d.extraction.read_passages}/${d.extraction.eligible_passages} passages read)` : d.extraction.sampled_passages !== undefined ? ` (${d.extraction.sampled_passages}/${d.extraction.eligible_passages} passages sampled)` : ''}` : 'Asset extraction coverage unknown for this earlier upload.'}</p>
                  <p className="text-xs text-muted-foreground">{availability(d)}</p>
                  {d.parse_warnings?.map((warning) => <p key={warning} className="text-xs text-critical">{warning}</p>)}
                  {!!d.text_quality_pages?.length && <p className="text-xs text-critical">Check source text on pages {d.text_quality_pages.join(', ')}.</p>}
                </div>
                <Button variant="outline" size="sm" asChild><Link to={`/ask?document=${d.id}`}>Ask document</Link></Button>
                <Button variant="outline" size="sm" onClick={() => reprocess(d.id)}>Reprocess</Button>
                <Button variant="outline" size="sm" disabled={d.status !== 'processed'} onClick={() => startAssetExtraction(d.id)}>Extract assets</Button>
                <Badge variant={d.status === 'processed' && (d.parse_warnings?.length || d.unreadable_pages?.length || d.text_quality_pages?.length) ? 'review' : statusTone(d.status)}>
                  {d.status === 'processed' && (d.parse_warnings?.length || d.unreadable_pages?.length || d.text_quality_pages?.length) ? 'processed · review warnings' : d.status}
                </Badge>
              </div>
            ))}
          </div>
        )}
      </Card>
    </>
  )
}
