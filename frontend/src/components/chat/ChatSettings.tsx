import { useState } from 'react'

export interface ChatSettings { temperature: number; max_tokens: number; thinking: boolean; detail: 'brief' | 'balanced' | 'detailed' }

const KEY = 'atlas.chatSettings'
const DEFAULTS: ChatSettings = { temperature: 0.3, max_tokens: 1500, thinking: false, detail: 'balanced' }

function load(): ChatSettings {
  try {
    return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(KEY) ?? '{}') }
  } catch {
    return DEFAULTS
  }
}

/** User chat settings, kept in this browser. The server validates every value. */
export function useChatSettings(): [ChatSettings, (next: ChatSettings) => void] {
  const [settings, setSettings] = useState(load)
  return [settings, next => { localStorage.setItem(KEY, JSON.stringify(next)); setSettings(next) }]
}

const LENGTHS = [['Short', 600], ['Medium', 1500], ['Long', 3000]] as const

export function ChatSettingsPanel({ value, onChange }: { value: ChatSettings; onChange: (next: ChatSettings) => void }) {
  const option = 'rounded-md border px-3 py-1.5 text-xs transition-colors'
  const on = 'border-primary bg-primary/10 text-foreground'
  const off = 'border-border text-muted-foreground hover:text-foreground'
  return (
    <div className="grid gap-5 sm:grid-cols-2">
      <fieldset className="space-y-2">
        <legend className="text-xs font-medium text-muted-foreground">Detail</legend>
        <div className="flex gap-2">
          {(['brief', 'balanced', 'detailed'] as const).map(d => (
            <button key={d} type="button" className={`${option} ${value.detail === d ? on : off}`} onClick={() => onChange({ ...value, detail: d })}>{d[0].toUpperCase() + d.slice(1)}</button>
          ))}
        </div>
      </fieldset>
      <fieldset className="space-y-2">
        <legend className="text-xs font-medium text-muted-foreground">Maximum length</legend>
        <div className="flex gap-2">
          {LENGTHS.map(([label, tokens]) => (
            <button key={label} type="button" className={`${option} ${value.max_tokens === tokens ? on : off}`} onClick={() => onChange({ ...value, max_tokens: tokens })}>{label}</button>
          ))}
        </div>
      </fieldset>
      <label className="space-y-2">
        <span className="flex justify-between text-xs font-medium text-muted-foreground">Creativity <span>{value.temperature <= 0.2 ? 'Precise' : value.temperature >= 0.7 ? 'Varied' : 'Balanced'}</span></span>
        <input type="range" min={0} max={1} step={0.1} value={value.temperature} onChange={e => onChange({ ...value, temperature: Number(e.target.value) })} className="w-full accent-primary" />
      </label>
      <label className="flex items-center gap-3 self-end text-sm">
        <input type="checkbox" checked={value.thinking} onChange={e => onChange({ ...value, thinking: e.target.checked })} className="size-4 accent-primary" />
        Show the model's thinking <span className="text-xs text-muted-foreground">(slower)</span>
      </label>
    </div>
  )
}
