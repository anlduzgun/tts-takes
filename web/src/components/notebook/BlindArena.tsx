import { useMemo, useState, type ReactNode } from 'react'
import { Eye, EyeOff, Plus, Shuffle, Trash2, Trophy, X } from 'lucide-react'
import type { ActiveTrack, CompareItem, NotebookCell } from '@/types'
import { audioEngine } from '@/lib/audioEngine'
import { Button, cn } from '@/components/ui'
import { TakeLaneRow } from '@/components/takes/TakeLaneRow'

export interface BlindArenaProps {
  cell: NotebookCell
  index: number
  /** Persist a cell patch (title/blind/items/votes). */
  onPatch: (patch: Partial<NotebookCell>) => void
  onTitleDraft: (title: string) => void
  onTitleCommit: () => void
  onPinTake: () => void
  onDelete: () => void
  /** Header controls shared with other cells (move up/down…). */
  headerExtra?: ReactNode
}

function hash(str: string): number {
  let h = 2166136261
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i)
    h = Math.imul(h, 16777619)
  }
  return h >>> 0
}

/** Stable shuffle: same seed + same ids → same order. */
function seededShuffle<T>(items: T[], getId: (t: T) => string, seed: number): T[] {
  return [...items].sort((a, b) => hash(`${seed}:${getId(a)}`) - hash(`${seed}:${getId(b)}`))
}

function winnerOf(votes: Record<string, number> | undefined): string | null {
  let best: string | null = null
  let bestN = 0
  for (const [k, n] of Object.entries(votes || {})) {
    if (n > bestN) {
      best = k
      bestN = n
    }
  }
  return best
}

/**
 * Blind A/B arena: display order shuffled per mount, identities/metrics hidden
 * until Reveal, a single winner (votes = {winnerId: 1}), then a comparison summary.
 */
export function BlindArena({ cell, index, onPatch, onTitleDraft, onTitleCommit, onPinTake, onDelete, headerExtra }: BlindArenaProps) {
  const items: CompareItem[] = cell.items || []
  const blind = Boolean(cell.blind)
  const [seed, setSeed] = useState(() => Math.floor(Math.random() * 1e9))
  const [revealed, setRevealed] = useState(false)
  const order = useMemo(() => seededShuffle(items, (i) => i.id, seed), [items, seed])
  const winner = winnerOf(cell.votes)
  const hidden = blind && !revealed

  const resetCandidate = () => {
    if (audioEngine.getSnapshot().track?.id.startsWith(`arena:${cell.id}:`)) audioEngine.reset()
  }

  const pickWinner = (id: string) => {
    resetCandidate()
    onPatch({ votes: { [id]: 1 } })
    setRevealed(true)
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Trophy className="w-3.5 h-3.5 text-[var(--accent)]" />
        <span className="font-mono text-[11px] text-[var(--fg-faint)]">Arena [{index + 1}]</span>
        <input
          value={cell.title || ''}
          onChange={(e) => onTitleDraft(e.target.value)}
          onBlur={onTitleCommit}
          className="bg-transparent text-[13px] font-semibold text-[var(--fg)] focus:outline-none min-w-0 flex-1"
        />
        <div className="flex items-center gap-1">
          <Button
            size="xs"
            variant={blind ? 'secondary' : 'ghost'}
            onClick={() => {
              resetCandidate()
              onPatch({ blind: !blind })
              setRevealed(false)
            }}
            title="Blind mode hides engine, duration, loudness and labels until you reveal"
          >
            {blind ? <EyeOff className="w-3 h-3" /> : <Eye className="w-3 h-3" />}
            {blind ? 'Blind' : 'Open'}
          </Button>
          {hidden && items.length > 1 && (
            <Button size="xs" variant="ghost" onClick={() => { resetCandidate(); setRevealed(true) }}>
              Reveal
            </Button>
          )}
          {items.length > 1 && (
            <Button
              size="xs"
              variant="ghost"
              onClick={() => {
                resetCandidate()
                setSeed(Math.floor(Math.random() * 1e9))
                setRevealed(false)
              }}
              title="Reshuffle and hide again"
            >
              <Shuffle className="w-3 h-3" /> New round
            </Button>
          )}
          <Button size="xs" variant="ghost" onClick={onPinTake} title="Choose a take from this notebook to include in the listening test">
            <Plus className="w-3 h-3" /> Pin take
          </Button>
          {headerExtra}
          <Button size="xs" variant="ghost" onClick={onDelete} title="Delete cell">
            <Trash2 className="w-3 h-3 text-[var(--danger)]" />
          </Button>
        </div>
      </div>

      {items.length === 0 ? (
        <div className="text-center py-6 text-xs text-[var(--fg-muted)]">
          Pin 2–4 takes from your synthesis cells, listen level-matched, and pick a winner before seeing which model made it.
        </div>
      ) : (
        <div className="space-y-0.5">
          {order.map((item, i) => {
            const letter = String.fromCharCode(65 + i)
            const track: ActiveTrack = {
              id: `arena:${cell.id}:${item.id}`,
              blind: hidden,
              title: hidden ? `Candidate ${letter}` : item.label,
              subtitle: hidden ? 'Blind candidate' : item.engine,
              engine: hidden ? undefined : item.engine,
              providerType: hidden ? undefined : item.provider_type,
              url: item.url,
              dur: item.dur,
              lufs: item.lufs,
              peakDb: item.peak_db,
              outline: item.outline,
            }
            const isWinner = winner === item.id
            return (
              <TakeLaneRow
                key={item.id}
                index={i + 1}
                track={track}
                label={hidden ? `Candidate ${letter}` : `${letter} · ${item.label}`}
                engine={item.engine}
                providerType={item.provider_type}
                dur={item.dur}
                lufs={item.lufs}
                pitchHz={item.pitch_hz}
                blind={hidden}
                picked={isWinner && !hidden}
                actionsWidth={120}
                labelExtra={
                  isWinner && !hidden ? (
                    <span className="inline-flex items-center gap-1 px-1.5 rounded bg-[var(--local-soft)] text-[var(--local)] text-[10px] font-medium leading-[16px]">
                      <Trophy className="w-2.5 h-2.5" /> winner
                    </span>
                  ) : undefined
                }
                actions={[
                  {
                    key: 'win',
                    label: isWinner ? 'Your pick' : 'Pick as winner',
                    icon: <Trophy className="w-3.5 h-3.5" />,
                    active: isWinner,
                    tone: 'local',
                    onClick: () => pickWinner(item.id),
                  },
                  {
                    key: 'rm',
                    label: 'Remove from arena',
                    icon: <X className="w-3.5 h-3.5" />,
                    tone: 'danger',
                    onClick: () => {
                      const next: Partial<NotebookCell> = { items: items.filter((x) => x.id !== item.id) }
                      if (cell.votes && item.id in cell.votes) {
                        const v = { ...cell.votes }
                        delete v[item.id]
                        next.votes = v
                      }
                      onPatch(next)
                    },
                  },
                ]}
              />
            )
          })}
        </div>
      )}

      {/* Pick-a-winner strip (always visible so it works without hover) */}
      {items.length > 1 && hidden && (
        <div className="flex flex-wrap items-center gap-1.5 pl-[68px]">
          <span className="text-[11px] text-[var(--fg-muted)]">Your pick:</span>
          {order.map((item, i) => (
            <button
              key={item.id}
              type="button"
              onClick={() => pickWinner(item.id)}
              className={cn(
                'h-6 px-2.5 rounded-md text-[11px] font-semibold font-mono cursor-pointer',
                winner === item.id
                  ? 'bg-[var(--local-soft)] text-[var(--local)]'
                  : 'bg-[var(--bg-subtle)] text-[var(--fg)] hover:bg-[var(--bg-hover)]',
              )}
            >
              {String.fromCharCode(65 + i)}
            </button>
          ))}
        </div>
      )}

      {/* Summary after reveal */}
      {items.length > 1 && !hidden && (
        <div className="ml-[68px] rounded-lg bg-[var(--bg-subtle)]/60 px-3 py-2">
          <div className="text-[11px] font-medium text-[var(--fg-muted)] mb-1">
            {winner ? 'Result' : 'Pick a winner (trophy) to record the result'}
          </div>
          <table className="w-full text-[11px] font-mono tabular-nums">
            <tbody>
              {order.map((item, i) => (
                <tr key={item.id} className={cn(winner === item.id ? 'text-[var(--local)] font-semibold' : 'text-[var(--fg-muted)]')}>
                  <td className="pr-2 w-6">{String.fromCharCode(65 + i)}</td>
                  <td className="pr-2 truncate max-w-[260px] font-sans">{item.label}</td>
                  <td className="pr-2">{item.engine}</td>
                  <td className="pr-2 text-right">{item.dur != null ? `${item.dur.toFixed(2)}s` : '—'}</td>
                  <td className="pr-2 text-right">{item.lufs != null ? `${item.lufs.toFixed(1)} LUFS` : '—'}</td>
                  <td className="w-14 text-right">{winner === item.id ? '★ won' : ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
