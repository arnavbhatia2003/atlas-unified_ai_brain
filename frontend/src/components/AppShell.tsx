import { useEffect, useState } from 'react'
import { Link, NavLink } from 'react-router-dom'
import {
  Boxes,
  ClipboardCheck,
  Home,
  LogOut,
  MessageSquareText,
  PanelLeft,
  Plug,
  Share2,
  SquareStack,
  type LucideIcon,
} from 'lucide-react'

import { api, LIVE_RUN, type ModelPreflight, type RunSummary } from '@/lib/api'
import { cn } from '@/lib/utils'

const KIND_LABEL: Record<string, string> = {
  chat_turn: 'Answer', rca: 'RCA', compliance: 'Compliance', document_ingest: 'Upload', document_reprocess: 'Reprocess',
  asset_extraction: 'Assets',
}

function runLink(run: RunSummary): string {
  if (run.kind === 'chat_turn') return run.conversation_id ? `/ask?conversation=${run.conversation_id}` : '/ask'
  if (run.kind === 'rca' || run.kind === 'compliance') return `/workflows/${run.kind}?run=${run.id}`
  return `/workflows/documents?run=${run.id}`
}

/** Preflight warnings: models missing from provider lists, retired models and rejected credentials. */
function modelWarnings(models: ModelPreflight | undefined): string[] {
  if (!models || models.ok) return []
  return [
    ...(models.missing ?? []).map(m => `${m.model} missing from the ${m.provider} list (${m.role})`),
    ...(models.retired ?? []).map(m => `${m.model} retired (HTTP ${m.status})`),
    ...Object.entries(models.credential_rejected ?? {}).map(([p, s]) => `${p} credential rejected (HTTP ${s})`),
    ...Object.entries(models.unchecked ?? {}).map(([p, e]) => `${p} model list unavailable (${e})`),
  ]
}

/** Active runs by kind, with status and wait reason; each opens its page. Runs continue without this view. */
function Activity({ collapsed }: { collapsed: boolean }) {
  const [runs, setRuns] = useState<RunSummary[] | null>(null)
  const [warnings, setWarnings] = useState<string[]>([])
  useEffect(() => {
    const controller = new AbortController()
    const refresh = () => api.runs({}, controller.signal).then(r => setRuns(r.runs.filter(run => LIVE_RUN.includes(run.status)))).catch(() => setRuns(null))
    const check = () => api.health(controller.signal).then(h => setWarnings(modelWarnings(h.checks.models))).catch(() => setWarnings([]))
    refresh()
    check()
    const timer = setInterval(refresh, 5000)
    const healthTimer = setInterval(check, 60000)
    return () => { clearInterval(timer); clearInterval(healthTimer); controller.abort() }
  }, [])
  if (collapsed) return runs?.length || warnings.length ? <p className="text-center text-xs text-primary" title="Active runs and model warnings">{(runs?.length ?? 0) + warnings.length}</p> : null
  return (
    <section aria-label="Active runs" className="px-3 text-xs">
      <p className="pb-1 text-[10px] font-medium uppercase tracking-[0.24em] text-muted-foreground">Activity</p>
      {warnings.length > 0 && (
        <ul aria-label="Model warnings" className="mb-1 space-y-1 text-destructive">
          {warnings.map(w => <li key={w}>{w}</li>)}
        </ul>
      )}
      {runs === null ? <p className="text-muted-foreground">Run status unavailable</p> : runs.length === 0 ? <p className="text-muted-foreground">No active runs</p> : (
        <ul className="space-y-1">
          {runs.slice(0, 6).map(run => (
            <li key={run.id}>
              <Link to={runLink(run)} className="block hover:text-primary">
                <span className="font-medium">{KIND_LABEL[run.kind] ?? run.kind}</span> · {run.status}
                {run.wait_reason && run.status === 'waiting' ? ` · ${run.wait_reason}` : ''}
                {run.resume_at && run.status === 'waiting' ? ` until ${new Date(run.resume_at * 1000).toLocaleTimeString()}` : ''}
                <span className="block truncate text-muted-foreground">{run.label}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

interface NavItem {
  to: string
  label: string
  short: string
  icon: LucideIcon
}

const PRIMARY: NavItem[] = [
  { to: '/home', label: 'Home', short: 'Home', icon: Home },
  { to: '/graph', label: 'Knowledge graph', short: 'Graph', icon: Share2 },
  { to: '/ask', label: 'Ask Copilot', short: 'Ask', icon: MessageSquareText },
  { to: '/workflows', label: 'Workflows', short: 'Work', icon: SquareStack },
]

const SECONDARY: NavItem[] = [
  { to: '/connectors', label: 'Connectors', short: 'Sources', icon: Plug },
  { to: '/assets', label: 'Assets', short: 'Assets', icon: Boxes },
  { to: '/review', label: 'Review queue', short: 'Review', icon: ClipboardCheck },
]

function Brand() {
  return (
    <div className="flex select-none items-center gap-2.5">
      <span
        aria-hidden
        className="flex size-6 shrink-0 items-center justify-center bg-primary font-display text-xs leading-none text-primary-foreground"
      >
        A
      </span>
      <span className="leading-none">
        <span className="block font-display text-base uppercase tracking-tight">
          Atlas
        </span>
        <span className="mt-1 block text-[9px] uppercase tracking-[0.24em] text-muted-foreground">
          Asset Intelligence
        </span>
      </span>
    </div>
  )
}

function SideNavLink({ item, collapsed }: { item: NavItem; collapsed: boolean }) {
  const Icon = item.icon
  return (
    <NavLink
      to={item.to}
      title={collapsed ? item.label : undefined}
      className={({ isActive }) =>
        cn(
          'group relative flex items-center text-xs font-medium uppercase tracking-[0.14em] transition-colors',
          collapsed ? 'justify-center px-0 py-2.5' : 'gap-3 px-3 py-2.5',
          isActive
            ? 'bg-secondary text-foreground'
            : 'text-muted-foreground hover:bg-secondary hover:text-foreground',
        )
      }
    >
      {({ isActive }) => (
        <>
          <span
            className={cn(
              'absolute left-0 top-1/2 h-5 w-1 -translate-y-1/2 bg-primary transition-opacity',
              isActive ? 'opacity-100' : 'opacity-0',
            )}
            aria-hidden
          />
          <Icon
            className={cn('size-4.5 shrink-0', isActive && 'text-primary')}
            aria-hidden
          />
          {!collapsed && item.label}
        </>
      )}
    </NavLink>
  )
}

function BottomTab({ item }: { item: NavItem }) {
  const Icon = item.icon
  return (
    <NavLink
      to={item.to}
      className={({ isActive }) =>
        cn(
          'flex flex-1 flex-col items-center justify-center gap-1 py-1.5 text-[10px] font-medium uppercase tracking-wider transition-colors',
          isActive ? 'text-primary' : 'text-muted-foreground',
        )
      }
    >
      <Icon className="size-5" aria-hidden />
      {item.short}
    </NavLink>
  )
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const [collapsed, setCollapsed] = useState<boolean>(() => {
    if (typeof window === 'undefined') return false
    return localStorage.getItem('atlas.sidebar.collapsed') === '1'
  })
  useEffect(() => {
    localStorage.setItem('atlas.sidebar.collapsed', collapsed ? '1' : '0')
  }, [collapsed])

  return (
    <div
      className="min-h-svh"
      style={{ ['--sidebar-w' as string]: collapsed ? '4.5rem' : '16rem' }}
    >
      {/* Desktop sidebar — a solid instrument panel, collapsible to a rail */}
      <aside
        className={cn(
          'fixed inset-y-0 left-0 z-30 hidden flex-col gap-6 border-r border-border bg-card py-5 transition-[width,padding] duration-200 ease-out md:flex',
          collapsed ? 'w-[4.5rem] px-2' : 'w-64 px-4',
        )}
      >
        <div
          className={cn(
            'flex items-center',
            collapsed ? 'justify-center' : 'justify-between px-2',
          )}
        >
          {!collapsed && <Brand />}
          <button
            onClick={() => setCollapsed((c) => !c)}
            title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            className="flex size-8 shrink-0 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
          >
            <PanelLeft className="size-4.5" />
          </button>
        </div>
        <nav className="flex flex-col gap-1">
          {PRIMARY.map((item) => (
            <SideNavLink key={item.to} item={item} collapsed={collapsed} />
          ))}
        </nav>
        <div className="flex flex-col gap-1">
          {!collapsed && (
            <p className="px-3 pb-1 text-[10px] font-medium uppercase tracking-[0.24em] text-muted-foreground">
              Records
            </p>
          )}
          {SECONDARY.map((item) => (
            <SideNavLink key={item.to} item={item} collapsed={collapsed} />
          ))}
        </div>

        <Activity collapsed={collapsed} />

        {/* Back to the public landing page */}
        <div className="mt-auto flex flex-col gap-1">
          <Link
            to="/"
            title={collapsed ? 'Exit to landing page' : undefined}
            className={cn(
              'group flex items-center text-xs font-medium uppercase tracking-[0.14em] text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground',
              collapsed ? 'justify-center px-0 py-2.5' : 'gap-3 px-3 py-2.5',
            )}
          >
            <LogOut className="size-4.5 shrink-0" aria-hidden />
            {!collapsed && 'Exit to landing'}
          </Link>
        </div>
      </aside>

      {/* Mobile top bar */}
      <header className="sticky top-0 z-30 flex items-center border-b border-border bg-background px-4 py-3 md:hidden">
        <Brand />
        <details className="ml-auto">
          <summary className="cursor-pointer text-xs uppercase">Activity</summary>
          <div className="absolute right-2 mt-2 w-64 border border-border bg-card py-2"><Activity collapsed={false} /></div>
        </details>
      </header>

      {/* Main content — margin follows the sidebar width via the CSS var */}
      <main className="px-4 pb-24 pt-6 transition-[margin] duration-200 ease-out md:ml-[var(--sidebar-w)] md:px-8 md:pb-10 lg:px-12">
        <div className="mx-auto w-full max-w-6xl">{children}</div>
      </main>

      {/* Mobile bottom tab bar */}
      <nav className="fixed inset-x-0 bottom-0 z-30 flex items-stretch gap-1 border-t border-border bg-background px-2 py-1.5 md:hidden">
        {PRIMARY.map((item) => (
          <BottomTab key={item.to} item={item} />
        ))}
      </nav>
    </div>
  )
}
