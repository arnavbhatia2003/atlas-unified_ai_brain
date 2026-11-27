import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'

import { LIVE_RUN, api, startAnswerRun, streamRun } from './api'
import type { WorkflowEvent } from './types'

/** An RCA or compliance run named in the URL (?run=). It reattaches after navigation or refresh;
 *  leaving the page only detaches the viewer. */
export function useAnswerRun(kind: 'rca' | 'compliance') {
  const [params, setParams] = useSearchParams()
  const runId = params.get('run')
  const [events, setEvents] = useState<WorkflowEvent[]>([])
  const [ended, setEnded] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (runId) return
    const controller = new AbortController()
    api.runs({ kind }, controller.signal)
      .then(({ runs }) => { const live = runs.find(r => LIVE_RUN.includes(r.status)); if (live) setParams({ run: live.id }, { replace: true }) })
      .catch(() => undefined)
    return () => controller.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    if (!runId) return
    const controller = new AbortController()
    setEvents([])
    setEnded(null)
    setError(null)
    ;(async () => {
      try {
        for await (const ev of streamRun(runId, controller.signal)) {
          if (ev.step === 'heartbeat') continue
          if (ev.step === '_end') { setEnded(String(ev.status)); break }
          setEvents(prev => [...prev, ev])
        }
      } catch (e) {
        if (!controller.signal.aborted) { setError(e instanceof Error ? e.message : 'Lost the run status connection'); setEnded('unknown') }
      }
    })()
    return () => controller.abort()
  }, [runId])

  async function start(body: unknown) {
    setError(null)
    try {
      const started = await startAnswerRun(`/api/${kind}`, body)
      setParams({ run: started.runId })
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Request failed')
    }
  }

  async function stop() {
    if (runId) await api.runControl(runId, 'cancel').catch(e => setError(e instanceof Error ? e.message : 'Could not stop the run'))
  }

  const failure = events.find(e => e.step === 'error')?.message ?? (ended === 'cancelled' ? 'Stopped. The run was cancelled.' : null)
  return { runId, events, streaming: !!runId && ended === null, error: error ?? failure, start, stop,
           result: events.findLast(e => e.step === 'complete')?.result, status: events.findLast(e => e.message)?.message ?? '' }
}
