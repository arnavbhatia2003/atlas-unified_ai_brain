import { useState } from 'react'
import { Loader2, RefreshCw } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { apiUrl, streamWorkflow } from '@/lib/api'
import type { WorkflowEvent } from '@/lib/types'

const PENDING = /graph has not been published/i

/** Explains a failed load. A stale graph gets a rebuild button instead of "is the backend running?". */
export function LoadError({ error, what, onRetry }: { error: string; what: string; onRetry: () => void }) {
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)

  async function rebuild() {
    setBusy(true)
    setFailure(null)
    try {
      for await (const ev of streamWorkflow('/api/ingest', { systems: {} }) as AsyncGenerator<WorkflowEvent>) {
        if (ev.step === 'error') throw new Error(ev.message ?? 'Graph rebuild failed')
      }
      onRetry()
    } catch (e) {
      setFailure(e instanceof Error ? e.message : 'Graph rebuild failed')
    } finally {
      setBusy(false)
    }
  }

  const message = /failed to fetch|networkerror|load failed/i.test(error)
    ? `Couldn't reach the backend at ${apiUrl()} to load ${what}. Start it there, or change the backend address in the sidebar, then retry.`
    : PENDING.test(error)
      ? 'Source records changed after the graph was last built, for example after an interrupted asset extraction. Rebuild the graph to use it again.'
      : `Couldn't load ${what}: ${error}`
  return (
    <div className="flex flex-col items-center gap-3 px-5 text-center text-sm">
      <p className="max-w-md text-critical">{message}</p>
      {failure && <p className="max-w-md text-critical">{failure}</p>}
      {PENDING.test(error) ? (
        <Button size="sm" onClick={rebuild} disabled={busy}>
          {busy ? <Loader2 className="animate-spin" /> : <RefreshCw />}
          {busy ? 'Rebuilding…' : 'Rebuild graph'}
        </Button>
      ) : (
        <Button size="sm" variant="outline" onClick={onRetry}>Retry</Button>
      )}
    </div>
  )
}
