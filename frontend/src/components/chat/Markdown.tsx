import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

export interface NumberedSource { n: number; id?: string; label: string; quote?: string; cited?: boolean; sha256?: string | null }

/** Chat answer Markdown: tables, lists and code blocks; [n] becomes a source chip. Raw HTML is never rendered. */
export function Markdown({ text, sources = [] }: { text: string; sources?: NumberedSource[] }) {
  const linked = text.replace(/\[(\d{1,3})\](?!\()/g, (_, n) => `[${n}](#source-${n})`)
  return (
    <div className="space-y-3 text-sm leading-7 text-foreground/90 [&_code]:font-mono [&_code]:text-[12px] [&_li]:my-1 [&_ol]:list-decimal [&_ol]:pl-5 [&_ul]:list-disc [&_ul]:pl-5 [&_h1]:text-base [&_h2]:text-base [&_h3]:text-sm [&_h1,&_h2,&_h3]:font-semibold [&_strong]:font-semibold">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ href, children }) => {
            const n = /^#source-(\d+)$/.exec(href ?? '')?.[1]
            if (n) {
              const source = sources.find(s => s.n === Number(n))
              return <a href={`#source-${n}`} title={source?.label} className="mx-0.5 inline-flex items-center rounded bg-linked-soft px-1.5 align-baseline font-mono text-[11px] font-medium text-linked no-underline">{n}</a>
            }
            // External links are shown as text, never followed: model output must not exfiltrate or redirect.
            return <span className="underline decoration-dotted" title={href}>{children}</span>
          },
          img: ({ alt }) => <span className="text-muted-foreground">[image: {alt || 'not shown'}]</span>,
          table: ({ children }) => <div className="overflow-x-auto"><table className="w-full border-collapse text-left text-[13px]">{children}</table></div>,
          th: ({ children }) => <th className="border-b border-border px-2 py-1.5 font-medium text-muted-foreground">{children}</th>,
          td: ({ children }) => <td className="border-b border-border/50 px-2 py-1.5 align-top">{children}</td>,
          pre: ({ children }) => <pre className="overflow-x-auto rounded-md border border-border/60 bg-background/60 p-3 leading-6">{children}</pre>,
        }}
      >
        {linked}
      </ReactMarkdown>
    </div>
  )
}
