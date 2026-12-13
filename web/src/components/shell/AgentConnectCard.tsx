import { useCallback, useEffect, useRef, useState } from 'react'
import { Bot, Check, Copy, RotateCcw } from 'lucide-react'
import { api } from '@/lib/api'
import { copyText } from '@/lib/clipboard'
import type { AgentConfig } from '@/types'
import { Badge, Button, Card, cn } from '@/components/ui'

type ClientTab = 'claude' | 'codex' | 'mcp'

const TABS: Array<{ id: ClientTab; label: string }> = [
  { id: 'claude', label: 'Claude Code' },
  { id: 'codex', label: 'Codex CLI' },
  { id: 'mcp', label: 'Antigravity / Cursor' },
]

/** A copyable snippet with a 1-click Copy button and short "Copied" feedback. */
export function CopyBlock({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState<'ok' | 'fail' | null>(null)
  const timer = useRef<number | undefined>(undefined)
  useEffect(() => () => window.clearTimeout(timer.current), [])
  const copy = async () => {
    const ok = await copyText(text)
    setCopied(ok ? 'ok' : 'fail')
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => setCopied(null), 1600)
  }
  return (
    <div className="relative group/copy">
      <pre
        aria-label={label}
        className="font-mono text-[11px] leading-relaxed whitespace-pre-wrap break-all rounded-lg bg-[var(--bg)] border border-[var(--border)] text-[var(--fg)] px-3 py-2.5 pr-24 max-h-64 overflow-auto"
      >
        {text}
      </pre>
      <Button
        size="xs"
        variant={copied === 'ok' ? 'primary' : 'secondary'}
        className="absolute top-1.5 right-1.5"
        onClick={() => void copy()}
        title={`Copy ${label}`}
        aria-label={`Copy ${label}`}
      >
        {copied === 'ok' ? <Check className="w-3 h-3" /> : <Copy className="w-3 h-3" />}
        {copied === 'ok' ? 'Copied' : copied === 'fail' ? 'Select & copy' : 'Copy'}
      </Button>
    </div>
  )
}

/**
 * Settings → Agents & MCP: connect any MCP client (Claude Code, Codex CLI, Antigravity, Cursor, Gemini CLI, …) to the
 * tts-takes server once, for every project. Snippets come from GET /api/agents/config (real paths on this machine).
 */
export function AgentConnectCard() {
  const [config, setConfig] = useState<AgentConfig | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [tab, setTab] = useState<ClientTab>('claude')

  const load = useCallback(async () => {
    setLoading(true)
    try {
      setConfig(await api.agentConfig())
      setError('')
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const s = config?.snippets

  return (
    <Card id="agents-mcp-card" className="p-5 space-y-4 scroll-mt-6">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <Bot className="w-4 h-4 text-[var(--accent)]" />
          <h2 className="text-sm font-semibold text-[var(--fg)]">Agents &amp; MCP</h2>
          {config && config.projects_count > 0 && (
            <Badge>
              {config.projects_count} project{config.projects_count === 1 ? '' : 's'}
            </Badge>
          )}
        </div>
        <Button size="xs" variant="secondary" disabled={loading} onClick={() => void load()}>
          Refresh
        </Button>
      </div>

      <p className="text-xs text-[var(--fg-muted)] leading-relaxed">
        Connect once; works across all projects in Studio. Agents read your listening notes &amp; notebooks, slice audio,
        and propose forks — you always decide.
      </p>

      {error && !config && (
        <div className="flex items-center gap-2 text-xs text-[var(--danger)] bg-[var(--danger-soft)] px-3 py-2 rounded-lg">
          <span className="flex-1 min-w-0 break-words">Couldn’t load the agent setup: {error}</span>
          <Button size="xs" variant="ghost" className="text-[var(--danger)]" onClick={() => void load()}>
            <RotateCcw className="w-3 h-3" /> Retry
          </Button>
        </div>
      )}

      {loading && !config && !error && (
        <div className="space-y-2" aria-busy="true">
          <div className="tt-shimmer h-7 rounded-lg w-72" />
          <div className="tt-shimmer h-12 rounded-lg" />
        </div>
      )}

      {config && s && (
        <div className="space-y-3">
          <div role="tablist" aria-label="Agent client" className="inline-flex flex-wrap gap-0.5 p-0.5 rounded-lg bg-[var(--bg-subtle)]">
            {TABS.map((t) => (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={tab === t.id}
                onClick={() => setTab(t.id)}
                className={cn(
                  'h-6.5 px-2.5 rounded-md text-[11px] font-medium cursor-pointer transition-colors',
                  tab === t.id
                    ? 'bg-[var(--bg-elevated)] text-[var(--fg)] shadow-xs'
                    : 'text-[var(--fg-muted)] hover:text-[var(--fg)]',
                )}
              >
                {t.label}
              </button>
            ))}
          </div>

          <div role="tabpanel" className="space-y-2">
            {tab === 'claude' && (
              <>
                <p className="text-[11px] text-[var(--fg-muted)]">Run once in a terminal (user scope: every folder):</p>
                <CopyBlock label="Claude Code command" text={s.claude_code_cli} />
              </>
            )}
            {tab === 'codex' && (
              <>
                <p className="text-[11px] text-[var(--fg-muted)]">Run once in a terminal:</p>
                <CopyBlock label="Codex CLI command" text={s.codex_cli} />
                <p className="text-[11px] text-[var(--fg-muted)] pt-1">
                  Or add to <code className="font-mono">~/.codex/config.toml</code>:
                </p>
                <CopyBlock label="Codex config.toml entry" text={s.codex_toml} />
              </>
            )}
            {tab === 'mcp' && (
              <>
                <p className="text-[11px] text-[var(--fg-muted)] leading-relaxed">
                  Add to the client’s MCP servers config — Cursor: <code className="font-mono">~/.cursor/mcp.json</code>;
                  Antigravity: MCP servers → raw config. The same JSON works for Gemini CLI (
                  <code className="font-mono">~/.gemini/settings.json</code>) and any other MCP client.
                </p>
                <CopyBlock label="MCP JSON config" text={s.mcp_json} />
              </>
            )}
          </div>

          {config.tools.length > 0 && (
            <details className="group/tools text-xs">
              <summary className="cursor-pointer select-none text-[11px] text-[var(--fg-muted)] hover:text-[var(--fg)]">
                {config.tools.length} tools the agent gets
              </summary>
              <ul className="mt-2 grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-1">
                {config.tools.map((t) => (
                  <li key={t.name} className="min-w-0 text-[11px] leading-snug">
                    <code className="font-mono text-[var(--fg)]">{t.name}</code>
                    {t.summary && <span className="text-[var(--fg-muted)]"> — {t.summary}</span>}
                  </li>
                ))}
              </ul>
            </details>
          )}
          {error && <p className="text-[11px] text-[var(--danger)]">Refresh failed: {error}</p>}
        </div>
      )}
    </Card>
  )
}
