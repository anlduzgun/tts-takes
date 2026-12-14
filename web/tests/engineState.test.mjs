import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  deleteNeedsSharedCache,
  deletionSummary,
  isEngineReady,
  quickLabEngines,
  jobFinished,
  latestSetupJob,
  locationLabel,
  missingWeightsText,
  setupDestination,
  setupNeeded,
  setupPhase,
  setupSizeText,
  setupStepLabel,
  weightsLocationNote,
} from '../src/lib/engineState.ts'

const engine = (over = {}) => ({
  name: 'piper',
  title: 'Piper TTS (ONNX)',
  provider_type: 'local',
  availability: 'installable',
  runnable: true,
  installed: false,
  models_ready: false,
  missing_models: [{ file: 'tr_TR-dfki-medium.onnx', size: '63 MB' }, { file: 'en_US-amy.onnx', size: '63 MB' }],
  specs: { disk_size: '~126 MB' },
  download_dir: '/Users/ada/.tts-takes/models/piper',
  ...over,
})

const job = (over = {}) => ({
  id: 'j1',
  kind: 'engine_setup',
  label: 'Set up piper',
  meta: { engine: 'piper' },
  status: 'running',
  progress: 10,
  message: '',
  logs: [],
  created: '2026-12-13T10:00:00',
  ...over,
})

test('finished statuses include cancelled', () => {
  for (const s of ['done', 'failed', 'cancelled']) assert.equal(jobFinished(s), true, s)
  for (const s of ['queued', 'running']) assert.equal(jobFinished(s), false, s)
})

test('the setup job is the environment step below 40%, then the download', () => {
  assert.equal(setupPhase(null), 'install')
  assert.equal(setupPhase(0), 'install')
  assert.equal(setupPhase(39.9), 'install')
  assert.equal(setupPhase(40), 'download')
  assert.equal(setupPhase(100), 'download')
  assert.equal(setupStepLabel('install'), 'Step 1/2 · Creating environment')
  assert.equal(setupStepLabel('download'), 'Step 2/2 · Downloading weights')
  assert.equal(setupStepLabel('install', 1), 'Downloading weights')
})

test('setupNeeded and isEngineReady agree for local engines', () => {
  assert.equal(setupNeeded(engine()), true)
  assert.equal(setupNeeded(engine({ installed: true })), true)
  assert.equal(setupNeeded(engine({ installed: true, models_ready: true })), false)
  assert.equal(setupNeeded(engine({ runnable: false })), false)
  assert.equal(setupNeeded(engine({ provider_type: 'cloud' })), false)
  assert.equal(isEngineReady(engine({ installed: true, models_ready: true })), true)
  assert.equal(isEngineReady(engine({ provider_type: 'cloud', availability: 'needs_key' })), false)
  assert.equal(isEngineReady(engine({ provider_type: 'cloud', availability: 'ready' })), true)
})

test('size and destination shown before Download & Install', () => {
  assert.equal(missingWeightsText(engine()), '63 MB + 63 MB')
  assert.equal(setupSizeText(engine()), '~126 MB')
  assert.equal(setupSizeText(engine({ installed: true })), '63 MB + 63 MB')
  assert.equal(setupSizeText(engine({ specs: {} })), '63 MB + 63 MB')
  assert.equal(setupDestination(engine()), '~/.tts-takes/models/piper')
  assert.equal(setupDestination(engine({ name: 'qwen3-tts', download_dir: null })), '~/.tts-takes/models/qwen3-tts')
})

test('latestSetupJob re-attaches to the newest running setup of that engine', () => {
  const jobs = [
    job({ id: 'old', created: '2026-12-13T09:00:00' }),
    job({ id: 'new', created: '2026-12-13T11:00:00', status: 'queued' }),
    job({ id: 'done', created: '2026-12-13T12:00:00', status: 'cancelled' }),
    job({ id: 'other', created: '2026-12-13T13:00:00', meta: { engine: 'kokoro' } }),
    job({ id: 'legacy', created: '2026-12-13T14:00:00', kind: 'engine_install' }),
  ]
  assert.equal(latestSetupJob(jobs, 'piper')?.id, 'new')
  assert.equal(latestSetupJob(jobs, 'kokoro')?.id, 'other')
  assert.equal(latestSetupJob(jobs, 'qwen3-tts'), null)
})

test('weights location notes and labels', () => {
  assert.equal(weightsLocationNote('central', '/Users/ada/.tts-takes/models/kokoro'), '')
  assert.equal(weightsLocationNote('legacy_cache', '/Users/ada/.cache/tts-takes/kokoro'), 'in legacy cache ~/.cache/tts-takes/kokoro')
  assert.equal(weightsLocationNote('hf_cache', '/Users/ada/.cache/huggingface/hub/x'), 'in shared Hugging Face cache')
  assert.equal(weightsLocationNote('none', null), '')
  assert.equal(locationLabel('central'), 'Models folder')
  assert.equal(locationLabel('hf_cache'), 'HF cache')
  assert.equal(locationLabel(undefined), 'None')
  assert.equal(deleteNeedsSharedCache('hf_cache'), true)
  assert.equal(deleteNeedsSharedCache('central'), false)
})

test('deletionSummary reports freed space and kept folders', () => {
  const r = { ok: true, freed_bytes: 353_000_000, removed: ['/x'], kept: [] }
  assert.equal(deletionSummary('Kokoro', r), 'Kokoro weights deleted · freed 353 MB')
  assert.equal(
    deletionSummary('Qwen3', {
      ...r,
      freed_bytes: 0,
      kept: [{ path: '/Users/ada/.cache/huggingface/hub/models--q', reason: 'shared Hugging Face cache' }],
    }),
    'Qwen3 weights deleted · kept ~/.cache/huggingface/hub/models--q (shared Hugging Face cache)',
  )
  assert.equal(
    deletionSummary('Piper', r, { uninstalled: true, extraFreedBytes: 130_000_000 }),
    'Piper uninstalled · freed 483 MB',
  )
  assert.equal(deletionSummary('Piper', null, { uninstalled: true }), 'Piper uninstalled')
})

test('Quick Lab uses ready local voices by default and respects deselection', () => {
  const local = engine({ installed: true, models_ready: true })
  const unavailable = engine({ name: 'missing', models_ready: false })
  assert.deepEqual(quickLabEngines([local, unavailable], { missing: true }), [local])
  assert.deepEqual(quickLabEngines([local], { [local.name]: false }), [])
})

test('Quick Lab cloud voices require consent and explicit selection together', () => {
  const cloud = engine({ name: 'cloud', provider_type: 'cloud', auth_status: { configured: true, consent: true } })
  assert.deepEqual(quickLabEngines([cloud], {}), [])
  assert.deepEqual(quickLabEngines([cloud], { cloud: true }), [cloud])
  const revoked = { ...cloud, auth_status: { configured: true, consent: false } }
  assert.deepEqual(quickLabEngines([revoked], { cloud: true }), [])
})
