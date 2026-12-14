import { Ellipsis } from 'lucide-react'
import { useId, useRef } from 'react'
import { cn, Kbd } from '@/components/ui'
import type { TakeLaneAction } from './TakeLaneRow'

const quick = ['star', 'pick', 'note', 'agent', 'win', 'rm']
const tones = {
  default: 'text-[var(--fg-muted)] hover:text-[var(--fg)]',
  accent: 'text-[var(--accent)]',
  danger: 'text-[var(--fg-muted)] hover:text-[var(--danger)]',
  local: 'text-[var(--local)]',
  star: 'text-[var(--star)]',
}

export function TakeActions({ actions, onFocus }: { actions: TakeLaneAction[]; onFocus?: () => void }) {
  const id = useId()
  const menu = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const secondary = actions.filter((a) => !quick.includes(a.key))

  function renderAction(a: TakeLaneAction, inline: boolean) {
    const hint = a.shortcut ? `${a.label} (${a.shortcut})` : a.label
    return (
      <button
        key={a.key} type="button" disabled={a.disabled}
        onClick={(e) => {
          e.stopPropagation()
          menu.current?.hidePopover()
          onFocus?.()
          if (e.detail) {
            e.currentTarget.blur()
            trigger.current?.blur()
          }
          a.onClick(e)
        }}
        aria-label={a.label}
        aria-pressed={a.key === 'note' || a.key === 'agent' ? undefined : a.active}
        aria-expanded={a.key === 'note' || a.key === 'agent' ? a.active : undefined}
        data-action={a.key}
        title={inline ? undefined : hint}
        className={cn(
          'relative inline-flex items-center rounded-md hover:bg-[var(--bg-hover)] cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed',
          inline ? 'group/action w-8 h-8 justify-center shrink-0 [&>svg]:size-4' : 'w-full gap-2.5 px-2.5 h-9 text-xs text-left',
          a.active ? tones[a.tone || 'accent'] : tones[a.tone === 'danger' ? 'danger' : 'default'],
          a.active && 'bg-[var(--accent-soft)]',
        )}
      >
        {a.icon}
        {inline ? (
          <span aria-hidden className="pointer-events-none absolute bottom-full right-0 mb-1 hidden whitespace-nowrap rounded-md px-2 py-1.5 bg-[var(--fg)] text-[var(--bg)] shadow-lg text-[11px] z-20 group-hover/action:block group-focus-visible/action:block">
            {hint}
          </span>
        ) : (
          <>
            <span className="flex-1">{a.label}</span>
            {a.shortcut && <Kbd>{a.shortcut}</Kbd>}
          </>
        )}
      </button>
    )
  }

  return (
    <>
      {quick.map((key) => {
        const a = actions.find((item) => item.key === key)
        return a && renderAction(a, true)
      })}
      {secondary.length > 0 && (
        <>
          <button
            ref={trigger} type="button" popoverTarget={id} aria-label="More take actions"
            title="More actions · Compare, hide and manage this take"
            className="w-8 h-8 inline-flex items-center justify-center rounded-md hover:bg-[var(--bg-hover)] text-[var(--fg-muted)] cursor-pointer"
          >
            <Ellipsis size={18} />
          </button>
          <div
            ref={menu} id={id} popover="auto"
            className="fixed inset-auto m-0 p-1.5 w-72 max-w-[94vw] max-h-[70vh] overflow-auto rounded-xl border bg-[var(--bg-elevated)] text-[var(--fg)] shadow-2xl"
            onToggle={(event) => {
              const el = event.currentTarget
              if (!el.matches(':popover-open') || !trigger.current) return
              const rect = trigger.current.getBoundingClientRect()
              el.style.left = Math.max(8, Math.min(innerWidth - el.offsetWidth - 8, rect.right - el.offsetWidth)) + 'px'
              el.style.top = Math.max(8, rect.bottom + el.offsetHeight + 10 < innerHeight ? rect.bottom + 4 : rect.top - el.offsetHeight - 4) + 'px'
            }}
          >
            {secondary.map((a) => renderAction(a, false))}
          </div>
        </>
      )}
    </>
  )
}
