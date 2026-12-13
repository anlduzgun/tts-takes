import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  audioPath,
  buildNotebookCellBrief,
  buildScriptLineBrief,
  compactSettings,
  critiqueFix,
  critiqueRange,
  formatAgentLabel,
  formatRange,
  hasSuggestion,
  isAgentAuthor,
  openCritiques,
} from '../src/lib/agentBrief.ts'

const critique = (over = {}) => ({
  id: 'cr_1a2b3c4d',
  by: 'claude',
  created: '2026-12-13T23:15:00',
  summary: "The word 'sun' is clipped at 1.4s; try slightly slower speed.",
  start_s: 1.2,
  end_s: 1.9,
  suggested_settings: { speed: 0.92 },
  suggested_text: null,
  suggested_engine: null,
  status: 'open',
  ...over,
})

const project = { id: 'abc123def0', title: 'Launch film', audio_root: '/Users/ada/films/launch/out/' }

test('isAgentAuthor: humans, Studio and empty authors are not agents', () => {
  for (const by of [undefined, null, '', '   ', 'you', 'config', 'notebook', 'studio', 'tts-takes', 'page', 'You', ' Studio ']) {
    assert.equal(isAgentAuthor(by), false, `${JSON.stringify(by)} is not an agent`)
  }
  for (const by of ['claude', 'codex', 'gemini', 'antigravity', 'cursor', 'my-local-bot', 'Claude']) {
    assert.equal(isAgentAuthor(by), true, `${by} is an agent`)
  }
})

test('formatAgentLabel: known agents, dashed slugs, fallback and empty', () => {
  assert.equal(formatAgentLabel('claude'), 'Claude')
  assert.equal(formatAgentLabel('codex'), 'Codex')
  assert.equal(formatAgentLabel('antigravity'), 'Antigravity')
  assert.equal(formatAgentLabel('gemini'), 'Gemini')
  assert.equal(formatAgentLabel('cursor'), 'Cursor')
  assert.equal(formatAgentLabel('CODEX'), 'Codex')
  assert.equal(formatAgentLabel('claude-code'), 'Claude Code')
  assert.equal(formatAgentLabel('my-review-bot'), 'My Review Bot')
  assert.equal(formatAgentLabel('codex-cli'), 'Codex CLI')
  assert.equal(formatAgentLabel('open_hands'), 'Open Hands')
  assert.equal(formatAgentLabel('aider'), 'Aider')
  assert.equal(formatAgentLabel('  '), 'Agent')
  assert.equal(formatAgentLabel(''), 'Agent')
})

test('critique helpers: open filter, range, fix payload without null keys', () => {
  const list = [critique(), critique({ id: 'cr_b', status: 'applied' }), critique({ id: 'cr_c', status: 'dismissed' })]
  assert.deepEqual(openCritiques(list).map((c) => c.id), ['cr_1a2b3c4d'])
  assert.deepEqual(openCritiques(undefined), [])

  assert.deepEqual(critiqueRange(critique()), [1.2, 1.9])
  assert.equal(critiqueRange(critique({ start_s: null, end_s: null })), null)
  assert.equal(critiqueRange(critique({ start_s: 2, end_s: 1 })), null)
  assert.equal(formatRange(1.2, 1.9), '1.20s–1.90s')

  assert.deepEqual(critiqueFix(critique()), { settings: { speed: 0.92 } })
  assert.deepEqual(critiqueFix(critique({ suggested_settings: null, suggested_text: 'Hello there.', suggested_engine: 'piper' })), {
    text: 'Hello there.',
    engine: 'piper',
  })
  assert.equal(hasSuggestion(critique({ suggested_settings: {}, suggested_text: '  ' })), false)
  assert.equal(hasSuggestion(critique()), true)
})

test('compactSettings and audioPath', () => {
  assert.equal(compactSettings({ voice: 'af_heart', speed: 0.95, ref: null, prompt: '' }), 'voice=af_heart, speed=0.95')
  assert.equal(audioPath('/root/out/', 'audio/03/a.wav'), '/root/out/audio/03/a.wav')
  assert.equal(audioPath(undefined, 'audio/03/a.wav'), 'audio/03/a.wav')
  assert.equal(audioPath('/root/out', '/elsewhere/a.wav'), '/elsewhere/a.wav')
})

test('buildNotebookCellBrief: ids, paths, timings, open critiques only, hidden outputs excluded, MCP tools', () => {
  const notebook = { id: 'nb_lab', title: 'Voice lab' }
  const cell = {
    id: 'c_1',
    title: 'Opening line',
    text: 'The sun rose over the [[hills]].',
    max: 4.5,
    outputs: [
      {
        id: 'out_1',
        label: 'Warm',
        engine: 'kokoro',
        settings: { voice: 'af_heart', speed: 1 },
        seed: 42,
        file: 'audio/_nb_lab/c_1/out_1.wav',
        by: 'notebook',
        dur: 3.214,
        lufs: -18.44,
        starred: true,
        hidden: false,
        note: 'Too breathy at the start',
        regions: [
          { id: 'r2', start_s: 2, end_s: 2.4, text: 'Clipped ending', by: 'codex' },
          { id: 'r1', start_s: 1.2, end_s: 1.6, text: 'Softer' },
        ],
        critiques: [critique(), critique({ id: 'cr_done', status: 'dismissed', summary: 'Old dismissed advice' })],
      },
      {
        id: 'out_2',
        label: 'Warm (slower)',
        engine: 'kokoro',
        settings: { voice: 'af_heart', speed: 0.92 },
        file: 'audio/_nb_lab/c_1/out_2.wav',
        by: 'codex',
        parent: 'out_1',
        origin: "Slower so 'sun' isn't clipped",
        hidden: false,
        note: '',
      },
      { id: 'out_3', label: 'Rejected', engine: 'piper', file: 'audio/_nb_lab/c_1/out_3.wav', hidden: true, note: '' },
    ],
  }
  const brief = buildNotebookCellBrief(project, notebook, cell)

  assert.match(brief, /abc123def0/)
  assert.match(brief, /Launch film/)
  assert.match(brief, /`nb_lab`/)
  assert.match(brief, /Voice lab/)
  assert.match(brief, /`c_1`/)
  assert.match(brief, /Opening line/)
  assert.match(brief, /The sun rose over the \[\[hills\]\]\./)
  assert.match(brief, /max 4\.5 s/)
  assert.match(brief, /`out_1`/)
  assert.match(brief, /`out_2`/)
  assert.match(brief, /\/Users\/ada\/films\/launch\/out\/audio\/_nb_lab\/c_1\/out_1\.wav/)
  assert.match(brief, /voice=af_heart, speed=1 · seed 42/)
  assert.match(brief, /3\.21 s · -18\.4 LUFS/)
  assert.match(brief, /Too breathy at the start/)
  // timed notes sorted, 2 decimals, agent tagged; the human note has no tag
  assert.match(brief, /1\.20–1\.60 s: Softer\n/)
  assert.match(brief, /2\.00–2\.40 s: Clipped ending \[Codex\]/)
  assert.ok(brief.indexOf('1.20–1.60 s') < brief.indexOf('2.00–2.40 s'))
  // agent authorship, lineage and rationale
  assert.match(brief, /Author: Codex/)
  assert.doesNotMatch(brief, /Author: Notebook/)
  assert.match(brief, /Parent: `out_1`/)
  assert.match(brief, /Slower so 'sun' isn't clipped/)
  // open critiques only
  assert.match(brief, /`cr_1a2b3c4d` \[Claude\] 1\.20–1\.90 s: The word 'sun' is clipped/)
  assert.match(brief, /speed=0\.92/)
  assert.doesNotMatch(brief, /Old dismissed advice/)
  assert.doesNotMatch(brief, /cr_done/)
  // hidden outputs excluded
  assert.doesNotMatch(brief, /out_3/)
  assert.doesNotMatch(brief, /Rejected/)
  assert.match(brief, /1 hidden not listed/)
  // the instruction
  for (const tool of ['read_notebook', 'slice_audio', 'fork_notebook_output', 'add_critique']) assert.match(brief, new RegExp(tool))
  assert.match(brief, /`tts-takes` MCP/)
  assert.match(brief, /project: "abc123def0"/)
  assert.match(brief, /Propose, don’t pick/)
})

test('buildNotebookCellBrief works without audio_root and outputs', () => {
  const brief = buildNotebookCellBrief({ id: 'p1' }, { id: 'nb' }, { id: 'c_9', text: '' })
  assert.match(brief, /`p1`/)
  assert.match(brief, /No takes yet/)
  assert.match(brief, /read_notebook/)
})

test('buildScriptLineBrief: takes, notes keyed line/take, picked, hidden excluded, MCP tools', () => {
  const line = { id: '03', text: 'Welcome to the show.', max: 3 }
  const takes = {
    'kokoro-adam': {
      file: 'audio/03/kokoro-adam.wav',
      engine: 'kokoro',
      settings: { voice: 'am_adam' },
      by: 'config',
      dur: 2.5,
      lufs: -17.96,
      regions: [{ id: 'r1', start_s: 0.5, end_s: 0.9, text: 'Rushed "welcome"' }],
      critiques: [critique({ id: 'cr_open', by: 'gemini', start_s: null, end_s: null, suggested_settings: null, suggested_text: 'Welcome… to the show.' })],
    },
    'kokoro-adam-v2': {
      file: 'audio/03/kokoro-adam-v2.wav',
      engine: 'kokoro',
      settings: { voice: 'am_adam', speed: 0.9 },
      by: 'antigravity',
      parent: 'kokoro-adam',
      origin: 'Pause after welcome',
      created: '2026-12-13T23:20:00',
    },
    'piper-old': { file: 'audio/03/piper-old.wav', engine: 'piper', by: 'config' },
  }
  const notes = { '03/kokoro-adam': 'Good energy', '04/kokoro-adam': 'Other line note' }
  const brief = buildScriptLineBrief(project, line, takes, notes, { picked: 'kokoro-adam', hidden: ['piper-old'] })

  assert.match(brief, /abc123def0/)
  assert.match(brief, /`\[03\]`/)
  assert.match(brief, /Welcome to the show\./)
  assert.match(brief, /max 3 s/)
  assert.match(brief, /Picked for export: `kokoro-adam`/)
  assert.match(brief, /### kokoro-adam · ✓ picked/)
  assert.match(brief, /\/Users\/ada\/films\/launch\/out\/audio\/03\/kokoro-adam\.wav/)
  assert.match(brief, /Good energy/)
  assert.doesNotMatch(brief, /Other line note/)
  assert.match(brief, /0\.50–0\.90 s: Rushed "welcome"/)
  assert.match(brief, /`cr_open` \[Gemini\]: /)
  assert.match(brief, /text “Welcome… to the show\.”/)
  assert.match(brief, /Author: Antigravity/)
  assert.doesNotMatch(brief, /Author: Config/)
  assert.match(brief, /Parent: `kokoro-adam`/)
  assert.match(brief, /Pause after welcome/)
  assert.doesNotMatch(brief, /piper-old/)
  assert.match(brief, /1 hidden not listed/)
  for (const tool of ['listening_notes', 'slice_audio', 'make_take', 'add_critique']) assert.match(brief, new RegExp(tool))
  assert.match(brief, /"line": "03"/)
  assert.match(brief, /Propose, don’t pick/)
})

test('buildScriptLineBrief without picks or takes', () => {
  const brief = buildScriptLineBrief({ id: 'p2' }, { id: '01', text: 'Hi.' }, {}, {})
  assert.match(brief, /Picked for export: none yet/)
  assert.match(brief, /No takes yet/)
})
