import type { ReactNode } from 'react'
import { FileText, Plus, Sparkles, Trophy } from 'lucide-react'
import { cn } from '@/components/ui'

export type AddableCellKind = 'synth' | 'markdown' | 'compare'

/** Zero-modal hover divider between cells: + Synth / Note / Arena. */
export function AddCellDivider({ onAdd, alwaysVisible }: { onAdd: (kind: AddableCellKind) => void; alwaysVisible?: boolean }) {
  const items: Array<{ kind: AddableCellKind; label: string; icon: ReactNode }> = [
    { kind: 'synth', label: 'Synthesis', icon: <Sparkles className="w-3 h-3" /> },
    { kind: 'markdown', label: 'Note', icon: <FileText className="w-3 h-3" /> },
    { kind: 'compare', label: 'Blind arena', icon: <Trophy className="w-3 h-3" /> },
  ]
  return (
    <div className={cn('group/add relative h-5 flex items-center', alwaysVisible && 'h-8')}>
      <div
        className={cn(
          'absolute inset-x-0 top-1/2 border-t border-dashed border-[var(--border-strong)] transition-opacity',
          alwaysVisible ? 'opacity-60' : 'opacity-0 group-hover/add:opacity-100',
        )}
      />
      <div
        className={cn(
          'relative mx-auto flex items-center gap-1 px-1.5 rounded-full bg-[var(--bg)] transition-opacity',
          alwaysVisible ? 'opacity-100' : 'opacity-0 group-hover/add:opacity-100 focus-within:opacity-100',
        )}
      >
        <Plus className="w-3 h-3 text-[var(--fg-faint)]" />
        {items.map((it) => (
          <button
            key={it.kind}
            type="button"
            onClick={() => onAdd(it.kind)}
            className="inline-flex items-center gap-1 h-5 px-2 rounded-full text-[11px] text-[var(--fg-muted)] hover:text-[var(--accent)] hover:bg-[var(--accent-soft)] cursor-pointer"
          >
            {it.icon}
            {it.label}
          </button>
        ))}
      </div>
    </div>
  )
}
