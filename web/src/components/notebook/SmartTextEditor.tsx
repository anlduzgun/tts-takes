import { shortcut } from '@/lib/shortcuts'
import React, { useLayoutEffect, useMemo, useRef } from 'react'
import { Brackets } from 'lucide-react'
import { cn } from '@/components/ui'

export interface SmartTextEditorProps {
  value: string
  onChange: (next: string) => void
  onBlur?: () => void
  /** ⇧↵ */
  onRun?: () => void
  /** Line max in seconds (for the estimate readout). */
  max?: number | null
  details?: boolean
  placeholder?: string
  /** Receives the underlying textarea (focus management). */
  textareaRef?: (el: HTMLTextAreaElement | null) => void
  className?: string
}

const EMPH_RE = /\[\[([^\]]+?)\]\]/g
/** Average narration pace used for the spoken-duration estimate. */
const WORDS_PER_SEC = 2.6

export function emphasisWords(text: string): string[] {
  const out: string[] = []
  for (const m of text.matchAll(EMPH_RE)) out.push(m[1].trim())
  return out
}

export function estimateSpokenSeconds(text: string): { words: number; seconds: number } {
  const plain = text.replace(/\[\[|\]\]/g, '').trim()
  const words = plain ? plain.split(/\s+/).length : 0
  return { words, seconds: words / WORDS_PER_SEC }
}

/** Wrap the selection in [[…]], or unwrap if the selection (or caret) is inside an emphasis. */
function toggleEmphasis(value: string, start: number, end: number): { text: string; selStart: number; selEnd: number } {
  // Caret/selection inside an existing [[...]] → unwrap it.
  for (const m of value.matchAll(EMPH_RE)) {
    const s = m.index ?? 0
    const e = s + m[0].length
    if (start >= s && end <= e) {
      const inner = m[1]
      return {
        text: value.slice(0, s) + inner + value.slice(e),
        selStart: s,
        selEnd: s + inner.length,
      }
    }
  }
  let a = start
  let b = end
  if (a === b) {
    // No selection → the word under the caret.
    while (a > 0 && /[\p{L}\p{N}'’-]/u.test(value[a - 1])) a--
    while (b < value.length && /[\p{L}\p{N}'’-]/u.test(value[b])) b++
    if (a === b) return { text: value, selStart: start, selEnd: end }
  }
  // Trim whitespace out of the selection.
  while (a < b && /\s/.test(value[a])) a++
  while (b > a && /\s/.test(value[b - 1])) b--
  const sel = value.slice(a, b)
  return {
    text: value.slice(0, a) + `[[${sel}]]` + value.slice(b),
    selStart: a + 2,
    selEnd: a + 2 + sel.length,
  }
}

/** Auto-growing narration textarea with [[emphasis]] chips, ⌘E toggle and a spoken-length estimate. */
export function SmartTextEditor({
  value,
  onChange,
  onBlur,
  onRun,
  max,
  placeholder,
  details,
  textareaRef,
  className,
}: SmartTextEditorProps) {
  const ref = useRef<HTMLTextAreaElement | null>(null)

  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const resize = () => {
      el.style.height = 'auto'
      el.style.height = Math.max(44, el.scrollHeight + 2) + 'px'
    }
    resize()
    let width = el.offsetWidth
    const observer = new ResizeObserver(() => {
      if (width !== el.offsetWidth) {
        width = el.offsetWidth
        resize()
      }
    })
    observer.observe(el)
    return () => observer.disconnect()
  }, [value])

  const emph = useMemo(() => emphasisWords(value), [value])
  const { words, seconds } = useMemo(() => estimateSpokenSeconds(value), [value])
  const over = Boolean(max && seconds > max)

  const applyToggle = () => {
    const el = ref.current
    if (!el) return
    const r = toggleEmphasis(value, el.selectionStart, el.selectionEnd)
    if (r.text === value) return
    onChange(r.text)
    requestAnimationFrame(() => {
      el.focus()
      el.setSelectionRange(r.selStart, r.selEnd)
    })
  }

  return (
    <div className={cn('space-y-1.5', className)}>
      <div className="tt-narration">
        <textarea
          aria-label="Narration"
          title={`Edit narration · ${shortcut('E')} to emphasize · Shift+Enter to run`}
          ref={(el) => {
            ref.current = el
            textareaRef?.(el)
          }}
          rows={1}
          value={value}
          placeholder={placeholder}
          onChange={(e) => onChange(e.target.value)}
          onBlur={onBlur}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && e.shiftKey && !e.metaKey && !e.ctrlKey) {
              e.preventDefault()
              onRun?.()
            } else if ((e.key === 'e' || e.key === 'E') && (e.metaKey || e.ctrlKey)) {
              e.preventDefault()
              applyToggle()
            }
          }}
          className="w-full resize-none overflow-hidden focus:outline-none"
        />
        {value && (
          <div aria-hidden className="tt-copy">
            {value.split(EMPH_RE).map((part, i) =>
              i % 2 ? <em key={i}>{part}</em> : part)}
          </div>
        )}
      </div>
      {details && <div className="flex flex-wrap items-center gap-1.5 min-h-[20px]">
        <button
          type="button"
          onMouseDown={(e) => e.preventDefault() /* keep the textarea selection */}
          onClick={applyToggle}
          title={`Wrap / unwrap emphasis [[…]] (${shortcut('E')})`}
          className="inline-flex items-center gap-1 h-5 px-1.5 rounded text-[10px] font-mono text-[var(--fg-muted)] hover:text-[var(--accent)] hover:bg-[var(--bg-subtle)] cursor-pointer"
        >
          <Brackets className="w-3 h-3" /> [[ ]] {shortcut('E')}
        </button>
        {emph.map((w, i) => (
          <span
            key={`${w}-${i}`}
            className="px-1.5 rounded bg-[var(--accent-soft)] text-[var(--accent)] text-[10px] font-medium leading-[18px]"
            title="Emphasized"
          >
            {w}
          </span>
        ))}
        <span className="ml-auto font-mono text-[11px] tabular-nums text-[var(--fg-faint)]">
          {words} word{words === 1 ? '' : 's'} ·{' '}
          <span className={cn(over ? 'text-[var(--warn)] font-semibold' : 'text-[var(--fg-muted)]')}>
            ~{seconds.toFixed(1)}s
          </span>
          {max ? ` / max ${max}s` : ''}
        </span>
      </div>}
    </div>
  )
}
