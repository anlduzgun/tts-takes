import React, { useEffect, useState } from 'react'
import { CheckCircle2, FolderOpen, Moon, Stethoscope, Sun } from 'lucide-react'
import { api } from '@/lib/api'
import { audioEngine } from '@/lib/audioEngine'
import type { Preferences } from '@/types'
import { FolderPickerModal } from '@/components/FolderPickerModal'
import { AgentConnectCard } from '@/components/shell/AgentConnectCard'
import { ModelStorageCard } from '@/components/shell/ModelStorageCard'
import { Badge, Button, Card, Input } from '@/components/ui'

interface Props {
  prefs: Preferences
  onUpdatePrefs: (patch: Partial<Preferences>) => Promise<void>
  onToast: (msg: string, tone?: 'ok' | 'err') => void
  /** Reload the Model Hub's engine list (after weights are deleted or the models folder changes). */
  onHubChanged?: () => void
}

export function SettingsView({ prefs, onUpdatePrefs, onToast, onHubChanged }: Props) {
  const [doctor, setDoctor] = useState<Record<string, unknown> | null>(null)
  const [lufs, setLufs] = useState(String(prefs.target_lufs))
  const [rootDir, setRootDir] = useState(prefs.default_project_root || '~/Documents')
  const [browseOpen, setBrowseOpen] = useState(false)

  useEffect(() => {
    void api.doctor().then(setDoctor).catch(() => {})
  }, [])

  const saveGeneral = async () => {
    const num = parseFloat(lufs)
    if (!Number.isFinite(num)) {
      onToast('Enter a valid target LUFS number (e.g. -18).', 'err')
      return
    }
    await onUpdatePrefs({ target_lufs: num, default_project_root: rootDir })
    audioEngine.setTargetLufs(num)
    onToast('Studio preferences saved.')
  }

  const engines = (doctor?.engines as Array<{
    name: string
    title: string
    provider_type: string
    installed: boolean
    models_ready: boolean
    configured: boolean | null
    running: boolean
  }>) || []

  return (
    <div className="max-w-4xl mx-auto p-6 space-y-6">
      <div>
        <h1 className="text-xl font-semibold text-[var(--fg)] tracking-tight">Studio Settings &amp; Diagnostics</h1>
        <p className="text-xs text-[var(--fg-muted)] mt-1">
          Configure audio defaults, workspace folder locations, and verify local/cloud runtime health.
        </p>
      </div>

      <Card className="p-5 space-y-4">
        <h2 className="text-sm font-semibold text-[var(--fg)]">Studio Preferences</h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-[var(--fg)]">Theme</label>
            <div className="flex gap-2">
              <Button
                variant={prefs.theme === 'dark' ? 'primary' : 'secondary'}
                onClick={() => void onUpdatePrefs({ theme: 'dark' })}
              >
                <Moon className="w-3.5 h-3.5" /> Dark Studio
              </Button>
              <Button
                variant={prefs.theme === 'light' ? 'primary' : 'secondary'}
                onClick={() => void onUpdatePrefs({ theme: 'light' })}
              >
                <Sun className="w-3.5 h-3.5" /> Light Studio
              </Button>
            </div>
          </div>

          <div className="space-y-1.5">
            <label className="text-xs font-medium text-[var(--fg)]">Default Level-Match Target (LUFS)</label>
            <Input value={lufs} onChange={(e) => setLufs(e.target.value)} className="font-mono" />
            <p className="text-[11px] text-[var(--fg-muted)]">Video narration standard is typically -16 to -20 LUFS.</p>
          </div>
        </div>

        <div className="space-y-1.5">
          <label className="text-xs font-medium text-[var(--fg)]">Default New Project Parent Folder</label>
          <div className="flex gap-2">
            <Input value={rootDir} onChange={(e) => setRootDir(e.target.value)} className="font-mono" />
            <Button variant="secondary" onClick={() => setBrowseOpen(true)}>
              <FolderOpen className="w-3.5 h-3.5" /> Browse
            </Button>
          </div>
        </div>

        <div className="flex justify-end">
          <Button variant="primary" onClick={() => void saveGeneral()}>
            Save Preferences
          </Button>
        </div>
      </Card>

      <ModelStorageCard
        modelsDir={prefs.models_dir}
        onUpdatePrefs={onUpdatePrefs}
        onToast={onToast}
        onHubChanged={() => {
          onHubChanged?.()
          void api.doctor().then(setDoctor).catch(() => {})
        }}
      />

      <AgentConnectCard />

      <Card className="p-5 space-y-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Stethoscope className="w-4 h-4 text-[var(--accent)]" />
            <h2 className="text-sm font-semibold text-[var(--fg)]">System Diagnostics</h2>
          </div>
          <Button size="xs" variant="secondary" onClick={() => void api.doctor().then(setDoctor)}>
            Refresh
          </Button>
        </div>

        {!doctor && (
          <div className="text-xs text-[var(--fg-muted)] py-6 text-center animate-pulse">
            Inspecting local environments, cached weights, and provider status...
          </div>
        )}

        {doctor && (
          <div className="space-y-3 text-xs">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 font-mono text-[11px]">
              <div className="p-2.5 rounded-lg bg-[var(--bg)] border border-[var(--border)]">
                <span className="text-[var(--fg-faint)]">tts-takes:</span> v{String(doctor.version)} (Python {String(doctor.python)})
              </div>
              <div className="p-2.5 rounded-lg bg-[var(--bg)] border border-[var(--border)] truncate" title={String(doctor.home)}>
                <span className="text-[var(--fg-faint)]">Home:</span> {String(doctor.home)}
              </div>
              <div className="p-2.5 rounded-lg bg-[var(--bg)] border border-[var(--border)] truncate" title={String(doctor.projects_file)}>
                <span className="text-[var(--fg-faint)]">Projects Registry:</span> {String(doctor.projects_file)}
              </div>
              <div className="p-2.5 rounded-lg bg-[var(--bg)] border border-[var(--border)]">
                <span className="text-[var(--fg-faint)]">Registered Projects:</span> {String(doctor.project_count)}
              </div>
            </div>

            <div className="divide-y divide-[var(--border)] rounded-xl border border-[var(--border)] overflow-hidden">
              {engines.map((e) => (
                <div key={e.name} className="px-3.5 py-2.5 flex items-center justify-between bg-[var(--bg)]">
                  <div>
                    <span className="font-medium text-[var(--fg)]">{e.title}</span>
                    <span className="ml-2 font-mono text-[11px] text-[var(--fg-faint)]">{e.name}</span>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <Badge tone={e.provider_type === 'cloud' ? 'cloud' : 'local'}>{e.provider_type}</Badge>
                    {e.provider_type === 'cloud' ? (
                      <Badge tone={e.configured ? 'local' : 'warn'}>{e.configured ? 'Key Configured' : 'Needs API Key'}</Badge>
                    ) : (
                      <>
                        <Badge tone={e.installed ? 'local' : 'neutral'}>{e.installed ? 'Env Installed' : 'Not Installed'}</Badge>
                        {e.installed && (
                          <Badge tone={e.models_ready ? 'local' : 'warn'}>
                            {e.models_ready ? (
                              <>
                                <CheckCircle2 className="w-3 h-3" /> Weights Ready
                              </>
                            ) : (
                              'Weights Missing'
                            )}
                          </Badge>
                        )}
                      </>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </Card>

      <FolderPickerModal
        open={browseOpen}
        initialPath={rootDir}
        title="Default Project Parent Folder"
        onClose={() => setBrowseOpen(false)}
        onSelect={(p) => setRootDir(p)}
      />
    </div>
  )
}
