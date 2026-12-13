import { useCallback, useEffect, useState } from 'react'
import { FolderInput, FolderOpen, HardDrive, RotateCcw, Trash2 } from 'lucide-react'
import { api } from '@/lib/api'
import { formatBytes, shortenHome } from '@/lib/bytes'
import { deleteNeedsSharedCache, deletionSummary, locationLabel } from '@/lib/engineState'
import type { HubStorage, HubStorageItem, Preferences } from '@/types'
import { FolderPickerModal } from '@/components/FolderPickerModal'
import { Badge, Button, Card } from '@/components/ui'

interface Props {
  /** prefs.models_dir: set when the user chose their own models folder. */
  modelsDir?: string | null
  onUpdatePrefs: (patch: Partial<Preferences>) => Promise<void>
  onToast: (msg: string, tone?: 'ok' | 'err') => void
  /** Reload the hub's engine list after weights were deleted or the folder changed. */
  onHubChanged?: () => void
}

const LOCATION_TONE: Record<string, 'local' | 'warn' | 'cloud' | 'accent' | 'neutral'> = {
  central: 'local',
  legacy_cache: 'warn',
  hf_cache: 'cloud',
  custom: 'accent',
}

/** Settings card: the models folder (open / change / reset), total disk footprint and a per-engine breakdown. */
export function ModelStorageCard({ modelsDir, onUpdatePrefs, onToast, onHubChanged }: Props) {
  const [storage, setStorage] = useState<HubStorage | null>(null)
  const [error, setError] = useState('')
  const [pickerOpen, setPickerOpen] = useState(false)
  const [confirmName, setConfirmName] = useState<string | null>(null)
  const [includeSharedHf, setIncludeSharedHf] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      const next = await api.hubStorage()
      setStorage(next)
      setError('')
      return next
    } catch (e) {
      setError((e as Error).message)
      return null
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const setFolder = async (dir: string | null) => {
    const before = storage?.models_root
    await onUpdatePrefs({ models_dir: dir }) // App toasts a failure
    const next = await load()
    onHubChanged?.()
    if (next && next.models_root !== before) {
      onToast(dir ? `New downloads go to ${shortenHome(next.models_root)}` : 'Models folder reset to the default')
    }
  }

  const removeItem = async (item: HubStorageItem, deleteSharedHf: boolean) => {
    setBusy(item.name)
    try {
      const hasEnv = item.installed || item.venv_bytes > 0
      if (hasEnv) {
        const r = await api.removeEngine(item.name, true, deleteSharedHf)
        onToast(
          deletionSummary(item.title, r.weights, {
            uninstalled: true,
            extraFreedBytes: r.venv_removed ? item.venv_bytes : 0,
          }),
        )
      } else {
        const r = await api.deleteEngineWeights(item.name, deleteNeedsSharedCache(item.weights_location))
        onToast(deletionSummary(item.title, r))
      }
      await load()
      onHubChanged?.()
    } catch (e) {
      onToast((e as Error).message, 'err')
    } finally {
      setBusy(null)
      setConfirmName(null)
      setIncludeSharedHf(false)
    }
  }

  const root = storage?.models_root ?? ''
  const items = (storage?.items ?? []).filter((i) => i.installed || i.weights_bytes > 0 || i.venv_bytes > 0)
  const weightsTotal = storage?.total_weights_bytes ?? 0
  const envTotal = storage?.total_venv_bytes ?? 0

  return (
    <Card className="p-5 space-y-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <HardDrive className="w-4 h-4 text-[var(--accent)]" />
          <h2 className="text-sm font-semibold text-[var(--fg)]">Model Storage</h2>
        </div>
        <Button size="xs" variant="secondary" onClick={() => void load()}>
          Refresh
        </Button>
      </div>

      {error && <div className="text-xs text-[var(--danger)] bg-[var(--danger-soft)] px-3 py-2 rounded-lg">{error}</div>}

      <div className="space-y-1.5">
        <div className="rounded-lg bg-[var(--bg)] border border-[var(--border)] p-3 flex flex-wrap items-center gap-2">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1.5 text-[11px] text-[var(--fg-faint)]">
              Models folder
              {modelsDir ? <Badge tone="accent">Custom</Badge> : <span>· default</span>}
            </div>
            <div className="font-mono text-xs text-[var(--fg)] truncate" title={root || undefined}>
              {storage ? shortenHome(root) : '…'}
            </div>
          </div>
          <Button
            size="xs"
            variant="secondary"
            disabled={!root}
            onClick={() => void api.revealFs(root).catch((e: Error) => onToast(e.message, 'err'))}
          >
            <FolderOpen className="w-3 h-3" /> Open in Finder
          </Button>
          <Button size="xs" variant="secondary" onClick={() => setPickerOpen(true)}>
            <FolderInput className="w-3 h-3" /> Change Folder
          </Button>
          {modelsDir && (
            <Button size="xs" variant="ghost" onClick={() => void setFolder(null)}>
              <RotateCcw className="w-3 h-3" /> Reset to default
            </Button>
          )}
        </div>
        <p className="text-[11px] text-[var(--fg-muted)]">
          Download &amp; Install puts weights here. Changing the folder doesn&apos;t move files already downloaded: move them
          yourself (older legacy caches are still found where they are).
        </p>
      </div>

      {storage && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-baseline gap-x-1.5 gap-y-0.5 text-xs">
            <span className="text-[var(--fg-muted)]">On disk</span>
            <span className="font-mono tabular-nums font-semibold text-[var(--fg)]">{formatBytes(weightsTotal + envTotal)}</span>
            <span className="font-mono tabular-nums text-[11px] text-[var(--fg-faint)]">
              · {formatBytes(weightsTotal)} weights · {formatBytes(envTotal)} isolated environments
            </span>
            {storage.engines_root && (
              <span className="text-[11px] text-[var(--fg-faint)] truncate" title={storage.engines_root}>
                · environments in <span className="font-mono">{shortenHome(storage.engines_root)}</span>
              </span>
            )}
          </div>

          {items.length === 0 ? (
            <div className="text-xs text-[var(--fg-muted)] rounded-lg bg-[var(--bg-subtle)]/50 px-3 py-2.5">
              Nothing downloaded yet. Install an engine from the Model Hub.
            </div>
          ) : (
            <div className="overflow-x-auto rounded-xl border border-[var(--border)]">
              <table className="w-full text-left text-xs border-collapse bg-[var(--bg)]">
                <thead>
                  <tr className="text-[11px] text-[var(--fg-faint)] border-b border-[var(--border)]">
                    <th className="py-2 px-3 font-medium">Engine</th>
                    <th className="py-2 px-3 font-medium text-right">Weights</th>
                    <th className="py-2 px-3 font-medium text-right">Env</th>
                    <th className="py-2 px-3 font-medium">Location</th>
                    <th className="py-2 px-3" />
                  </tr>
                </thead>
                <tbody>
                  {items.map((item) => {
                    const confirming = confirmName === item.name
                    const hasEnv = item.installed || item.venv_bytes > 0
                    const shared = deleteNeedsSharedCache(item.weights_location)
                    const freeing = hasEnv
                      ? shared
                        ? item.venv_bytes + (includeSharedHf ? item.weights_bytes : 0)
                        : item.venv_bytes + item.weights_bytes
                      : item.weights_bytes
                    return (
                      <tr key={item.name} className="border-b border-[var(--border)]/60 last:border-0">
                        <td className="py-2 px-3 max-w-[220px]">
                          <div className="font-medium text-[var(--fg)] truncate">{item.title}</div>
                          {item.weights_path && (
                            <button
                              type="button"
                              onClick={() => void api.revealFs(item.weights_path!).catch((e: Error) => onToast(e.message, 'err'))}
                              className="block max-w-full text-left font-mono text-[11px] text-[var(--fg-faint)] hover:text-[var(--fg)] truncate cursor-pointer"
                              title={`Open ${item.weights_path} in Finder`}
                            >
                              {shortenHome(item.weights_path)}
                            </button>
                          )}
                        </td>
                        <td className="py-2 px-3 text-right font-mono tabular-nums text-[11px] text-[var(--fg-muted)] whitespace-nowrap">
                          {item.weights_bytes > 0 ? formatBytes(item.weights_bytes) : '—'}
                        </td>
                        <td className="py-2 px-3 text-right font-mono tabular-nums text-[11px] text-[var(--fg-muted)] whitespace-nowrap">
                          {item.venv_bytes > 0 ? formatBytes(item.venv_bytes) : '—'}
                        </td>
                        <td className="py-2 px-3 whitespace-nowrap">
                          {item.weights_location !== 'none' && (
                            <Badge tone={LOCATION_TONE[item.weights_location] ?? 'neutral'}>{locationLabel(item.weights_location)}</Badge>
                          )}
                        </td>
                        <td className="py-2 px-3 text-right">
                          {confirming ? (
                            <div className="inline-flex flex-col items-end gap-1.5">
                              <span className="inline-flex items-center gap-1 whitespace-nowrap">
                                <span className="text-[11px] text-[var(--fg)] mr-1">
                                  {hasEnv
                                    ? `Uninstall${freeing > 0 ? ` (${formatBytes(freeing)})` : ''}?`
                                    : `Delete ${formatBytes(item.weights_bytes)}${shared ? ' from shared HF cache' : ''}?`}
                                </span>
                                <Button
                                  size="xs"
                                  variant="danger"
                                  disabled={busy === item.name}
                                  onClick={() => void removeItem(item, shared && includeSharedHf)}
                                >
                                  {busy === item.name ? 'Removing…' : hasEnv ? 'Uninstall' : 'Delete'}
                                </Button>
                                <Button
                                  size="xs"
                                  variant="ghost"
                                  disabled={busy === item.name}
                                  onClick={() => {
                                    setConfirmName(null)
                                    setIncludeSharedHf(false)
                                  }}
                                >
                                  Keep
                                </Button>
                              </span>
                              {hasEnv && shared && item.weights_bytes > 0 && (
                                <label className="inline-flex items-center gap-1.5 text-[11px] text-[var(--fg-muted)] cursor-pointer select-none whitespace-nowrap">
                                  <input
                                    type="checkbox"
                                    checked={includeSharedHf}
                                    disabled={busy === item.name}
                                    onChange={(e) => setIncludeSharedHf(e.target.checked)}
                                    className="accent-[var(--danger)]"
                                  />
                                  <span>Also delete {formatBytes(item.weights_bytes)} from shared HF cache</span>
                                </label>
                              )}
                            </div>
                          ) : (
                            <Button
                              size="xs"
                              variant="ghost"
                              disabled={busy !== null}
                              onClick={() => {
                                setIncludeSharedHf(false)
                                setConfirmName(item.name)
                              }}
                            >
                              <Trash2 className="w-3 h-3 text-[var(--danger)]" /> {hasEnv ? 'Uninstall' : 'Delete files'}
                            </Button>
                          )}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      <FolderPickerModal
        open={pickerOpen}
        initialPath={root || modelsDir || ''}
        title="Models Folder"
        selectLabel="Use This Folder"
        onClose={() => setPickerOpen(false)}
        onSelect={(p) => void setFolder(p)}
      />
    </Card>
  )
}
