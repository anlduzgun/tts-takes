import assert from 'node:assert/strict'
import { test } from 'node:test'
import { voiceChoices, voiceLabel, voiceSettings } from '../src/lib/voiceChoices.ts'

const chatterbox = { name: 'chatterbox', controls: { ref: { kind: 'ref' } }, voices: [] }
const kokoro = {
  name: 'kokoro', provider_type: 'local', installed: true, runnable: true, models_ready: true,
  controls: { voice: { kind: 'voice' } }, voices: ['af_heart', 'am_onyx'],
  capabilities: { reference_from: true }, voice_meta: { af_heart: 'American English' },
}

test('Built-in Chatterbox clears the previous reference, even without project recordings', () => {
  const [builtin] = voiceChoices(chatterbox, [], [])
  assert.deepEqual(voiceSettings({ ref: 'refs/old.wav', cfg: 0.6 }, builtin), { ref: null, cfg: 0.6 })
})

test('Project clips and generated Kokoro references use ref, never a Chatterbox voice parameter', () => {
  const refs = [{ name: 'host.wav', rel: 'refs/host.wav', source: 'project' }]
  const choices = voiceChoices(chatterbox, refs, [kokoro])
  assert.deepEqual(choices.map(c => c.value), ['', 'refs/host.wav', 'kokoro:af_heart', 'kokoro:am_onyx'])
  assert.deepEqual(voiceSettings({}, choices[1]), { ref: 'refs/host.wav' })
  assert.deepEqual(voiceSettings({ cfg: 0.5 }, choices[2]), { cfg: 0.5, ref: 'kokoro:af_heart' })
  assert.equal(voiceLabel('chatterbox', { ref: 'refs/host.wav' }), 'chatterbox · host.wav')
})

test('Existing synthetic references stay available without Kokoro and are not repeated', () => {
  const refs = [{ name: 'kokoro:am_onyx@1', rel: 'kokoro:am_onyx@1', source: 'kokoro' }]
  const ids = source => voiceChoices(chatterbox, refs, [source]).map(c => c.value)
  assert.deepEqual(ids({ ...kokoro, models_ready: false }), ['', 'kokoro:am_onyx@1'])
  assert.deepEqual(ids(kokoro), ['', 'kokoro:am_onyx@1', 'kokoro:af_heart'])
})

test('Named speakers retain their own voice setting and search metadata', () => {
  const [voice] = voiceChoices(kokoro, [], [kokoro])
  assert.equal(voice.hint, 'American English')
  assert.deepEqual(voiceSettings({ speed: 1 }, voice), { voice: 'af_heart', speed: 1 })
})
