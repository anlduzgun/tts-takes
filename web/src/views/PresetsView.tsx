import React, { useState } from 'react'
import { Bookmark, Plus, Trash2 } from 'lucide-react'
import { api } from '@/lib/api'
import type { HubEngine, Preset } from '@/types'
import { EngineControls } from '@/components/EngineControls'
import { Badge, Button, Card, EmptyState, Input, Modal, Select } from '@/components/ui'

interface Props {
  presets: Preset[]
  engines: HubEngine[]
  onRefresh: () => void
  onToast: (msg: string, tone?: 'ok' | 'err') => void
}

export function PresetsView({ presets, engines, onRefresh, onToast }: Props) {
  const runnable = engines.filter((e) => e.runnable)
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [engineName, setEngineName] = useState(runnable[0]?.name || 'gemini-tts')
  const [settings, setSettings] = useState<Record<string, unknown>>(runnable[0]?.defaults || {})
  const [tags, setTags] = useState('')

  const activeEngine = runnable.find((e) => e.name === engineName) || runnable[0]

  const handleSave = async () => {
    try {
      await api.savePreset({
        name,
        engine: engineName,
        settings,
        description,
        tags: tags
          .split(',')
          .map((t) => t.trim())
          .filter(Boolean),
      })
      onToast(`Preset "${name}" saved.`)
      setOpen(false)
      setName('')
      setDescription('')
      setTags('')
      onRefresh()
    } catch (e) {
      onToast((e as Error).message, 'err')
    }
  }

  return (
    <div className="max-w-5xl mx-auto p-6 space-y-6">
      <div className="flex items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold text-[var(--fg)] tracking-tight">Global Voice Presets</h1>
          <p className="text-xs text-[var(--fg-muted)] mt-1">
            Save your winning engine + voice + style-prompt recipes once and reuse them in any Notebook cell or Script Voice Cast.
          </p>
        </div>
        <Button
          variant="primary"
          onClick={() => {
            if (activeEngine) {
              setEngineName(activeEngine.name)
              setSettings({ ...activeEngine.defaults })
            }
            setOpen(true)
          }}
        >
          <Plus className="w-3.5 h-3.5" />
          New Preset
        </Button>
      </div>

      {presets.length === 0 ? (
        <EmptyState
          icon={<Bookmark className="w-5 h-5" />}
          title="No saved voice presets yet"
          description="Create one here or click 'Save as Preset' on any take inside your Audio Lab Notebook."
          action={
            <Button variant="primary" onClick={() => setOpen(true)}>
              <Plus className="w-3.5 h-3.5" /> Create First Preset
            </Button>
          }
        />
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {presets.map((p) => (
            <Card key={p.id} className="p-4 flex flex-col justify-between gap-3">
              <div className="space-y-2">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="text-sm font-semibold text-[var(--fg)]">{p.name}</div>
                    {p.description && <div className="text-xs text-[var(--fg-muted)] mt-0.5">{p.description}</div>}
                  </div>
                  <div className="flex items-center gap-1.5">
                    <Badge tone={p.provider_type === 'cloud' ? 'cloud' : 'local'}>{p.engine}</Badge>
                    <Button
                      size="xs"
                      variant="ghost"
                      onClick={async () => {
                        await api.deletePreset(p.id)
                        onToast(`Deleted preset "${p.name}".`)
                        onRefresh()
                      }}
                    >
                      <Trash2 className="w-3.5 h-3.5 text-[var(--danger)]" />
                    </Button>
                  </div>
                </div>
                <div className="rounded-lg bg-[var(--bg)] border border-[var(--border)] p-2.5 font-mono text-[11px] text-[var(--fg-muted)] space-y-0.5">
                  {Object.entries(p.settings)
                    .filter(([, v]) => v !== null && v !== '')
                    .map(([k, v]) => (
                      <div key={k} className="truncate">
                        <span className="text-[var(--fg-faint)]">{k}:</span> <span className="text-[var(--fg)]">{String(v)}</span>
                      </div>
                    ))}
                </div>
                {p.tags.length > 0 && (
                  <div className="flex flex-wrap gap-1">
                    {p.tags.map((t) => (
                      <Badge key={t}>#{t}</Badge>
                    ))}
                  </div>
                )}
              </div>
            </Card>
          ))}
        </div>
      )}

      <Modal
        open={open}
        onClose={() => setOpen(false)}
        title="Create Voice Preset"
        subtitle="Reusable across all Audio Lab projects."
        footer={
          <>
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button variant="primary" disabled={!name.trim()} onClick={() => void handleSave()}>
              Save Preset
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1">
              <label className="text-xs font-medium text-[var(--fg)]">Preset Name</label>
              <Input placeholder="e.g. Quiet Wonder Narrator" value={name} onChange={(e) => setName(e.target.value)} />
            </div>
            <div className="space-y-1">
              <label className="text-xs font-medium text-[var(--fg)]">Engine</label>
              <Select
                className="w-full"
                value={engineName}
                onChange={(e) => {
                  const next = e.target.value
                  setEngineName(next)
                  const found = runnable.find((x) => x.name === next)
                  setSettings({ ...(found?.defaults || {}) })
                }}
              >
                {runnable.map((e) => (
                  <option key={e.name} value={e.name}>
                    {e.title} ({e.provider_type})
                  </option>
                ))}
              </Select>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1">
              <label className="text-xs font-medium text-[var(--fg)]">Description</label>
              <Input placeholder="Optional note" value={description} onChange={(e) => setDescription(e.target.value)} />
            </div>
            <div className="space-y-1">
              <label className="text-xs font-medium text-[var(--fg)]">Tags (comma separated)</label>
              <Input placeholder="documentary, warm, tr" value={tags} onChange={(e) => setTags(e.target.value)} />
            </div>
          </div>
          {activeEngine && <EngineControls engine={activeEngine} settings={settings} onChange={setSettings} compact />}
        </div>
      </Modal>
    </div>
  )
}
