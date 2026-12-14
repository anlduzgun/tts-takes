import { modifier } from '@/lib/shortcuts'
import React, { useEffect } from 'react'
import { Modal } from './ui'

type Row = [keys: string[], label: string]

const GROUPS: Array<{ title: string; rows: Row[] }> = [
  {
    title: 'Playback',
    rows: [
      [['Space'], 'Play / pause'],
      [['B'], 'Toggle A/B slot'],
      [['⇧', 'click Play'], 'Compare A/B with current'],
      [['L'], 'Level-Match on/off'],
      [['⇧', 'L'], 'Toggle loop'],
      [['Esc'], 'Clear loop'],
      [['drag waveform'], 'Select a range and loop it'],
      [['N'], 'Add a note to the selection'],
    ],
  },
  {
    title: 'Navigation',
    rows: [
      [['J', 'K'], 'Next / previous take'],
      [['↓', '↑'], 'Next / previous take'],
      [['1–9'], 'Play nth take'],
      [[modifier, 'K'], 'Command palette'],
      [['?'], 'This sheet'],
    ],
  },
  {
    title: 'Take Actions',
    rows: [
      [['S'], 'Star'],
      [['H'], 'Hide'],
      [['P'], 'Pick'],
      [['F'], 'Tweak'],
      [['R'], 'Re-roll'],
      [['A'], 'Pin to slot A'],
      [['⇧', 'B'], 'Pin to slot B'],
    ],
  },
  {
    title: 'Editor',
    rows: [
      [['⇧', '↵'], 'Run cell'],
      [[modifier, '↵'], 'Generate (drawer / popover)'],
      [[modifier, 'E'], 'Wrap [[emphasis]]'],
    ],
  },
]

function Kbd({ children }: { children: React.ReactNode }) {
  return (
    <kbd className="inline-flex items-center justify-center min-w-[20px] h-5 px-1.5 rounded border border-[var(--border-strong)] bg-[var(--bg-subtle)] text-[10px] font-mono font-medium text-[var(--fg)] leading-none whitespace-nowrap">
      {children}
    </kbd>
  )
}

export function ShortcutsModal({ open, onClose }: { open: boolean; onClose: () => void }): React.JSX.Element | null {
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        e.stopPropagation()
        onClose()
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [open, onClose])

  if (!open) return null
  return (
    <Modal open={open} onClose={onClose} title="Keyboard shortcuts" width="max-w-2xl">
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-8 gap-y-5">
        {GROUPS.map((g) => (
          <section key={g.title}>
            <h3 className="text-[13px] font-semibold text-[var(--fg)] mb-2">{g.title}</h3>
            <ul className="space-y-1.5">
              {g.rows.map(([keys, label]) => (
                <li key={`${keys.join('+')}-${label}`} className="flex items-center justify-between gap-3 text-xs">
                  <span className="text-[var(--fg-muted)]">{label}</span>
                  <span className="flex items-center gap-1 shrink-0">
                    {keys.map((k, i) => (
                      <React.Fragment key={k}>
                        {i > 0 && keys.length === 2 && keys[0] !== '⇧' && keys[0] !== modifier && (
                          <span className="text-[10px] text-[var(--fg-faint)]">/</span>
                        )}
                        <Kbd>{k}</Kbd>
                      </React.Fragment>
                    ))}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </Modal>
  )
}
