import React, { useEffect, useMemo, useState } from 'react'
import { BookOpen, ChevronRight, FileText, FolderOpen, Sparkles } from 'lucide-react'
import { api } from '@/lib/api'
import type { HubEngine } from '@/types'
import { FolderPickerModal } from './FolderPickerModal'
import { Badge, Button, Input, Modal, Textarea, cn } from './ui'

interface Props {
  open: boolean
  engines: HubEngine[]
  defaultRoot: string
  onClose: () => void
  onCreated: (projectId: string) => void
}

type Mode = 'lab' | 'script'

export function NewProjectModal({ open, engines, defaultRoot, onClose, onCreated }: Props) {
  const [title, setTitle] = useState('')
  const [mode, setMode] = useState<Mode>('lab')
  const [scriptText, setScriptText] = useState('')
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const [parentDir, setParentDir] = useState(defaultRoot || '~/Documents')
  const [exportDir, setExportDir] = useState('')
  const [vaultNote, setVaultNote] = useState('')
  const [selectedEngines, setSelectedEngines] = useState<string[]>([])
  const [browseTarget, setBrowseTarget] = useState<'project' | 'export' | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  // Follow the preference once it loads (unless the user already changed it)
  useEffect(() => {
    if (defaultRoot) setParentDir((cur) => (cur === '~/Documents' ? defaultRoot : cur))
  }, [defaultRoot])

  const runnableEngines = useMemo(
    () =>
      engines.filter(
        (e) =>
          e.runnable &&
          ((e.provider_type === 'local' && e.installed) || (e.provider_type === 'cloud' && e.auth_status?.configured)),
      ),
    [engines],
  )

  const slug = useMemo(
    () =>
      (title || 'audio-lab-project')
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, '-')
        .replace(/^-|-$/g, '') || 'audio-lab-project',
    [title],
  )

  const targetFolder = parentDir.replace(/\/$/, '') + '/' + slug

  const toggleEngine = (name: string) => {
    setSelectedEngines((prev) => (prev.includes(name) ? prev.filter((x) => x !== name) : [...prev, name]))
  }

  const handleCreate = async () => {
    if (busy) return
    setError('')
    setBusy(true)
    try {
      const takes = selectedEngines.map((engName) => {
        const eng = engines.find((e) => e.name === engName)
        return { name: engName.replace(/[^a-z0-9]/g, '') + '-main', engine: engName, settings: eng?.defaults || {} }
      })
      const pasted = mode === 'script' && scriptText.trim().length > 0
      const res = await api.createProject({
        folder: targetFolder,
        title: title.trim() || slug,
        template: mode === 'lab' ? 'lab' : pasted ? 'import' : 'script',
        takes,
        script_text: pasted ? scriptText : undefined,
        export_dir: exportDir.trim() || undefined,
        vault_note: vaultNote.trim() || undefined,
      })
      onCreated(res.id)
      onClose()
      setTitle('')
      setExportDir('')
      setVaultNote('')
      setScriptText('')
      setSelectedEngines([])
      setAdvancedOpen(false)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <Modal
        open={open}
        onClose={onClose}
        title="New project"
        subtitle="A plain folder on disk. Everything else can be changed later."
        width="max-w-lg"
        footer={
          <>
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button variant="primary" disabled={busy} onClick={() => void handleCreate()}>
              <Sparkles className="w-3.5 h-3.5" />
              {busy ? 'Creating…' : 'Create Project'}
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <div className="space-y-1.5">
            <label htmlFor="np-title" className="text-xs font-medium text-[var(--fg)]">
              Project Name
            </label>
            <Input
              id="np-title"
              autoFocus
              placeholder="e.g. Blind Spot Narration"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void handleCreate()
              }}
            />
            <div className="text-[11px] font-mono text-[var(--fg-faint)] truncate" title={targetFolder}>
              {targetFolder}
            </div>
          </div>

          <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label="Starting mode">
            {[
              { id: 'lab' as const, icon: BookOpen, label: 'Audio Lab Notebook', desc: 'Cells for trying lines across models & voices' },
              { id: 'script' as const, icon: FileText, label: 'Narration Script', desc: 'Line-by-line takes, picks and export' },
            ].map((t) => (
              <button
                key={t.id}
                type="button"
                role="radio"
                aria-checked={mode === t.id}
                onClick={() => setMode(t.id)}
                className={cn(
                  'text-left p-3 rounded-xl border transition-colors cursor-pointer',
                  mode === t.id
                    ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
                    : 'border-[var(--border)] bg-[var(--bg)] hover:border-[var(--border-strong)]',
                )}
              >
                <t.icon className="w-4 h-4 text-[var(--accent)] mb-1.5" />
                <div className="text-xs font-semibold text-[var(--fg)]">{t.label}</div>
                <div className="text-[11px] text-[var(--fg-muted)] mt-0.5 leading-snug">{t.desc}</div>
              </button>
            ))}
          </div>

          {mode === 'script' && (
            <div className="space-y-1.5">
              <label htmlFor="np-script" className="text-xs font-medium text-[var(--fg)]">
                Paste script <span className="font-normal text-[var(--fg-faint)]">(optional, one line per row)</span>
              </label>
              <Textarea
                id="np-script"
                rows={4}
                placeholder={'[01] Look up on a clear night.\n[02] Every star you see is a [[sun]]. | max 3.5'}
                value={scriptText}
                onChange={(e) => setScriptText(e.target.value)}
                className="font-mono"
              />
            </div>
          )}

          {/* Advanced options */}
          <div>
            <button
              type="button"
              onClick={() => setAdvancedOpen((v) => !v)}
              aria-expanded={advancedOpen}
              className="inline-flex items-center gap-1 text-xs text-[var(--fg-muted)] hover:text-[var(--fg)] cursor-pointer"
            >
              <ChevronRight className={cn('w-3.5 h-3.5 transition-transform', advancedOpen && 'rotate-90')} />
              Advanced options
              {!advancedOpen && (
                <span className="text-[11px] text-[var(--fg-faint)]">· folder, export, Obsidian note, voice cast</span>
              )}
            </button>

            {advancedOpen && (
              <div className="mt-3 space-y-3.5 pl-4">
                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-[var(--fg)]">Parent Folder</label>
                  <div className="flex gap-1.5">
                    <Input value={parentDir} onChange={(e) => setParentDir(e.target.value)} className="font-mono" />
                    <Button variant="secondary" onClick={() => setBrowseTarget('project')} aria-label="Browse">
                      <FolderOpen className="w-3.5 h-3.5" />
                    </Button>
                  </div>
                </div>
                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-[var(--fg)]">Export Folder</label>
                  <div className="flex gap-1.5">
                    <Input
                      placeholder="Default: <project>/takes/export"
                      value={exportDir}
                      onChange={(e) => setExportDir(e.target.value)}
                      className="font-mono"
                    />
                    <Button variant="secondary" onClick={() => setBrowseTarget('export')} aria-label="Browse">
                      <FolderOpen className="w-3.5 h-3.5" />
                    </Button>
                  </div>
                </div>
                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-[var(--fg)]">Obsidian Note</label>
                  <Input
                    placeholder="~/Documents/Obsidian Vault/.../Voice.md"
                    value={vaultNote}
                    onChange={(e) => setVaultNote(e.target.value)}
                    className="font-mono"
                  />
                </div>
                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-[var(--fg)]">Initial Voice Cast</label>
                  {runnableEngines.length === 0 ? (
                    <div className="text-[11px] text-[var(--fg-muted)]">
                      No engines installed or connected yet; add them later from Model Hub.
                    </div>
                  ) : (
                    <div className="flex flex-wrap gap-1.5">
                      {runnableEngines.map((e) => {
                        const active = selectedEngines.includes(e.name)
                        return (
                          <button
                            key={e.name}
                            type="button"
                            aria-pressed={active}
                            onClick={() => toggleEngine(e.name)}
                            className={cn(
                              'flex items-center gap-1.5 px-2.5 py-1 rounded-lg border text-xs transition-colors cursor-pointer',
                              active
                                ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--fg)]'
                                : 'border-[var(--border)] bg-[var(--bg)] text-[var(--fg-muted)] hover:border-[var(--border-strong)]',
                            )}
                          >
                            <span className="font-medium">{e.title}</span>
                            <Badge tone={e.provider_type === 'cloud' ? 'cloud' : 'local'}>{e.provider_type}</Badge>
                          </button>
                        )
                      })}
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>

          {error && <div className="text-xs text-[var(--danger)] bg-[var(--danger-soft)] px-3 py-2 rounded-lg">{error}</div>}
        </div>
      </Modal>

      <FolderPickerModal
        open={browseTarget !== null}
        initialPath={browseTarget === 'export' ? exportDir || parentDir : parentDir}
        title={browseTarget === 'export' ? 'Choose Export Folder' : 'Choose Parent Folder for Project'}
        onClose={() => setBrowseTarget(null)}
        onSelect={(p) => {
          if (browseTarget === 'export') setExportDir(p)
          else setParentDir(p)
        }}
      />
    </>
  )
}
