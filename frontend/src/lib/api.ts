import { demoFixtureFor } from './demoData'
import type {
  AssetDoc,
  AssetSummary,
  Connector,
  DocumentParse,
  GraphData,
  HistoryItem,
  HistoryRun,
  Overview,
  ReviewItem,
  WorkflowEvent,
} from './types'

// Build-time default backend address. Strip any trailing slash(es) so a
// VITE_API_URL like "https://host/" doesn't produce double-slash paths
// ("https://host//api/...") that 404. An empty VITE_API_URL (for example an
// empty variable in the host's build settings) counts as unset.
const BUILD_API_URL = (import.meta.env.VITE_API_URL?.trim() || 'http://localhost:8001').replace(
  /\/+$/,
  '',
)
const API_URL_KEY = 'atlas.apiUrl'

/** The backend this browser talks to: the address saved in the app
 *  (sidebar -> Backend) wins over the build-time VITE_API_URL default. */
export function apiUrl(): string {
  try {
    const saved = localStorage.getItem(API_URL_KEY)
    if (saved) return saved.replace(/\/+$/, '')
  } catch {
    // Storage unavailable (private mode, blocked cookies): use the default.
  }
  return BUILD_API_URL
}

/** Save a backend address for this browser; empty restores the build default. */
export function setApiUrl(url: string) {
  const clean = url.trim().replace(/\/+$/, '')
  try {
    if (clean) localStorage.setItem(API_URL_KEY, clean)
    else localStorage.removeItem(API_URL_KEY)
  } catch {
    // Ignore: the build default still applies.
  }
}

// Demo mode: when the backend cannot be reached at all (network error, or
// an address that returns a web page instead of API data), reads serve the
// bundled Riverbend seed data (lib/demoData.ts) so the hosted frontend
// still shows what Atlas looks like. Any successful real response turns it
// off. Writes are refused with a clear message instead.
let demoMode = false
const demoListeners = new Set<() => void>()

export function isDemoMode(): boolean {
  return demoMode
}

export function onDemoModeChange(fn: () => void): () => void {
  demoListeners.add(fn)
  return () => { demoListeners.delete(fn) }
}

function setDemoMode(on: boolean) {
  if (demoMode === on) return
  demoMode = on
  demoListeners.forEach(fn => fn())
}

const DEMO_WRITE_MESSAGE = 'Demo mode: no backend is connected. Connect your backend to do this — see the setup guide in the README.'

function isNetworkError(e: unknown): boolean {
  return e instanceof TypeError
}

function assertNotDemo() {
  if (demoMode) throw new Error(DEMO_WRITE_MESSAGE)
}

async function getJSON<T>(path: string, signal?: AbortSignal): Promise<T> {
  let res: Response
  try {
    res = await fetch(`${apiUrl()}${path}`, {
      headers: { Accept: 'application/json' },
      signal,
    })
  } catch (e) {
    // Backend unreachable (not an HTTP error): serve seed data in demo mode.
    if (!signal?.aborted && isNetworkError(e)) {
      const fixture = demoFixtureFor(path)
      if (fixture !== undefined) {
        setDemoMode(true)
        return fixture as T
      }
    }
    throw e
  }
  if (!res.ok) {
    const detail = await res.json().catch(() => null)
    throw new Error(typeof detail?.detail === 'string' ? detail.detail : `GET ${path} failed: ${res.status}`)
  }
  try {
    const data = (await res.json()) as T
    setDemoMode(false)
    return data
  } catch (e) {
    // A 200 that is not JSON means the address does not point at the API
    // (for example the static host's SPA fallback page). Treat it like an
    // unreachable backend so demo mode can serve seed data.
    const fixture = demoFixtureFor(path)
    if (fixture !== undefined) {
      setDemoMode(true)
      return fixture as T
    }
    throw new Error('The backend address returned a web page instead of API data. Check the backend address in the sidebar.', { cause: e })
  }
}

async function sendJSON<T>(method: string, path: string, body?: unknown): Promise<T> {
  assertNotDemo()
  let res: Response
  try {
    res = await fetch(`${apiUrl()}${path}`, {
      method,
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch (e) {
    if (isNetworkError(e)) {
      setDemoMode(true)
      throw new Error(DEMO_WRITE_MESSAGE, { cause: e })
    }
    throw e
  }
  if (!res.ok) {
    const detail = await res.json().catch(() => null)
    throw new Error(typeof detail?.detail === 'string' ? detail.detail : `${method} ${path} failed: ${res.status}`)
  }
  try {
    const data = (await res.json()) as T
    setDemoMode(false)
    return data
  } catch (e) {
    // Same as getJSON: a non-JSON 200 means the address is not the API.
    setDemoMode(true)
    throw new Error(DEMO_WRITE_MESSAGE, { cause: e })
  }
}

export interface ConnectorCreate {
  name: string
  description: string
  kind: 'manual' | 'api'
  endpoint?: string | null
  payload?: unknown
}

export const api = {
  health: (signal?: AbortSignal) => getJSON<{ checks: { docling: { state: string; ok: boolean; device: string; stage_batch_pages: number; threads: number }; models?: ModelPreflight } }>('/api/health', signal),
  overview: (signal?: AbortSignal) => getJSON<Overview>('/api/overview', signal),
  graph: (asset?: string, signal?: AbortSignal) =>
    getJSON<GraphData>(
      `/api/graph${asset ? `?asset=${encodeURIComponent(asset)}` : ''}`,
      signal,
    ),
  assets: (signal?: AbortSignal) => getJSON<AssetSummary[]>('/api/assets', signal),
  review: (signal?: AbortSignal) => getJSON<ReviewItem[]>('/api/review', signal),
  connectors: (signal?: AbortSignal) => getJSON<Connector[]>('/api/connectors', signal),
  createConnector: (body: ConnectorCreate) =>
    sendJSON<Connector>('POST', '/api/connectors', body),
  importRecords: async (file: File): Promise<{ records: Record<string, unknown>[] }> => {
    assertNotDemo()
    const body = new FormData()
    body.append('file', file)
    const response = await fetch(`${apiUrl()}/api/connectors/import`, { method: 'POST', body })
    if (!response.ok) {
      const error = await response.json()
      throw new Error(error.detail ?? 'File import failed')
    }
    return response.json()
  },
  deleteConnector: (id: number) =>
    sendJSON<{ ok: boolean }>('DELETE', `/api/connectors/${id}`),
  deleteDocument: (id: number) =>
    sendJSON<{ ok: boolean }>('DELETE', `/api/documents/${id}`),
  resolveReview: (id: number, action: 'merge' | 'separate' | 'dismiss') =>
    sendJSON<{ ok: boolean; status?: string }>(
      'POST',
      `/api/review/${id}/resolve`,
      { action },
    ),
  asset: (id: string, signal?: AbortSignal) =>
    getJSON<AssetDoc>(`/api/asset/${encodeURIComponent(id)}`, signal),
  documents: (signal?: AbortSignal) =>
    getJSON<DocumentParse[]>('/api/documents', signal),
  figurePages: (ids: number[], figure: string) => {
    const query = new URLSearchParams({ figure })
    ids.forEach(id => query.append('document_id', String(id)))
    return getJSON<{ pages: { document_id: number; filename: string; sha256: string; page: number }[]; truncated: boolean }>(`/api/documents/figure-pages?${query}`)
  },
  startIngestPath: (path: string, extract_assets = false) =>
    sendJSON<IngestJob>('POST', '/api/documents/ingest-path', { path, extract_assets }),
  reprocessDocument: (id: number, extract_assets = false) =>
    sendJSON<IngestJob>('POST', `/api/documents/${id}/reprocess`, { extract_assets }),
  extractAssets: (id: number) => sendJSON<IngestJob>('POST', `/api/documents/${id}/extract-assets`, {}),
  runs: (filters: { lane?: 'ingest' | 'answer'; kind?: string } = {}, signal?: AbortSignal) =>
    getJSON<{ runs: RunSummary[] }>(`/api/runs?${new URLSearchParams(filters)}`, signal),
  run: (id: string, signal?: AbortSignal) => getJSON<RunSummary>(`/api/runs/${id}`, signal),
  runControl: (id: string, action: 'cancel' | 'pause' | 'resume') =>
    sendJSON<{ ok: boolean }>('POST', `/api/runs/${id}/${action}`),
  retryRun: (id: string) => sendJSON<IngestJob>('POST', `/api/runs/${id}/retry`),
  conversations: (signal?: AbortSignal) =>
    getJSON<{ conversations: ConversationSummary[] }>('/api/conversations', signal),
  conversation: (id: string, signal?: AbortSignal) =>
    getJSON<Conversation>(`/api/conversations/${id}`, signal),
  history: (kind?: 'rca' | 'compliance', signal?: AbortSignal) =>
    getJSON<HistoryItem[]>(`/api/history${kind ? `?kind=${kind}` : ''}`, signal),
  historyRun: (id: number, signal?: AbortSignal) =>
    getJSON<HistoryRun>(`/api/history/${id}`, signal),
}

/** Parse an SSE `data: {json}\n\n` response body into WorkflowEvents. */
async function* readSSE(res: Response, label: string): AsyncGenerator<WorkflowEvent> {
  if (!res.ok || !res.body) {
    throw new Error(`${label} failed: ${res.status}`)
  }
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let sep: number
      while ((sep = buffer.indexOf('\n\n')) !== -1) {
        const frame = buffer.slice(0, sep)
        buffer = buffer.slice(sep + 2)
        const dataLine = frame.split('\n').find((l) => l.startsWith('data:'))
        const idLine = frame.split('\n').find((l) => l.startsWith('id:'))
        if (!dataLine) continue
        const json = dataLine.slice(5).trim()
        if (json) {
          try {
            // _id is the run event ID; a reconnect resumes after the last one seen.
            yield { ...(JSON.parse(json) as WorkflowEvent), ...(idLine ? { _id: Number(idLine.slice(3).trim()) } : {}) }
          } catch {
            // ignore malformed frame
          }
        }
      }
    }
  } finally {
    reader.releaseLock()
  }
}

/**
 * POST a JSON body and stream Server-Sent Events back as they arrive.
 * Abort via the AbortSignal (used to interrupt a running answer/workflow).
 */
export async function* streamWorkflow(
  path: string,
  body: unknown,
  signal?: AbortSignal,
): AsyncGenerator<WorkflowEvent> {
  assertNotDemo()
  const res = await fetch(`${apiUrl()}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify(body),
    signal,
  })
  yield* readSSE(res, `POST ${path}`)
}

export interface IngestJob {
  job_id?: string
  status?: string
  label?: string
  count?: number
  error?: string
}

export interface RunSummary {
  id: string
  kind: string
  lane: 'ingest' | 'answer'
  label: string
  status: 'queued' | 'running' | 'waiting' | 'paused' | 'done' | 'error' | 'cancelled'
  wait_reason: string | null
  resume_at: number | null
  parent_id: string | null
  conversation_id: string | null
  started_at: number
  finished_at: number | null
  event_count: number
  last_message: string | null
  retryable: boolean
}

export const LIVE_RUN = ['queued', 'running', 'waiting', 'paused']

/** Model preflight in /api/health: list check plus retirements and rejected credentials seen since startup. */
export interface ModelPreflight {
  ok: boolean
  checked: boolean
  missing?: { role: string; provider: string; model: string }[]
  unchecked?: Record<string, string>
  retired?: { provider: string; model: string; status: number }[]
  credential_rejected?: Record<string, number>
}

export interface ConversationSummary {
  id: string
  title: string
  scope: { document_id?: number | null; document_ids?: number[] | null } | null
  updated_at: string
}

export interface Conversation extends ConversationSummary {
  turns: { id: number; role: 'user' | 'assistant'; content: string; run_id: string | null; result: unknown; run_status: string | null }[]
  runs: { id: string; status: string; parent_id: string | null }[]
}

/** Start an answer-lane run (chat, RCA, compliance). Returns its IDs; follow it with streamRun.
 *  The POST's own tail is dropped: a run never depends on the request that created it. */
export async function startAnswerRun(path: string, body: unknown): Promise<{ runId: string; conversationId: string | null }> {
  assertNotDemo()
  const res = await fetch(`${apiUrl()}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream', 'Idempotency-Key': crypto.randomUUID() },
    body: JSON.stringify(body),
  })
  if (!res.ok) {
    const detail = await res.json().catch(() => null)
    throw new Error(typeof detail?.detail === 'string' ? detail.detail : `POST ${path} failed: ${res.status}`)
  }
  const runId = res.headers.get('X-Atlas-Run-Id')
  res.body?.cancel().catch(() => undefined)
  if (!runId) throw new Error('The server did not name the run it started')
  return { runId, conversationId: res.headers.get('X-Atlas-Conversation-Id') }
}

/** Follow a run: replay its events after `after`, then the live tail. It reconnects after a dropped
 *  connection from the last event ID and ends with the `_end` event. Aborting only detaches. */
export async function* streamRun(runId: string, signal?: AbortSignal, after = 0): AsyncGenerator<WorkflowEvent> {
  assertNotDemo()
  let cursor = after
  for (let attempt = 0; ; attempt++) {
    try {
      const res = await fetch(`${apiUrl()}/api/runs/${runId}/stream?after=${cursor}`, { headers: { Accept: 'text/event-stream' }, signal })
      for await (const ev of readSSE(res, `GET /api/runs/${runId}/stream`)) {
        if (typeof ev._id === 'number') cursor = ev._id
        yield ev
        if (ev.step === '_end') return
      }
    } catch (e) {
      if (signal?.aborted) throw e
    }
    if (attempt >= 5) throw new Error('Lost the run status connection. The run continues on the server; reopen it to check.')
    await new Promise((resolve) => setTimeout(resolve, 2000))
  }
}

/** Upload PDFs (multipart) and START a background ingest job. Returns the job id
 *  immediately; the job keeps running server-side even if the page is left. */
export async function startDocumentUpload(files: File[], extractAssets = false): Promise<IngestJob> {
  assertNotDemo()
  if (!files.length || files.length > 8) throw new Error('Choose between one and eight documents')
  if (files.some(f => f.size > 50 * 1024 * 1024) || files.reduce((total, f) => total + f.size, 0) > 100 * 1024 * 1024) {
    throw new Error('Limit: 50 MB per document, 100 MB per upload')
  }
  const fd = new FormData()
  for (const f of files) fd.append('files', f)
  // Do NOT set Content-Type — the browser adds the multipart boundary.
  const res = await fetch(`${apiUrl()}/api/documents/ingest?extract_assets=${extractAssets}`, {
    method: 'POST',
    headers: { Accept: 'application/json' },
    body: fd,
  })
  if (!res.ok) {
    const detail = await res.json().catch(() => null)
    throw new Error(typeof detail?.detail === 'string' ? detail.detail : `Upload failed: ${res.status}`)
  }
  return (await res.json()) as IngestJob
}

