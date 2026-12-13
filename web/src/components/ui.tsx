import React from 'react'
import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'
import { X } from 'lucide-react'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'primary' | 'secondary' | 'ghost' | 'danger' | 'outline'
  size?: 'xs' | 'sm' | 'md'
}

export function Button({ variant = 'secondary', size = 'sm', className, ...props }: ButtonProps & { ref?: React.Ref<HTMLButtonElement> }) {
  const variants = {
    primary: 'bg-[var(--accent)] text-[var(--accent-fg)] hover:opacity-92 shadow-sm border border-transparent',
    secondary: 'bg-[var(--bg-subtle)] text-[var(--fg)] hover:bg-[var(--bg-hover)] border border-[var(--border)]',
    outline: 'bg-transparent text-[var(--fg)] hover:bg-[var(--bg-subtle)] border border-[var(--border-strong)]',
    ghost: 'bg-transparent text-[var(--fg-muted)] hover:text-[var(--fg)] hover:bg-[var(--bg-subtle)] border border-transparent',
    danger: 'bg-[var(--danger-soft)] text-[var(--danger)] hover:opacity-90 border border-transparent',
  }
  const sizes = {
    xs: 'h-6.5 px-2 text-[11px] gap-1 rounded-md',
    sm: 'h-8 px-3 text-xs gap-1.5 rounded-lg',
    md: 'h-9 px-4 text-sm gap-2 rounded-lg',
  }
  return (
    <button
      {...props}
      className={cn(
        'inline-flex items-center justify-center font-medium transition-colors cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed whitespace-nowrap',
        variants[variant],
        sizes[size],
        className,
      )}
    />
  )
}

interface BadgeProps {
  tone?: 'neutral' | 'local' | 'cloud' | 'accent' | 'warn' | 'danger'
  className?: string
  children: React.ReactNode
}

export function Badge({ tone = 'neutral', className, children }: BadgeProps) {
  const tones = {
    neutral: 'bg-[var(--bg-subtle)] text-[var(--fg-muted)] border-[var(--border)]',
    local: 'bg-[var(--local-soft)] text-[var(--local)] border-transparent',
    cloud: 'bg-[var(--cloud-soft)] text-[var(--cloud)] border-transparent',
    accent: 'bg-[var(--accent-soft)] text-[var(--accent)] border-transparent',
    warn: 'bg-[var(--warn-soft)] text-[var(--warn)] border-transparent',
    danger: 'bg-[var(--danger-soft)] text-[var(--danger)] border-transparent',
  }
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 px-2 py-0.5 text-[11px] font-medium rounded-full border leading-tight whitespace-nowrap',
        tones[tone],
        className,
      )}
    >
      {children}
    </span>
  )
}

export function Card({ className, children, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      {...props}
      className={cn('rounded-xl bg-[var(--bg-elevated)] border border-[var(--border)]', className)}
    >
      {children}
    </div>
  )
}

// React 19: `ref` is a plain prop on function components, so ComponentProps<'x'> lets callers pass refs through.
export function Input({ className, ...props }: React.ComponentProps<'input'>) {
  return (
    <input
      {...props}
      className={cn(
        'w-full h-8.5 px-3 text-xs rounded-lg bg-[var(--bg-input)] text-[var(--fg)] placeholder:text-[var(--fg-faint)] border border-[var(--border-strong)] focus:outline-none focus:border-[var(--accent)] transition-colors',
        className,
      )}
    />
  )
}

export function Textarea({ className, ...props }: React.ComponentProps<'textarea'>) {
  return (
    <textarea
      {...props}
      className={cn(
        'w-full px-3 py-2 text-xs rounded-lg bg-[var(--bg-input)] text-[var(--fg)] placeholder:text-[var(--fg-faint)] border border-[var(--border-strong)] focus:outline-none focus:border-[var(--accent)] transition-colors resize-y',
        className,
      )}
    />
  )
}

export function Select({ className, ...props }: React.ComponentProps<'select'>) {
  return (
    <select
      {...props}
      className={cn(
        'h-8.5 px-2.5 text-xs rounded-lg bg-[var(--bg-input)] text-[var(--fg)] border border-[var(--border-strong)] focus:outline-none focus:border-[var(--accent)] transition-colors',
        className,
      )}
    />
  )
}

const modalStack: object[] = []

export function Modal({
  open,
  onClose,
  title,
  subtitle,
  width = 'max-w-xl',
  children,
  footer,
}: {
  open: boolean
  onClose: () => void
  title: string
  subtitle?: string
  width?: string
  children: React.ReactNode
  footer?: React.ReactNode
}) {
  // Esc closes the modal (App's global Esc handler skips while any [aria-modal] is open)
  const onCloseRef = React.useRef(onClose)
  onCloseRef.current = onClose
  React.useEffect(() => {
    if (!open) return
    const token = {}
    modalStack.push(token)
    const onKey = (e: KeyboardEvent) => {
      // Only the top-most modal reacts, so nested pickers close one at a time
      if (e.key === 'Escape' && !e.defaultPrevented && modalStack[modalStack.length - 1] === token) {
        e.preventDefault()
        onCloseRef.current()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('keydown', onKey)
      const i = modalStack.indexOf(token)
      if (i >= 0) modalStack.splice(i, 1)
    }
  }, [open])

  if (!open) return null
  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={title}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 backdrop-blur-xs p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div className={cn('w-full rounded-2xl bg-[var(--bg-elevated)] border border-[var(--border-strong)] shadow-2xl overflow-hidden flex flex-col max-h-[88vh]', width)}>
        <div className="flex items-start justify-between gap-4 px-5 py-4 border-b border-[var(--border)]">
          <div>
            <h2 className="text-sm font-semibold text-[var(--fg)]">{title}</h2>
            {subtitle && <p className="text-xs text-[var(--fg-muted)] mt-0.5">{subtitle}</p>}
          </div>
          <button
            onClick={onClose}
            className="p-1 rounded-lg text-[var(--fg-muted)] hover:text-[var(--fg)] hover:bg-[var(--bg-subtle)] cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
        <div className="p-5 overflow-y-auto flex-1">{children}</div>
        {footer && <div className="px-5 py-3.5 border-t border-[var(--border)] bg-[var(--bg-subtle)]/50 flex items-center justify-end gap-2">{footer}</div>}
      </div>
    </div>
  )
}

/** Keyboard hint chip, e.g. <Kbd>⌘K</Kbd>. */
export function Kbd({ className, children }: { className?: string; children: React.ReactNode }) {
  return <kbd className={cn('tt-kbd', className)}>{children}</kbd>
}

/** Small uppercase section label. */
export function SectionLabel({ className, children }: { className?: string; children: React.ReactNode }) {
  return <div className={cn('tt-label', className)}>{children}</div>
}

/** Thin progress bar; `value` null = indeterminate shimmer. */
export function ProgressBar({ value, className }: { value: number | null | undefined; className?: string }) {
  if (value === null || value === undefined) {
    return <div className={cn('h-1 rounded-full tt-shimmer', className)} />
  }
  return (
    <div className={cn('h-1 rounded-full bg-[var(--bg-subtle)] overflow-hidden', className)}>
      <div
        className="h-full bg-[var(--accent)] transition-[width] duration-300"
        style={{ width: `${Math.max(2, Math.min(100, value))}%` }}
      />
    </div>
  )
}

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon: React.ReactNode
  title: string
  description: string
  action?: React.ReactNode
}) {
  return (
    <div className="flex flex-col items-center justify-center text-center py-12 px-6 border border-dashed border-[var(--border-strong)] rounded-2xl bg-[var(--bg-subtle)]/35">
      <div className="w-11 h-11 rounded-xl bg-[var(--bg-elevated)] border border-[var(--border)] flex items-center justify-center text-[var(--fg-muted)] mb-3">
        {icon}
      </div>
      <h3 className="text-sm font-semibold text-[var(--fg)]">{title}</h3>
      <p className="text-xs text-[var(--fg-muted)] max-w-md mt-1 leading-relaxed">{description}</p>
      {action && <div className="mt-4 flex items-center gap-2">{action}</div>}
    </div>
  )
}
