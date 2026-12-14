import { shortcut } from '@/lib/shortcuts'
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AudioLines,
  ArrowDown,
  ArrowUp,
  Check,
  ClipboardCopy,
  Dices,
  Download,
  Edit3,
  Eye,
  EyeOff,
  FileText,
  FolderOpen,
  GitCompareArrows,
  GitFork,
  MessageSquare,
  Play,
  Plus,
  Sparkles,
  Trash2,
  Upload,
} from 'lucide-react'
import { api } from '@/lib/api'
import { audioEngine, useAudioSelector } from '@/lib/audioEngine'
import { toast } from '@/lib/toast'
import { onApp } from '@/lib/appEvents'
import { copyText } from '@/lib/clipboard'
import { buildScriptLineBrief, isAgentAuthor, openCritiques, type CritiqueFix } from '@/lib/agentBrief'
import type { ActiveTrack, AgentCritique, Job, ProjectState, ScriptLine, TakeRecord } from '@/types'
import { FolderPickerModal } from '@/components/FolderPickerModal'
import { Badge, Button, EmptyState, Input, Modal, Textarea, cn } from '@/components/ui'
import { TakeLaneRow, type TakeLaneAction } from '@/components/takes/TakeLaneRow'
import { TakeLaneShimmer } from '@/components/takes/TakeLaneShimmer'
import { AgentCritiques } from '@/components/takes/AgentCritiques'
import { compareAB } from '@/components/takes/compareAB'
import { TweakDrawer, type TweakValues } from '@/components/takes/TweakDrawer'
import { buildLineage, computeDiffChips, randomSeed, type LineageNode } from '@/components/takes/diffChips'
import { useRovingTakes } from '@/components/takes/useRovingTakes'

interface Props {
  project: ProjectState
  onReload: () => void
  onOpenCast: () => void
  onToast: (msg: string, tone?: 'ok' | 'err') => void
}



/** Drop a pending-variant shimmer if nothing has happened after this long. */
const PENDING_TTL_MS = 10 * 60 * 1000

function lineTrack(pid: string, lineId: string, takeName: string, rec: TakeRecord): ActiveTrack {
  const voice = rec.settings?.voice ? String(rec.settings.voice) : ''
  return {
    id: `script:${pid}:${lineId}:${takeName}:${rec.created || ''}`,
    review: { projectId: pid, target: { line: lineId, variant: takeName, created: rec.created } },
    regions: rec.regions,
    title: `${lineId} · ${takeName}`,
    subtitle: [rec.engine, voice].filter(Boolean).join(' · '),
    engine: rec.engine,
    providerType: rec.provider_type,
    // a take's file can be made again under the same name: the time it was made keeps the browser's cache honest
    url: `/api/projects/${pid}/audio/${rec.file}${rec.created ? `?v=${encodeURIComponent(rec.created)}` : ''}`,
    lufs: rec.lufs,
    peakDb: rec.peak_db,
    dur: rec.dur,
    outline: rec.outline,
  }
}

/** Roving-focus id of a take row. */
function takeKey(lineId: string, name: string): string {
  return `${lineId}/${name}`
}

function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : String(e)
}

function diffSource(rec: TakeRecord, fallbackText: string) {
  return {
    engine: rec.engine,
    settings: rec.settings,
    seed: rec.seed,
    text: rec.source_text ?? rec.text ?? fallbackText,
    emphasis: rec.emphasis,
  }
}

interface PendingVariant {
  jobId: string
  lineId: string
  base: string
  label: string
  engine?: string
  providerType?: 'local' | 'cloud'
  started: number
  /** Take names on the line when the job started (a new name = this job landed). */
  known: string[]
  status: Job['status']
}

function EmphasisText({ text }: { text: string }) {
  return (
    <>
      {text.split(/(\[\[.+?\]\])/g).map((part, i) =>
        part.startsWith('[[') && part.endsWith(']]') ? (
          <span key={i} className="underline decoration-[var(--accent)] decoration-2 underline-offset-4 font-semibold">
            {part.slice(2, -2)}
          </span>
        ) : (
          <React.Fragment key={i}>{part}</React.Fragment>
        ),
      )}
    </>
  )
}

export function ScriptStudioView({ project, onReload, onOpenCast, onToast: _onToast }: Props) {
  const slotA = useAudioSelector((s) => s.slotA)
  const slotB = useAudioSelector((s) => s.slotB)

  // ---- Local (optimistic) copies, reconciled whenever the project reloads ----
  const deletedRef = useRef<Set<string>>(new Set())
  const [lines, setLines] = useState<ScriptLine[]>(() => project.lines)
  const [picks, setPicks] = useState<Record<string, string>>(project.picks)
  const [hidden, setHidden] = useState<Record<string, string[]>>(project.hidden)
  const [notes, setNotes] = useState<Record<string, string>>(project.notes)
  useEffect(() => {
    setLines(project.lines.filter((l) => !deletedRef.current.has(l.id)))
  }, [project.lines])
  useEffect(() => setPicks(project.picks), [project.picks])
  useEffect(() => setHidden(project.hidden), [project.hidden])
  useEffect(() => setNotes(project.notes), [project.notes])

  const [editingLine, setEditingLine] = useState<string | null>(null)
  const [editText, setEditText] = useState('')
  const [editMax, setEditMax] = useState('')

  const [addOpen, setAddOpen] = useState(false)
  const [newLineText, setNewLineText] = useState('')
  const [newLineId, setNewLineId] = useState('')
  const [newLineMax, setNewLineMax] = useState('')

  const [importOpen, setImportOpen] = useState(false)
  const [importText, setImportText] = useState('')
  const [importReplace, setImportReplace] = useState(false)

  const [showHidden, setShowHidden] = useState<Record<string, boolean>>({})
  const [noteDrafts, setNoteDrafts] = useState<Record<string, string>>({})
  const [noteEditing, setNoteEditing] = useState<string | null>(null)

  const [details, setDetails] = useState(false)
  const [focusedId, setFocusedId] = useState<string | null>(null)
  const [lastLineId, setLastLineId] = useState<string | null>(null)
  const [tweak, setTweak] = useState<{ lineId: string; name: string } | null>(null)
  const [pending, setPending] = useState<PendingVariant[]>([])
  const [now, setNow] = useState(() => Date.now())
  const [pendingLineFocus, setPendingLineFocus] = useState<string | null>(null)
  const [flashLine, setFlashLine] = useState<string | null>(null)

  // Export modal
  const [exportOpen, setExportOpen] = useState(false)
  const [exportDest, setExportDest] = useState(project.export_dir)
  const [exportGain, setExportGain] = useState(true)
  const [saveExportDest, setSaveExportDest] = useState(true)
  const [exportBrowse, setExportBrowse] = useState(false)
  const [exportResult, setExportResult] = useState<{ dest: string; short_dest: string; count: number; missing: string[] } | null>(null)

  const projectRef = useRef(project)
  projectRef.current = project
  const linesRef = useRef(lines)
  linesRef.current = lines
  const onReloadRef = useRef(onReload)
  onReloadRef.current = onReload

  // Reset transient UI when switching projects
  useEffect(() => {
    deletedRef.current = new Set()
    setFocusedId(null)
    setLastLineId(null)
    setTweak(null)
    setPending([])
    setEditingLine(null)
    setNoteEditing(null)
    setNoteDrafts({})
  }, [project.id])

  const runnableEngines = useMemo(() => project.engines.filter((e) => e.runnable), [project.engines])
  const engineByName = useMemo(() => new Map(project.engines.map((e) => [e.name, e])), [project.engines])
  const castCount = Object.keys(project.takes).length

  const pickedCount = useMemo(
    () => lines.filter((l) => picks[l.id] && project.files[l.id]?.[picks[l.id]]).length,
    [lines, picks, project.files],
  )

  // ---- Lineage rows per line ----
  const rowsByLine = useMemo(() => {
    const map: Record<string, Array<LineageNode<string>>> = {}
    for (const l of lines) {
      const files = project.files[l.id] || {}
      const hid = new Set(hidden[l.id] || [])
      const names = Object.keys(files).filter((n) => showHidden[l.id] || !hid.has(n))
      map[l.id] = buildLineage(names, (n) => n, (n) => files[n]?.parent ?? null)
    }
    return map
  }, [lines, project.files, hidden, showHidden])

  const takeIndex = useMemo(() => {
    const m = new Map<string, { lineId: string; name: string; rec: TakeRecord }>()
    for (const l of lines) {
      const files = project.files[l.id] || {}
      for (const n of Object.keys(files)) m.set(takeKey(l.id, n), { lineId: l.id, name: n, rec: files[n] })
    }
    return m
  }, [lines, project.files])

  const flatIds = useMemo(() => {
    const ids: string[] = []
    for (const l of lines) for (const node of rowsByLine[l.id] || []) ids.push(takeKey(l.id, node.id))
    return ids
  }, [lines, rowsByLine])

  // ---- Optimistic pick / hide / note ----
  const pickTake = (lineId: string, name: string) => {
    const prev = picks[lineId] ?? null
    const next = prev === name ? null : name
    const apply = (v: string | null) =>
      setPicks((p) => {
        const n = { ...p }
        if (v) n[lineId] = v
        else delete n[lineId]
        return n
      })
    apply(next)
    api.pick(project.id, lineId, next).catch((e) => {
      apply(prev)
      toast.error(`Couldn't ${next ? 'pick' : 'unpick'} take: ${errMsg(e)}`)
    })
  }

  const toggleHide = (lineId: string, name: string) => {
    const prevList = hidden[lineId] || []
    const hiding = !prevList.includes(name)
    if (hiding && picks[lineId] === name) {
      toast.info('This take is picked — pick another one before hiding it.')
      return
    }
    const key = takeKey(lineId, name)
    if (hiding && !showHidden[lineId] && focusedId === key) {
      const idx = flatIds.indexOf(key)
      setFocusedId(flatIds[idx + 1] ?? flatIds[idx - 1] ?? null)
    }
    const nextList = hiding ? [...prevList, name] : prevList.filter((n) => n !== name)
    setHidden((p) => ({ ...p, [lineId]: nextList }))
    api.hide(project.id, lineId, name, hiding).catch((e) => {
      setHidden((p) => ({ ...p, [lineId]: prevList }))
      toast.error(`Couldn't ${hiding ? 'hide' : 'restore'} take: ${errMsg(e)}`)
    })
  }

  const saveNote = (lineId: string, name: string, text: string) => {
    const key = takeKey(lineId, name)
    const prev = notes[key] ?? ''
    const next = text.trim()
    if (next === prev) return
    const apply = (v: string) =>
      setNotes((p) => {
        const n = { ...p }
        if (v) n[key] = v
        else delete n[key]
        return n
      })
    apply(next)
    api.note(project.id, lineId, name, next).catch((e) => {
      apply(prev)
      toast.error(`Couldn't save note: ${errMsg(e)}`)
    })
  }

  // ---- Variants (tweak / re-roll) with pending shimmers ----
  const startVariant = async (lineId: string, base: string, body: Record<string, unknown>, label: string, engine?: string) => {
    const job = await api.variant(project.id, { line: lineId, base, ...body })
    const eng = engine ? engineByName.get(engine) : undefined
    setPending((p) => [
      ...p,
      {
        jobId: job.id,
        lineId,
        base,
        label,
        engine,
        providerType: eng?.provider_type,
        started: Date.now(),
        known: Object.keys(projectRef.current.files[lineId] || {}),
        status: job.status,
      },
    ])
  }

  const reroll = async (lineId: string, name: string) => {
    const rec = project.files[lineId]?.[name]
    if (!rec) return
    const eng = rec.engine ? engineByName.get(rec.engine) : undefined
    if (eng && !eng.capabilities?.seed) {
      toast.info(`${eng.title} is deterministic — a new seed gives the same take. Use Tweak (F) instead.`)
      return
    }
    const seed = randomSeed()
    try {
      await startVariant(lineId, name, { seed, note: 're-roll' }, `${name} · seed ${seed}`, rec.engine)
    } catch (e) {
      toast.error(errMsg(e))
    }
  }

  const generateTweak = async (lineId: string, name: string, v: TweakValues) => {
    // Script variants have no free label; keep it with the note so it isn't lost.
    const note = v.label ? (v.note ? `${v.label} — ${v.note}` : v.label) : v.note
    try {
      await startVariant(
        lineId,
        name,
        { engine: v.engine, settings: v.settings, text: v.text, seed: v.seed, note },
        v.label || `${name} (tweak)`,
        v.engine,
      )
      setTweak(null)
    } catch (e) {
      toast.error(errMsg(e))
    }
  }

  /** "Try fix" on an agent critique: a variant with only the suggested changes; the rationale becomes its note/origin. */
  const tryCritiqueFix = async (lineId: string, name: string, c: AgentCritique, fix: CritiqueFix) => {
    const rec = projectRef.current.files[lineId]?.[name]
    await startVariant(lineId, name, { ...fix, note: `Fix: ${c.summary}` }, `${name} · fix`, fix.engine || rec?.engine)
  }

  const copyLineBrief = async (line: ScriptLine) => {
    const brief = buildScriptLineBrief(project, line, project.files[line.id] || {}, notes, {
      picked: picks[line.id] ?? null,
      hidden: hidden[line.id] || [],
    })
    if (await copyText(brief)) toast.info('Agent brief copied — paste into Claude, Codex, or Antigravity')
    else toast.error('Couldn’t copy the brief to the clipboard.')
  }

  // A new take on the line retires the oldest pending shimmer there.
  useEffect(() => {
    setPending((prev) => {
      if (!prev.length) return prev
      const used = new Map<string, number>()
      const next = prev.filter((p) => {
        const names = Object.keys(project.files[p.lineId] || {})
        const fresh = names.filter((n) => !p.known.includes(n)).length
        const u = used.get(p.lineId) || 0
        if (fresh > u) {
          used.set(p.lineId, u + 1)
          return false
        }
        return true
      })
      return next.length === prev.length ? prev : next
    })
  }, [project.files])

  // Follow our own variant jobs (App owns the job list; we only need status for our shimmers).
  const hasPending = pending.length > 0
  const pendingRef = useRef(pending)
  pendingRef.current = pending
  useEffect(() => {
    if (!hasPending || typeof EventSource === 'undefined') return
    const es = new EventSource('/api/events')
    es.addEventListener('job', (ev) => {
      let job: Job
      try {
        job = JSON.parse((ev as MessageEvent).data) as Job
      } catch {
        return
      }
      const mine = pendingRef.current.find((p) => p.jobId === job.id)
      if (!mine) return
      setPending((prev) => {
        const i = prev.findIndex((p) => p.jobId === job.id)
        if (i < 0) return prev
        if (job.status === 'failed' || job.status === 'cancelled') return prev.filter((p) => p.jobId !== job.id) // App toasts it
        if (prev[i].status === job.status) return prev
        const copy = [...prev]
        copy[i] = { ...copy[i], status: job.status }
        return copy
      })
      // The new take lands in project.files on reload, which retires the shimmer.
      if (job.status === 'done' && mine.status !== 'done') onReloadRef.current()
    })
    return () => es.close()
  }, [hasPending])

  // Elapsed timer + stale cleanup
  useEffect(() => {
    if (!hasPending) return
    const t = window.setInterval(() => {
      const ts = Date.now()
      setNow(ts)
      setPending((prev) => {
        const next = prev.filter((p) => ts - p.started < PENDING_TTL_MS)
        return next.length === prev.length ? prev : next
      })
    }, 1000)
    return () => window.clearInterval(t)
  }, [hasPending])

  // ---- A/B pins ----
  const pinA = (lineId: string, name: string, rec: TakeRecord) => audioEngine.setSlot('A', lineTrack(project.id, lineId, name, rec))
  const pinB = (lineId: string, name: string, rec: TakeRecord) => {
    const track = lineTrack(project.id, lineId, name, rec)
    audioEngine.setSlot('B', track)
  }

  // ---- Full cut / export ----
  const picksRef = useRef(picks)
  picksRef.current = picks
  const playFullCut = () => {
    const proj = projectRef.current
    const queue: ActiveTrack[] = []
    for (const l of linesRef.current) {
      const pName = picksRef.current[l.id]
      const rec = pName ? proj.files[l.id]?.[pName] : null
      if (pName && rec) queue.push(lineTrack(proj.id, l.id, pName, rec))
    }
    if (queue.length === 0) {
      toast.error('Pick at least one take to play a Full Cut.')
      return
    }
    audioEngine.playQueue(queue)
  }

  const openExport = () => {
    setExportDest(projectRef.current.export_dir)
    setExportResult(null)
    setExportOpen(true)
  }

  const handleExport = async () => {
    try {
      const res = await api.exportProject(project.id, {
        dest: exportDest.trim() || undefined,
        apply_gain: exportGain,
        save_dest: saveExportDest,
      })
      setExportResult(res)
      onReload()
    } catch (e) {
      toast.error(errMsg(e))
    }
  }

  // ---- Script line operations ----
  const saveEdit = async (line: ScriptLine) => {
    const text = editText
    const max = editMax.trim() ? parseFloat(editMax) : null
    const prev = line
    setLines((ls) => ls.map((l) => (l.id === line.id ? { ...l, text, max } : l)))
    setEditingLine(null)
    try {
      await api.scriptOp(project.id, { op: 'edit', line: line.id, text, max })
      onReload()
    } catch (e) {
      setLines((ls) => ls.map((l) => (l.id === line.id ? prev : l)))
      toast.error(errMsg(e))
    }
  }

  const moveLine = async (lineId: string, by: -1 | 1) => {
    setLines((ls) => {
      const i = ls.findIndex((l) => l.id === lineId)
      const j = i + by
      if (i < 0 || j < 0 || j >= ls.length) return ls
      const next = [...ls]
      ;[next[i], next[j]] = [next[j], next[i]]
      return next
    })
    try {
      await api.scriptOp(project.id, { op: 'move', line: lineId, by })
      onReload()
    } catch (e) {
      toast.error(errMsg(e))
      onReload()
    }
  }

  const deleteLine = async (line: ScriptLine) => {
    const snapshot = linesRef.current
    const idx = snapshot.findIndex((l) => l.id === line.id)
    const before = snapshot.slice(0, Math.max(0, idx)).map((l) => l.id)
    deletedRef.current.add(line.id)
    setLines((ls) => ls.filter((l) => l.id !== line.id))
    if (tweak?.lineId === line.id) setTweak(null)
    if (editingLine === line.id) setEditingLine(null)
    try {
      await api.scriptOp(project.id, { op: 'delete', line: line.id })
    } catch (e) {
      deletedRef.current.delete(line.id)
      setLines(snapshot)
      toast.error(errMsg(e))
      return
    }
    onReload()
    toast.undo('Line deleted', async () => {
      // The takes folder and lines/<id>.md (pick, hidden, notes) survive a delete; re-adding the same id brings them back.
      const current = linesRef.current
      const ids = new Set(current.map((l) => l.id))
      const prevId = [...before].reverse().find((id) => ids.has(id)) ?? null
      try {
        if (prevId) {
          await api.scriptOp(project.id, { op: 'add', id: line.id, text: line.text, max: line.max, after: prevId })
        } else if (current.length > 0) {
          // No line before it any more: add after the first line, then move it up once.
          await api.scriptOp(project.id, { op: 'add', id: line.id, text: line.text, max: line.max, after: current[0].id })
          await api.scriptOp(project.id, { op: 'move', line: line.id, by: -1 })
        } else {
          await api.scriptOp(project.id, { op: 'add', id: line.id, text: line.text, max: line.max })
        }
        deletedRef.current.delete(line.id)
        setLines((ls) => {
          if (ls.some((l) => l.id === line.id)) return ls
          const next = [...ls]
          const at = prevId ? next.findIndex((l) => l.id === prevId) + 1 : 0
          next.splice(at, 0, line)
          return next
        })
        onReload()
      } catch (e) {
        toast.error(`Couldn't restore line: ${errMsg(e)}`)
        onReload()
      }
    })
  }

  const generateLines = async (lineIds?: string[]) => {
    try {
      await api.generate(project.id, lineIds ? { lines: lineIds } : {})
    } catch (e) {
      toast.error(errMsg(e))
    }
  }

  // ---- App-level commands ----
  const playFullCutRef = useRef(playFullCut)
  playFullCutRef.current = playFullCut
  const openExportRef = useRef(openExport)
  openExportRef.current = openExport
  useEffect(() => {
    const offFocus = onApp('tts:focus-line', (d) => {
      if (d?.lineId) setPendingLineFocus(d.lineId)
    })
    const offPlay = onApp('tts:play-full-cut', () => playFullCutRef.current())
    const offExport = onApp('tts:open-export', () => openExportRef.current())
    return () => {
      offFocus()
      offPlay()
      offExport()
    }
  }, [])

  useEffect(() => {
    if (!pendingLineFocus) return
    const el = document.getElementById(`line-${pendingLineFocus}`)
    if (!el) return // not rendered yet (project still loading) — retried when lines change
    el.scrollIntoView({ behavior: 'smooth', block: 'center' })
    const first = rowsByLine[pendingLineFocus]?.[0]
    if (first) setFocusedId(takeKey(pendingLineFocus, first.id))
    setLastLineId(pendingLineFocus)
    setFlashLine(pendingLineFocus)
    setPendingLineFocus(null)
  }, [pendingLineFocus, rowsByLine])

  useEffect(() => {
    if (!flashLine) return
    const t = window.setTimeout(() => setFlashLine(null), 1400)
    return () => window.clearTimeout(t)
  }, [flashLine])

  // ---- Roving keyboard focus ----
  const setFocus = useCallback(
    (id: string | null) => {
      setFocusedId(id)
      const hit = id ? takeIndex.get(id) : undefined
      if (hit) setLastLineId(hit.lineId)
    },
    [takeIndex],
  )

  useRovingTakes({
    ids: flatIds,
    focusedId,
    setFocusedId: setFocus,
    enabled: !addOpen && !importOpen && !exportOpen && !exportBrowse,
    handlers: {
      pick: (id) => {
        const hit = takeIndex.get(id)
        if (hit) pickTake(hit.lineId, hit.name)
      },
      hide: (id) => {
        const hit = takeIndex.get(id)
        if (hit) toggleHide(hit.lineId, hit.name)
      },
      tweak: (id) => {
        const hit = takeIndex.get(id)
        if (hit) setTweak({ lineId: hit.lineId, name: hit.name })
      },
      reroll: (id) => {
        const hit = takeIndex.get(id)
        if (hit) void reroll(hit.lineId, hit.name)
      },
      pinA: (id) => {
        const hit = takeIndex.get(id)
        if (hit) pinA(hit.lineId, hit.name, hit.rec)
      },
      pinB: (id) => {
        const hit = takeIndex.get(id)
        if (hit) pinB(hit.lineId, hit.name, hit.rec)
      },
      playNth: (n, cur) => {
        const lineId =
          (cur && takeIndex.get(cur)?.lineId) || lastLineId || lines.find((l) => (rowsByLine[l.id] || []).length)?.id
        if (!lineId) return
        const node = (rowsByLine[lineId] || [])[n - 1]
        const rec = node ? project.files[lineId]?.[node.id] : undefined
        if (!node || !rec) return
        setFocus(takeKey(lineId, node.id))
        audioEngine.play(lineTrack(project.id, lineId, node.id, rec))
      },
    },
  })

  // ---- Render ----
  const renderShimmers = (list: PendingVariant[], depth: number) =>
    list.map((p) => (
      <TakeLaneShimmer
        key={p.jobId}
        label={p.label}
        engine={p.engine}
        providerType={p.providerType}
        status={p.status === 'done' ? 'done' : p.status === 'running' ? 'running' : 'queued'}
        elapsed={(now - p.started) / 1000}
        depth={depth}
      />
    ))

  const renderLine = (line: ScriptLine, idx: number) => {
    const lineFiles = project.files[line.id] || {}
    const hiddenSet = new Set(hidden[line.id] || [])
    const picked = picks[line.id] || null
    const rows = rowsByLine[line.id] || []
    const isEditing = editingLine === line.id
    const maxDur = line.max ?? null
    const maxSeen = Math.max(0, ...rows.map((n) => lineFiles[n.id]?.dur || 0), details ? maxDur || 0 : 0)
    const timeScaleMax = maxSeen > 0 ? maxSeen * 1.05 : undefined
    const overMaxCount = maxDur ? rows.filter((n) => (lineFiles[n.id]?.dur || 0) > maxDur).length : 0
    const takeCount = Object.keys(lineFiles).length
    const hiddenCount = Object.keys(lineFiles).filter((n) => hiddenSet.has(n)).length
    const linePending = pending.filter((p) => p.lineId === line.id)
    const visibleNames = new Set(rows.map((r) => r.id))
    const orphanPending = linePending.filter((p) => !visibleNames.has(p.base))

    return (
      <section
        key={line.id}
        id={`line-${line.id}`}
        className={cn(
          'group/line rounded-xl bg-[var(--bg-elevated)] px-4 py-3 space-y-2 border transition-colors',
          flashLine === line.id ? 'border-[var(--accent)]/50' : 'border-transparent',
        )}
      >
        {/* Line header */}
        <div className="flex items-start gap-3">
          <span className="font-mono text-[11px] font-semibold text-[var(--accent)] pt-0.5 shrink-0">[{line.id}]</span>

          {isEditing ? (
            <div className="flex-1 space-y-2">
              <Textarea
                rows={2}
                autoFocus
                value={editText}
                onChange={(e) => setEditText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
                    e.preventDefault()
                    void saveEdit(line)
                  }
                  if (e.key === 'Escape') setEditingLine(null)
                }}
                className="text-xs"
              />
              <div className="flex items-center gap-2">
                <label className="flex items-center gap-1 text-[11px] text-[var(--fg-muted)]">
                  max
                  <Input
                    type="number"
                    step="0.1"
                    placeholder="—"
                    value={editMax}
                    onChange={(e) => setEditMax(e.target.value)}
                    className="w-20 h-7 font-mono text-[11px]"
                  />
                  s
                </label>
                <Button size="xs" variant="primary" onClick={() => void saveEdit(line)} title={`Save (${shortcut('↵')})`}>
                  Save
                </Button>
                <Button size="xs" variant="ghost" onClick={() => setEditingLine(null)}>
                  Cancel
                </Button>
              </div>
            </div>
          ) : (
            <div className="min-w-0 flex-1">
              <div className="text-base text-[var(--fg)] leading-relaxed tracking-tight break-words">
                <EmphasisText text={line.text} />
              </div>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 mt-1 text-xs empty:hidden">
                {picked && lineFiles[picked] ? (
                  <span className="inline-flex items-center gap-1 font-medium text-[var(--local)]">
                    <Check className="w-3 h-3" /> {picked}
                  </span>
                ) : null}
                {(details || overMaxCount > 0) && maxDur != null && <span className="font-mono tabular-nums text-[var(--fg-muted)]">max {maxDur}s</span>}
                {overMaxCount > 0 && (
                  <span className="font-mono tabular-nums text-[var(--warn)]">
                    {overMaxCount} over max
                  </span>
                )}
                {details && <span className="tabular-nums text-[var(--fg-muted)]">
                  {takeCount} take{takeCount === 1 ? '' : 's'}
                </span>}
                {hiddenCount > 0 && (
                  <button
                    onClick={() => setShowHidden((p) => ({ ...p, [line.id]: !p[line.id] }))}
                    className="text-[var(--fg-muted)] hover:text-[var(--fg)] cursor-pointer"
                  >
                    {showHidden[line.id] ? 'hide hidden' : `show ${hiddenCount} hidden`}
                  </button>
                )}
              </div>
            </div>
          )}

          {/* Line controls */}
          <div className="flex items-center gap-0.5 shrink-0">
            <Button
              size="xs"
              variant="ghost"
              className="opacity-60 group-hover/line:opacity-100 focus-visible:opacity-100 transition-opacity"
              onClick={() => void copyLineBrief(line)}
              title="Copy brief · this line, its takes and your notes as Markdown for any agent (Claude Code, Codex, Gemini, Antigravity, Cursor)"
              aria-label="Copy brief"
            >
              <ClipboardCopy className="w-3 h-3" />
            </Button>
            <Button
              size="xs"
              variant="ghost"
              disabled={castCount === 0}
              onClick={() => void generateLines([line.id])}
              title="Generate missing takes for this line"
            >
              <Sparkles className="w-3 h-3" /> Generate
            </Button>
            {project.editable && !isEditing && (
              <div className="flex items-center gap-0.5 opacity-60 group-hover/line:opacity-100 focus-within:opacity-100 transition-opacity">
                <Button
                  size="xs"
                  variant="ghost"
                  title="Edit line"
                  onClick={() => {
                    setEditingLine(line.id)
                    setEditText(line.text)
                    setEditMax(line.max != null ? String(line.max) : '')
                  }}
                >
                  <Edit3 className="w-3 h-3" />
                </Button>
                <Button size="xs" variant="ghost" title="Move up" disabled={idx === 0} onClick={() => void moveLine(line.id, -1)}>
                  <ArrowUp className="w-3 h-3" />
                </Button>
                <Button
                  size="xs"
                  variant="ghost"
                  title="Move down"
                  disabled={idx === lines.length - 1}
                  onClick={() => void moveLine(line.id, 1)}
                >
                  <ArrowDown className="w-3 h-3" />
                </Button>
                <Button size="xs" variant="ghost" title="Delete line" onClick={() => void deleteLine(line)}>
                  <Trash2 className="w-3 h-3 text-[var(--danger)]" />
                </Button>
              </div>
            )}
          </div>
        </div>

        {/* Take lanes */}
        {takeCount === 0 && linePending.length === 0 ? (
          <div className="text-xs text-[var(--fg-muted)] pl-1">
            No takes yet — <strong className="font-medium">Generate</strong> makes one per Voice Cast profile.
          </div>
        ) : (
          <div className="space-y-0.5">
            {rows.map((node, i) => {
              const name = node.id
              const rec = lineFiles[name]
              const key = takeKey(line.id, name)
              const track = lineTrack(project.id, line.id, name, rec)
              const parentRec = rec.parent ? lineFiles[rec.parent] : undefined
              // Agent takes whose parent is on this line: one click to hear before (A) / after (B).
              const parentTrack =
                parentRec && rec.parent && isAgentAuthor(rec.by) ? lineTrack(project.id, line.id, rec.parent, parentRec) : null
              const suggestionCount = openCritiques(rec.critiques).length
              const chips = parentRec
                ? computeDiffChips(diffSource(parentRec, line.text), diffSource(rec, line.text))
                : []
              const isPicked = picked === name
              const isHidden = hiddenSet.has(name)
              const note = notes[key] ?? ''
              const editingNote = noteEditing === key
              const noteVal = noteDrafts[key] ?? note
              const finishNote = (commit: boolean) => {
                setNoteEditing(null)
                if (commit) saveNote(line.id, name, noteVal)
                setNoteDrafts((p) => {
                  const n = { ...p }
                  delete n[key]
                  return n
                })
              }
              const noteEl =
                editingNote ? (
                  <input
                    autoFocus
                    placeholder="Listening note… (↵ save · Esc cancel)"
                    value={noteVal}
                    onChange={(e) => setNoteDrafts((p) => ({ ...p, [key]: e.target.value }))}
                    onBlur={() => finishNote(true)}
                    onKeyDown={(e) => {
                      e.stopPropagation()
                      if (e.key === 'Enter') finishNote(true)
                      if (e.key === 'Escape') finishNote(false)
                    }}
                    className="w-full max-w-xl h-6 px-2 text-[11px] rounded bg-[var(--bg-subtle)] text-[var(--fg)] placeholder:text-[var(--fg-faint)] focus:outline-none focus:ring-1 focus:ring-[var(--accent)]"
                  />
                ) : note ? (
                  <button
                    type="button"
                    onClick={() => setNoteEditing(key)}
                    className="text-left text-xs text-[var(--fg-muted)] hover:text-[var(--fg)] cursor-pointer whitespace-pre-wrap [overflow-wrap:anywhere] max-w-full"
                    title="Edit note"
                  >
                    “{note}”
                  </button>
                ) : undefined
              const actions: TakeLaneAction[] = [
                {
                  key: 'pick',
                  label: isPicked ? 'Unpick' : 'Pick for export',
                  shortcut: 'P',
                  icon: <Check className="w-3.5 h-3.5" />,
                  active: isPicked,
                  tone: 'local',
                  onClick: () => pickTake(line.id, name),
                },
                {
                  key: 'hide',
                  label: isPicked ? 'Picked takes can’t be hidden' : isHidden ? 'Restore' : 'Hide',
                  shortcut: 'H',
                  icon: isHidden ? <Eye className="w-3.5 h-3.5" /> : <EyeOff className="w-3.5 h-3.5" />,
                  disabled: isPicked,
                  onClick: () => toggleHide(line.id, name),
                },
                {
                  key: 'tweak',
                  label: 'Fork & adjust settings',
                  shortcut: 'F',
                  icon: <GitFork className="w-3.5 h-3.5" />,
                  active: tweak?.lineId === line.id && tweak.name === name,
                  onClick: () =>
                    setTweak((p) => (p?.lineId === line.id && p.name === name ? null : { lineId: line.id, name })),
                },
                {
                  key: 'reroll',
                  label: 'Generate again with a new seed',
                  shortcut: 'R',
                  icon: <Dices className="w-3.5 h-3.5" />,
                  onClick: () => void reroll(line.id, name),
                },
                ...(parentTrack
                  ? [
                      {
                        key: 'parent-ab',
                        label: 'Compare with parent (A/B)',
                        icon: <GitCompareArrows className="w-3.5 h-3.5" />,
                        active: slotA?.id === parentTrack.id && slotB?.id === track.id,
                        onClick: () => compareAB(parentTrack, track),
                      } satisfies TakeLaneAction,
                    ]
                  : []),
                {
                  key: 'a',
                  label: slotA?.id === track.id ? 'Unpin A' : 'Pin as A for comparison',
                  shortcut: 'A',
                  icon: <span className="font-mono text-[11px] font-semibold">A</span>,
                  active: slotA?.id === track.id,
                  onClick: () => pinA(line.id, name, rec),
                },
                {
                  key: 'b',
                  label: slotB?.id === track.id ? 'Unpin B' : 'Pin as B for comparison',
                  active: slotB?.id === track.id,
                  shortcut: '⇧B',
                  icon: <span className="font-mono text-[11px] font-semibold">B</span>,
                  onClick: () => pinB(line.id, name, rec),
                },
                {
                  key: 'note',
                  label: 'Note on the whole take',
                  icon: <MessageSquare className="w-3.5 h-3.5" />,
                  active: Boolean(note),
                  onClick: () => setNoteEditing(key),
                },
              ]
              const childPending = linePending.filter((p) => p.base === name)
              return (
                <React.Fragment key={name}>
                  <TakeLaneRow
                    takeId={key}
                    index={i + 1}
                    track={track}
                    label={name}
                    engine={rec.engine}
                    providerType={rec.provider_type}
                    author={rec.by}
                    origin={rec.origin && rec.origin !== 're-roll' ? rec.origin : null}
                    dur={rec.dur}
                    lufs={rec.lufs}
                    pitchHz={rec.pitch_hz}
                    pitchRangeSt={rec.pitch_range_st}
                    maxDuration={maxDur}
                    timeScaleMax={timeScaleMax}
                    pauses={rec.pauses}
                    diffChips={chips}
                    depth={node.depth}
                    isLastChild={node.isLast}
                    guides={node.guides}
                    focused={focusedId === key}
                    picked={isPicked}
                    hidden={isHidden}
                    actions={actions}
                    onFocus={() => setFocus(key)}
                    labelExtra={
                      isPicked ? (
                        <span className="shrink-0 inline-flex items-center gap-0.5 px-1.5 rounded bg-[var(--local-soft)] text-[var(--local)] text-[10px] font-medium leading-[16px]">
                          <Check className="w-2.5 h-2.5" /> picked
                        </span>
                      ) : undefined
                    }
                    details={details}
                    seed={rec.seed}
                    editingNote={editingNote}
                    note={noteEl}
                    suggestionCount={suggestionCount}
                    suggestions={suggestionCount > 0 && (
                      <AgentCritiques
                        projectId={project.id}
                        target={{ line: line.id, variant: name, created: rec.created }}
                        critiques={rec.critiques}
                        track={track}
                        onTryFix={(c, fix) => tryCritiqueFix(line.id, name, c, fix)}
                        onChanged={() => onReload()}
                      />
                    )}
                  />
                  {tweak?.lineId === line.id && tweak.name === name && (
                    <div className="pl-[68px] py-1">
                      <TweakDrawer
                        engines={runnableEngines}
                        refs={project.refs}
                        initial={{
                          engine: rec.engine || runnableEngines[0]?.name || '',
                          settings: rec.settings || {},
                          seed: null,
                          text: rec.source_text || line.text,
                        }}
                        parent={diffSource(rec, line.text)}
                        onGenerate={(v) => generateTweak(line.id, name, v)}
                        onClose={() => setTweak(null)}
                      />
                    </div>
                  )}
                  {renderShimmers(childPending, node.depth + 1)}
                </React.Fragment>
              )
            })}
            {renderShimmers(orphanPending, 0)}
          </div>
        )}
      </section>
    )
  }

  return (
    <div className="max-w-6xl mx-auto p-6 space-y-4">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 pb-2">
        <div className="min-w-0">
          <div className="flex items-center gap-2.5">
            <h1 className="text-base font-semibold text-[var(--fg)]">Production Script</h1>
            <Badge tone={pickedCount === lines.length && lines.length > 0 ? 'local' : 'neutral'}>
              {pickedCount} / {lines.length} picked
            </Badge>
            {details && <Badge>{castCount} cast voice{castCount === 1 ? '' : 's'}</Badge>}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <Button variant={details ? 'secondary' : 'ghost'} aria-pressed={details} onClick={() => setDetails(v => !v)}
            title="Compare measurements and settings across takes">
            <AudioLines size={15} /> Details
          </Button>
          <Button size="sm" variant="ghost" disabled={pickedCount === 0} onClick={playFullCut} title="Listen to your selected takes in script order">
            <Play className="w-3.5 h-3.5" /> Full Cut
          </Button>
          {project.editable && (
            <>
              <Button size="sm" variant="ghost" onClick={() => setImportOpen(true)}>
                <Upload className="w-3.5 h-3.5" /> Paste Full Script
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setAddOpen(true)}>
                <Plus className="w-3.5 h-3.5" /> Add Line
              </Button>
            </>
          )}
          <Button
            size="sm"
            variant="secondary"
            disabled={lines.length === 0 || castCount === 0}
            onClick={() => void generateLines()}
          >
            <Sparkles className="w-3.5 h-3.5" /> Generate Missing
          </Button>
          <Button size="sm" variant="primary" disabled={pickedCount === 0} onClick={openExport}>
            <Download className="w-3.5 h-3.5" /> Export Picks
          </Button>
        </div>
      </div>

      {castCount === 0 && (
        <div className="rounded-xl bg-[var(--bg-subtle)] px-4 py-3 flex flex-wrap items-center justify-between gap-3">
          <div className="text-xs text-[var(--fg)]">
            <strong className="font-semibold">No Voice Cast profiles yet.</strong> Add one or more local/cloud voices to
            batch-generate lines.
          </div>
          <Button size="xs" variant="primary" onClick={onOpenCast}>
            Configure Voice Cast
          </Button>
        </div>
      )}

      {lines.length === 0 ? (
        <EmptyState
          icon={<FileText className="w-5 h-5" />}
          title="No lines in script.txt yet"
          description="Add lines manually, paste a full narration script, or click '→ Script' on any winning take in your Audio Notebook."
          action={
            <>
              <Button variant="primary" onClick={() => setAddOpen(true)}>
                <Plus className="w-3.5 h-3.5" /> Add Line
              </Button>
              <Button variant="secondary" onClick={() => setImportOpen(true)}>
                <Upload className="w-3.5 h-3.5" /> Paste Script
              </Button>
            </>
          }
        />
      ) : (
        <div className="space-y-3">{lines.map((line, idx) => renderLine(line, idx))}</div>
      )}

      {/* Add Line Modal */}
      <Modal
        open={addOpen}
        onClose={() => setAddOpen(false)}
        title="Add Narration Line"
        footer={
          <>
            <Button variant="ghost" onClick={() => setAddOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              disabled={!newLineText.trim()}
              onClick={async () => {
                try {
                  const res = await api.scriptOp(project.id, {
                    op: 'add',
                    text: newLineText,
                    id: newLineId.trim() || undefined,
                    max: newLineMax.trim() ? parseFloat(newLineMax) : undefined,
                  })
                  setNewLineText('')
                  setNewLineId('')
                  setNewLineMax('')
                  setAddOpen(false)
                  if (res.line) setPendingLineFocus(res.line)
                  onReload()
                } catch (e) {
                  toast.error(errMsg(e))
                }
              }}
            >
              Add Line
            </Button>
          </>
        }
      >
        <div className="space-y-3">
          <div className="space-y-1">
            <label className="text-xs font-medium text-[var(--fg)]">Text (use [[word]] for emphasis)</label>
            <Textarea autoFocus rows={3} value={newLineText} onChange={(e) => setNewLineText(e.target.value)} />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1">
              <label className="text-xs font-medium text-[var(--fg)]">Line ID (optional)</label>
              <Input value={newLineId} onChange={(e) => setNewLineId(e.target.value)} placeholder="Auto (01, 02...)" className="font-mono" />
            </div>
            <div className="space-y-1">
              <label className="text-xs font-medium text-[var(--fg)]">Max Seconds (optional)</label>
              <Input
                type="number"
                step="0.1"
                value={newLineMax}
                onChange={(e) => setNewLineMax(e.target.value)}
                placeholder="e.g. 4.5"
                className="font-mono"
              />
            </div>
          </div>
        </div>
      </Modal>

      {/* Bulk Paste / Import Script Modal */}
      <Modal
        open={importOpen}
        onClose={() => setImportOpen(false)}
        title="Paste / Import Narration Script"
        subtitle="One narration line per row. Supports [id] prefixes, [[emphasis]], and | max 4.5."
        footer={
          <>
            <Button variant="ghost" onClick={() => setImportOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              disabled={!importText.trim()}
              onClick={async () => {
                try {
                  await api.importScript(project.id, importText, importReplace)
                  setImportText('')
                  setImportOpen(false)
                  onReload()
                } catch (e) {
                  toast.error(errMsg(e))
                }
              }}
            >
              Import Lines
            </Button>
          </>
        }
      >
        <div className="space-y-3">
          <Textarea
            rows={8}
            value={importText}
            onChange={(e) => setImportText(e.target.value)}
            placeholder={'[open] Look up on a clear night.\nEvery star you see is a [[sun]]. | max 3.5'}
            className="font-mono"
          />
          <label className="flex items-center gap-2 text-xs text-[var(--fg-muted)] cursor-pointer">
            <input
              type="checkbox"
              checked={importReplace}
              onChange={(e) => setImportReplace(e.target.checked)}
              className="accent-[var(--accent)]"
            />
            Replace existing script lines instead of appending
          </label>
        </div>
      </Modal>

      {/* Export Picks Modal */}
      <Modal
        open={exportOpen}
        onClose={() => setExportOpen(false)}
        title="Export Picked Narration"
        subtitle="Write chosen <id>.wav files and manifest.json directly to any target folder on disk."
        footer={
          <>
            <Button variant="ghost" onClick={() => setExportOpen(false)}>
              Close
            </Button>
            {exportResult && (
              <Button variant="secondary" onClick={() => void api.revealFs(exportResult.dest).catch((e) => toast.error(errMsg(e)))}>
                <FolderOpen className="w-3.5 h-3.5" /> Open folder
              </Button>
            )}
            <Button variant="primary" disabled={pickedCount === 0} onClick={() => void handleExport()}>
              <Download className="w-3.5 h-3.5" /> Export {pickedCount} Line{pickedCount === 1 ? '' : 's'}
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-[var(--fg)]">Destination Folder</label>
            <div className="flex gap-2">
              <Input value={exportDest} onChange={(e) => setExportDest(e.target.value)} className="font-mono" />
              <Button variant="secondary" onClick={() => setExportBrowse(true)}>
                <FolderOpen className="w-3.5 h-3.5" /> Browse
              </Button>
            </div>
          </div>
          <label className="flex items-center gap-2 text-xs text-[var(--fg)] cursor-pointer">
            <input type="checkbox" checked={exportGain} onChange={(e) => setExportGain(e.target.checked)} className="accent-[var(--accent)]" />
            Apply loudness normalization ({project.target_lufs} LUFS) directly to exported WAVs
          </label>
          <label className="flex items-center gap-2 text-xs text-[var(--fg-muted)] cursor-pointer">
            <input
              type="checkbox"
              checked={saveExportDest}
              onChange={(e) => setSaveExportDest(e.target.checked)}
              className="accent-[var(--accent)]"
            />
            Remember this folder as the project&apos;s default export path
          </label>
          {exportResult && (
            <div className="rounded-xl bg-[var(--local-soft)] p-3 text-xs space-y-1">
              <div className="font-semibold text-[var(--local)]">Exported {exportResult.count} file(s) + manifest.json</div>
              <div className="font-mono text-[11px] text-[var(--fg)]">{exportResult.short_dest}</div>
              {exportResult.missing.length > 0 && (
                <div className="text-[11px] text-[var(--fg-muted)]">Unpicked lines skipped: {exportResult.missing.join(', ')}</div>
              )}
            </div>
          )}
        </div>
      </Modal>

      <FolderPickerModal
        open={exportBrowse}
        initialPath={exportDest || project.root}
        title="Choose Export Destination Folder"
        onClose={() => setExportBrowse(false)}
        onSelect={(p) => setExportDest(p)}
      />
    </div>
  )
}
