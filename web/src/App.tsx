import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Activity,
  AudioWaveform,
  Bookmark,
  BookOpen,
  CheckCircle2,
  ChevronsUpDown,
  Cloud,
  Cpu,
  FileText,
  FolderOpen,
  FolderPlus,
  Home,
  Keyboard,
  Layers,
  ListMusic,
  Mic,
  Moon,
  Play,
  Plus,
  Search,
  Settings,
  Share,
  Sliders,
  Sun,
  Users,
  X,
} from 'lucide-react'
import { api } from '@/lib/api'
import { audioEngine, useAudioSelector } from '@/lib/audioEngine'
import { emitApp, isTypingTarget } from '@/lib/appEvents'
import { toast } from '@/lib/toast'
import type { HubEngine, Job, Notebook, Preferences, Preset, ProjectState, ProjectSummary, ScratchRunResult } from '@/types'
import { CommandPalette, type PaletteCommand } from '@/components/CommandPalette'
import { FolderPickerModal } from '@/components/FolderPickerModal'
import { GlobalTransportBar } from '@/components/GlobalTransportBar'
import { NewProjectModal } from '@/components/NewProjectModal'
import { ShortcutsModal } from '@/components/ShortcutsModal'
import { Badge, Button, Kbd, ProgressBar, SectionLabel, cn } from '@/components/ui'
import { Onboarding } from '@/components/shell/Onboarding'
import { QuickLabPrompt } from '@/components/shell/QuickLabPrompt'
import { ToastStack } from '@/components/shell/ToastStack'
import { isEngineReady } from '@/components/shell/engineSetup'
import { ModelHubView } from '@/views/ModelHubView'
import { NotebookView } from '@/views/NotebookView'
import { PresetsView } from '@/views/PresetsView'
import { ProjectAssetsView } from '@/views/ProjectAssetsView'
import { ScriptStudioView } from '@/views/ScriptStudioView'
import { SettingsView } from '@/views/SettingsView'

type TopNav = 'workspace' | 'hub' | 'presets' | 'settings'
type ProjectSubView = 'notebook' | 'script' | 'cast' | 'refs' | 'files'

const isActiveJob = (j: Job) => j.status === 'queued' || j.status === 'running'
const ENGINE_ERROR_RE = /not installed|api key|consent|keychain|engine|model weights|missing model|gemini/i

/** Views call onToast(msg,'err') for errors and onToast(msg) for confirmations. */
const onToast = (msg: string, tone: 'ok' | 'err' = 'ok') => {
  if (tone === 'err') toast.error(msg)
  else toast.info(msg)
}

const projectTitle = (p: ProjectSummary) => p.title || p.folder.split('/').filter(Boolean).pop() || p.folder

export function App() {
  const [topNav, setTopNav] = useState<TopNav>('workspace')
  const [projects, setProjects] = useState<ProjectSummary[]>([])
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null)
  const [project, setProject] = useState<ProjectState | null>(null)
  const [subView, setSubView] = useState<ProjectSubView>('notebook')
  const [activeNotebookId, setActiveNotebookId] = useState<string | null>(null)
  const [notebook, setNotebook] = useState<Notebook | null>(null)

  const [hubEngines, setHubEngines] = useState<HubEngine[]>([])
  const [globalsLoaded, setGlobalsLoaded] = useState(false)
  const [presets, setPresets] = useState<Preset[]>([])
  const [jobs, setJobs] = useState<Job[]>([])
  const [prefs, setPrefs] = useState<Preferences>({
    theme: 'dark',
    target_lufs: -18.0,
    cloud_consent: {},
    default_project_root: '~/Documents',
  })

  const [newProjectOpen, setNewProjectOpen] = useState(false)
  const [openFolderModal, setOpenFolderModal] = useState(false)
  const [jobsDrawerOpen, setJobsDrawerOpen] = useState(false)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [paletteMode, setPaletteMode] = useState<'all' | 'projects'>('all')
  const [shortcutsOpen, setShortcutsOpen] = useState(false)

  // Refs for long-lived listeners (SSE, keydown) so they never need re-binding
  const activeProjectIdRef = useRef(activeProjectId)
  activeProjectIdRef.current = activeProjectId
  const activeNotebookIdRef = useRef(activeNotebookId)
  activeNotebookIdRef.current = activeNotebookId
  const paletteOpenRef = useRef(paletteOpen)
  paletteOpenRef.current = paletteOpen
  const shortcutsOpenRef = useRef(shortcutsOpen)
  shortcutsOpenRef.current = shortcutsOpen
  const levelMatched = useAudioSelector((s) => s.levelMatched)
  const levelMatchedRef = useRef(levelMatched)
  levelMatchedRef.current = levelMatched
  const toastedJobs = useRef<Set<string>>(new Set())

  // Apply theme class to <html>
  useEffect(() => {
    document.documentElement.classList.toggle('dark', prefs.theme !== 'light')
  }, [prefs.theme])

  const refreshHub = useCallback(() => {
    void api
      .hubEngines(activeProjectIdRef.current || undefined)
      .then((r) => setHubEngines(r.engines))
      .catch(() => {})
  }, [])

  const loadGlobals = useCallback(async () => {
    try {
      const [pRes, hRes, prRes, jRes, prefRes] = await Promise.all([
        api.listProjects(),
        api.hubEngines(),
        api.listPresets(),
        api.listJobs(),
        api.getPreferences(),
      ])
      setProjects(pRes.projects)
      setHubEngines(hRes.engines)
      setPresets(prRes.presets)
      setJobs(jRes.jobs)
      setPrefs(prefRes)
      audioEngine.setTargetLufs(prefRes.target_lufs || -18.0)

      // Respect URL /projects/<id> on initial load; otherwise land on Home (Quick Lab + recent projects)
      const m = window.location.pathname.match(/^\/projects\/([0-9a-f]{10})/)
      if (m && pRes.projects.some((x) => x.id === m[1] && !x.error)) {
        setActiveProjectId((cur) => cur || m[1])
      }
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setGlobalsLoaded(true)
    }
  }, [])

  const reloadProjectList = useCallback(async () => {
    try {
      const res = await api.listProjects()
      setProjects(res.projects)
    } catch {
      // keep previous list
    }
  }, [])

  const loadProject = useCallback(async (pid: string) => {
    try {
      const state = await api.getProject(pid)
      if (activeProjectIdRef.current !== pid) return
      setProject(state)
      setHubEngines(state.engines)
      audioEngine.setTargetLufs(state.target_lufs)
      if (state.notebooks.length > 0) {
        setActiveNotebookId((cur) => (cur && state.notebooks.some((n) => n.id === cur) ? cur : state.notebooks[0].id))
      } else {
        setActiveNotebookId(null)
        setNotebook(null)
      }
    } catch (e) {
      toast.error((e as Error).message)
    }
  }, [])

  const loadNotebook = useCallback(async (pid: string, nid: string) => {
    try {
      const res = await api.getNotebook(pid, nid)
      if (activeProjectIdRef.current !== pid || activeNotebookIdRef.current !== nid) return
      setNotebook(res.notebook)
    } catch (e) {
      toast.error((e as Error).message)
    }
  }, [])

  useEffect(() => {
    void loadGlobals()
  }, [loadGlobals])

  useEffect(() => {
    if (activeProjectId) {
      void loadProject(activeProjectId)
    } else {
      setProject(null)
      setNotebook(null)
    }
  }, [activeProjectId, loadProject])

  useEffect(() => {
    if (activeProjectId && activeNotebookId) {
      void loadNotebook(activeProjectId, activeNotebookId)
    }
  }, [activeProjectId, activeNotebookId, loadNotebook])

  // Live SSE stream for jobs, installs, downloads and synthesis completion (one connection for the app's lifetime)
  useEffect(() => {
    const es = new EventSource('/api/events')
    es.addEventListener('job', (ev) => {
      let job: Job
      try {
        job = JSON.parse((ev as MessageEvent).data) as Job
      } catch {
        return
      }
      setJobs((prev) => {
        const idx = prev.findIndex((j) => j.id === job.id)
        if (idx >= 0) {
          const copy = [...prev]
          copy[idx] = job
          return copy
        }
        return [job, ...prev].slice(0, 50)
      })
      const finished = job.status === 'failed' || job.status === 'done'
      if (!finished || toastedJobs.current.has(job.id)) return
      toastedJobs.current.add(job.id)
      const engineJob = job.kind.startsWith('engine_')
      if (job.status === 'failed' && job.error) {
        const engineRelated = engineJob || job.kind === 'audition' || ENGINE_ERROR_RE.test(job.error)
        toast.error(
          job.error,
          engineRelated
            ? {
                label: 'Open Model Hub',
                run: () => setTopNav('hub'),
              }
            : undefined,
        )
      }
      if (engineJob) {
        refreshHub()
        if (job.status === 'done' && job.kind !== 'engine_update') toast.info(`${job.label}: done`)
      }
    })
    es.addEventListener('project_changed', (ev) => {
      try {
        const info = JSON.parse((ev as MessageEvent).data) as { project_id?: string }
        const pid = activeProjectIdRef.current
        if (info.project_id && info.project_id === pid) {
          void loadProject(pid)
          const nid = activeNotebookIdRef.current
          if (nid) void loadNotebook(pid, nid)
        }
      } catch {
        // ignore
      }
    })
    es.addEventListener('hub_changed', () => {
      refreshHub()
      const pid = activeProjectIdRef.current
      if (pid) void loadProject(pid)
    })
    return () => es.close()
  }, [loadProject, loadNotebook, refreshHub])

  // Global keyboard shortcuts
  useEffect(() => {
    // ⌘K / Ctrl+K in the capture phase: works while typing and while the palette input has focus
    const onPaletteKey = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey
      if (mod && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        e.stopPropagation()
        setShortcutsOpen(false)
        setPaletteMode('all')
        setPaletteOpen((v) => !v)
      }
    }
    const onKey = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey
      // Palette / shortcuts sheet own their keys while open
      if (paletteOpenRef.current || shortcutsOpenRef.current) return
      if (e.defaultPrevented || mod || e.altKey) return
      if (isTypingTarget(e.target)) return
      const modalOpen = Boolean(document.querySelector('[aria-modal="true"]'))

      if (e.code === 'Space' && !e.shiftKey) {
        e.preventDefault()
        audioEngine.togglePlayPause()
      } else if (e.code === 'KeyB' && !e.shiftKey) {
        e.preventDefault()
        audioEngine.toggleAB()
      } else if (e.code === 'KeyL') {
        e.preventDefault()
        if (e.shiftKey) audioEngine.toggleLoop()
        else audioEngine.setLevelMatched(!levelMatchedRef.current)
      } else if (e.key === '?') {
        e.preventDefault()
        setShortcutsOpen(true)
      } else if (e.key === 'Escape' && !modalOpen) {
        audioEngine.clearLoop()
      }
    }
    window.addEventListener('keydown', onPaletteKey, true)
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('keydown', onPaletteKey, true)
      window.removeEventListener('keydown', onKey)
    }
  }, [])

  // Fire a view event once the target view is mounted (after navigation / project switch)
  const pendingEmit = useRef<{ view: 'notebook' | 'script'; fire: () => void } | null>(null)
  const [emitTick, setEmitTick] = useState(0)
  const emitWhenReady = useCallback((view: 'notebook' | 'script', fire: () => void) => {
    pendingEmit.current = { view, fire }
    setEmitTick((t) => t + 1)
  }, [])
  useEffect(() => {
    const p = pendingEmit.current
    if (!p) return
    const ready =
      topNav === 'workspace' &&
      project !== null &&
      project.id === activeProjectId &&
      subView === p.view &&
      (p.view !== 'notebook' || (notebook !== null && notebook.id === activeNotebookId))
    if (!ready) return
    pendingEmit.current = null
    window.setTimeout(p.fire, 60)
  }, [emitTick, topNav, project, activeProjectId, subView, notebook, activeNotebookId])

  const updatePrefs = async (patch: Partial<Preferences>) => {
    try {
      const next = await api.patchPreferences(patch)
      setPrefs(next)
    } catch (e) {
      toast.error((e as Error).message)
    }
  }

  const activeJobs = useMemo(() => jobs.filter(isActiveJob), [jobs])
  const readyEngines = useMemo(() => hubEngines.filter(isEngineReady), [hubEngines])
  const localInstalledCount = useMemo(
    () => hubEngines.filter((e) => e.provider_type === 'local' && e.installed).length,
    [hubEngines],
  )
  const geminiEngine = useMemo(() => hubEngines.find((e) => e.name === 'gemini-tts'), [hubEngines])

  /** Notebook ids with a queued/running job (meta.notebook_id from execute_cell / fork; label fallback). */
  const busyNotebookIds = useMemo(() => {
    const ids = new Set<string>()
    if (!project) return ids
    for (const j of activeJobs) {
      if (j.project_id && j.project_id !== project.id) continue
      const nid = j.meta?.notebook_id ?? j.meta?.nid
      if (typeof nid === 'string') {
        ids.add(nid)
      } else if (j.project_id === project.id) {
        for (const nb of project.notebooks) if (nb.title && j.label.includes(nb.title)) ids.add(nb.id)
      }
    }
    return ids
  }, [activeJobs, project])

  const selectProject = useCallback((pid: string, initialView: ProjectSubView = 'notebook') => {
    if (pid !== activeProjectIdRef.current) {
      setActiveNotebookId(null)
      setNotebook(null)
      setProject(null)
    }
    setActiveProjectId(pid)
    setTopNav('workspace')
    setSubView(initialView)
    window.history.replaceState(null, '', `/projects/${pid}`)
  }, [])

  const goHome = () => {
    setActiveProjectId(null)
    setActiveNotebookId(null)
    setTopNav('workspace')
    window.history.replaceState(null, '', '/')
  }

  const openNotebook = (nid: string) => {
    setActiveNotebookId(nid)
    setSubView('notebook')
    setTopNav('workspace')
  }

  const createNotebook = async (title = 'Untitled Notebook'): Promise<string | null> => {
    if (!project) return null
    try {
      const res = await api.createNotebook(project.id, title)
      openNotebook(res.notebook.id)
      await loadProject(project.id)
      return res.notebook.id
    } catch (e) {
      toast.error((e as Error).message)
      return null
    }
  }

  const openScriptLine = (lineId: string) => {
    setTopNav('workspace')
    setSubView('script')
    emitWhenReady('script', () => emitApp('tts:focus-line', { lineId }))
  }

  const addCell = async () => {
    if (!project) return
    setTopNav('workspace')
    setSubView('notebook')
    if (!activeNotebookId) {
      const nid = await createNotebook()
      if (!nid) return
    }
    emitWhenReady('notebook', () => emitApp('tts:add-cell', { kind: 'synth' }))
  }

  const scriptAction = (name: 'tts:play-full-cut' | 'tts:open-export') => {
    setTopNav('workspace')
    setSubView('script')
    emitWhenReady('script', () => emitApp(name, {}))
  }

  const connectGemini = () => {
    setTopNav('hub')
    window.setTimeout(() => emitApp('tts:focus-gemini-key', {}), 80)
  }

  const openPalette = (mode: 'all' | 'projects' = 'all') => {
    setShortcutsOpen(false)
    setPaletteMode(mode)
    setPaletteOpen(true)
  }

  const onQuickLabLaunched = async (res: ScratchRunResult) => {
    setJobs((prev) => [res.job, ...prev.filter((j) => j.id !== res.job.id)].slice(0, 50))
    await reloadProjectList()
    const same = activeProjectIdRef.current === res.project_id
    selectProject(res.project_id, 'notebook')
    setActiveNotebookId(res.notebook_id)
    if (same) {
      void loadProject(res.project_id)
      void loadNotebook(res.project_id, res.notebook_id)
    }
  }

  const buildCommands = (): PaletteCommand[] => {
    const ic = 'w-3.5 h-3.5'
    const cmds: PaletteCommand[] = []
    for (const p of projects) {
      if (p.error) continue
      cmds.push({
        id: `project:${p.id}`,
        group: 'Projects',
        label: projectTitle(p),
        hint: p.id === activeProjectId ? 'current' : p.updated_text || undefined,
        keywords: `project switch ${p.folder}`,
        icon: <FolderOpen className={ic} />,
        run: () => selectProject(p.id),
      })
    }
    cmds.push(
      {
        id: 'project:new',
        group: 'Projects',
        label: 'New project…',
        keywords: 'create',
        icon: <FolderPlus className={ic} />,
        run: () => setNewProjectOpen(true),
      },
      {
        id: 'project:open',
        group: 'Projects',
        label: 'Open existing project folder…',
        keywords: 'browse import',
        icon: <FolderOpen className={ic} />,
        run: () => setOpenFolderModal(true),
      },
    )
    if (paletteMode === 'projects') return cmds

    if (project) {
      for (const nb of project.notebooks) {
        cmds.push({
          id: `nb:${nb.id}`,
          group: 'Notebooks',
          label: nb.title,
          hint: `${nb.cell_count} cells`,
          keywords: `notebook ${nb.id}`,
          icon: <BookOpen className={ic} />,
          run: () => openNotebook(nb.id),
        })
      }
      cmds.push(
        {
          id: 'nb:new',
          group: 'Notebooks',
          label: 'New notebook',
          keywords: 'create untitled',
          icon: <Plus className={ic} />,
          run: () => void createNotebook(),
        },
        {
          id: 'cell:add',
          group: 'Notebooks',
          label: 'Add synthesis cell',
          keywords: 'new cell line synth',
          icon: <Plus className={ic} />,
          run: () => void addCell(),
        },
        {
          id: 'script:full-cut',
          group: 'Script',
          label: 'Play Full Cut',
          keywords: 'listen all picked takes',
          icon: <Play className={ic} />,
          run: () => scriptAction('tts:play-full-cut'),
        },
        {
          id: 'script:export',
          group: 'Script',
          label: 'Export…',
          keywords: 'wav render bounce',
          icon: <Share className={ic} />,
          run: () => scriptAction('tts:open-export'),
        },
        {
          id: 'project:reveal',
          group: 'Project',
          label: 'Open project folder in Finder',
          hint: project.short_root,
          keywords: 'reveal finder files',
          icon: <FolderOpen className={ic} />,
          run: () => void api.revealFs(project.root).catch((e: Error) => toast.error(e.message)),
        },
        {
          id: 'view:script',
          group: 'Project',
          label: 'Production Script',
          icon: <FileText className={ic} />,
          run: () => {
            setTopNav('workspace')
            setSubView('script')
          },
        },
        {
          id: 'view:cast',
          group: 'Project',
          label: 'Voice Cast',
          icon: <Users className={ic} />,
          run: () => {
            setTopNav('workspace')
            setSubView('cast')
          },
        },
        {
          id: 'view:refs',
          group: 'Project',
          label: 'Reference Audio',
          icon: <Mic className={ic} />,
          run: () => {
            setTopNav('workspace')
            setSubView('refs')
          },
        },
        {
          id: 'view:files',
          group: 'Project',
          label: 'Exports & Paths',
          icon: <Sliders className={ic} />,
          run: () => {
            setTopNav('workspace')
            setSubView('files')
          },
        },
      )
    }

    cmds.push(
      { id: 'go:home', group: 'Go to', label: 'Home · Quick Lab', keywords: 'welcome scratch', icon: <Home className={ic} />, run: goHome },
      { id: 'go:hub', group: 'Go to', label: 'Model Hub', keywords: 'engines install models', icon: <Cpu className={ic} />, run: () => setTopNav('hub') },
      { id: 'go:presets', group: 'Go to', label: 'Presets', icon: <Bookmark className={ic} />, run: () => setTopNav('presets') },
      { id: 'go:settings', group: 'Go to', label: 'Settings', keywords: 'preferences lufs', icon: <Settings className={ic} />, run: () => setTopNav('settings') },
      {
        id: 'app:gemini',
        group: 'General',
        label: geminiEngine?.auth_status?.configured ? 'Gemini TTS key…' : 'Connect Gemini TTS…',
        keywords: 'api key google ai studio cloud',
        icon: <Cloud className={ic} />,
        run: connectGemini,
      },
      {
        id: 'app:theme',
        group: 'General',
        label: prefs.theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme',
        keywords: 'toggle theme dark light appearance',
        icon: prefs.theme === 'dark' ? <Sun className={ic} /> : <Moon className={ic} />,
        run: () => void updatePrefs({ theme: prefs.theme === 'dark' ? 'light' : 'dark' }),
      },
      {
        id: 'app:shortcuts',
        group: 'General',
        label: 'Keyboard shortcuts',
        hint: '?',
        keywords: 'keys help',
        icon: <Keyboard className={ic} />,
        run: () => setShortcutsOpen(true),
      },
      {
        id: 'app:activity',
        group: 'General',
        label: jobsDrawerOpen ? 'Hide activity' : 'Show activity',
        keywords: 'jobs running progress',
        icon: <Activity className={ic} />,
        run: () => setJobsDrawerOpen((v) => !v),
      },
    )
    // Script lines last: there can be many, and the unfiltered list is capped
    if (project) {
      for (const line of project.lines) {
        const text = line.text.length > 72 ? line.text.slice(0, 72) + '…' : line.text
        cmds.push({
          id: `line:${line.id}`,
          group: 'Script lines',
          label: `[${line.id}] ${text}`,
          hint: project.picks[line.id] ? 'picked' : undefined,
          keywords: `line ${line.spoken}`,
          icon: <ListMusic className={ic} />,
          run: () => openScriptLine(line.id),
        })
      }
    }
    return cmds
  }

  const activeProjectSummary = projects.find((p) => p.id === activeProjectId)
  const currentProjectName = project?.title || (activeProjectSummary ? projectTitle(activeProjectSummary) : null)

  return (
    <div className="h-screen flex flex-col bg-[var(--bg)] text-[var(--fg)] overflow-hidden">
      {/* TOP HEADER */}
      <header className="h-12 shrink-0 border-b border-[var(--border)] bg-[var(--bg-elevated)] px-4 flex items-center justify-between gap-4 z-20">
        <div className="flex items-center gap-5">
          <button onClick={goHome} className="flex items-center gap-2.5 cursor-pointer" title="Home · Quick Lab">
            <div className="w-7 h-7 rounded-lg bg-[var(--accent)] text-white flex items-center justify-center shadow-xs">
              <AudioWaveform className="w-4 h-4" />
            </div>
            <span className="text-[13px] font-semibold tracking-tight text-[var(--fg)]">tts-takes</span>
          </button>

          <nav className="flex items-center gap-0.5">
            {[
              { id: 'workspace' as const, label: 'Workspace', icon: Layers },
              { id: 'hub' as const, label: 'Model Hub', icon: Cpu },
              { id: 'presets' as const, label: 'Presets', icon: Bookmark },
              { id: 'settings' as const, label: 'Settings', icon: Settings },
            ].map((item) => (
              <button
                key={item.id}
                onClick={() => setTopNav(item.id)}
                aria-current={topNav === item.id ? 'page' : undefined}
                className={cn(
                  'inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer',
                  topNav === item.id
                    ? 'bg-[var(--bg-subtle)] text-[var(--fg)]'
                    : 'text-[var(--fg-muted)] hover:text-[var(--fg)] hover:bg-[var(--bg-subtle)]/60',
                )}
              >
                <item.icon className="w-3.5 h-3.5" />
                {item.label}
              </button>
            ))}
          </nav>
        </div>

        <div className="flex items-center gap-1.5">
          <button
            onClick={() => openPalette('all')}
            className="hidden sm:inline-flex items-center gap-2 h-7 pl-2.5 pr-1.5 rounded-lg text-[11px] text-[var(--fg-faint)] bg-[var(--bg-subtle)] hover:text-[var(--fg)] cursor-pointer w-52 justify-between"
            title="Command palette"
          >
            <span className="inline-flex items-center gap-1.5">
              <Search className="w-3 h-3" /> Jump to…
            </span>
            <Kbd>⌘K</Kbd>
          </button>

          <button
            onClick={() => setTopNav('hub')}
            className="hidden lg:inline-flex items-center gap-1.5 px-2.5 h-7 rounded-lg text-[11px] text-[var(--fg-muted)] hover:text-[var(--fg)] hover:bg-[var(--bg-subtle)] cursor-pointer"
          >
            <Cpu className="w-3 h-3 text-[var(--local)]" />
            <span className="font-mono tabular-nums">{localInstalledCount}</span> local
          </button>

          <button
            onClick={connectGemini}
            className={cn(
              'hidden md:inline-flex items-center gap-1.5 px-2.5 h-7 rounded-lg text-[11px] cursor-pointer transition-colors',
              geminiEngine?.auth_status?.configured
                ? 'text-[var(--cloud)] hover:bg-[var(--cloud-soft)]'
                : 'text-[var(--fg-muted)] hover:text-[var(--fg)] hover:bg-[var(--bg-subtle)]',
            )}
          >
            <Cloud className="w-3 h-3" />
            <span>{geminiEngine?.auth_status?.configured ? 'Gemini ready' : 'Connect Gemini TTS'}</span>
          </button>

          <button
            onClick={() => setJobsDrawerOpen((v) => !v)}
            aria-pressed={jobsDrawerOpen}
            className={cn(
              'inline-flex items-center gap-1.5 px-2.5 h-7 rounded-lg text-[11px] cursor-pointer transition-colors',
              activeJobs.length > 0
                ? 'bg-[var(--accent-soft)] text-[var(--accent)]'
                : 'text-[var(--fg-muted)] hover:text-[var(--fg)] hover:bg-[var(--bg-subtle)]',
            )}
          >
            <Activity className={cn('w-3 h-3', activeJobs.length > 0 && 'animate-pulse')} />
            <span>{activeJobs.length > 0 ? `${activeJobs.length} running` : 'Activity'}</span>
          </button>

          <button
            onClick={() => setShortcutsOpen(true)}
            className="p-1.5 rounded-lg text-[var(--fg-muted)] hover:text-[var(--fg)] hover:bg-[var(--bg-subtle)] cursor-pointer"
            title="Keyboard shortcuts (?)"
            aria-label="Keyboard shortcuts"
          >
            <Keyboard className="w-4 h-4" />
          </button>

          <button
            onClick={() => void updatePrefs({ theme: prefs.theme === 'dark' ? 'light' : 'dark' })}
            className="p-1.5 rounded-lg text-[var(--fg-muted)] hover:text-[var(--fg)] hover:bg-[var(--bg-subtle)] cursor-pointer"
            title="Toggle dark / light"
            aria-label="Toggle theme"
          >
            {prefs.theme === 'dark' ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
          </button>
        </div>
      </header>

      {/* BODY */}
      <div className="flex-1 flex min-h-0 overflow-hidden">
        {/* LEFT SIDEBAR (Workspace tab) */}
        {topNav === 'workspace' && (
          <aside className="w-60 shrink-0 border-r border-[var(--border)] bg-[var(--bg-elevated)] flex flex-col min-h-0">
            {/* Project switcher */}
            <div className="p-2.5 flex items-center gap-1">
              <button
                onClick={() => openPalette('projects')}
                className="flex-1 min-w-0 flex items-center justify-between gap-2 h-8 pl-2.5 pr-1.5 rounded-lg hover:bg-[var(--bg-subtle)] cursor-pointer text-left"
                title="Switch project (⌘K)"
              >
                <span className="flex items-center gap-1.5 min-w-0">
                  <span className={cn('text-[13px] font-semibold truncate', currentProjectName ? 'text-[var(--fg)]' : 'text-[var(--fg-muted)]')}>
                    {currentProjectName || (projects.some((p) => !p.error) ? 'Select a project' : 'No projects yet')}
                  </span>
                  <ChevronsUpDown className="w-3 h-3 shrink-0 text-[var(--fg-faint)]" />
                </span>
                <Kbd>⌘K</Kbd>
              </button>
              <button
                onClick={() => setNewProjectOpen(true)}
                className="p-1.5 rounded-lg hover:bg-[var(--bg-subtle)] text-[var(--fg-muted)] hover:text-[var(--accent)] cursor-pointer"
                title="New project"
                aria-label="New project"
              >
                <FolderPlus className="w-3.5 h-3.5" />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto px-2.5 pb-3 space-y-5">
              {project ? (
                <>
                  {/* Notebooks */}
                  <div className="space-y-0.5">
                    <div className="flex items-center justify-between px-1.5 mb-1">
                      <SectionLabel>Audio Notebooks</SectionLabel>
                      <button
                        onClick={() => void createNotebook()}
                        className="p-0.5 rounded hover:bg-[var(--bg-subtle)] text-[var(--fg-muted)] hover:text-[var(--accent)] cursor-pointer"
                        title="New notebook"
                        aria-label="New notebook"
                      >
                        <Plus className="w-3.5 h-3.5" />
                      </button>
                    </div>
                    {project.notebooks.length === 0 ? (
                      <button
                        onClick={() => void createNotebook()}
                        className="w-full text-left px-2.5 py-2 rounded-lg text-xs text-[var(--fg-muted)] hover:bg-[var(--bg-subtle)] border border-dashed border-[var(--border)] cursor-pointer"
                      >
                        + New notebook
                      </button>
                    ) : (
                      project.notebooks.map((nb) => {
                        const active = subView === 'notebook' && activeNotebookId === nb.id
                        const busy = busyNotebookIds.has(nb.id)
                        return (
                          <button
                            key={nb.id}
                            onClick={() => openNotebook(nb.id)}
                            title={`notebooks/${nb.id}.lab.json`}
                            className={cn(
                              'w-full flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg text-xs transition-colors cursor-pointer',
                              active
                                ? 'bg-[var(--accent-soft)] text-[var(--accent)] font-medium'
                                : 'text-[var(--fg-muted)] hover:text-[var(--fg)] hover:bg-[var(--bg-subtle)]',
                            )}
                          >
                            <span className="flex items-center gap-2 min-w-0">
                              <BookOpen className="w-3.5 h-3.5 shrink-0" />
                              <span className="truncate">{nb.title}</span>
                            </span>
                            <span className="flex items-center gap-1.5 shrink-0">
                              {busy && <span className="tt-pulse-dot" aria-label="Running" />}
                              <span className="font-mono tabular-nums text-[11px] opacity-70">{nb.output_count}</span>
                            </span>
                          </button>
                        )
                      })
                    )}
                  </div>

                  {/* Production & files */}
                  <div className="space-y-0.5">
                    <SectionLabel className="px-1.5 mb-1">Production &amp; Files</SectionLabel>
                    {[
                      {
                        id: 'script' as const,
                        label: 'Production Script',
                        icon: FileText,
                        count: `${Object.keys(project.picks).length}/${project.lines.length}`,
                      },
                      { id: 'cast' as const, label: 'Voice Cast', icon: Users, count: String(Object.keys(project.takes).length) },
                      { id: 'refs' as const, label: 'Reference Audio', icon: Mic, count: String(project.refs.length) },
                      { id: 'files' as const, label: 'Exports & Paths', icon: Sliders, count: String(project.exports.length) },
                    ].map((item) => (
                      <button
                        key={item.id}
                        onClick={() => setSubView(item.id)}
                        className={cn(
                          'w-full flex items-center justify-between px-2.5 py-1.5 rounded-lg text-xs transition-colors cursor-pointer',
                          subView === item.id
                            ? 'bg-[var(--bg-subtle)] text-[var(--fg)] font-medium'
                            : 'text-[var(--fg-muted)] hover:text-[var(--fg)] hover:bg-[var(--bg-subtle)]/70',
                        )}
                      >
                        <span className="flex items-center gap-2">
                          <item.icon className="w-3.5 h-3.5" />
                          {item.label}
                        </span>
                        <span className="font-mono tabular-nums text-[11px] text-[var(--fg-faint)]">{item.count}</span>
                      </button>
                    ))}
                  </div>
                </>
              ) : activeProjectId ? (
                <div className="space-y-2 px-1.5 pt-1">
                  <div className="tt-shimmer h-3 rounded w-2/3" />
                  <div className="tt-shimmer h-3 rounded w-1/2" />
                  <div className="tt-shimmer h-3 rounded w-3/5" />
                </div>
              ) : (
                <div className="text-xs text-[var(--fg-muted)] px-1.5 leading-relaxed">
                  Pick a project with <Kbd>⌘K</Kbd>, create a new one, or try a line in Quick Lab.
                </div>
              )}
            </div>

            {project && (
              <div className="px-3 py-2 border-t border-[var(--border)] text-[11px] font-mono text-[var(--fg-faint)] truncate">
                <button
                  onClick={() => void api.revealFs(project.root).catch((e: Error) => toast.error(e.message))}
                  className="hover:text-[var(--fg)] truncate block w-full text-left cursor-pointer"
                  title={`Open ${project.root} in Finder`}
                >
                  {project.short_root}
                </button>
              </div>
            )}
          </aside>
        )}

        {/* MAIN */}
        <main className="flex-1 overflow-y-auto min-w-0">
          {topNav === 'hub' && (
            <ModelHubView
              engines={hubEngines}
              jobs={jobs}
              onRefresh={() => {
                refreshHub()
                if (activeProjectId) void loadProject(activeProjectId)
              }}
              onToast={onToast}
            />
          )}

          {topNav === 'presets' && (
            <PresetsView
              presets={presets}
              engines={hubEngines}
              onRefresh={() => void api.listPresets().then((r) => setPresets(r.presets))}
              onToast={onToast}
            />
          )}

          {topNav === 'settings' && <SettingsView prefs={prefs} onUpdatePrefs={updatePrefs} onToast={onToast} />}

          {topNav === 'workspace' && !activeProjectId && (
            /* HOME: Quick Lab + first-run onboarding + recent projects */
            <div className="max-w-3xl mx-auto px-6 py-10 space-y-8">
              <div className="space-y-1.5">
                <h1 className="text-xl font-semibold tracking-tight text-[var(--fg)]">Quick Lab</h1>
                <p className="text-xs text-[var(--fg-muted)] leading-relaxed">
                  Hear any line across your engines side by side, level-matched. Results land in a scratch notebook you can keep.
                </p>
              </div>

              {globalsLoaded && readyEngines.length === 0 && (
                <Onboarding engines={hubEngines} jobs={jobs} onRefresh={refreshHub} onError={(m) => toast.error(m)} />
              )}

              <QuickLabPrompt
                readyCount={readyEngines.length}
                readyNames={readyEngines.map((e) => e.title.replace(/\s*\(.*\)$/, ''))}
                onLaunched={(res) => void onQuickLabLaunched(res)}
                onError={(m) => toast.error(m)}
              />

              <div className="space-y-2.5">
                <div className="flex items-center justify-between">
                  <SectionLabel>Recent projects</SectionLabel>
                  <div className="flex items-center gap-1">
                    <Button variant="ghost" size="xs" onClick={() => setOpenFolderModal(true)}>
                      <FolderOpen className="w-3 h-3" /> Open folder
                    </Button>
                    <Button variant="secondary" size="xs" onClick={() => setNewProjectOpen(true)}>
                      <FolderPlus className="w-3 h-3" /> New project
                    </Button>
                  </div>
                </div>
                {projects.length === 0 ? (
                  <div className="text-xs text-[var(--fg-muted)] rounded-xl bg-[var(--bg-subtle)]/50 px-4 py-3">
                    No projects yet. Quick Lab works without one; create a project when you want a script and exports.
                  </div>
                ) : (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    {projects.map((p) => {
                      const displayTitle = projectTitle(p)
                      return (
                        <div
                          key={p.id}
                          role={p.error ? undefined : 'button'}
                          tabIndex={p.error ? undefined : 0}
                          onClick={() => !p.error && selectProject(p.id)}
                          onKeyDown={(e) => {
                            if (!p.error && (e.key === 'Enter' || e.key === ' ')) {
                              e.preventDefault()
                              selectProject(p.id)
                            }
                          }}
                          className={cn(
                            'rounded-xl bg-[var(--bg-elevated)] px-3.5 py-3 space-y-1 border border-transparent transition-colors',
                            p.error ? 'opacity-75' : 'hover:border-[var(--accent)]/50 cursor-pointer',
                          )}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-[13px] font-semibold text-[var(--fg)] truncate">{displayTitle}</span>
                            {p.error ? (
                              <div className="flex items-center gap-1 shrink-0">
                                <Badge tone="danger">Missing</Badge>
                                <Button
                                  size="xs"
                                  variant="ghost"
                                  onClick={async (e) => {
                                    e.stopPropagation()
                                    try {
                                      await api.removeProject(p.id)
                                      await reloadProjectList()
                                    } catch (err) {
                                      toast.error((err as Error).message)
                                    }
                                  }}
                                >
                                  Remove
                                </Button>
                              </div>
                            ) : (
                              <span className="text-[11px] font-mono tabular-nums text-[var(--fg-faint)] shrink-0">
                                {p.picked ?? 0}/{p.lines ?? 0} picked
                              </span>
                            )}
                          </div>
                          <div className="text-[11px] font-mono text-[var(--fg-faint)] truncate" title={p.folder}>
                            {p.folder}
                          </div>
                          {!p.error && (
                            <div className="text-[11px] text-[var(--fg-muted)]">
                              {p.notebook_count ?? 0} notebooks · {p.cast_count ?? 0} voices
                              {p.updated_text ? ` · ${p.updated_text}` : ''}
                            </div>
                          )}
                        </div>
                      )
                    })}
                  </div>
                )}
              </div>
            </div>
          )}

          {topNav === 'workspace' && activeProjectId && !project && (
            <div className="max-w-3xl mx-auto p-8 space-y-3">
              <div className="tt-shimmer h-5 rounded w-1/3" />
              <div className="tt-shimmer h-24 rounded-xl" />
              <div className="tt-shimmer h-24 rounded-xl" />
            </div>
          )}

          {topNav === 'workspace' && project && subView === 'notebook' &&
            (notebook ? (
              <NotebookView
                project={project}
                notebook={notebook}
                presets={presets}
                jobs={jobs}
                onReloadNotebook={() => activeProjectId && activeNotebookId && void loadNotebook(activeProjectId, activeNotebookId)}
                onReloadProject={() => activeProjectId && void loadProject(activeProjectId)}
                onReloadPresets={() => void api.listPresets().then((r) => setPresets(r.presets))}
                onDeleteNotebook={async () => {
                  const pid = project.id
                  const nid = notebook.id
                  const title = notebook.title
                  try {
                    await api.deleteNotebook(pid, nid)
                  } catch (e) {
                    toast.error((e as Error).message)
                    return
                  }
                  setNotebook(null)
                  await loadProject(pid)
                  toast.undo(`Deleted "${title}"`, async () => {
                    try {
                      await api.restoreNotebook(pid, nid)
                      if (activeProjectIdRef.current !== pid) {
                        selectProject(pid, 'notebook')
                        setActiveNotebookId(nid)
                      } else {
                        openNotebook(nid)
                        await loadProject(pid)
                      }
                    } catch (e) {
                      toast.error((e as Error).message)
                    }
                  })
                }}
                onGoToHub={() => setTopNav('hub')}
                onToast={onToast}
                onOpenScriptLine={openScriptLine}
              />
            ) : project.notebooks.length === 0 ? (
              <div className="max-w-3xl mx-auto p-10 text-center space-y-3">
                <h2 className="text-[13px] font-semibold text-[var(--fg)]">No notebook in this project yet</h2>
                <p className="text-xs text-[var(--fg-muted)]">
                  A notebook holds cells: one line of text, rendered by several engines side by side.
                </p>
                <Button variant="primary" onClick={() => void createNotebook()}>
                  <Plus className="w-3.5 h-3.5" /> New notebook
                </Button>
              </div>
            ) : (
              <div className="max-w-3xl mx-auto p-8 space-y-3">
                <div className="tt-shimmer h-5 rounded w-1/3" />
                <div className="tt-shimmer h-28 rounded-xl" />
              </div>
            ))}

          {topNav === 'workspace' && project && subView === 'script' && (
            <ScriptStudioView
              project={project}
              onReload={() => activeProjectId && void loadProject(activeProjectId)}
              onOpenCast={() => setSubView('cast')}
              onToast={onToast}
            />
          )}

          {topNav === 'workspace' && project && (subView === 'cast' || subView === 'refs' || subView === 'files') && (
            <ProjectAssetsView
              project={project}
              section={subView}
              presets={presets}
              onReload={() => activeProjectId && void loadProject(activeProjectId)}
              onToast={onToast}
            />
          )}
        </main>

        {/* ACTIVITY DRAWER */}
        {jobsDrawerOpen && (
          <aside className="w-80 shrink-0 border-l border-[var(--border)] bg-[var(--bg-elevated)] flex flex-col min-h-0">
            <div className="px-4 py-2.5 border-b border-[var(--border)] flex items-center justify-between">
              <div className="flex items-center gap-2 text-[13px] font-semibold text-[var(--fg)]">
                <Activity className="w-3.5 h-3.5 text-[var(--accent)]" />
                Activity
              </div>
              <button
                onClick={() => setJobsDrawerOpen(false)}
                className="p-1 rounded hover:bg-[var(--bg-subtle)] cursor-pointer"
                aria-label="Close activity"
              >
                <X className="w-3.5 h-3.5 text-[var(--fg-muted)]" />
              </button>
            </div>
            <div className="flex-1 overflow-y-auto p-2 space-y-1">
              {jobs.length === 0 ? (
                <div className="text-xs text-[var(--fg-muted)] text-center py-8">No jobs yet in this session.</div>
              ) : (
                jobs.map((j) => (
                  <div
                    key={j.id}
                    className={cn(
                      'rounded-lg px-3 py-2 space-y-1 text-xs',
                      isActiveJob(j) ? 'bg-[var(--accent-soft)]/60' : 'hover:bg-[var(--bg-subtle)]/60',
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-[var(--fg)] truncate">{j.label}</span>
                      <span
                        className={cn(
                          'inline-flex items-center gap-1 text-[11px] shrink-0',
                          j.status === 'done'
                            ? 'text-[var(--local)]'
                            : j.status === 'failed'
                              ? 'text-[var(--danger)]'
                              : j.status === 'running'
                                ? 'text-[var(--accent)]'
                                : 'text-[var(--fg-faint)]',
                        )}
                      >
                        {j.status === 'done' && <CheckCircle2 className="w-3 h-3" />}
                        {j.status}
                      </span>
                    </div>
                    {j.status === 'running' && <ProgressBar value={j.progress} />}
                    {(j.error || j.message) && (
                      <div
                        className={cn(
                          'text-[11px] font-mono break-words',
                          j.status === 'failed' ? 'text-[var(--danger)]' : 'text-[var(--fg-muted)]',
                        )}
                      >
                        {j.status === 'failed' ? j.error || j.message : j.message}
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>
          </aside>
        )}
      </div>

      {/* PERSISTENT TRANSPORT BAR (always visible) */}
      <GlobalTransportBar />

      {/* OVERLAYS */}
      <CommandPalette
        open={paletteOpen}
        onClose={() => {
          setPaletteOpen(false)
          setPaletteMode('all')
        }}
        commands={paletteOpen ? buildCommands() : []}
      />
      <ShortcutsModal open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />
      <ToastStack />

      <NewProjectModal
        open={newProjectOpen}
        engines={hubEngines}
        defaultRoot={prefs.default_project_root}
        onClose={() => setNewProjectOpen(false)}
        onCreated={async (pid) => {
          await loadGlobals()
          selectProject(pid, 'notebook')
        }}
      />

      <FolderPickerModal
        open={openFolderModal}
        initialPath={prefs.default_project_root}
        title="Open Existing tts-takes Project Folder"
        selectLabel="Open Project"
        onClose={() => setOpenFolderModal(false)}
        onSelect={async (folderPath) => {
          try {
            const res = await api.openProject(folderPath)
            await reloadProjectList()
            selectProject(res.id)
          } catch (e) {
            toast.error((e as Error).message)
          }
        }}
      />
    </div>
  )
}
