import { alt } from '@/lib/shortcuts'
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertCircle,
  AudioLines,
  ArrowDown,
  ArrowRight,
  ArrowUp,
  BookmarkPlus,
  BookOpen,
  Bot,
  ChevronsRight,
  ClipboardCopy,
  Dices,
  Eye,
  EyeOff,
  FileText,
  GitCompareArrows,
  GitFork,
  Loader2,
  MessageSquare,
  Plus,
  RotateCcw,
  Sparkles,
  Star,
  Trash2,
  X,
} from 'lucide-react'
import { api } from '@/lib/api'
import { audioEngine, useAudioSelector } from '@/lib/audioEngine'
import { toast } from '@/lib/toast'
import { onApp } from '@/lib/appEvents'
import { copyText } from '@/lib/clipboard'
import {
  buildNotebookCellBrief,
  formatAgentLabel,
  isAgentAuthor,
  openCritiques,
  type CritiqueFix,
} from '@/lib/agentBrief'
import type {
  ActiveTrack,
  AgentCritique,
  CompareItem,
  Job,
  Notebook,
  NotebookCell,
  NotebookOutput,
  Preset,
  ProjectState,
  SynthTarget,
} from '@/types'
import { Badge, Button, EmptyState, Input, Modal, cn } from '@/components/ui'
import { TakeLaneRow, type TakeLaneAction } from '@/components/takes/TakeLaneRow'
import { TakeLaneShimmer, type ShimmerStatus } from '@/components/takes/TakeLaneShimmer'
import { AgentCritiques } from '@/components/takes/AgentCritiques'
import { compareAB } from '@/components/takes/compareAB'
import { TweakDrawer, type TweakValues } from '@/components/takes/TweakDrawer'
import { buildLineage, computeDiffChips, randomSeed, type LineageNode } from '@/components/takes/diffChips'
import { useRovingTakes } from '@/components/takes/useRovingTakes'
import { SmartTextEditor } from '@/components/notebook/SmartTextEditor'
import { TargetPopover, newTargetId } from '@/components/notebook/TargetPopover'
import { BlindArena } from '@/components/notebook/BlindArena'
import { AddCellDivider, type AddableCellKind } from '@/components/notebook/AddCellDivider'

interface Props {
  project: ProjectState
  notebook: Notebook
  presets: Preset[]
  jobs: Job[]
  onReloadNotebook: () => void
  onReloadProject: () => void
  onReloadPresets: () => void
  onDeleteNotebook: () => void
  onGoToHub: () => void
  onToast: (msg: string, tone?: 'ok' | 'err') => void
  /** Navigate to a script line (used by the "In script · [04]" pill). */
  onOpenScriptLine?: (lineId: string) => void
}

const AUTOPLAY_KEY = 'tts:nb-autoplay'

/** "Warm · seed 42 (fork) (fork)" → "Warm". */
function baseLabel(label: string): string {
  let s = label || ''
  for (let i = 0; i < 6; i++) {
    const next = s.replace(/\s*\(fork\)\s*$/i, '').replace(/\s*·\s*seed\s+\d+\s*$/i, '')
    if (next === s) break
    s = next
  }
  return s.trim() || label
}

function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : String(e)
}

function parseTime(s: string | null | undefined): number | null {
  if (!s) return null
  const t = Date.parse(s)
  return Number.isFinite(t) ? t : null
}

const TARGET_RE = /target:([^:\s]+):(start|done|failed)/

/** Parse `target:{tid}:start|done|failed` log lines into a per-target status map. */
function targetStatuses(logs: string[] | undefined): Record<string, 'running' | 'done' | 'failed'> {
  const out: Record<string, 'running' | 'done' | 'failed'> = {}
  for (const line of logs || []) {
    const m = TARGET_RE.exec(line)
    if (!m) continue
    out[m[1]] = m[2] === 'start' ? 'running' : m[2] === 'done' ? 'done' : 'failed'
  }
  return out
}

function isActive(j: Job | undefined): boolean {
  return !j || j.status === 'queued' || j.status === 'running'
}

interface TrackedJob {
  jobId: string
  kind: 'run' | 'fork'
  cellId: string
  targetIds?: string[]
  parentOutputId?: string
  label?: string
  engine?: string
  providerType?: 'local' | 'cloud'
  started: number
  /** The job object returned by the POST (used until the SSE jobs list has it). */
  job?: Job
  /** Done; keep the shimmer until the reloaded notebook arrives. */
  awaiting?: boolean
  retry?: () => void
}

interface CellError {
  message: string
  retry?: () => void
}

function loadAutoplay(): Record<string, boolean> {
  try {
    return JSON.parse(localStorage.getItem(AUTOPLAY_KEY) || '{}') as Record<string, boolean>
  } catch {
    return {}
  }
}

export function NotebookView({
  project,
  notebook,
  presets,
  jobs,
  onReloadNotebook,
  onReloadProject,
  onReloadPresets,
  onDeleteNotebook,
  onGoToHub,
  onToast: _onToast,
  onOpenScriptLine,
}: Props) {
  const slotA = useAudioSelector((s) => s.slotA)
  const slotB = useAudioSelector((s) => s.slotB)

  // ---- Local copy of cells (optimistic UI), reconciled whenever props change ----
  const deletedRef = useRef<Set<string>>(new Set())
  const [cells, setCells] = useState<NotebookCell[]>(notebook.cells)
  useEffect(() => {
    setCells(notebook.cells.filter((c) => !deletedRef.current.has(c.id)))
  }, [notebook.cells])

  const [titleDraft, setTitleDraft] = useState(notebook.title)
  const [editingTitle, setEditingTitle] = useState(false)
  const [cellDrafts, setCellDrafts] = useState<Record<string, Partial<NotebookCell>>>({})
  const [showHiddenByCell, setShowHiddenByCell] = useState<Record<string, boolean>>({})
  const [editingMarkdown, setEditingMarkdown] = useState<Record<string, boolean>>({})
  const [noteDrafts, setNoteDrafts] = useState<Record<string, string>>({})
  const [noteEditing, setNoteEditing] = useState<string | null>(null)

  const [focusedId, setFocusedId] = useState<string | null>(null)
  const [details, setDetails] = useState<Record<string, boolean>>({})
  const [lastCellId, setLastCellId] = useState<string | null>(null)
  const playingCell = useAudioSelector(s => {
    const source = s.track?.review
    return s.playing && source?.projectId === project.id && 'cell' in source.target && source.target.notebook === notebook.id
      ? source.target.cell : null
  })
  const currentCell = cells.find(c => c.id === (playingCell ?? lastCellId)) ?? cells.find(c => c.kind === 'synth')
  const [tweak, setTweak] = useState<{ cellId: string; outId: string } | null>(null)
  const [targetPop, setTargetPop] = useState<{ cellId: string; editTargetId?: string } | null>(null)
  const [presetModal, setPresetModal] = useState<{ out: NotebookOutput } | null>(null)
  const [presetName, setPresetName] = useState('')
  const [presetDesc, setPresetDesc] = useState('')
  const [arenaPickerCellId, setArenaPickerCellId] = useState<string | null>(null)

  const [localJobs, setLocalJobs] = useState<Record<string, TrackedJob>>({})
  const [cellErrors, setCellErrors] = useState<Record<string, CellError>>({})
  const [autoPlay, setAutoPlay] = useState<Record<string, boolean>>(loadAutoplay)
  const [pendingFocus, setPendingFocus] = useState<string | null>(null)
  const [flashCell, setFlashCell] = useState<string | null>(null)
  const [now, setNow] = useState(() => Date.now())

  const textareaRefs = useRef<Record<string, HTMLTextAreaElement | null>>({})
  const pendingAutoplay = useRef<Record<string, Set<string>>>({})
  const seenActive = useRef<Set<string>>(new Set())
  const handled = useRef<Set<string>>(new Set())

  // Refs for async / keyboard handlers
  const cellsRef = useRef(cells)
  cellsRef.current = cells
  const draftsRef = useRef(cellDrafts)
  draftsRef.current = cellDrafts
  const autoPlayRef = useRef(autoPlay)
  autoPlayRef.current = autoPlay

  // Reset transient UI when switching notebooks
  useEffect(() => {
    setTweak(null)
    setTargetPop(null)
    setDetails({})
    setFocusedId(null)
    setCellDrafts({})
    setCellErrors({})
    setEditingTitle(false)
    setTitleDraft(notebook.title)
    deletedRef.current = new Set()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [notebook.id])

  const runnableEngines = useMemo(() => project.engines.filter((e) => e.runnable), [project.engines])
  const readyEngines = useMemo(
    () =>
      runnableEngines.filter(
        (e) => (e.provider_type === 'local' && e.installed) || (e.provider_type === 'cloud' && e.auth_status?.configured),
      ),
    [runnableEngines],
  )
  const engineByName = useMemo(() => new Map(project.engines.map((e) => [e.name, e])), [project.engines])

  const getCell = useCallback(
    (c: NotebookCell): NotebookCell => ({ ...c, ...(cellDrafts[c.id] || {}) }),
    [cellDrafts],
  )

  const patchLocalCell = (cid: string, patch: Partial<NotebookCell>) => {
    setCellDrafts((p) => ({ ...p, [cid]: { ...(p[cid] || {}), ...patch } }))
  }

  /** Persist a cell patch (explicit, or the cell's pending drafts). Optimistic; reloads only on failure. */
  const commitCell = useCallback(
    async (cid: string, explicitPatch?: Partial<NotebookCell>): Promise<boolean> => {
      const patch = explicitPatch ?? draftsRef.current[cid]
      if (!patch || Object.keys(patch).length === 0) return true
      setCells((cs) => cs.map((c) => (c.id === cid ? { ...c, ...patch } : c)))
      setCellDrafts((p) => {
        if (!p[cid]) return p
        const next = { ...p }
        if (!explicitPatch) {
          delete next[cid]
        } else {
          const rest: Partial<NotebookCell> = { ...next[cid] }
          for (const k of Object.keys(patch) as Array<keyof NotebookCell>) delete rest[k]
          next[cid] = rest
        }
        return next
      })
      try {
        await api.updateCell(project.id, notebook.id, cid, patch as Record<string, unknown>)
        return true
      } catch (e) {
        toast.error(errMsg(e))
        onReloadNotebook()
        return false
      }
    },
    [project.id, notebook.id, onReloadNotebook],
  )

  // ---- Output patches (optimistic star / hide / note / promoted_line) ----
  const patchOutputLocal = (cid: string, oid: string, patch: Partial<NotebookOutput>) => {
    setCells((cs) =>
      cs.map((c) =>
        c.id !== cid ? c : { ...c, outputs: (c.outputs || []).map((o) => (o.id === oid ? { ...o, ...patch } : o)) },
      ),
    )
  }

  const patchOutput = async (cid: string, out: NotebookOutput, patch: { starred?: boolean; hidden?: boolean; note?: string }) => {
    const prev: Partial<NotebookOutput> = {}
    if (patch.starred !== undefined) prev.starred = out.starred
    if (patch.hidden !== undefined) prev.hidden = out.hidden
    if (patch.note !== undefined) prev.note = out.note
    patchOutputLocal(cid, out.id, patch)
    try {
      await api.patchOutput(project.id, notebook.id, cid, out.id, patch)
    } catch (e) {
      patchOutputLocal(cid, out.id, prev)
      toast.error(`Couldn't update take: ${errMsg(e)}`)
    }
  }

  // ---- Jobs: runs + forks for this notebook ----
  const tracked = useMemo(() => {
    const byId = new Map(jobs.map((j) => [j.id, j]))
    const list: Array<{ info: TrackedJob; job: Job | undefined }> = []
    const seen = new Set<string>()
    for (const info of Object.values(localJobs)) {
      seen.add(info.jobId)
      list.push({ info, job: byId.get(info.jobId) ?? info.job })
    }
    for (const j of jobs) {
      if (seen.has(j.id)) continue
      const meta = j.meta || {}
      if (meta.notebook_id !== notebook.id) continue
      const rawCid = meta.cell_id
      const cid = typeof rawCid === 'string' ? rawCid : ''
      if (!cid) continue
      const started = parseTime(j.created) ?? Date.now()
      if (j.kind === 'synth_cell') list.push({ info: { jobId: j.id, kind: 'run', cellId: cid, started }, job: j })
      else if (j.kind === 'fork_output') {
        const rawParent = meta.parent_output_id
        list.push({
          info: {
            jobId: j.id,
            kind: 'fork',
            cellId: cid,
            started,
            parentOutputId: typeof rawParent === 'string' ? rawParent : undefined,
          },
          job: j,
        })
      }
    }
    return list
  }, [jobs, localJobs, notebook.id])

  const visibleJobs = useMemo(() => tracked.filter(({ info, job }) => isActive(job) || info.awaiting), [tracked])
  const anyActive = visibleJobs.length > 0

  // Completion / failure handling
  useEffect(() => {
    let reload = false
    const doneIds: string[] = []
    const failedIds: string[] = []
    for (const { info, job } of tracked) {
      if (!job) continue
      if (isActive(job)) {
        seenActive.current.add(info.jobId)
        continue
      }
      if (handled.current.has(info.jobId)) continue
      if (!seenActive.current.has(info.jobId) && !localJobs[info.jobId]) continue // old history
      handled.current.add(info.jobId)
      if (job.status === 'done') {
        reload = true
        doneIds.push(info.jobId)
        if (autoPlayRef.current[info.cellId]) {
          const cell = cellsRef.current.find((c) => c.id === info.cellId)
          pendingAutoplay.current[info.cellId] = new Set((cell?.outputs || []).map((o) => o.id))
        }
        setCellErrors((p) => {
          if (!p[info.cellId]) return p
          const n = { ...p }
          delete n[info.cellId]
          return n
        })
      } else {
        failedIds.push(info.jobId)
        setCellErrors((p) => ({
          ...p,
          [info.cellId]: {
            message: job.error || job.message || (info.kind === 'fork' ? 'Fork failed' : 'Synthesis failed'),
            retry: info.retry,
          },
        }))
      }
    }
    if (doneIds.length || failedIds.length) {
      setLocalJobs((p) => {
        const n = { ...p }
        for (const id of doneIds) if (n[id]) n[id] = { ...n[id], awaiting: true }
        for (const id of failedIds) delete n[id]
        return n
      })
    }
    if (reload) onReloadNotebook()
  }, [tracked, localJobs, onReloadNotebook])

  // Fresh notebook arrived → drop "awaiting" shimmers, fire auto-play.
  useEffect(() => {
    setLocalJobs((p) => {
      const keys = Object.keys(p).filter((k) => p[k].awaiting)
      if (!keys.length) return p
      const n = { ...p }
      for (const k of keys) delete n[k]
      return n
    })
  }, [notebook.cells])

  useEffect(() => {
    for (const [cid, known] of Object.entries(pendingAutoplay.current)) {
      const cell = cells.find((c) => c.id === cid)
      const fresh = (cell?.outputs || []).filter((o) => !known.has(o.id) && !o.hidden)
      if (fresh.length) {
        delete pendingAutoplay.current[cid]
        audioEngine.play(makeTrack(fresh[0]))
        setFocusedId(fresh[0].id)
      }
    }
  }, [cells, project.id])

  // Elapsed timer tick
  useEffect(() => {
    if (!anyActive) return
    const t = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(t)
  }, [anyActive])

  // ---- Lineage rows per synth cell ----
  const rowsByCell = useMemo(() => {
    const map: Record<string, Array<LineageNode<NotebookOutput>>> = {}
    for (const c of cells) {
      if (c.kind !== 'synth') continue
      const showHidden = Boolean(showHiddenByCell[c.id])
      const outs = (c.outputs || []).filter((o) => showHidden || !o.hidden)
      map[c.id] = buildLineage(outs, (o) => o.id, (o) => o.parent)
    }
    return map
  }, [cells, showHiddenByCell])

  const outIndex = useMemo(() => {
    const m = new Map<string, { cellId: string; out: NotebookOutput; track: ActiveTrack }>()
    for (const c of cells) {
      const positions = new Map((rowsByCell[c.id] || []).map((node, i) => [node.id, i + 1]))
      for (const out of c.outputs || []) {
        const number = positions.get(out.id)
        const track: ActiveTrack = {
          id: `nb:${project.id}:${notebook.id}:${c.id}:${out.id}`,
          title: [number && `#${number}`, out.label || out.engine || out.id].filter(Boolean).join(' · '),
          subtitle: [out.engine, out.settings?.voice].filter(Boolean).join(' · '),
          engine: out.engine,
          providerType: out.provider_type,
          url: `/api/projects/${project.id}/audio/${out.file}`,
          lufs: out.lufs,
          peakDb: out.peak_db,
          dur: out.dur,
          outline: out.outline,
          review: { projectId: project.id, target: { notebook: notebook.id, cell: c.id, output: out.id } },
          regions: out.regions,
        }
        m.set(out.id, { cellId: c.id, out, track })
      }
    }
    return m
  }, [cells, rowsByCell, project.id, notebook.id])

  const makeTrack = (out: NotebookOutput) => outIndex.get(out.id)!.track

  // Hidden rows and new forks change the displayed numbers. Keep pinned and queued labels in sync.
  useEffect(() => {
    audioEngine.updateTracks((track) => {
      const target = track.review?.target
      if (!target || !('output' in target)) return track
      const latest = outIndex.get(target.output)?.track
      return latest?.id === track.id && latest.title !== track.title ? latest : track
    })
  }, [outIndex])

  const flatIds = useMemo(() => {
    const ids: string[] = []
    for (const c of cells) for (const n of rowsByCell[c.id] || []) ids.push(n.id)
    return ids
  }, [cells, rowsByCell])

  // ---- Actions ----
  const handleRunCell = useCallback(
    async (cid: string, targetIds?: string[], overrideTargets?: SynthTarget[]) => {
      const raw = cellsRef.current.find((c) => c.id === cid)
      if (!raw) return
      const merged: NotebookCell = {
        ...raw,
        ...(draftsRef.current[cid] || {}),
        ...(overrideTargets ? { targets: overrideTargets } : {}),
      }
      if (!merged.text?.trim()) {
        toast.error('Write some narration text in the cell first.')
        textareaRefs.current[cid]?.focus()
        return
      }
      if (!merged.targets || merged.targets.length === 0) {
        toast.error('Add at least one model target to this cell first.')
        setTargetPop({ cellId: cid })
        return
      }
      const d = draftsRef.current[cid]
      if (d && Object.keys(d).length) {
        const ok = await commitCell(cid)
        if (!ok) return
      }
      setCellErrors((p) => {
        if (!p[cid]) return p
        const n = { ...p }
        delete n[cid]
        return n
      })
      try {
        const job = await api.runCell(project.id, notebook.id, cid, targetIds)
        const ids = targetIds ?? merged.targets.map((t) => t.id)
        setLocalJobs((p) => ({
          ...p,
          [job.id]: {
            jobId: job.id,
            kind: 'run',
            cellId: cid,
            targetIds: ids,
            started: Date.now(),
            job,
            retry: () => void handleRunCellRef.current(cid, targetIds),
          },
        }))
      } catch (e) {
        setCellErrors((p) => ({ ...p, [cid]: { message: errMsg(e), retry: () => void handleRunCellRef.current(cid, targetIds) } }))
      }
    },
    [project.id, notebook.id, commitCell],
  )
  const handleRunCellRef = useRef(handleRunCell)
  handleRunCellRef.current = handleRunCell

  const startFork = async (cellId: string, out: NotebookOutput, body: Record<string, unknown>, label: string, engine: string) => {
    const eng = engineByName.get(engine)
    const job = await api.forkOutput(project.id, notebook.id, cellId, out.id, body)
    setLocalJobs((p) => ({
      ...p,
      [job.id]: {
        jobId: job.id,
        kind: 'fork',
        cellId,
        parentOutputId: out.id,
        label,
        engine,
        providerType: eng?.provider_type,
        started: Date.now(),
        job,
        retry: () => {
          void startFork(cellId, out, body, label, engine).catch((e) => toast.error(errMsg(e)))
        },
      },
    }))
  }

  const reroll = async (cellId: string, out: NotebookOutput) => {
    const eng = out.engine ? engineByName.get(out.engine) : undefined
    if (eng && !eng.capabilities?.seed) {
      toast.info(`${eng.title} is deterministic — a new seed gives the same take. Use Tweak (F) instead.`)
      return
    }
    const seed = randomSeed()
    const label = `${baseLabel(out.label)} · seed ${seed}`
    try {
      await startFork(cellId, out, { seed, label, note: 're-roll' }, label, out.engine || '')
    } catch (e) {
      toast.error(errMsg(e))
    }
  }

  const generateTweak = async (cellId: string, out: NotebookOutput, v: TweakValues) => {
    const label = v.label || baseLabel(out.label)
    try {
      await startFork(
        cellId,
        out,
        { engine: v.engine, settings: v.settings, text: v.text, seed: v.seed, label, note: v.note },
        label,
        v.engine,
      )
      setTweak(null)
    } catch (e) {
      toast.error(errMsg(e))
    }
  }

  /** "Try fix" on an agent critique: fork the take with only the suggested changes; the rationale becomes its origin. */
  const tryCritiqueFix = async (cellId: string, out: NotebookOutput, c: AgentCritique, fix: CritiqueFix) => {
    const body: Record<string, unknown> = { ...fix, origin: `Fix: ${c.summary}`, note: '' }
    await startFork(cellId, out, body, `${baseLabel(out.label)} · fix`, fix.engine || out.engine || '')
  }

  const copyCellBrief = async (cell: NotebookCell) => {
    const ok = await copyText(buildNotebookCellBrief(project, notebook, cell))
    if (ok) toast.info('Agent brief copied — paste into Claude, Codex, or Antigravity')
    else toast.error('Couldn’t copy the brief to the clipboard.')
  }

  const promote = async (cellId: string, out: NotebookOutput) => {
    if (out.promoted_line) {
      if (onOpenScriptLine) onOpenScriptLine(out.promoted_line)
      else toast.info(`Already in the script as line [${out.promoted_line}].`)
      return
    }
    try {
      const res = await api.promoteCell(project.id, notebook.id, cellId, out.id)
      patchOutputLocal(cellId, out.id, { promoted_line: res.line })
      onReloadProject()
    } catch (e) {
      toast.error(errMsg(e))
    }
  }

  const pinA = (out: NotebookOutput) => audioEngine.setSlot('A', makeTrack(out))
  const pinB = (out: NotebookOutput) => {
    const track = makeTrack(out)
    audioEngine.setSlot('B', track)
  }

  const toggleHide = (cellId: string, out: NotebookOutput) => {
    const hiding = !out.hidden
    if (hiding && !showHiddenByCell[cellId] && focusedId === out.id) {
      const idx = flatIds.indexOf(out.id)
      setFocusedId(flatIds[idx + 1] ?? flatIds[idx - 1] ?? null)
    }
    void patchOutput(cellId, out, { hidden: hiding })
  }

  const deleteCell = async (cell: NotebookCell) => {
    const index = cellsRef.current.findIndex((c) => c.id === cell.id)
    const snapshot = getCell(cell)
    deletedRef.current.add(cell.id)
    setCells((cs) => cs.filter((c) => c.id !== cell.id))
    if (tweak?.cellId === cell.id) setTweak(null)
    if (targetPop?.cellId === cell.id) setTargetPop(null)
    try {
      await api.deleteCell(project.id, notebook.id, cell.id)
    } catch (e) {
      deletedRef.current.delete(cell.id)
      toast.error(errMsg(e))
      onReloadNotebook()
      return
    }
    toast.undo('Cell deleted', async () => {
      try {
        deletedRef.current.delete(cell.id)
        await api.restoreCell(project.id, notebook.id, snapshot, Math.max(0, index))
        setCells((cs) => {
          if (cs.some((c) => c.id === cell.id)) return cs
          const next = [...cs]
          next.splice(Math.min(Math.max(0, index), next.length), 0, snapshot)
          return next
        })
        onReloadNotebook()
      } catch (e) {
        deletedRef.current.add(cell.id)
        toast.error(`Couldn't restore cell: ${errMsg(e)}`)
      }
    })
  }

  const moveCell = async (cid: string, dir: -1 | 1) => {
    setCells((cs) => {
      const i = cs.findIndex((c) => c.id === cid)
      const j = i + dir
      if (i < 0 || j < 0 || j >= cs.length) return cs
      const next = [...cs]
      ;[next[i], next[j]] = [next[j], next[i]]
      return next
    })
    try {
      await api.moveCell(project.id, notebook.id, cid, dir)
    } catch (e) {
      toast.error(errMsg(e))
      onReloadNotebook()
    }
  }

  const adding = useRef(false)
  const [addingCell, setAddingCell] = useState(false)
  const addCell = useCallback(
    async (kind: AddableCellKind, afterId?: string | null) => {
      if (adding.current) return
      let data: Record<string, unknown> | undefined
      const cs = cellsRef.current
      if (kind === 'synth') {
        const end = afterId ? cs.findIndex((c) => c.id === afterId) : cs.length - 1
        for (let i = end; i >= 0; i--) {
          const c = cs[i]
          if (c?.kind === 'synth' && c.targets && c.targets.length) {
            data = { targets: c.targets.map((t) => ({ ...t, id: newTargetId() })) }
            break
          }
        }
      }
      try {
        adding.current = true
        setAddingCell(true)
        const res = await api.addCell(project.id, notebook.id, kind, afterId ?? undefined, data)
        setCells((prev) => {
          if (prev.some((c) => c.id === res.cell.id)) return prev
          const next = [...prev]
          const at = afterId ? next.findIndex((c) => c.id === afterId) + 1 : next.length
          next.splice(at <= 0 ? next.length : at, 0, res.cell)
          return next
        })
        if (kind === 'markdown') setEditingMarkdown((p) => ({ ...p, [res.cell.id]: true }))
        setPendingFocus(res.cell.id)
        onReloadNotebook()
      } catch (e) {
        toast.error(`Couldn’t add cell. ${errMsg(e)}`)
      } finally {
        adding.current = false
        setAddingCell(false)
      }
    },
    [project.id, notebook.id, onReloadNotebook],
  )

  // Focus newly created / requested cells
  useEffect(() => {
    if (!pendingFocus) return
    const el = document.getElementById(`nb-cell-${pendingFocus}`)
    if (!el) return
    el.scrollIntoView({ behavior: 'smooth', block: 'center' })
    const ta = textareaRefs.current[pendingFocus]
    if (ta) ta.focus({ preventScroll: true })
    setFlashCell(pendingFocus)
    setPendingFocus(null)
  }, [pendingFocus, cells])

  useEffect(() => {
    if (!flashCell) return
    const timer = window.setTimeout(() => setFlashCell(null), 1200)
    return () => window.clearTimeout(timer)
  }, [flashCell])

  // App-level commands
  useEffect(() => {
    const offAdd = onApp('tts:add-cell', (d) => void addCell(d?.kind || 'synth', null))
    const offFocus = onApp('tts:focus-cell', (d) => {
      if (d?.cellId) setPendingFocus(d.cellId)
    })
    return () => {
      offAdd()
      offFocus()
    }
  }, [addCell])

  // ---- Roving keyboard focus ----
  useRovingTakes({
    ids: flatIds,
    focusedId,
    setFocusedId: (id) => {
      setFocusedId(id)
      if (id) {
        const hit = outIndex.get(id)
        if (hit) setLastCellId(hit.cellId)
      }
    },
    enabled: !presetModal && !arenaPickerCellId,
    handlers: {
      star: (id) => {
        const hit = outIndex.get(id)
        if (hit) void patchOutput(hit.cellId, hit.out, { starred: !hit.out.starred })
      },
      hide: (id) => {
        const hit = outIndex.get(id)
        if (hit) toggleHide(hit.cellId, hit.out)
      },
      tweak: (id) => {
        const hit = outIndex.get(id)
        if (hit) setTweak({ cellId: hit.cellId, outId: id })
      },
      reroll: (id) => {
        const hit = outIndex.get(id)
        if (hit) void reroll(hit.cellId, hit.out)
      },
      pinA: (id) => {
        const hit = outIndex.get(id)
        if (hit) pinA(hit.out)
      },
      pinB: (id) => {
        const hit = outIndex.get(id)
        if (hit) pinB(hit.out)
      },
      playNth: (n, cur) => {
        const cid =
          (cur && outIndex.get(cur)?.cellId) ||
          cells.find(c => c.id === lastCellId)?.id ||
          cells.find((c) => c.kind === 'synth' && (rowsByCell[c.id] || []).length)?.id
        if (!cid) return
        const node = (rowsByCell[cid] || [])[n - 1]
        if (!node) return
        setFocusedId(node.id)
        audioEngine.play(makeTrack(node.item))
      },
    },
  })

  const toggleAutoplay = (cid: string) => {
    setAutoPlay((p) => {
      const next = { ...p, [cid]: !p[cid] }
      if (!next[cid]) delete next[cid]
      try {
        localStorage.setItem(AUTOPLAY_KEY, JSON.stringify(next))
      } catch {
        // storage unavailable — keep in memory
      }
      return next
    })
  }

  const saveTargets = async (cid: string, editId: string | undefined, saved: SynthTarget[], run: boolean) => {
    const raw = cellsRef.current.find((c) => c.id === cid)
    if (!raw) return
    const existing = { ...raw, ...(draftsRef.current[cid] || {}) }.targets || []
    const next = editId ? existing.map((t) => (t.id === editId ? saved[0] : t)) : [...existing, ...saved]
    setTargetPop(null)
    const ok = await commitCell(cid, { targets: next })
    if (ok && run) {
      await handleRunCell(
        cid,
        saved.map((t) => t.id),
        next,
      )
    }
  }

  const allOutputs = useMemo(() => {
    const items: Array<{ cellId: string; cellTitle: string; out: NotebookOutput }> = []
    for (const c of cells) {
      if (c.kind !== 'synth') continue
      for (const o of c.outputs || []) if (!o.hidden) items.push({ cellId: c.id, cellTitle: c.title, out: o })
    }
    return items
  }, [cells])

  // ---- Render helpers ----
  const cellHeaderButtons = (cell: NotebookCell, idx: number) => (
    <>
      <Button size="xs" variant="ghost" disabled={idx === 0} onClick={() => void moveCell(cell.id, -1)} title="Move up">
        <ArrowUp className="w-3 h-3" />
      </Button>
      <Button
        size="xs"
        variant="ghost"
        disabled={idx === cells.length - 1}
        onClick={() => void moveCell(cell.id, 1)}
        title="Move down"
      >
        <ArrowDown className="w-3 h-3" />
      </Button>
    </>
  )

  const deleteButton = (cell: NotebookCell) => (
    <Button size="xs" variant="ghost" onClick={() => void deleteCell(cell)} title="Delete cell">
      <Trash2 className="w-3 h-3 text-[var(--danger)]" />
    </Button>
  )

  const renderShimmersForParent = (cellId: string, parentId: string | null, depth: number) =>
    visibleJobs
      .filter(({ info }) => info.kind === 'fork' && info.cellId === cellId && (info.parentOutputId ?? null) === parentId)
      .map(({ info, job }) => (
        <TakeLaneShimmer
          key={info.jobId}
          label={info.label || 'Fork'}
          engine={info.engine}
          providerType={info.providerType}
          status={info.awaiting ? 'done' : job?.status === 'running' ? 'running' : 'queued'}
          elapsed={(now - info.started) / 1000}
          depth={depth}
        />
      ))

  const renderSynthCell = (rawCell: NotebookCell, idx: number) => {
    const cell = getCell(rawCell)
    const rows = rowsByCell[cell.id] || []
    const allOuts = cell.outputs || []
    const showHidden = Boolean(showHiddenByCell[cell.id])
    const hiddenCount = allOuts.filter((o) => o.hidden).length
    const runs = visibleJobs.filter(({ info }) => info.kind === 'run' && info.cellId === cell.id)
    const isRunning = runs.some(({ job, info }) => isActive(job) && !info.awaiting)
    const err = cellErrors[cell.id]
    const maxDur = cell.max ?? null
    const maxSeen = Math.max(0, ...rows.map((n) => n.item.dur || 0), details[cell.id] ? maxDur || 0 : 0)
    const timeScaleMax = maxSeen > 0 ? maxSeen * 1.05 : undefined
    const visibleOutIds = new Set(rows.map((r) => r.id))
    const orphanForks = visibleJobs.filter(
      ({ info }) =>
        info.kind === 'fork' && info.cellId === cell.id && info.parentOutputId && !visibleOutIds.has(info.parentOutputId),
    )
    const runTargets = cell.targets || []
    const popEditTarget = targetPop?.cellId === cell.id && targetPop.editTargetId
      ? runTargets.find((t) => t.id === targetPop.editTargetId) || null
      : null

    return (
      <section
        key={cell.id}
        id={`nb-cell-${cell.id}`}
        onFocusCapture={() => setLastCellId(cell.id)}
        onPointerDownCapture={() => setLastCellId(cell.id)}
        className={cn(
          'tt-cell rounded-2xl bg-[var(--bg-elevated)] border p-4 lg:p-5 space-y-3 transition-colors',
          currentCell?.id === cell.id && 'tt-current',
          isRunning ? 'border-[var(--accent)]/50' : flashCell === cell.id ? 'border-[var(--accent)]/40' : 'border-transparent',
        )}
      >
        {/* Header */}
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono text-[11px] font-semibold text-[var(--accent)] shrink-0">#{idx + 1}</span>
          {isAgentAuthor(cell.by) && (
            <span
              title={`Cell added by ${formatAgentLabel(cell.by as string)} (agent)`}
              className="shrink-0 inline-flex items-center gap-0.5 px-1 rounded text-[10px] font-medium leading-4 bg-[var(--accent-soft)] text-[var(--accent)]"
            >
              <Bot className="w-2.5 h-2.5" aria-hidden /> {formatAgentLabel(cell.by as string)}
            </span>
          )}
          <input
            value={cell.title || ''}
            onChange={(e) => patchLocalCell(cell.id, { title: e.target.value })}
            onBlur={() => void commitCell(cell.id)}
            placeholder="Experiment title…"
            className="bg-transparent text-sm font-medium text-[var(--fg-muted)] focus:outline-none min-w-32 flex-1"
          />
          <div className="flex flex-wrap items-center gap-1">
            <Button
              variant={details[cell.id] ? 'secondary' : 'ghost'}
              aria-pressed={Boolean(details[cell.id])}
              title="Measurements, duration, auto-play and cell controls"
              onClick={() => setDetails(prev => ({ ...prev, [cell.id]: !prev[cell.id] }))}
            >
              <AudioLines size={15} /> Details
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => void copyCellBrief(cell)}
              title="Copy brief · this cell, its takes and your notes as Markdown for any agent (Claude Code, Codex, Gemini, Antigravity, Cursor)"
              aria-label="Copy brief"
            >
              <ClipboardCopy size={15} />
            </Button>
            <Button
              size="sm"
              variant="ghost"
              className={rows.length < 2 ? 'hidden' : undefined}
              disabled={rows.length === 0}
              onClick={() => audioEngine.playQueue(rows.map((r) => makeTrack(r.item)))}
              title="Play every visible take in order"
            >
              <ChevronsRight className="w-3.5 h-3.5" /> Play All
            </Button>
            <Button
              size="sm"
              variant="primary"
              disabled={isRunning}
              onClick={() => void handleRunCell(cell.id)}
              title="Generate takes (⇧↵)"
            >
              {isRunning ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
              {isRunning ? 'Running…' : 'Run'}
            </Button>
          </div>
        </div>
        {details[cell.id] && (
          <div className="flex flex-wrap items-center gap-2 py-1">
            <label className="flex items-center gap-1 text-[11px] text-[var(--fg-muted)] mr-1" title="Target duration in seconds. Longer takes are highlighted.">
              Max
              <input
                type="number"
                step="0.1"
                min="0.5"
                placeholder="—"
                value={cell.max ?? ''}
                onChange={(e) => patchLocalCell(cell.id, { max: e.target.value ? parseFloat(e.target.value) : null })}
                onBlur={() => void commitCell(cell.id)}
                className="w-12 h-6 px-1.5 font-mono text-[11px] rounded bg-[var(--bg-subtle)] text-[var(--fg)] focus:outline-none focus:ring-1 focus:ring-[var(--accent)]"
              />
              s
            </label>
            <button
              type="button"
              onClick={() => toggleAutoplay(cell.id)}
              title="Auto-play the first new take when this cell finishes running"
              className={cn(
                'h-6.5 px-2 rounded-md text-[11px] cursor-pointer inline-flex items-center gap-1',
                autoPlay[cell.id]
                  ? 'bg-[var(--accent-soft)] text-[var(--accent)]'
                  : 'text-[var(--fg-muted)] hover:text-[var(--fg)] hover:bg-[var(--bg-subtle)]',
              )}
            >
              <span
                className={cn(
                  'w-1.5 h-1.5 rounded-full',
                  autoPlay[cell.id] ? 'bg-[var(--accent)]' : 'bg-[var(--fg-faint)]',
                )}
              />
              Auto-play
            </button>
            <div className="ml-auto flex gap-1">{cellHeaderButtons(cell, idx)}{deleteButton(cell)}</div>
          </div>
        )}

        {/* Text */}
        <SmartTextEditor
          value={cell.text || ''}
          onChange={(v) => patchLocalCell(cell.id, { text: v })}
          onBlur={() => void commitCell(cell.id)}
          onRun={() => void handleRunCell(cell.id)}
          max={maxDur}
          placeholder="Type a line to hear it…"
          details={details[cell.id]}
          textareaRef={(el) => {
            textareaRefs.current[cell.id] = el
          }}
        />

        {/* Targets bar + anchored popover */}
        <div className="relative">
          <div className="flex flex-wrap items-center gap-1.5" data-popover-anchor>

            {runTargets.map((t) => {
              const eng = engineByName.get(t.engine)
              const isCloud = eng?.provider_type === 'cloud'
              return (
                <div
                  key={t.id}
                  className={cn(
                    'group/chip inline-flex items-center gap-1 pl-2 pr-0.5 h-6.5 rounded-md bg-[var(--bg-subtle)] text-xs',
                    targetPop?.editTargetId === t.id && 'ring-1 ring-[var(--accent)]',
                  )}
                >
                  <span className={cn('w-1.5 h-1.5 rounded-full', isCloud ? 'bg-[var(--cloud)]' : 'bg-[var(--local)]')} />
                  <button
                    type="button"
                    onClick={(e) => {
                      if (e.altKey) {
                        const copy: SynthTarget = { ...t, id: newTargetId(), label: `${t.label} copy` }
                        const list = [...runTargets]
                        list.splice(list.indexOf(t) + 1, 0, copy)
                        void commitCell(cell.id, { targets: list })
                        return
                      }
                      setTargetPop({ cellId: cell.id, editTargetId: t.id })
                    }}
                    className="font-medium text-[var(--fg)] hover:text-[var(--accent)] cursor-pointer"
                    title={`Edit target (${alt}-click duplicates)`}
                  >
                    {t.label}
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleRunCell(cell.id, [t.id])}
                    className="p-1 rounded text-[var(--fg-faint)] hover:text-[var(--accent)] cursor-pointer"
                    title="Generate new take with this target"
                    aria-label="Generate new take with this target"
                  >
                    <Sparkles className="w-2.5 h-2.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => void commitCell(cell.id, { targets: runTargets.filter((x) => x.id !== t.id) })}
                    className="p-1 rounded text-[var(--fg-faint)] hover:text-[var(--danger)] cursor-pointer opacity-0 group-hover/chip:opacity-100"
                    title="Remove target"
                  >
                    <X className="w-2.5 h-2.5" />
                  </button>
                </div>
              )
            })}
            <button
              type="button"
              onClick={() =>
                setTargetPop((p) => (p && p.cellId === cell.id && !p.editTargetId ? null : { cellId: cell.id }))
              }
              title="Choose a voice, model and settings to try on this line"
              className="inline-flex items-center gap-1 h-6.5 px-2 rounded-md text-[11px] text-[var(--fg-muted)] hover:text-[var(--accent)] hover:bg-[var(--accent-soft)] cursor-pointer"
            >
              <Plus className="w-3 h-3" /> Add voice
            </button>
            {hiddenCount > 0 && (
              <button
                onClick={() => setShowHiddenByCell((p) => ({ ...p, [cell.id]: !showHidden }))}
                title={showHidden ? 'Hide hidden takes' : 'Show hidden takes'}
                className="ml-auto flex gap-1 items-center px-2 py-1 text-xs text-[var(--fg-muted)] hover:text-[var(--fg)] cursor-pointer"
              >
                {showHidden ? <Eye size={13} /> : <EyeOff size={13} />}{hiddenCount} hidden
              </button>
            )}
          </div>
          {targetPop?.cellId === cell.id && (
            <TargetPopover
              key={targetPop.editTargetId || 'new'}
              engines={runnableEngines}
              defaultEngine={readyEngines[0]?.name}
              presets={presets}
              refs={project.refs}
              editTarget={popEditTarget}
              onClose={() => setTargetPop(null)}
              onSave={(saved, { run }) => void saveTargets(cell.id, targetPop.editTargetId, saved, run)}
            />
          )}
        </div>

        {/* Error banner */}
        {err && (
          <div className="flex items-start gap-2 rounded-lg bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]">
            <AlertCircle className="w-3.5 h-3.5 mt-px shrink-0" />
            <span className="flex-1 min-w-0 break-words">{err.message}</span>
            {err.retry && (
              <Button
                size="xs"
                variant="ghost"
                className="text-[var(--danger)]"
                onClick={() => {
                  setCellErrors((p) => {
                    const n = { ...p }
                    delete n[cell.id]
                    return n
                  })
                  err.retry?.()
                }}
              >
                <RotateCcw className="w-3 h-3" /> Retry
              </Button>
            )}
            <button
              type="button"
              className="p-0.5 rounded hover:bg-[var(--bg-hover)] cursor-pointer"
              onClick={() =>
                setCellErrors((p) => {
                  const n = { ...p }
                  delete n[cell.id]
                  return n
                })
              }
              title="Dismiss"
            >
              <X className="w-3 h-3" />
            </button>
          </div>
        )}

        {/* Take lanes */}
        {(rows.length > 0 || runs.length > 0 || orphanForks.length > 0 || hiddenCount > 0) && (
          <div className="tt-lanes">
            {rows.map((node, i) => {
              const out = node.item
              const parent = out.parent ? outIndex.get(out.parent)?.out : undefined
              const chips = parent
                ? computeDiffChips(
                    {
                      engine: parent.engine,
                      settings: parent.settings,
                      seed: parent.seed,
                      text: parent.source_text ?? parent.text,
                      emphasis: parent.emphasis,
                    },
                    {
                      engine: out.engine,
                      settings: out.settings,
                      seed: out.seed,
                      text: out.source_text ?? out.text,
                      emphasis: out.emphasis,
                    },
                  )
                : []
              const track = makeTrack(out)
              const parentHit = out.parent ? outIndex.get(out.parent) : undefined
              // Agent takes with a parent in this cell: one click to hear before (A) / after (B).
              const agentParent = isAgentAuthor(out.by) && parentHit?.cellId === cell.id ? parentHit : undefined
              const suggestionCount = openCritiques(out.critiques).length
              const editingNote = noteEditing === out.id
              const noteVal = noteDrafts[out.id] ?? out.note ?? ''
              const saveNote = () => {
                setNoteEditing(null)
                if (noteVal !== (out.note || '')) void patchOutput(cell.id, out, { note: noteVal })
                setNoteDrafts((p) => {
                  const n = { ...p }
                  delete n[out.id]
                  return n
                })
              }
              const noteEl =
                editingNote ? (
                  <input
                    autoFocus
                    placeholder="Listening note… (↵ save · Esc cancel)"
                    value={noteVal}
                    onChange={(e) => setNoteDrafts((p) => ({ ...p, [out.id]: e.target.value }))}
                    onBlur={saveNote}
                    onKeyDown={(e) => {
                      e.stopPropagation()
                      if (e.key === 'Enter') saveNote()
                      if (e.key === 'Escape') {
                        setNoteDrafts((p) => {
                          const n = { ...p }
                          delete n[out.id]
                          return n
                        })
                        setNoteEditing(null)
                      }
                    }}
                    className="w-full max-w-xl h-6 px-2 text-[11px] rounded bg-[var(--bg-subtle)] text-[var(--fg)] placeholder:text-[var(--fg-faint)] focus:outline-none focus:ring-1 focus:ring-[var(--accent)]"
                  />
                ) : out.note ? (
                  <button
                    type="button"
                    onClick={() => setNoteEditing(out.id)}
                    className="text-left text-xs text-[var(--fg-muted)] hover:text-[var(--fg)] cursor-pointer whitespace-pre-wrap [overflow-wrap:anywhere] max-w-full"
                    title="Edit note"
                  >
                    “{out.note}”
                  </button>
                ) : undefined
              const actions: TakeLaneAction[] = [
                {
                  key: 'star',
                  label: out.starred ? 'Unstar' : 'Star',
                  shortcut: 'S',
                  icon: <Star className="w-3.5 h-3.5" fill={out.starred ? 'currentColor' : 'none'} />,
                  active: out.starred,
                  tone: 'star',
                  onClick: () => void patchOutput(cell.id, out, { starred: !out.starred }),
                },
                {
                  key: 'hide',
                  label: out.hidden ? 'Restore' : 'Hide',
                  shortcut: 'H',
                  icon: out.hidden ? <Eye className="w-3.5 h-3.5" /> : <EyeOff className="w-3.5 h-3.5" />,
                  onClick: () => toggleHide(cell.id, out),
                },
                {
                  key: 'tweak',
                  label: 'Fork & adjust settings',
                  shortcut: 'F',
                  icon: <GitFork className="w-3.5 h-3.5" />,
                  active: tweak?.outId === out.id,
                  onClick: () =>
                    setTweak((p) => (p?.outId === out.id ? null : { cellId: cell.id, outId: out.id })),
                },
                {
                  key: 'reroll',
                  label: 'Generate again with a new seed',
                  shortcut: 'R',
                  icon: <Dices className="w-3.5 h-3.5" />,
                  onClick: () => void reroll(cell.id, out),
                },
                ...(agentParent
                  ? [
                      {
                        key: 'parent-ab',
                        label: 'Compare with parent (A/B)',
                        icon: <GitCompareArrows className="w-3.5 h-3.5" />,
                        active: slotA?.id === agentParent.track.id && slotB?.id === track.id,
                        onClick: () => compareAB(agentParent.track, track),
                      } satisfies TakeLaneAction,
                    ]
                  : []),
                {
                  key: 'a',
                  label: slotA?.id === track.id ? 'Unpin A' : 'Pin as A for comparison',
                  shortcut: 'A',
                  icon: <span className="font-mono text-[11px] font-semibold">A</span>,
                  active: slotA?.id === track.id,
                  onClick: () => pinA(out),
                },
                {
                  key: 'b',
                  label: slotB?.id === track.id ? 'Unpin B' : 'Pin as B for comparison',
                  active: slotB?.id === track.id,
                  shortcut: '⇧B',
                  icon: <span className="font-mono text-[11px] font-semibold">B</span>,
                  onClick: () => pinB(out),
                },
                {
                  key: 'note',
                  label: 'Note on the whole take',
                  icon: <MessageSquare className="w-3.5 h-3.5" />,
                  active: Boolean(out.note),
                  onClick: () => setNoteEditing(out.id),
                },
                {
                  key: 'preset',
                  label: 'Save as global preset',
                  icon: <BookmarkPlus className="w-3.5 h-3.5" />,
                  onClick: () => {
                    setPresetModal({ out })
                    setPresetName(baseLabel(out.label))
                    setPresetDesc('')
                  },
                },
                {
                  key: 'promote',
                  label: out.promoted_line ? `Open script line [${out.promoted_line}]` : 'Send to script (picks this take)',
                  icon: <ArrowRight className="w-3.5 h-3.5" />,
                  tone: 'local',
                  onClick: () => void promote(cell.id, out),
                },
              ]
              return (
                <React.Fragment key={out.id}>
                  <TakeLaneRow
                    takeId={out.id}
                    index={i + 1}
                    track={track}
                    label={out.label}
                    engine={out.engine}
                    providerType={out.provider_type}
                    author={out.by}
                    origin={out.origin}
                    dur={out.dur}
                    lufs={out.lufs}
                    pitchHz={out.pitch_hz}
                    pitchRangeSt={out.pitch_range_st}
                    maxDuration={maxDur}
                    timeScaleMax={timeScaleMax}
                    pauses={out.pauses}
                    diffChips={chips}
                    depth={node.depth}
                    isLastChild={node.isLast}
                    guides={node.guides}
                    focused={focusedId === out.id}
                    starred={out.starred}
                    hidden={out.hidden}
                    actions={actions}
                    onFocus={() => {
                      setFocusedId(out.id)
                      setLastCellId(cell.id)
                    }}
                    labelExtra={
                      out.promoted_line ? (
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation()
                            if (onOpenScriptLine && out.promoted_line) onOpenScriptLine(out.promoted_line)
                          }}
                          className="shrink-0 inline-flex items-center px-1.5 rounded bg-[var(--local-soft)] text-[var(--local)] text-[10px] font-medium leading-[16px] hover:brightness-110 cursor-pointer"
                          title="Open this line in Script Studio"
                        >
                          In script · [{out.promoted_line}]
                        </button>
                      ) : undefined
                    }
                    details={Boolean(details[cell.id])}
                    seed={out.seed}
                    editingNote={editingNote}
                    note={noteEl}
                    suggestionCount={suggestionCount}
                    suggestions={suggestionCount > 0 && (
                      <AgentCritiques
                        projectId={project.id}
                        target={{ notebook: notebook.id, cell: cell.id, output: out.id }}
                        critiques={out.critiques}
                        track={track}
                        onTryFix={(c, fix) => tryCritiqueFix(cell.id, out, c, fix)}
                        onChanged={(critiques) => {
                          patchOutputLocal(cell.id, out.id, { critiques })
                          onReloadNotebook()
                        }}
                      />
                    )}
                  />
                  {tweak?.outId === out.id && (
                    <div className="pl-[68px] py-1">
                      <TweakDrawer
                        engines={runnableEngines}
                        refs={project.refs}
                        initial={{
                          engine: out.engine || runnableEngines[0]?.name || '',
                          settings: out.settings || {},
                          seed: null,
                          text: out.source_text || cell.text || '',
                          label: baseLabel(out.label),
                        }}
                        parent={{
                          engine: out.engine,
                          settings: out.settings,
                          seed: out.seed,
                          text: out.source_text || cell.text || '',
                          emphasis: out.emphasis,
                        }}
                        onGenerate={(v) => generateTweak(cell.id, out, v)}
                        onClose={() => setTweak(null)}
                      />
                    </div>
                  )}
                  {renderShimmersForParent(cell.id, out.id, node.depth + 1)}
                </React.Fragment>
              )
            })}

            {orphanForks.map(({ info, job }) => (
              <TakeLaneShimmer
                key={info.jobId}
                label={info.label || 'Fork'}
                engine={info.engine}
                providerType={info.providerType}
                status={info.awaiting ? 'done' : job?.status === 'running' ? 'running' : 'queued'}
                elapsed={(now - info.started) / 1000}
              />
            ))}

            {runs.map(({ info, job }) => {
              const statuses = targetStatuses(job?.logs)
              const anyMarker = Object.keys(statuses).length > 0
              const wanted = info.targetIds ? new Set(info.targetIds) : null
              const targets = runTargets.filter((t) => !wanted || wanted.has(t.id))
              const jobRunning = job?.status === 'running'
              return targets.map((t, ti) => {
                let st: ShimmerStatus
                if (info.awaiting) st = 'done'
                else if (statuses[t.id]) st = statuses[t.id]
                else if (!jobRunning) st = 'queued'
                else if (anyMarker) st = 'queued'
                else st = ti === 0 ? 'running' : 'queued'
                const eng = engineByName.get(t.engine)
                return (
                  <TakeLaneShimmer
                    key={`${info.jobId}:${t.id}`}
                    label={t.label}
                    engine={t.engine}
                    providerType={eng?.provider_type}
                    status={st}
                    elapsed={(now - info.started) / 1000}
                  />
                )
              })
            })}
          </div>
        )}
      </section>
    )
  }

  const renderMarkdownCell = (rawCell: NotebookCell, idx: number) => {
    const cell = getCell(rawCell)
    const editing = editingMarkdown[cell.id] ?? !cell.markdown
    return (
      <section
        key={cell.id}
        id={`nb-cell-${cell.id}`}
        className={cn(
          'rounded-xl px-4 py-3 space-y-2 border transition-colors',
          flashCell === cell.id ? 'border-[var(--accent)]/40' : 'border-transparent',
        )}
      >
        <div className="flex items-center gap-2">
          <FileText className="w-3.5 h-3.5 text-[var(--fg-faint)]" />
          <span className="font-mono text-[11px] text-[var(--fg-faint)]">Md [{idx + 1}]</span>
          <input
            value={cell.title || ''}
            onChange={(e) => patchLocalCell(cell.id, { title: e.target.value })}
            onBlur={() => void commitCell(cell.id)}
            className="bg-transparent text-[13px] font-semibold text-[var(--fg)] focus:outline-none flex-1 min-w-0"
          />
          <div className="flex items-center gap-1">
            <Button
              size="xs"
              variant="ghost"
              onClick={() => {
                if (editing) void commitCell(cell.id)
                setEditingMarkdown((p) => ({ ...p, [cell.id]: !editing }))
              }}
            >
              {editing ? 'Done' : 'Edit'}
            </Button>
            {cellHeaderButtons(cell, idx)}
            {deleteButton(cell)}
          </div>
        </div>
        {editing ? (
          <textarea
            rows={4}
            autoFocus={pendingFocus === cell.id}
            ref={(el) => {
              textareaRefs.current[cell.id] = el
            }}
            placeholder="Direction notes, pacing goals, script brainstorm…"
            value={cell.markdown || ''}
            onChange={(e) => patchLocalCell(cell.id, { markdown: e.target.value })}
            onBlur={() => void commitCell(cell.id)}
            className="w-full px-3 py-2 text-xs leading-relaxed rounded-lg bg-[var(--bg-input)] text-[var(--fg)] placeholder:text-[var(--fg-faint)] border border-transparent focus:outline-none focus:border-[var(--accent)]/70 resize-y"
          />
        ) : (
          <div
            className="text-xs text-[var(--fg)] whitespace-pre-wrap leading-relaxed cursor-text"
            onDoubleClick={() => setEditingMarkdown((p) => ({ ...p, [cell.id]: true }))}
          >
            {cell.markdown || <span className="text-[var(--fg-faint)]">Empty note</span>}
          </div>
        )}
      </section>
    )
  }

  const renderArenaCell = (rawCell: NotebookCell, idx: number) => {
    const cell = getCell(rawCell)
    return (
      <section
        key={cell.id}
        id={`nb-cell-${cell.id}`}
        className={cn(
          'rounded-xl bg-[var(--bg-elevated)] px-4 py-3 border transition-colors',
          flashCell === cell.id ? 'border-[var(--accent)]/40' : 'border-transparent',
        )}
      >
        <BlindArena
          cell={cell}
          index={idx}
          onPatch={(patch) => void commitCell(cell.id, patch)}
          onTitleDraft={(title) => patchLocalCell(cell.id, { title })}
          onTitleCommit={() => void commitCell(cell.id)}
          onPinTake={() => setArenaPickerCellId(cell.id)}
          onDelete={() => void deleteCell(cell)}
          headerExtra={cellHeaderButtons(cell, idx)}
        />
      </section>
    )
  }

  /** Future cell kinds (agent_review, audio_slice): show what's there, keep move/delete working. */
  const renderOtherCell = (rawCell: NotebookCell, idx: number) => {
    const cell = getCell(rawCell)
    const body = cell.markdown || cell.text || ''
    return (
      <section key={cell.id} id={`nb-cell-${cell.id}`} className="rounded-xl bg-[var(--bg-elevated)] px-4 py-3 space-y-2">
        <div className="flex items-center gap-2">
          <Badge tone="neutral">{cell.kind.replace('_', ' ')}</Badge>
          <span className="font-mono text-[11px] text-[var(--fg-faint)]">[{idx + 1}]</span>
          <span className="text-[13px] font-semibold text-[var(--fg)] flex-1 min-w-0 truncate">{cell.title || cell.kind}</span>
          <div className="flex items-center gap-1">
            {cellHeaderButtons(cell, idx)}
            {deleteButton(cell)}
          </div>
        </div>
        {body ? (
          <div className="text-xs text-[var(--fg)] whitespace-pre-wrap leading-relaxed">{body}</div>
        ) : (
          <div className="text-[11px] text-[var(--fg-faint)]">This cell kind is created by agents and has no editor yet.</div>
        )}
      </section>
    )
  }

  const renderCell = (c: NotebookCell, idx: number) => {
    if (c.kind === 'markdown') return renderMarkdownCell(c, idx)
    if (c.kind === 'compare') return renderArenaCell(c, idx)
    if (c.kind === 'synth') return renderSynthCell(c, idx)
    return renderOtherCell(c, idx)
  }

  return (
    <div className="max-w-6xl mx-auto p-6 space-y-4">
      {/* Notebook header */}
      <div className="flex flex-wrap items-center justify-between gap-3 pb-3">
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="w-8 h-8 rounded-lg bg-[var(--accent-soft)] text-[var(--accent)] flex items-center justify-center shrink-0">
            <BookOpen className="w-4 h-4" />
          </div>
          {editingTitle ? (
            <form
              className="flex items-center gap-2"
              onSubmit={async (e) => {
                e.preventDefault()
                if (titleDraft.trim() && titleDraft.trim() !== notebook.title) {
                  try {
                    await api.renameNotebook(project.id, notebook.id, titleDraft.trim())
                    onReloadNotebook()
                    onReloadProject()
                  } catch (err) {
                    toast.error(errMsg(err))
                  }
                }
                setEditingTitle(false)
              }}
            >
              <Input
                autoFocus
                value={titleDraft}
                onChange={(e) => setTitleDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Escape') setEditingTitle(false)
                }}
                className="w-64"
              />
              <Button type="submit" size="xs" variant="primary">
                Save
              </Button>
            </form>
          ) : (
            <button
              onClick={() => {
                setTitleDraft(notebook.title)
                setEditingTitle(true)
              }}
              className="text-left group cursor-pointer"
              title="Click to rename notebook"
            >
              <h1 className="text-base font-semibold text-[var(--fg)] group-hover:text-[var(--accent)] transition-colors">
                {notebook.title}
              </h1>
              <div className="text-[11px] font-mono text-[var(--fg-faint)]">
                {cells.length} cell{cells.length === 1 ? '' : 's'}
                <span className="opacity-0 group-hover:opacity-100 transition-opacity"> · notebooks/{notebook.id}.lab.json</span>
              </div>
            </button>
          )}
        </div>

        <div className="flex items-center gap-1">
          <Button
            variant="primary"
            onClick={() => void addCell('synth')}
            disabled={addingCell}
            title="Add a new synthesis cell at the end with the previous voice settings"
          >
            <Plus size={15} /> Add cell
          </Button>
          <Button size="xs" variant="ghost" onClick={onDeleteNotebook} title="Delete notebook">
            <Trash2 className="w-3.5 h-3.5 text-[var(--danger)]" />
          </Button>
        </div>
      </div>

      {readyEngines.length === 0 && (
        <div className="rounded-xl bg-[var(--warn-soft)] px-4 py-3 flex flex-wrap items-center justify-between gap-3">
          <div className="text-xs text-[var(--fg)]">
            <strong>No voice engine is ready.</strong> Install a local engine or connect a cloud provider in Model Hub.
          </div>
          <Button size="xs" variant="primary" onClick={onGoToHub}>
            Open Model Hub
          </Button>
        </div>
      )}

      {cells.length === 0 ? (
        <EmptyState
          icon={<Sparkles className="w-5 h-5" />}
          title="Empty Audio Notebook"
          description="Add a Synthesis Cell to test one line across several local and cloud models — ⇧↵ runs it."
          action={
            <Button variant="primary" disabled={addingCell} onClick={() => void addCell('synth', null)}>
              <Plus className="w-3.5 h-3.5" /> Add First Synthesis Cell
            </Button>
          }
        />
      ) : (
        <div>
          {cells.map((c, idx) => (
            <React.Fragment key={c.id}>
              {renderCell(c, idx)}
              <AddCellDivider onAdd={(kind) => void addCell(kind, c.id)} disabled={addingCell} />
            </React.Fragment>
          ))}
        </div>
      )}

      {/* Save as Global Preset */}
      <Modal
        open={presetModal !== null}
        onClose={() => setPresetModal(null)}
        title="Save as Global Voice Preset"
        subtitle="Reuse this exact engine & voice recipe in any notebook or project."
        footer={
          <>
            <Button variant="ghost" onClick={() => setPresetModal(null)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              disabled={!presetName.trim()}
              onClick={async () => {
                if (!presetModal) return
                try {
                  await api.savePreset({
                    name: presetName.trim(),
                    engine: presetModal.out.engine || 'kokoro',
                    settings: presetModal.out.settings || {},
                    seed: presetModal.out.seed || 7,
                    description: presetDesc.trim(),
                  })
                  onReloadPresets()
                  setPresetModal(null)
                } catch (e) {
                  toast.error(errMsg(e))
                }
              }}
            >
              Save Preset
            </Button>
          </>
        }
      >
        <div className="space-y-3">
          <div className="space-y-1">
            <label className="text-xs font-medium text-[var(--fg)]">Preset Name</label>
            <Input autoFocus value={presetName} onChange={(e) => setPresetName(e.target.value)} />
          </div>
          <div className="space-y-1">
            <label className="text-xs font-medium text-[var(--fg)]">Description (optional)</label>
            <Input value={presetDesc} onChange={(e) => setPresetDesc(e.target.value)} placeholder="e.g. Quiet Wonder warm opener" />
          </div>
        </div>
      </Modal>

      {/* Pin take into arena */}
      <Modal
        open={arenaPickerCellId !== null}
        onClose={() => setArenaPickerCellId(null)}
        title="Pin Take to Blind Arena"
        subtitle="Pick any synthesized take from this notebook."
      >
        <div className="space-y-1 max-h-80 overflow-y-auto">
          {allOutputs.length === 0 ? (
            <div className="text-xs text-[var(--fg-muted)] py-6 text-center">Run a synthesis cell first to have takes to compare.</div>
          ) : (
            allOutputs.map(({ cellId, cellTitle, out }) => {
              const arena = cells.find((c) => c.id === arenaPickerCellId)
              const already = Boolean(arena?.items?.some((x) => x.id === out.id))
              return (
                <button
                  key={out.id}
                  type="button"
                  disabled={already}
                  onClick={async () => {
                    if (!arena) return
                    const nextItem: CompareItem = {
                      id: out.id,
                      label: `${cellTitle}: ${out.label}`,
                      engine: out.engine || 'unknown',
                      provider_type: out.provider_type,
                      url: `/api/projects/${project.id}/audio/${out.file}`,
                      dur: out.dur,
                      lufs: out.lufs,
                      peak_db: out.peak_db,
                      pitch_hz: out.pitch_hz,
                      outline: out.outline,
                      cell_id: cellId,
                      output_id: out.id,
                    }
                    const merged = getCell(arena)
                    await commitCell(arena.id, { items: [...(merged.items || []), nextItem] })
                    setArenaPickerCellId(null)
                  }}
                  className="w-full flex items-center justify-between p-2.5 rounded-lg hover:bg-[var(--bg-subtle)] text-left cursor-pointer disabled:opacity-40 disabled:cursor-default"
                >
                  <div className="min-w-0">
                    <div className="text-xs font-medium text-[var(--fg)] truncate">
                      {out.label} <span className="font-normal text-[var(--fg-faint)]">({cellTitle})</span>
                    </div>
                    <div className="text-[11px] font-mono tabular-nums text-[var(--fg-muted)]">
                      {out.engine} · {out.dur?.toFixed(2)}s · {out.lufs?.toFixed(1)} LUFS
                    </div>
                  </div>
                  <Badge tone={out.provider_type === 'cloud' ? 'cloud' : 'local'}>
                    {already ? 'pinned' : out.provider_type || 'local'}
                  </Badge>
                </button>
              )
            })
          )}
        </div>
      </Modal>
    </div>
  )
}
