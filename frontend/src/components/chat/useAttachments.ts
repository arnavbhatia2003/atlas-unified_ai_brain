import { useState } from 'react'

import { api, startDocumentUpload, streamRun } from '@/lib/api'

export interface Attachment { name: string; status: 'uploading' | 'reading' | 'ready' | 'failed'; detail?: string }

const ACCEPTED = /\.(pdf|png|jpe?g)$/i

/** Upload files from the chat through the normal ingestion run, then report the new document IDs. */
export function useAttachments(onReady: (documentIds: number[]) => void) {
  const [items, setItems] = useState<Attachment[]>([])
  const busy = items.some(i => i.status === 'uploading' || i.status === 'reading')

  async function add(files: File[]) {
    const rejected = files.filter(f => !ACCEPTED.test(f.name))
    const accepted = files.filter(f => ACCEPTED.test(f.name)).slice(0, 8)
    const set = (status: Attachment['status'], detail?: string) =>
      setItems(current => [...current.filter(i => !accepted.some(f => f.name === i.name)), ...accepted.map(f => ({ name: f.name, status, detail }))])
    setItems(current => [...current, ...rejected.map(f => ({ name: f.name, status: 'failed' as const, detail: 'Only PDF, PNG and JPEG files can be attached' }))])
    if (!accepted.length) return
    set('uploading')
    try {
      const before = new Set((await api.documents()).map(d => d.id))
      const job = await startDocumentUpload(accepted)
      if (!job.job_id) throw new Error(job.error ?? 'The upload did not start')
      set('reading', 'Reading the document')
      let failed = ''
      for await (const ev of streamRun(job.job_id)) {
        if (ev.step === 'progress' || ev.step === 'document') set('reading', 'Reading the document')
        if (ev.step === '_end' && ev.status !== 'done') failed = 'The document could not be processed'
      }
      if (failed) throw new Error(failed)
      const named = (await api.documents()).filter(d => accepted.some(f => f.name === d.filename))
      // A file uploaded before is reused, so fall back to the newest document with the same name.
      const fresh = named.filter(d => !before.has(d.id)).map(d => d.id)
      const added = fresh.length ? fresh : accepted.map(f => Math.max(...named.filter(d => d.filename === f.name).map(d => d.id))).filter(Number.isFinite)
      set('ready')
      if (added.length) onReady(added)
    } catch (e) {
      set('failed', e instanceof Error ? e.message : 'Upload failed')
    }
  }

  return { items, busy, add, clear: () => setItems(current => current.filter(i => i.status !== 'ready' && i.status !== 'failed')) }
}
