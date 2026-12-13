import React, { useState } from 'react'
import { AlertCircle, Info, RotateCcw, X } from 'lucide-react'
import { dismiss, useToasts, type ToastItem } from '@/lib/toast'
import { cn } from '@/components/ui'

/**
 * Bottom-right stack of toasts, sitting above the global transport bar.
 * error = danger accent + optional action, undo = Undo button + countdown, info = quiet.
 */
export function ToastStack() {
  const items = useToasts()
  if (items.length === 0) return null
  return (
    <div
      className="fixed right-4 bottom-[92px] z-[60] flex flex-col items-end gap-2 pointer-events-none"
      aria-live="polite"
      role="status"
    >
      {items.map((t) => (
        <ToastRow key={t.id} item={t} />
      ))}
    </div>
  )
}

function ToastRow({ item }: { item: ToastItem }) {
  const [busy, setBusy] = useState(false)
  const Icon = item.kind === 'error' ? AlertCircle : item.kind === 'undo' ? RotateCcw : Info

  const runAction = async () => {
    if (!item.action || busy) return
    setBusy(true)
    try {
      await item.action.run()
    } finally {
      dismiss(item.id)
    }
  }

  return (
    <div
      className={cn(
        'tt-toast-in pointer-events-auto relative overflow-hidden w-[340px] max-w-[calc(100vw-2rem)] rounded-xl shadow-xl',
        'bg-[var(--bg-elevated)] border text-xs',
        item.kind === 'error' ? 'border-[var(--danger)]/45' : 'border-[var(--border-strong)]',
      )}
    >
      <div className="flex items-start gap-2.5 pl-3 pr-2 py-2.5">
        <Icon
          className={cn(
            'w-3.5 h-3.5 mt-0.5 shrink-0',
            item.kind === 'error' ? 'text-[var(--danger)]' : 'text-[var(--fg-muted)]',
          )}
        />
        <div className="flex-1 min-w-0 text-[var(--fg)] leading-snug break-words">{item.message}</div>
        {item.action && (
          <button
            onClick={() => void runAction()}
            disabled={busy}
            className={cn(
              'shrink-0 px-2 h-6 rounded-md text-[11px] font-semibold cursor-pointer transition-colors disabled:opacity-50',
              item.kind === 'error'
                ? 'text-[var(--danger)] hover:bg-[var(--danger-soft)]'
                : 'text-[var(--accent)] hover:bg-[var(--accent-soft)]',
            )}
          >
            {item.action.label}
          </button>
        )}
        <button
          onClick={() => dismiss(item.id)}
          className="shrink-0 p-1 rounded-md text-[var(--fg-faint)] hover:text-[var(--fg)] hover:bg-[var(--bg-subtle)] cursor-pointer"
          aria-label="Dismiss"
        >
          <X className="w-3 h-3" />
        </button>
      </div>
      {item.kind === 'undo' && (
        <div className="absolute left-0 right-0 bottom-0 h-0.5 bg-[var(--bg-subtle)]">
          <div className="tt-countdown h-full bg-[var(--accent)]" style={{ animationDuration: `${item.ttl}ms` }} />
        </div>
      )}
    </div>
  )
}
