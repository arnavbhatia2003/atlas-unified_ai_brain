import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ArrowRight, ChevronDown, FileText, History, Loader2, Maximize2, MessagesSquare, Paperclip, Plus, RefreshCw, SlidersHorizontal, Square, X } from 'lucide-react'

import { ChatSettingsPanel, useChatSettings, type ChatSettings } from '@/components/chat/ChatSettings'
import { Markdown, type NumberedSource } from '@/components/chat/Markdown'
import { useAttachments } from '@/components/chat/useAttachments'

import {
  ComplianceReportView,
  HistoryDialog,
  RcaReportView,
} from '@/components/workflows/WorkflowViews'
import { Badge, StatusDot } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { apiUrl, LIVE_RUN, api, startAnswerRun, streamRun, type ConversationSummary } from '@/lib/api'
import { useAsync } from '@/lib/useAsync'
import { cn } from '@/lib/utils'
import type { ChatResult, Citation, ComplianceResult, RcaResult } from '@/lib/types'

const EXAMPLES = ['What can you help me with?', 'Which assets have recent incidents?', 'How do I upload a manual?']

// Plain progress lines for users; internal steps stay in LangSmith and the run log.
const FRIENDLY_STATUS: Record<string, string> = {
  route: 'Understanding your question', retrieve: 'Searching your documents', retrieved: 'Reading the most relevant passages',
  prepare_visuals: 'Looking at the page images', answer: 'Writing the answer', generation: 'Writing the answer',
  model_retry: 'The AI service is busy; retrying in a few seconds', model_fallback: 'Switching to a backup model',
}

interface UserTurn {
  role: 'user'
  id: string
  text: string
}
interface AssistantTurn {
  role: 'assistant'
  id: string
  activity: string[]
  runId: string | null
  tracing: boolean
  model: string
  answer: string
  thinking: string
  result: ChatResult | null
  status: string
  error: string | null
  streaming: boolean
}
type Turn = UserTurn | AssistantTurn

const uid = () => Math.random().toString(36).slice(2)
type VisualPage = { document_id: number; page: number }

export function AskCopilot() {
  const [params, setParams] = useSearchParams()
  const documents = useAsync(api.documents)
  const raw = params.get('documents') ?? params.get('document')
  const ids = raw === null ? [] : raw.split(',').map(Number)
  const invalid = raw !== null && (ids.length > 8 || !ids.length || new Set(ids).size !== ids.length || ids.some(id => !Number.isSafeInteger(id) || id <= 0)) || params.has('documents') && params.has('document')
  // No selection means All sources, so the chat is ready on arrival.
  const allSources = raw === null
  const [panel, setPanel] = useState<null | 'sources' | 'conversations' | 'settings'>(invalid ? 'sources' : null)
  const [settings, setSettings] = useChatSettings()
  const toggle = (name: 'sources' | 'conversations' | 'settings') => setPanel(current => current === name ? null : name)
  const visualRaw = params.get('pages')
  const visualPages = visualRaw?.split(',').map(value => {
    const match = /^(\d+):(\d+)$/.exec(value)
    return {document_id: Number(match?.[1]), page: Number(match?.[2])}
  }) ?? []
  const invalidPages = visualRaw !== null && (visualPages.length > 4 || new Set(visualPages.map(item => `${item.document_id}:${item.page}`)).size !== visualPages.length || visualPages.some(item => !ids.includes(item.document_id) || !Number.isSafeInteger(item.page) || item.page < 1 || item.page > 1000))
  const conversationId = params.get('conversation')
  function choose(next: number[]) {
    // The conversation continues with the new selection.
    setParams({ ...(next.length ? { [next.length === 1 ? 'document' : 'documents']: [...next].sort((a,b) => a-b).join(',') } : {}), ...(conversationId ? { conversation: conversationId } : {}) })
  }
  // Opening a conversation restores its stored scope, then the chat loads its turns.
  function openConversation(id: string, scope: ConversationSummary['scope']) {
    const selected = scope?.document_ids ?? (scope?.document_id ? [scope.document_id] : [])
    setParams(selected.length ? { [selected.length === 1 ? 'document' : 'documents']: selected.join(','), conversation: id } : { source: 'all', conversation: id })
  }
  useEffect(() => {
    if (!conversationId || raw !== null || allSources) return
    const loading = new AbortController()
    api.conversation(conversationId, loading.signal).then(found => openConversation(found.id, found.scope)).catch(() => undefined)
    return () => loading.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [conversationId])
  const scopeLabel = invalid ? 'Fix the source selection' : ids.length ? `${ids.length} document${ids.length === 1 ? '' : 's'}` : 'All sources'
  const tab = (name: 'sources' | 'conversations' | 'settings', icon: React.ReactNode, label: string) => (
    <button type="button" onClick={() => toggle(name)} aria-expanded={panel === name}
      className={cn('inline-flex items-center gap-2 rounded-md px-3 py-1.5 text-xs transition-colors', panel === name ? 'bg-secondary text-foreground' : 'text-muted-foreground hover:text-foreground')}>
      {icon}{label}
    </button>
  )
  return <div className="mx-auto max-w-3xl">
    <div className="mb-3 flex flex-wrap items-center gap-1 border-b border-border/60 pb-2">
      {tab('sources', <FileText className="size-3.5" />, scopeLabel)}
      {tab('conversations', <MessagesSquare className="size-3.5" />, 'Conversations')}
      {tab('settings', <SlidersHorizontal className="size-3.5" />, 'Settings')}
      <Link to={ids.length ? `/ask?${ids.length === 1 ? 'document' : 'documents'}=${ids.join(',')}` : '/ask'} className="ml-auto inline-flex items-center gap-2 rounded-md px-3 py-1.5 text-xs text-muted-foreground hover:text-foreground"><Plus className="size-3.5" />New chat</Link>
    </div>
    {panel && <div className="mb-4 rounded-lg border border-border/60 bg-card p-4 text-sm">
      {panel === 'conversations' && <ConversationList current={conversationId} onOpen={(id, scope) => { openConversation(id, scope); setPanel(null) }} />}
      {panel === 'settings' && <ChatSettingsPanel value={settings} onChange={setSettings} />}
      {panel === 'sources' && <div className="space-y-3">
        <p className="text-muted-foreground">Answer from everything, or pick up to eight documents. The conversation continues with the new selection.</p>
        {documents.error && <p role="alert" className="text-destructive">{documents.error}</p>}
        <label className="flex items-center gap-2"><input type="radio" checked={allSources} onChange={() => setParams(conversationId ? { conversation: conversationId } : {})} />All documents and asset records</label>
        <div className="max-h-56 space-y-1.5 overflow-y-auto pl-1">
          {documents.loading && <p className="text-muted-foreground">Loading documents…</p>}
          {documents.data?.map(doc => <label key={doc.id} className="flex items-center gap-2">
            <input type="checkbox" checked={!invalid && ids.includes(doc.id)} disabled={!invalid && !ids.includes(doc.id) && ids.length >= 8} onChange={event => choose(event.target.checked ? [...(invalid ? [] : ids), doc.id] : ids.filter(id => id !== doc.id))} />
            <span className="truncate">{doc.filename}</span><span className="shrink-0 text-xs text-muted-foreground">{doc.page_count} p</span>
          </label>)}
        </div>
        {!invalid && ids.length > 0 && documents.data && <VisualPagePicker key={`${ids.join(',')}:${visualRaw}`} documents={documents.data.filter(doc => ids.includes(doc.id))} pages={visualPages} onApply={pages => {
          const next = new URLSearchParams(params)
          next.delete('conversation')
          if (pages.length) next.set('pages', pages.map(item => `${item.document_id}:${item.page}`).join(','))
          else next.delete('pages')
          setParams(next)
        }} />}
      </div>}
    </div>}
    {invalid || invalidPages ? <p role="alert" className="text-destructive">Invalid manual or physical-page selection. Correct the selection before asking; it was not changed to All sources.</p> : (ids.length > 0 || allSources) && <DocumentChat key={conversationId ?? 'new'} documentId={ids.length === 1 ? ids[0] : undefined} documentIds={ids.length > 1 ? ids : undefined} visualPages={visualPages}
      conversationId={conversationId} settings={settings} onAttached={added => {
        // Attached files join the selected documents (or become the scope); the stored conversation continues.
        const next = [...new Set([...ids, ...added])].slice(-8)
        setParams(current => { const p = new URLSearchParams(current); p.delete('document'); p.delete('pages'); p.set(next.length === 1 ? 'document' : 'documents', next.join(',')); if (next.length === 1) p.delete('documents'); return p })
      }} />}
  </div>
}

function ConversationList({ current, onOpen }: { current: string | null; onOpen: (id: string, scope: ConversationSummary['scope']) => void }) {
  const list = useAsync(api.conversations)
  return <div>
    {list.error && <p role="alert" className="text-destructive">{list.error}</p>}
    {list.data && !list.data.conversations.length && <p className="text-muted-foreground">No conversations yet.</p>}
    <ul className="max-h-64 space-y-0.5 overflow-y-auto">
      {list.data?.conversations.map(c => <li key={c.id}>
        <button className={cn('flex w-full items-baseline justify-between gap-3 rounded-md px-2 py-1.5 text-left hover:bg-secondary', c.id === current && 'bg-secondary')} onClick={() => onOpen(c.id, c.scope)}>
          <span className="truncate">{c.title || 'Untitled'}</span>
          <span className="shrink-0 text-xs text-muted-foreground">{new Date(c.updated_at).toLocaleDateString()}</span>
        </button>
      </li>)}
    </ul>
  </div>
}

/** Advanced: send chosen page images (diagrams, scans) with the question. Collapsed unless pages are chosen. */
function VisualPagePicker({documents, pages, onApply}: {documents: {id:number; filename:string; page_count:number; sha256:string}[]; pages:VisualPage[]; onApply:(pages:VisualPage[]) => void}) {
  const [draft, setDraft] = useState<Record<number,string>>(() => Object.fromEntries(documents.map(doc => [doc.id, pages.filter(item => item.document_id === doc.id).map(item => item.page).join(', ')])))
  const [error, setError] = useState('')
  const [figure, setFigure] = useState('')
  const [finding, setFinding] = useState(false)
  const [findError, setFindError] = useState('')
  const [matches, setMatches] = useState<Awaited<ReturnType<typeof api.figurePages>> | null>(null)

  async function findFigure(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setFinding(true)
    setFindError('')
    setMatches(null)
    try {
      setMatches(await api.figurePages(documents.map(doc => doc.id), figure.trim()))
    } catch (error) {
      setFindError(error instanceof Error ? error.message : 'Figure search failed. Open the original to choose a page.')
    } finally {
      setFinding(false)
    }
  }

  return <details className="border-t border-border/60 pt-3 text-sm" open={pages.length > 0}>
    <summary className="cursor-pointer text-muted-foreground">Advanced: include page images{pages.length ? ` · ${pages.length} selected` : ''}</summary>
    <p className="my-2 text-muted-foreground">For diagrams or scanned pages, choose up to four pages; their images are sent with your question. Scanned and figure pages are attached automatically when they are relevant.</p>
    <form className="mb-3 flex items-end gap-2" onSubmit={findFigure}>
      <label className="space-y-1">Figure number
        <Input required maxLength={14} pattern={'[0-9]{1,4}(?:[.\\-][0-9]{1,4}){0,2}'} placeholder="e.g. 1-4" value={figure} disabled={finding} onChange={event => { setFigure(event.target.value); setMatches(null); setFindError('') }} />
      </label>
      <Button type="submit" size="sm" variant="outline" disabled={finding || !documents.length}>{finding ? 'Searching…' : 'Find figure pages'}</Button>
    </form>
    {findError && <p role="alert" className="text-destructive">{findError}</p>}
    {matches && <div className="mb-3 space-y-2">
      <p role="status" className="text-muted-foreground">{matches.pages.length ? 'Possible locations from indexed figure labels. Check the original before selecting a page.' : 'No indexed figure label matched. Open the original and choose its physical page.'} {matches.truncated && 'Showing the first 20 matches.'}</p>
      {matches.pages.map(match => <div key={`${match.document_id}:${match.page}`} className="flex flex-wrap items-center gap-2">
        <a className="underline" target="_blank" rel="noreferrer" href={`${apiUrl()}/api/documents/${match.document_id}/file?sha256=${match.sha256}#page=${match.page}`}>{match.filename} · page {match.page}</a>
        <Button type="button" size="sm" variant="outline" onClick={() => setDraft(current => {
          const selected = (current[match.document_id] ?? '').split(',').map(value => value.trim()).filter(Boolean)
          return { ...current, [match.document_id]: [...new Set([...selected, String(match.page)])].join(', ') }
        })}>Add page {match.page}</Button>
      </div>)}
    </div>}
    <form className="space-y-3" onSubmit={event => {
      event.preventDefault()
      const next = documents.flatMap(doc => (draft[doc.id] ?? '').trim() ? draft[doc.id].split(',').map(value => ({document_id:doc.id, page:/^\d+$/.test(value.trim()) ? Number(value.trim()) : NaN})) : [])
      if (next.length > 4 || new Set(next.map(item => `${item.document_id}:${item.page}`)).size !== next.length || next.some(item => !Number.isSafeInteger(item.page) || item.page < 1 || item.page > (documents.find(doc => doc.id === item.document_id)?.page_count ?? 0) || item.page > 1000)) {
        setError('Enter distinct physical page numbers within each manual, separated by commas; select at most four pages total.')
        return
      }
      setError('')
      onApply(next)
    }}>
      {documents.map(doc => <label key={doc.id} className="block space-y-1">
        <span>{doc.filename} · <a className="underline" target="_blank" rel="noreferrer" href={`${apiUrl()}/api/documents/${doc.id}/file?sha256=${doc.sha256}`}>Open original ({doc.page_count} pages)</a></span>
        {doc.page_count === 1 ? (
          <span className="flex items-center gap-2">
            <input type="checkbox" aria-label={`Include physical page 1 from ${doc.filename}`} checked={draft[doc.id] === '1'} onChange={event => setDraft({...draft,[doc.id]:event.target.checked ? '1' : ''})} />
            Include physical page 1
          </span>
        ) : (
          <Input aria-label={`Physical pages from ${doc.filename}`} placeholder="Physical pages, e.g. 2, 5" value={draft[doc.id] ?? ''} onChange={event => setDraft({...draft,[doc.id]:event.target.value})} />
        )}
      </label>)}
      {error && <p role="alert" className="text-destructive">{error}</p>}
      <Button type="submit" size="sm" variant="outline">Apply physical pages</Button>
    </form>
  </details>
}

function DocumentChat({ documentId, documentIds, visualPages, conversationId, settings, onAttached }: { documentId?: number; documentIds?: number[]; visualPages:VisualPage[]; conversationId: string | null; settings: ChatSettings; onAttached: (ids: number[]) => void }) {
  const attachments = useAttachments(onAttached)
  const [, setParams] = useSearchParams()
  const [input, setInput] = useState('')
  const [turns, setTurns] = useState<Turn[]>([])
  const [loadError, setLoadError] = useState('')
  // A routed RCA/Compliance result opens as a workflow window over the chat.
  const [workflow, setWorkflow] = useState<ChatResult | null>(null)
  const [historyKind, setHistoryKind] = useState<'rca' | 'compliance' | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  // Unmounting detaches the viewer only; the run continues on the server.
  useEffect(() => () => abortRef.current?.abort(), [])

  // Load the stored turns; a turn whose run is still live reattaches to it.
  useEffect(() => {
    if (!conversationId) return
    const loading = new AbortController()
    api.conversation(conversationId, loading.signal).then(conv => {
      const latest = (runId: string | null) => {
        let current = runId
        for (let child; current && (child = conv.runs.find(r => r.parent_id === current)); ) current = child.id
        return current
      }
      const loaded: Turn[] = []
      let live: { aId: string; runId: string } | null = null
      for (const turn of conv.turns.filter(t => t.role === 'user')) {
        const runId = latest(turn.run_id)
        const reply = conv.turns.find(t => t.role === 'assistant' && t.run_id === runId)
        const status = conv.runs.find(r => r.id === runId)?.status ?? 'missing'
        const aId = uid()
        const result = (reply?.result as ChatResult | null) ?? null
        loaded.push({ role: 'user', id: uid(), text: turn.content }, {
          role: 'assistant', id: aId, activity: [], runId, tracing: false, model: '', answer: reply?.content ?? '', thinking: result?.thinking ?? '', result,
          status: 'Reconnecting to the running answer', streaming: !reply && LIVE_RUN.includes(status),
          error: reply || LIVE_RUN.includes(status) ? null : `This turn did not finish (run ${status}). Retry starts a new run.`,
        })
        if (!reply && LIVE_RUN.includes(status) && runId) live = { aId, runId }
      }
      setTurns(loaded)
      if (live) follow(live.aId, live.runId)
    }).catch(e => { if (!loading.signal.aborted) setLoadError(e instanceof Error ? e.message : 'Could not load the conversation') })
    return () => loading.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [conversationId])

  const streaming = turns.some((t) => t.role === 'assistant' && t.streaming)
  const hasThread = turns.length > 0

  // Stick to the bottom while streaming, unless the user has scrolled up.
  const scrollRef = useRef<HTMLDivElement>(null)
  const bottomRef = useRef<HTMLDivElement>(null)
  const [stick, setStick] = useState(true)
  useEffect(() => {
    if (stick) bottomRef.current?.scrollIntoView({ block: 'end' })
  }, [turns, stick])

  function onScroll() {
    const el = scrollRef.current
    if (!el) return
    setStick(el.scrollHeight - el.scrollTop - el.clientHeight < 80)
  }

  function patchAssistant(id: string, patch: (t: AssistantTurn) => AssistantTurn) {
    setTurns((ts) =>
      ts.map((t) => (t.role === 'assistant' && t.id === id ? patch(t) : t)),
    )
  }

  /** again: "Ask again" resends an earlier question with fresh=true, so no cached result is reused. */
  async function submit(again?: string) {
    const message = (again ?? input).trim()
    if (!message || streaming) return
    if (again === undefined) setInput('')
    setStick(true)
    const aId = uid()
    setTurns((ts) => [
      ...ts,
      { role: 'user', id: uid(), text: message },
      {
        role: 'assistant',
        id: aId,
        activity: [],
        runId: null,
        tracing: false,
        model: '',
        answer: '',
        thinking: '',
        result: null,
        status: 'Thinking',
        error: null,
        streaming: true,
      },
    ])
    try {
      const started = await startAnswerRun('/api/chat', { message, document_id: documentId, document_ids: documentIds, visual_pages: visualPages, conversation_id: conversationId ?? undefined, fresh: again !== undefined, settings })
      patchAssistant(aId, t => ({ ...t, runId: started.runId }))
      // The URL names the conversation, so a refresh or another tab reattaches to this run.
      if (started.conversationId && started.conversationId !== conversationId) {
        setParams(current => { const next = new URLSearchParams(current); next.set('conversation', started.conversationId as string); return next }, { replace: true })
        return
      }
      await follow(aId, started.runId)
    } catch (e) {
      patchAssistant(aId, (t) => ({ ...t, streaming: false, error: e instanceof Error ? e.message : 'Request failed' }))
    }
  }

  /** Follow one run's events; a later mount or another tab can follow the same run. */
  async function follow(aId: string, runId: string) {
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller
    let completed = false
    let failure = ''
    try {
      for await (const ev of streamRun(runId, controller.signal)) {
        if (ev.step === 'start') {
          patchAssistant(aId, t => ({...t, runId}))
        } else if (ev.step === 'token') {
          patchAssistant(aId, t => ({...t, answer: t.answer + (ev.text ?? '')}))
        } else if (ev.step === 'thinking') {
          patchAssistant(aId, t => ({...t, thinking: t.thinking + (ev.text ?? '')}))
        } else if (ev.step === 'error') {
          failure = ev.message || 'The workflow failed'
        } else if (ev.step === 'complete' || ev.step === 'recovered_result') {
          completed = true
          const r = (ev.result as ChatResult) ?? null
          patchAssistant(aId, (t) => ({ ...t, result: r, answer: r?.answer || t.answer, thinking: r?.thinking ?? t.thinking }))
          if (r && (r.intent === 'rca' || r.intent === 'compliance')) setWorkflow(r)
        } else if (ev.step === 'waiting') {
          const until = typeof ev.resume_at === 'number' ? ` until ${new Date(ev.resume_at * 1000).toLocaleTimeString()}` : ''
          patchAssistant(aId, (t) => ({ ...t, status: `The service is busy; waiting${until}` }))
        } else if (ev.step === '_end') {
          if (!completed) failure ||= ev.status === 'cancelled' ? 'Stopped.' : 'Something went wrong before the answer finished. Try again.'
        } else if (FRIENDLY_STATUS[ev.step]) {
          patchAssistant(aId, (t) => ({ ...t, status: FRIENDLY_STATUS[ev.step] }))
        }
      }
      if (failure) patchAssistant(aId, (t) => ({ ...t, error: failure }))
      patchAssistant(aId, (t) => ({ ...t, streaming: false }))
    } catch (e) {
      if (controller.signal.aborted) return // Detached; the run continues.
      patchAssistant(aId, (t) => ({ ...t, streaming: false, error: e instanceof Error ? e.message : 'Lost the run status connection' }))
    } finally {
      if (abortRef.current === controller) abortRef.current = null
    }
  }

  async function stop(turn: AssistantTurn) {
    if (!turn.runId) return
    try {
      await api.runControl(turn.runId, 'cancel')
    } catch (e) {
      patchAssistant(turn.id, (t) => ({ ...t, error: e instanceof Error ? e.message : 'Could not stop the run; it may still be running' }))
    }
  }

  async function retry(turn: AssistantTurn) {
    if (!turn.runId) return
    try {
      const next = await api.retryRun(turn.runId)
      if (!next.job_id) throw new Error('The run could not be retried')
      patchAssistant(turn.id, (t) => ({ ...t, runId: next.job_id as string, error: null, answer: '', thinking: '', result: null, activity: [], status: 'Trying again', streaming: true }))
      await follow(turn.id, next.job_id)
    } catch (e) {
      patchAssistant(turn.id, (t) => ({ ...t, error: e instanceof Error ? e.message : 'Retry failed' }))
    }
  }

  const composer = (
    <Composer
      value={input}
      onChange={setInput}
      onSubmit={() => submit()}
      streaming={streaming || attachments.busy}
      attachments={attachments}
    />
  )

  return (
    <>
      {loadError && <p role="alert" className="mb-3 text-sm text-critical">{loadError}</p>}
      {!hasThread ? (
        // Empty state: centered composer + quick questions (Claude-style).
        <div className="flex min-h-[62svh] flex-col items-center justify-center">
          <div className="w-full max-w-2xl">
            {composer}
            <div className="mt-3 flex flex-wrap justify-center gap-2">
              {(documentId || documentIds ? ['Summarize these documents', 'Are any specifications missing or contradictory?'] : EXAMPLES).map((ex) => (
                <button
                  key={ex}
                  onClick={() => setInput(ex)}
                  className="rounded-full border border-border/70 px-3 py-1.5 text-xs text-muted-foreground transition-colors hover:border-primary hover:text-foreground"
                >
                  {ex}
                </button>
              ))}
            </div>
          </div>
        </div>
      ) : (
        // Active thread: scrollable messages above, composer pinned at bottom.
        <div className="flex h-[calc(100dvh-10rem)] flex-col md:h-[calc(100dvh-4.5rem)]">
          <div
            ref={scrollRef}
            onScroll={onScroll}
            className="flex-1 overflow-y-auto pb-2"
          >
            <div className="mx-auto max-w-3xl space-y-5">
              {turns.map((t, i) =>
                t.role === 'user' ? (
                  <UserBubble key={t.id} text={t.text} />
                ) : (
                  <AssistantMessage
                    key={t.id}
                    turn={t}
                    question={turns[i - 1]?.role === 'user' ? (turns[i - 1] as UserTurn).text : ''}
                    onAskAgain={(question) => submit(question)}
                    onStop={() => stop(t)}
                    onRetry={() => retry(t)}
                    onOpenWorkflow={setWorkflow}
                    onHistory={setHistoryKind}
                  />
                ),
              )}
              <div ref={bottomRef} />
            </div>
          </div>
          <div className="shrink-0 pt-3">
            <div className="mx-auto max-w-3xl">{composer}</div>
          </div>
        </div>
      )}

      {/* Workflow window overlaid on the chat background (RCA / compliance) */}
      <Modal
        open={!!workflow}
        onClose={() => setWorkflow(null)}
        title={workflow?.intent === 'rca' ? 'Root cause analysis' : 'Compliance review'}
        className="sm:max-w-2xl"
      >
        {workflow && (
          <div className="space-y-4">
            {workflow.intent === 'rca' ? (
              <RcaReportView result={workflow as unknown as RcaResult} />
            ) : (
              <ComplianceReportView result={workflow as unknown as ComplianceResult} />
            )}
            <div className="flex flex-wrap gap-2 border-t border-border/60 pt-4">
              <Button
                variant="outline"
                size="sm"
                onClick={() => setHistoryKind(workflow.intent as 'rca' | 'compliance')}
              >
                <History />
                Previous runs
              </Button>
              <Button variant="ghost" size="sm" asChild>
                <a href={workflow.intent === 'rca' ? '/workflows/rca' : '/workflows/compliance'}>
                  Open full workflow page
                  <ArrowRight />
                </a>
              </Button>
            </div>
          </div>
        )}
      </Modal>

      {historyKind && (
        <HistoryDialog
          kind={historyKind}
          open={!!historyKind}
          onClose={() => setHistoryKind(null)}
        />
      )}
    </>
  )
}

/** Single composer box: borderless textarea + send button in one container. */
function Composer({
  value,
  onChange,
  onSubmit,
  streaming,
  attachments,
}: {
  value: string
  onChange: (v: string) => void
  onSubmit: () => void
  streaming: boolean
  attachments: ReturnType<typeof useAttachments>
}) {
  const fileRef = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)
  return (
    <div
      onDragOver={e => { e.preventDefault(); setDragging(true) }}
      onDragLeave={() => setDragging(false)}
      onDrop={e => { e.preventDefault(); setDragging(false); attachments.add([...e.dataTransfer.files]) }}
      className={cn('rounded-2xl border bg-card p-2 shadow-soft transition focus-within:border-ring focus-within:ring-2 focus-within:ring-ring/30', dragging ? 'border-primary' : 'border-border')}
    >
      {attachments.items.length > 0 && <div className="flex flex-wrap gap-2 px-2 pt-1">
        {attachments.items.map(a => <span key={a.name} title={a.detail} className={cn('inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs', a.status === 'failed' ? 'border-critical/50 text-critical' : 'border-border text-muted-foreground')}>
          {a.status === 'uploading' || a.status === 'reading' ? <Loader2 className="size-3 animate-spin" /> : <Paperclip className="size-3" />}
          {a.name}{a.status === 'reading' ? ' · reading' : a.status === 'failed' ? ` · ${a.detail ?? 'failed'}` : ''}
        </span>)}
        {!attachments.busy && <button type="button" onClick={attachments.clear} className="text-xs text-muted-foreground hover:text-foreground" aria-label="Clear attachments"><X className="size-3.5" /></button>}
      </div>}
      <textarea
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault()
            onSubmit()
          }
        }}
        placeholder="Ask anything about your documents, assets or Atlas…"
        rows={2}
        className="w-full resize-none bg-transparent px-3 py-2.5 text-sm leading-relaxed text-foreground outline-none placeholder:text-muted-foreground"
      />
      <div className="flex items-center justify-between px-1.5 pb-1.5">
        <input ref={fileRef} type="file" multiple accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg" className="hidden"
          onChange={e => { attachments.add([...(e.target.files ?? [])]); e.target.value = '' }} />
        <Button type="button" variant="ghost" size="icon" onClick={() => fileRef.current?.click()} disabled={attachments.busy} aria-label="Attach a PDF or image" title="Attach a PDF or image">
          <Paperclip />
        </Button>
        <Button onClick={onSubmit} disabled={streaming || !value.trim()} aria-label="Send">
          {streaming ? <Loader2 className="animate-spin" /> : <ArrowRight />}
        </Button>
      </div>
    </div>
  )
}

/** User message — right-aligned bubble in the accent colour. */
function UserBubble({ text }: { text: string }) {
  return (
    <div className="flex justify-end">
      <div className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-primary px-4 py-2.5 text-sm leading-relaxed text-primary-foreground">
        {text}
      </div>
    </div>
  )
}

/** Assistant message — left-aligned card-surface bubble with rich content. */
function AssistantMessage({
  turn,
  question,
  onAskAgain,
  onStop,
  onRetry,
  onOpenWorkflow,
  onHistory,
}: {
  turn: AssistantTurn
  question: string
  onAskAgain: (question: string) => void
  onStop: () => void
  onRetry: () => void
  onOpenWorkflow: (r: ChatResult) => void
  onHistory: (k: 'rca' | 'compliance') => void
}) {
  const { result } = turn
  return (
    <div className="flex justify-start">
      <div className="w-full max-w-[90%] space-y-3 rounded-2xl rounded-bl-md border border-border/60 bg-card px-4 py-3 shadow-soft md:max-w-[85%]">
        {result?.test_model && <p role="status" className="border border-critical px-2 py-1 text-xs font-semibold text-critical">Test model, not a real answer</p>}
        {result?.reused && <div role="status" className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <Badge variant="outline" className="whitespace-normal break-all">Reused from run {result.reused.run_id} at {new Date(result.reused.at).toLocaleString()}</Badge>
          {question && <Button variant="outline" size="sm" onClick={() => onAskAgain(question)}><RefreshCw />Ask again</Button>}
        </div>}
        {turn.thinking && <details open={turn.streaming && !turn.answer} className="rounded-md border border-border/60 px-3 py-2 text-xs text-muted-foreground">
          <summary className="cursor-pointer select-none">Thinking</summary>
          <p className="mt-2 whitespace-pre-wrap leading-6">{turn.thinking}</p>
        </details>}
        {turn.error ? (
          <p className="text-sm text-critical">{turn.error}</p>
        ) : (
          <>
            {turn.streaming && !turn.answer && (
              <p className="flex items-center gap-1.5 text-sm text-muted-foreground">
                <StatusDot className="motion-safe:animate-pulse" />
                {turn.status}…
              </p>
            )}
            {turn.answer && <Markdown text={turn.answer} sources={(result?.sources as NumberedSource[] | undefined) ?? []} />}
            {!turn.streaming && result?.answer_mode === 'source_excerpts' && <p className="text-xs text-muted-foreground">These are source excerpts; a written answer was not available.</p>}
            {!turn.streaming && result && !turn.answer && <RoutedResult result={result} />}
          </>
        )}

        {turn.streaming && (
          <Button variant="outline" size="sm" onClick={onStop} disabled={!turn.runId}>
            <Square className="fill-current" />
            Stop
          </Button>
        )}
        {!turn.streaming && turn.error && turn.runId && (
          <Button variant="outline" size="sm" onClick={onRetry}>
            <RefreshCw />
            Retry
          </Button>
        )}

        {!turn.streaming && result && (result.sources as NumberedSource[] | undefined)?.length ? (
          <NumberedSources sources={result.sources as NumberedSource[]} />
        ) : !turn.streaming && result && (result.intent === 'ask' || result.intent === 'asset_lookup') && (
          <AssessmentDetails result={result} />
        )}

        {!turn.streaming &&
          result &&
          (result.intent === 'rca' || result.intent === 'compliance') && (
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" size="sm" onClick={() => onOpenWorkflow(result)}>
                <Maximize2 />
                {result.intent === 'rca' ? 'Open root-cause window' : 'Open compliance window'}
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => onHistory(result.intent as 'rca' | 'compliance')}
              >
                <History />
                History
              </Button>
            </div>
          )}
      </div>
    </div>
  )
}

/** Numbered sources of a conversational answer; cited ones first, the rest behind a toggle. */
function NumberedSources({ sources }: { sources: NumberedSource[] }) {
  const cited = sources.filter(s => s.cited)
  const shown = cited.length ? cited : sources
  return (
    <details className="border-t border-border/60 pt-3 text-sm">
      <summary className="cursor-pointer select-none text-xs text-muted-foreground">Sources · {shown.length}</summary>
      <ol className="mt-3 space-y-3">
        {shown.map(s => <li key={s.n} id={`source-${s.n}`} className="space-y-1">
          <p className="text-xs font-medium"><span className="mr-1.5 font-mono text-linked">{s.n}</span>
            {s.id?.startsWith('PDF:') ? <a className="underline-offset-2 hover:underline" target="_blank" rel="noreferrer" href={sourceUrl(s.id, s.sha256 ?? undefined)}>{s.label}</a> : s.label}
          </p>
          {s.quote && <p className="line-clamp-4 border-l-2 border-border pl-3 text-xs leading-5 text-muted-foreground">{s.quote}</p>}
        </li>)}
      </ol>
    </details>
  )
}

function RoutedResult({ result }: { result: ChatResult }) {
  if (result.intent === 'rca' && result.report) {
    return (
      <div className="space-y-2">
        <p className="text-sm leading-relaxed">{result.report.summary}</p>
      </div>
    )
  }
  if (result.intent === 'compliance' && result.narrative) {
    return <p className="text-sm leading-relaxed">{result.narrative.summary}</p>
  }
  if (result.intent === 'asset_lookup') {
    return <p className="text-sm leading-relaxed">{result.answer ?? 'Asset found.'}</p>
  }
  if (result.intent === 'overview') {
    return (
      <div className="space-y-3">
        <p className="text-sm leading-relaxed">{result.answer}</p>
        {result.assets && result.assets.length > 0 && (
          <ul className="divide-y divide-border/60 rounded-lg border border-border/60">
            {result.assets.map((a) => (
              <li
                key={a.unified_id}
                className="flex items-center justify-between gap-3 px-3 py-2 text-sm"
              >
                <span className="truncate">{a.asset_name || a.unified_id}</span>
                <span className="flex shrink-0 items-center gap-2">
                  {a.needs_review && <Badge variant="review">review</Badge>}
                  <span className="font-mono text-xs text-muted-foreground">
                    {a.unified_id}
                  </span>
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    )
  }
  return <p className="text-sm text-muted-foreground">No answer produced.</p>
}

function AssessmentDetails({ result }: { result: ChatResult }) {
  const [open, setOpen] = useState(false)
  const citations = normalizeCitations(result.citations)
  const contradictions = result.contradictions ?? []

  const searched = result.searched
  return (
    <div className="border-t border-border/60 pt-3">
      {searched && (
        <p className="mb-2 text-xs text-muted-foreground">
          Searched {searched.documents} document{searched.documents === 1 ? '' : 's'}
          {searched.record_systems.length > 0 ? ` and records from ${searched.record_systems.join(', ')}` : ' and no records'}
          {searched.resolved_assets.length > 0 && ` · asset ${searched.resolved_assets.join(', ')} resolved from the question`}
        </p>
      )}
      <button
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center justify-between text-sm font-medium"
      >
        Sources & contradictions
        <ChevronDown
          className={cn('size-4 text-muted-foreground transition-transform', open && 'rotate-180')}
        />
      </button>

      {open && (
        <div className="mt-4 space-y-5">
          {!!result.claims?.length && (
            <div className="space-y-3">
              <p className="text-xs font-medium text-muted-foreground">Evidence for each answer point</p>
              {result.claims.map((claim, index) => (
                <div key={index} className="space-y-1 text-sm">
                  <p>{claim.text}</p>
                  {claim.support.map((support, supportIndex) => (
                    <blockquote key={supportIndex} className="border-l-2 border-border pl-3 text-muted-foreground">
                      <p className="whitespace-pre-wrap">{support.kind === 'visual' ? `Original visual evidence · physical page ${support.physical_page}. The model reviewed the page; this is not a literal text quote.` : support.quote}</p>
                      {derivedLabel(citations.find(c => c.id === support.citation)) && <p className="text-xs">{derivedLabel(citations.find(c => c.id === support.citation))}</p>}
                      {support.citation.startsWith('PDF:') ? (
                        <a className="text-xs underline" target="_blank" rel="noreferrer" href={sourceUrl(support.citation, support.source_sha256 ?? citations.find(c => c.id === support.citation)?.source_sha256)}>{support.citation}</a>
                      ) : <span className="text-xs">{support.citation.includes('#') ? `Asset record field · ${support.citation}` : support.citation}</span>}
                    </blockquote>
                  ))}
                </div>
              ))}
            </div>
          )}
          {citations.length > 0 && (
            <div>
              <p className="mb-2 text-xs font-medium text-muted-foreground">
                Retrieved sources · {citations.length}
                {contradictions.length > 0 &&
                  ` · ${contradictions.length} contradiction${contradictions.length === 1 ? '' : 's'}`}
              </p>
              <div className="flex flex-wrap gap-2">
                {citations.map((c) => (
                  <Badge key={c.id} variant="linked" className="font-mono">
                    {c.id.startsWith("PDF:") ? <a target="_blank" rel="noreferrer" href={sourceUrl(c.id,c.source_sha256)}>{c.id}</a> : c.id}
                    {!c.id.startsWith("PDF:") && c.similarity != null && c.similarity > 0 && (
                      <span className="opacity-60">score {c.similarity.toFixed(3)}</span>
                    )}
                  </Badge>
                ))}
              </div>
            </div>
          )}

          {contradictions.length > 0 && (
            <div>
              <p className="mb-2 flex items-center gap-1.5 text-xs font-medium text-critical">
                <StatusDot tone="critical" />
                Contradicting / unresolved evidence
              </p>
              <ul className="space-y-1.5">
                {contradictions.map((c, i) => (
                  <li
                    key={i}
                    className="rounded-lg bg-critical-soft px-3 py-2 text-sm text-foreground/80"
                  >
                    {c}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function normalizeCitations(c: ChatResult['citations']): Citation[] {
  if (!c) return []
  return c.map((item) =>
    typeof item === 'string'
      ? { id: item, unified_id: null, system: '', similarity: 0 }
      : item,
  )
}

const DERIVED_LABELS = { ocr: 'Machine reading (OCR)', transcription: 'Machine transcription', table: 'Machine table reading' }

/** Derived evidence is labelled as derived (WP-09), for example "Machine transcription of page 2". */
function derivedLabel(citation?: Citation): string {
  if (citation?.auto_attached) return `Page image of physical page ${citation.physical_page}, attached because a retrieved passage came from a scanned or figure page`
  const kind = citation?.source_kind
  return kind && kind !== 'native' ? `${DERIVED_LABELS[kind]} of page ${citation.page}; check the page image` : ''
}

function sourceUrl(citation: string, hash?: string): string {
  const parts = citation.split(':')
  return `${apiUrl()}/api/documents/${encodeURIComponent(parts[1])}/file${hash ? `?sha256=${encodeURIComponent(hash)}` : ''}#page=${encodeURIComponent(parts[2].slice(1))}`
}
