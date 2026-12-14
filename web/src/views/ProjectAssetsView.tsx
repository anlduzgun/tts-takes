import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  Check,
  FolderOpen,
  Mic,
  Play,
  Plus,
  Save,
  Sliders,
  Trash2,
  Upload,
  Users,
} from 'lucide-react'
import { api } from '@/lib/api'
import { audioEngine } from '@/lib/audioEngine'
import type { Preset, ProjectState } from '@/types'
import { EngineControls } from '@/components/EngineControls'
import { FolderPickerModal } from '@/components/FolderPickerModal'
import { Badge, Button, Card, EmptyState, Input, Modal, Select } from '@/components/ui'

interface Props {
  project: ProjectState
  section: 'cast' | 'refs' | 'files'
  presets: Preset[]
  onReload: () => void
  onToast: (msg: string, tone?: 'ok' | 'err') => void
}

export function ProjectAssetsView({ project, section, presets, onReload, onToast }: Props) {
  const runnableEngines = useMemo(() => project.engines.filter((e) => e.runnable), [project.engines])

  // Cast modal
  const [castModal, setCastModal] = useState<{ oldName?: string } | null>(null)
  const [castName, setCastName] = useState('')
  const [castEngine, setCastEngine] = useState(runnableEngines[0]?.name || '')
  const [castSettings, setCastSettings] = useState<Record<string, unknown>>(runnableEngines[0]?.defaults || {})
  const [castSeeds, setCastSeeds] = useState('7')
  const [castNote, setCastNote] = useState('')

  // Refs upload
  const fileRef = useRef<HTMLInputElement | null>(null)
  const [dragging, setDragging] = useState(false)

  // Settings form
  const [title, setTitle] = useState(project.title)
  const [exportDir, setExportDir] = useState(project.export_dir)
  const [vaultNote, setVaultNote] = useState(project.vault_note)
  const [targetLufs, setTargetLufs] = useState(String(project.target_lufs))
  const [pronounceText, setPronounceText] = useState(
    Object.entries(project.pronounce || {})
      .map(([k, v]) => `${k} = ${v}`)
      .join('\n'),
  )
  const [browseExport, setBrowseExport] = useState(false)

  useEffect(() => {
    setTitle(project.title)
    setExportDir(project.export_dir)
    setVaultNote(project.vault_note)
    setTargetLufs(String(project.target_lufs))
    setPronounceText(
      Object.entries(project.pronounce || {})
        .map(([k, v]) => `${k} = ${v}`)
        .join('\n'),
    )
  }, [project.id, project.title, project.export_dir, project.vault_note, project.target_lufs, project.pronounce])

  const activeCastEng = runnableEngines.find((e) => e.name === castEngine)

  const openCastEditor = (raw?: Record<string, unknown>) => {
    if (raw) {
      const engName = String(raw.engine || runnableEngines[0]?.name || 'kokoro')
      const eng = runnableEngines.find((e) => e.name === engName)
      const settings: Record<string, unknown> = { ...(eng?.defaults || {}) }
      for (const k of Object.keys(eng?.defaults || {})) {
        if (k in raw) settings[k] = raw[k]
      }
      setCastModal({ oldName: String(raw.name) })
      setCastName(String(raw.name || ''))
      setCastEngine(engName)
      setCastSettings(settings)
      setCastSeeds(Array.isArray(raw.seeds) ? raw.seeds.join(', ') : String(raw.seed ?? '7'))
      setCastNote(String(raw.note || ''))
    } else {
      const eng = runnableEngines[0]
      setCastModal({})
      setCastName('')
      setCastEngine(eng?.name || '')
      setCastSettings({ ...(eng?.defaults || {}) })
      setCastSeeds('7')
      setCastNote('')
    }
  }

  const saveCast = async () => {
    const seeds = castSeeds
      .split(',')
      .map((s) => parseInt(s.trim(), 10))
      .filter((n) => Number.isFinite(n))
    const entry: Record<string, unknown> = {
      name: castName.trim(),
      engine: castEngine,
      settings: castSettings,
      note: castNote.trim(),
    }
    if (activeCastEng?.capabilities?.seed) {
      if (seeds.length > 1) entry.seeds = seeds
      else if (seeds.length === 1) entry.seed = seeds[0]
    }
    try {
      await api.upsertCast(project.id, entry, castModal?.oldName)
      onToast(`Saved Voice Cast profile "${castName.trim()}".`)
      setCastModal(null)
      onReload()
    } catch (e) {
      onToast((e as Error).message, 'err')
    }
  }

  const handleUploadFiles = async (files: FileList | null) => {
    if (!files || files.length === 0) return
    for (const f of Array.from(files)) {
      try {
        const r = await api.uploadRef(project.id, f)
        onToast(`Uploaded reference clip "${r.name}".`)
      } catch (e) {
        onToast((e as Error).message, 'err')
      }
    }
    onReload()
  }

  if (section === 'cast') {
    return (
      <div className="max-w-5xl mx-auto p-6 space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-lg font-semibold text-[var(--fg)]">Project Voice Cast</h1>
            <p className="text-xs text-[var(--fg-muted)] mt-0.5">
              Define the voice profiles used when generating lines in this project (stored cleanly as <code className="font-mono">[[takes]]</code> in <code className="font-mono">tts-takes.toml</code>).
            </p>
          </div>
          <div className="flex items-center gap-2">
            {presets.length > 0 && (
              <Select
                value=""
                onChange={async (e) => {
                  const pr = presets.find((x) => x.id === e.target.value)
                  if (!pr) return
                  const slug = pr.name.toLowerCase().replace(/[^a-z0-9_.-]+/g, '-').replace(/^-|-$/g, '') || 'voice'
                  try {
                    await api.upsertCast(project.id, {
                      name: slug,
                      engine: pr.engine,
                      settings: pr.settings,
                      seed: pr.seed,
                      note: pr.description,
                    })
                    onToast(`Added "${pr.name}" to Voice Cast.`)
                    onReload()
                  } catch (err) {
                    onToast((err as Error).message, 'err')
                  }
                }}
              >
                <option value="">+ Add from Global Preset...</option>
                {presets.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} ({p.engine})
                  </option>
                ))}
              </Select>
            )}
            <Button variant="primary" onClick={() => openCastEditor()}>
              <Plus className="w-3.5 h-3.5" /> Add Voice Profile
            </Button>
          </div>
        </div>

        {project.raw_takes.length === 0 ? (
          <EmptyState
            icon={<Users className="w-5 h-5" />}
            title="No Voice Cast profiles yet"
            description="Add a local or Google AI Studio voice profile to batch-generate takes for your script lines."
            action={
              <Button variant="primary" onClick={() => openCastEditor()}>
                <Plus className="w-3.5 h-3.5" /> Add First Voice Profile
              </Button>
            }
          />
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {project.raw_takes.map((raw) => {
              const name = String(raw.name || '')
              const engName = String(raw.engine || '')
              const eng = runnableEngines.find((e) => e.name === engName)
              return (
                <Card key={name} className="p-4 space-y-3">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-semibold text-[var(--fg)] font-mono">{name}</span>
                        <Badge tone={eng?.provider_type === 'cloud' ? 'cloud' : 'local'}>{engName}</Badge>
                      </div>
                      {Boolean(raw.note) && <div className="text-xs text-[var(--fg-muted)] mt-0.5">{String(raw.note)}</div>}
                    </div>
                    <div className="flex items-center gap-1">
                      <Button size="xs" variant="secondary" onClick={() => openCastEditor(raw)}>
                        Edit
                      </Button>
                      <Button
                        size="xs"
                        variant="ghost"
                        onClick={async () => {
                          await api.deleteCast(project.id, name)
                          onToast(`Removed "${name}" from Voice Cast.`)
                          onReload()
                        }}
                      >
                        <Trash2 className="w-3.5 h-3.5 text-[var(--danger)]" />
                      </Button>
                    </div>
                  </div>
                  <div className="rounded-lg bg-[var(--bg)] border border-[var(--border)] p-2.5 font-mono text-[11px] text-[var(--fg-muted)] space-y-0.5">
                    {Object.entries(raw)
                      .filter(([k]) => k !== 'name' && k !== 'engine' && k !== 'note')
                      .map(([k, v]) => (
                        <div key={k} className="truncate">
                          <span className="text-[var(--fg-faint)]">{k}:</span>{' '}
                          <span className="text-[var(--fg)]">{Array.isArray(v) ? v.join(', ') : String(v)}</span>
                        </div>
                      ))}
                  </div>
                </Card>
              )
            })}
          </div>
        )}

        <Modal
          open={castModal !== null}
          onClose={() => setCastModal(null)}
          title={castModal?.oldName ? `Edit Voice Profile · ${castModal.oldName}` : 'Add Voice Cast Profile'}
          footer={
            <>
              <Button variant="ghost" onClick={() => setCastModal(null)}>
                Cancel
              </Button>
              <Button variant="primary" disabled={!castName.trim()} onClick={() => void saveCast()}>
                <Check className="w-3.5 h-3.5" /> Save Profile
              </Button>
            </>
          }
        >
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <label className="text-xs font-medium text-[var(--fg)]">Profile ID (letters, digits, - _ .)</label>
                <Input placeholder="e.g. narrator-warm" value={castName} onChange={(e) => setCastName(e.target.value)} className="font-mono" />
              </div>
              <div className="space-y-1">
                <label className="text-xs font-medium text-[var(--fg)]">Engine</label>
                <Select
                  className="w-full"
                  value={castEngine}
                  onChange={(e) => {
                    const next = e.target.value
                    setCastEngine(next)
                    const eng = runnableEngines.find((x) => x.name === next)
                    setCastSettings({ ...(eng?.defaults || {}) })
                  }}
                >
                  {runnableEngines.map((e) => (
                    <option key={e.name} value={e.name}>
                      {e.title} ({e.provider_type})
                    </option>
                  ))}
                </Select>
              </div>
            </div>
            {activeCastEng && (
              <EngineControls
                engine={activeCastEng}
                settings={castSettings}
                onChange={setCastSettings}
                refs={project.refs}
                compact
              />
            )}
            <div className="grid grid-cols-2 gap-3">
              {activeCastEng?.capabilities?.seed && (
                <div className="space-y-1">
                  <label className="text-xs font-medium text-[var(--fg)]">Seeds (comma for multiple takes)</label>
                  <Input value={castSeeds} onChange={(e) => setCastSeeds(e.target.value)} className="font-mono" placeholder="7, 107" />
                </div>
              )}
              <div className="space-y-1">
                <label className="text-xs font-medium text-[var(--fg)]">Note (optional)</label>
                <Input value={castNote} onChange={(e) => setCastNote(e.target.value)} placeholder="e.g. documentary lead" />
              </div>
            </div>
          </div>
        </Modal>
      </div>
    )
  }

  if (section === 'refs') {
    return (
      <div className="max-w-4xl mx-auto p-6 space-y-5">
        <div>
          <h1 className="text-lg font-semibold text-[var(--fg)]">Reference Voice Clips</h1>
          <p className="text-xs text-[var(--fg-muted)] mt-0.5">
            Drop ~10s clean voice recordings into <code className="font-mono">refs/</code> for voice-cloning engines (Chatterbox, etc.). Only clone real people&apos;s voices with explicit consent.
          </p>
        </div>

        <div
          onDragOver={(e) => {
            e.preventDefault()
            setDragging(true)
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault()
            setDragging(false)
            void handleUploadFiles(e.dataTransfer.files)
          }}
          onClick={() => fileRef.current?.click()}
          className={`rounded-2xl border-2 border-dashed p-8 text-center cursor-pointer transition-colors ${
            dragging
              ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
              : 'border-[var(--border-strong)] bg-[var(--bg-elevated)] hover:border-[var(--accent)]/60'
          }`}
        >
          <input
            ref={fileRef}
            type="file"
            accept=".wav,.mp3,.m4a,.flac,.ogg"
            multiple
            className="hidden"
            onChange={(e) => void handleUploadFiles(e.target.files)}
          />
          <Upload className="w-6 h-6 mx-auto text-[var(--accent)] mb-2" />
          <div className="text-xs font-semibold text-[var(--fg)]">Drop audio files here or click to upload</div>
          <div className="text-[11px] text-[var(--fg-muted)] mt-1">Supports WAV, MP3, M4A, FLAC, OGG (up to 50 MB)</div>
        </div>

        {project.refs.length === 0 ? (
          <EmptyState
            icon={<Mic className="w-5 h-5" />}
            title="No reference clips yet"
            description="Upload a WAV clip above, or use a synthetic Kokoro reference like kokoro:am_onyx@0.85 inside Chatterbox."
          />
        ) : (
          <div className="space-y-2">
            {project.refs.map((r) => (
              <Card key={r.rel} className="px-4 py-3 flex items-center justify-between gap-3">
                <div className="min-w-0">
                  <div className="text-xs font-semibold text-[var(--fg)] font-mono truncate">{r.name}</div>
                  <div className="text-[11px] text-[var(--fg-muted)] font-mono">
                    {r.rel} · {(r.size / 1024).toFixed(0)} KB · {r.source}
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  <Button
                    size="xs"
                    variant="secondary"
                    onClick={() =>
                      audioEngine.play({
                        id: `ref:${r.rel}`,
                        title: r.name,
                        subtitle: 'Reference Clip',
                        url: r.url,
                      })
                    }
                  >
                    <Play className="w-3 h-3" /> Preview
                  </Button>
                  {r.source === 'project' && r.rel.startsWith('refs/') && (
                    <Button
                      size="xs"
                      variant="ghost"
                      onClick={async () => {
                        await api.deleteRef(project.id, r.name)
                        onToast(`Deleted ${r.name}.`)
                        onReload()
                      }}
                    >
                      <Trash2 className="w-3.5 h-3.5 text-[var(--danger)]" />
                    </Button>
                  )}
                </div>
              </Card>
            ))}
          </div>
        )}
      </div>
    )
  }

  // Project Settings, Paths & Exports
  return (
    <div className="max-w-4xl mx-auto p-6 space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-lg font-semibold text-[var(--fg)]">Project Paths, Exports &amp; Settings</h1>
          <p className="text-xs font-mono text-[var(--fg-muted)] mt-0.5">{project.short_root}</p>
        </div>
        <Button size="sm" variant="secondary" onClick={() => void api.revealFs(project.root).catch((e: Error) => onToast(e.message, 'err'))}>
          <FolderOpen className="w-3.5 h-3.5" /> Open Project Folder
        </Button>
      </div>

      <Card className="p-5 space-y-4">
        <div className="flex items-center gap-2 text-sm font-semibold text-[var(--fg)]">
          <Sliders className="w-4 h-4 text-[var(--accent)]" /> Configuration
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-[var(--fg)]">Project Title</label>
            <Input value={title} onChange={(e) => setTitle(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-[var(--fg)]">Target Loudness (LUFS)</label>
            <Input value={targetLufs} onChange={(e) => setTargetLufs(e.target.value)} className="font-mono" />
          </div>
        </div>

        <div className="space-y-1.5">
          <label className="text-xs font-medium text-[var(--fg)]">Default Export Folder</label>
          <div className="flex gap-2">
            <Input value={exportDir} onChange={(e) => setExportDir(e.target.value)} className="font-mono" />
            <Button variant="secondary" onClick={() => setBrowseExport(true)}>
              <FolderOpen className="w-3.5 h-3.5" /> Browse
            </Button>
          </div>
        </div>

        <div className="space-y-1.5">
          <label className="text-xs font-medium text-[var(--fg)]">Obsidian Summary Note Path (metadata only — no audio stored in Vault)</label>
          <Input
            value={vaultNote}
            onChange={(e) => setVaultNote(e.target.value)}
            placeholder="~/Documents/Obsidian Vault/10-Projects/.../Voice-over.md"
            className="font-mono"
          />
        </div>

        <div className="space-y-1.5">
          <label className="text-xs font-medium text-[var(--fg)]">Pronunciation Dictionary (one per line: word = spoken form)</label>
          <textarea
            rows={4}
            value={pronounceText}
            onChange={(e) => setPronounceText(e.target.value)}
            placeholder={'300,000 = three hundred thousand\nAI = A I'}
            className="w-full px-3 py-2 text-xs font-mono rounded-lg bg-[var(--bg)] text-[var(--fg)] border border-[var(--border-strong)] focus:outline-none focus:border-[var(--accent)]"
          />
        </div>

        <div className="flex justify-end">
          <Button
            variant="primary"
            onClick={async () => {
              const pronounce: Record<string, string> = {}
              for (const ln of pronounceText.split('\n')) {
                const idx = ln.indexOf('=')
                if (idx > 0) {
                  const k = ln.slice(0, idx).trim()
                  const v = ln.slice(idx + 1).trim()
                  if (k && v) pronounce[k] = v
                }
              }
              try {
                await api.updateProjectSettings(project.id, {
                  title,
                  export_dir: exportDir,
                  vault_note: vaultNote,
                  target_lufs: parseFloat(targetLufs) || -18.0,
                  pronounce,
                })
                onToast('Project settings saved to tts-takes.toml.')
                onReload()
              } catch (e) {
                onToast((e as Error).message, 'err')
              }
            }}
          >
            <Save className="w-3.5 h-3.5" /> Save Project Settings
          </Button>
        </div>
      </Card>

      <Card className="p-5 space-y-3">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-sm font-semibold text-[var(--fg)]">Exported Files</h2>
            <p className="text-[11px] font-mono text-[var(--fg-muted)]">{project.short_export_dir}</p>
          </div>
          {project.exports.length > 0 && (
            <Button size="xs" variant="secondary" onClick={() => void api.revealFs(project.export_dir).catch((e: Error) => onToast(e.message, 'err'))}>
              <FolderOpen className="w-3.5 h-3.5" /> Open folder
            </Button>
          )}
        </div>
        {project.exports.length === 0 ? (
          <div className="text-xs text-[var(--fg-muted)] py-3">
            No exported files in this folder yet. Pick takes in Production Script and click Export Picks.
          </div>
        ) : (
          <div className="divide-y divide-[var(--border)] rounded-xl border border-[var(--border)] overflow-hidden">
            {project.exports.map((ex) => (
              <div key={ex.name} className="px-3.5 py-2 flex items-center justify-between bg-[var(--bg)] text-xs font-mono">
                <span className="text-[var(--fg)]">{ex.name}</span>
                <span className="text-[var(--fg-muted)]">{(ex.size / 1024).toFixed(1)} KB</span>
              </div>
            ))}
          </div>
        )}
      </Card>

      <FolderPickerModal
        open={browseExport}
        initialPath={exportDir || project.root}
        title="Choose Default Export Folder"
        onClose={() => setBrowseExport(false)}
        onSelect={(p) => setExportDir(p)}
      />
    </div>
  )
}
