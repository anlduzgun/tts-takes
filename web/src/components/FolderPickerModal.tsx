import React, { useEffect, useState } from 'react'
import { ArrowUp, Folder, FolderPlus, HardDrive, Sparkles } from 'lucide-react'
import { api } from '@/lib/api'
import type { BrowseResult } from '@/types'
import { Badge, Button, Input, Modal } from './ui'

interface Props {
  open: boolean
  initialPath?: string
  title?: string
  selectLabel?: string
  onClose: () => void
  onSelect: (path: string) => void
}

export function FolderPickerModal({
  open,
  initialPath = '',
  title = 'Choose Folder',
  selectLabel = 'Use This Folder',
  onClose,
  onSelect,
}: Props) {
  const [data, setData] = useState<BrowseResult | null>(null)
  const [pathInput, setPathInput] = useState(initialPath)
  const [creating, setCreating] = useState(false)
  const [newFolderName, setNewFolderName] = useState('')
  const [error, setError] = useState('')

  const load = async (target: string) => {
    setError('')
    try {
      const res = await api.browseFs(target)
      setData(res)
      setPathInput(res.path)
    } catch (e) {
      setError((e as Error).message)
    }
  }

  useEffect(() => {
    if (open) void load(initialPath)
  }, [open, initialPath])

  const handleMkdir = async () => {
    if (!data || !newFolderName.trim()) return
    setError('')
    try {
      const res = await api.mkdirFs(data.path, newFolderName.trim())
      setNewFolderName('')
      setCreating(false)
      await load(res.path)
    } catch (e) {
      setError((e as Error).message)
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={title}
      subtitle="Browse your local folders without typing paths by hand."
      width="max-w-2xl"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={!data}
            onClick={() => {
              if (data) {
                onSelect(data.path)
                onClose()
              }
            }}
          >
            {selectLabel}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        {/* Bookmarks */}
        {data && (
          <div className="flex flex-wrap items-center gap-1.5">
            {data.bookmarks.map((b) => (
              <Button key={b.path} size="xs" variant="secondary" onClick={() => void load(b.path)}>
                <HardDrive className="w-3 h-3" />
                {b.label}
              </Button>
            ))}
            {data.parent && (
              <Button size="xs" variant="outline" onClick={() => void load(data.parent!)}>
                <ArrowUp className="w-3 h-3" />
                Up
              </Button>
            )}
            <Button size="xs" variant="ghost" className="ml-auto" onClick={() => setCreating((v) => !v)}>
              <FolderPlus className="w-3.5 h-3.5" />
              New Folder
            </Button>
          </div>
        )}

        {/* Path input */}
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            void load(pathInput)
          }}
        >
          <Input value={pathInput} onChange={(e) => setPathInput(e.target.value)} className="font-mono" />
          <Button type="submit" variant="secondary">
            Go
          </Button>
        </form>

        {/* Inline mkdir */}
        {creating && (
          <div className="flex items-center gap-2 p-2.5 rounded-lg bg-[var(--bg-subtle)] border border-[var(--border)]">
            <Input
              autoFocus
              placeholder="New folder name (e.g. ep05-voiceover)"
              value={newFolderName}
              onChange={(e) => setNewFolderName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault()
                  void handleMkdir()
                }
              }}
            />
            <Button variant="primary" size="sm" onClick={() => void handleMkdir()}>
              Create
            </Button>
          </div>
        )}

        {error && <div className="text-xs text-[var(--danger)] bg-[var(--danger-soft)] px-3 py-2 rounded-lg">{error}</div>}

        {/* Directory list */}
        <div className="border border-[var(--border)] rounded-xl max-h-72 overflow-y-auto divide-y divide-[var(--border)] bg-[var(--bg)]">
          {data?.dirs.length === 0 && <div className="p-6 text-center text-xs text-[var(--fg-muted)]">No subfolders here.</div>}
          {data?.dirs.map((d) => (
            <button
              key={d.path}
              type="button"
              onClick={() => void load(d.path)}
              className="w-full flex items-center justify-between px-3.5 py-2 text-left hover:bg-[var(--bg-subtle)] transition-colors cursor-pointer"
            >
              <span className="flex items-center gap-2.5 text-xs text-[var(--fg)] truncate">
                <Folder className="w-4 h-4 text-[var(--accent)] shrink-0" />
                <span className="truncate">{d.name}</span>
              </span>
              {d.is_project && (
                <Badge tone="local">
                  <Sparkles className="w-3 h-3" />
                  tts-takes project
                </Badge>
              )}
            </button>
          ))}
        </div>

        {data && (
          <div className="text-[11px] text-[var(--fg-muted)] font-mono truncate">
            Selected: <span className="text-[var(--fg)]">{data.path}</span>
          </div>
        )}
      </div>
    </Modal>
  )
}
