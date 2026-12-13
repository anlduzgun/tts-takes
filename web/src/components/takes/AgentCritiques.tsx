import { useEffect, useState } from 'react'
import { Bot, Loader2, Play, WandSparkles, X } from 'lucide-react'
import type { ActiveTrack, AgentCritique, CritiqueStatus, CritiqueTarget } from '@/types'
import { api } from '@/lib/api'
import { audioEngine } from '@/lib/audioEngine'
import { toast } from '@/lib/toast'
import {
  critiqueFix,
  critiqueRange,
  describeFix,
  formatAgentLabel,
  formatRange,
  openCritiques,
  type CritiqueFix,
} from '@/lib/agentBrief'

export interface AgentCritiquesProps {
  projectId: string
  /** The take the critiques sit on (notebook output or script take; pass `created` for script takes). */
  target: CritiqueTarget
  critiques?: AgentCritique[] | null
  /** The take's track: time-range pills loop that range on it. */
  track: ActiveTrack
  /** Blind listening: render nothing. */
  blind?: boolean
  /** Start a new take with the agent's suggestions (fork / variant). Resolve once the job is queued; throw on failure. */
  onTryFix: (critique: AgentCritique, fix: CritiqueFix) => Promise<void>
  /** A status change was saved: the take's full critique list as stored now. */
  onChanged?: (critiques: AgentCritique[]) => void
}

const errMsg = (e: unknown) => (e instanceof Error ? e.message : String(e))

/**
 * Open agent critiques on a take, under its notes: who, where (a loopable time range), what, and two choices —
 * Try fix (a new take with the suggestions; the original stays) or dismiss. The agent proposes, the human decides.
 */
export function AgentCritiques({ projectId, target, critiques, track, blind, onTryFix, onChanged }: AgentCritiquesProps) {
  const [gone, setGone] = useState<ReadonlySet<string>>(() => new Set())
  const [busy, setBusy] = useState<string | null>(null)
  // Once the stored list no longer has an optimistically hidden critique open, forget it (it may be re-opened later).
  useEffect(() => {
    setGone((prev) => {
      if (!prev.size) return prev
      const stillOpen = new Set(openCritiques(critiques).map((c) => c.id))
      const next = new Set([...prev].filter((id) => stillOpen.has(id)))
      return next.size === prev.size ? prev : next
    })
  }, [critiques])
  const open = openCritiques(critiques).filter((c) => !gone.has(c.id))
  if (blind || track.blind || open.length === 0) return null

  const hide = (id: string, on: boolean) =>
    setGone((prev) => {
      const next = new Set(prev)
      if (on) next.add(id)
      else next.delete(id)
      return next
    })

  const setStatus = async (c: AgentCritique, status: CritiqueStatus) => {
    const res = await api.updateCritiqueStatus(projectId, target, c.id, status)
    onChanged?.(res.critiques)
  }

  const tryFix = async (c: AgentCritique) => {
    if (busy) return
    setBusy(c.id)
    try {
      await onTryFix(c, critiqueFix(c))
    } catch (e) {
      toast.error(`Couldn’t start the fix: ${errMsg(e)}`)
      setBusy(null)
      return
    }
    hide(c.id, true)
    try {
      await setStatus(c, 'applied')
    } catch (e) {
      hide(c.id, false)
      toast.error(`The fix is generating, but the critique couldn’t be marked applied: ${errMsg(e)}`)
    } finally {
      setBusy(null)
    }
  }

  const dismiss = async (c: AgentCritique) => {
    hide(c.id, true)
    try {
      await setStatus(c, 'dismissed')
    } catch (e) {
      hide(c.id, false)
      toast.error(`Couldn’t dismiss the critique: ${errMsg(e)}`)
    }
  }

  return (
    <div className="mt-1 space-y-1" aria-label="Agent suggestions">
      {open.map((c) => {
        const who = formatAgentLabel(c.by)
        const range = critiqueRange(c)
        const fix = critiqueFix(c)
        const fixText = describeFix(fix)
        const working = busy === c.id
        return (
          <div key={c.id} className="group/crit flex items-start gap-1.5 text-[11px] leading-4">
            <span
              title={`Suggestion from ${who} (agent)${c.created ? ` · ${c.created.replace('T', ' ')}` : ''}`}
              className="shrink-0 mt-0.5 inline-flex items-center gap-0.5 px-1 rounded text-[10px] font-medium leading-4 bg-[var(--accent-soft)] text-[var(--accent)]"
            >
              <Bot size={10} aria-hidden /> {who}
            </span>
            {range && (
              <button
                type="button"
                onClick={() => audioEngine.selectRange(track, range[0], range[1])}
                title="Play this range on repeat"
                className="shrink-0 mt-0.5 inline-flex items-center gap-0.5 px-1 rounded font-mono text-[10px] leading-4 bg-[var(--bg-subtle)] text-[var(--fg-muted)] hover:text-[var(--accent)] cursor-pointer"
              >
                <Play size={9} aria-hidden /> {formatRange(range[0], range[1])}
              </button>
            )}
            <span className="min-w-0 flex-1 max-w-2xl py-0.5 text-[var(--fg-muted)] whitespace-pre-wrap [overflow-wrap:anywhere]">
              {c.summary}
            </span>
            {fixText && (
              <button
                type="button"
                disabled={Boolean(busy)}
                onClick={() => void tryFix(c)}
                title={`Try fix · generate a new take with ${fixText}. The original stays; you decide which to keep.`}
                className="shrink-0 inline-flex items-center gap-1 h-5 px-1.5 rounded text-[10px] font-medium text-[var(--accent)] hover:bg-[var(--accent-soft)] cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
              >
                {working ? <Loader2 size={10} className="animate-spin" /> : <WandSparkles size={10} />}
                Try fix
              </button>
            )}
            <button
              type="button"
              disabled={working}
              onClick={() => void dismiss(c)}
              title="Dismiss this suggestion (kept in the take’s history)"
              aria-label={`Dismiss suggestion from ${who}`}
              className="shrink-0 inline-flex items-center justify-center w-5 h-5 rounded text-[var(--fg-faint)] hover:text-[var(--fg)] hover:bg-[var(--bg-hover)] cursor-pointer disabled:opacity-45"
            >
              <X size={11} />
            </button>
          </div>
        )
      })}
    </div>
  )
}
