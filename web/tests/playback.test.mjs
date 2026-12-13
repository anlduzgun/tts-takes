// Run with Node 24. Real Web Audio playback is exercised in the studio.
import assert from 'node:assert/strict'
import { beforeEach, test } from 'node:test'

globalThis.Audio = class extends EventTarget {
  currentTime = 0
  duration = 4
  readyState = 1
  paused = true
  load() {
    this.currentTime = 0
    this.dispatchEvent(new Event('loadedmetadata'))
  }
  async play() {
    this.paused = false
    this.dispatchEvent(new Event('play'))
  }
  pause() {
    this.paused = true
    this.dispatchEvent(new Event('pause'))
  }
}
globalThis.requestAnimationFrame = () => 1
globalThis.cancelAnimationFrame = () => {}

const { audioEngine: player } = await import('../src/lib/audioEngine.ts')
const state = player.getSnapshot
const first = { id: '1', engine: 'chatterbox', title: 'First', url: 'a.wav', dur: 4 }
const second = { ...first, id: '2', title: 'Second', url: 'b.wav' }
const third = { ...first, id: '3', engine: 'kokoro', title: 'Third', url: 'c.wav' }

beforeEach(() => player.reset())

test('a single pin cannot trigger a comparison or occupy both slots', () => {
  player.play(first)
  player.setSlot('A', first)
  player.toggleAB()
  assert.equal(state().slotB, null)
  player.setSlot('B', first)
  assert.equal(state().slotA, null)
  assert.equal(state().slotB, first)
  player.setSlot('B', first)
  assert.equal(state().slotB, null)
})

test('playing a third output drops both old labels and the old loop', () => {
  player.play(first)
  player.compareWithCurrent(second)
  assert.equal(state().activeSlot, 'B')
  player.toggleAB()
  assert.equal(state().track, first)
  player.setLoop(1, 2)
  player.play(third)
  player.toggleAB()
  assert.equal(state().track.engine, 'kokoro')
  for (const key of ['slotA', 'slotB', 'activeSlot', 'loopStart', 'loopEnd']) assert.equal(state()[key], null)
})

test('queue playback clears comparison and a saved range takes over the queue', () => {
  player.setSlot('A', first)
  player.setSlot('B', second)
  player.playQueue([first, second])
  assert.equal(state().activeSlot, null)
  assert.equal(state().slotB, null)
  assert.equal(state().queue.length, 2)
  player.selectRange(first, 1.05, 2)
  assert.equal(state().queue.length, 0)
  assert.equal(player.getTime(), 1.05)
  assert.equal(state().loopEnd, 2)
  assert.equal(state().loopEnabled, true)
})

test('relabeling a take updates the playing and pinned copies without seeking', () => {
  player.play(first)
  player.compareWithCurrent(second)
  player.seek(1)
  player.updateTracks((t) => t.id === second.id ? { ...t, title: 'Renumbered' } : t)
  assert.equal(state().track.title, 'Renumbered')
  assert.equal(state().slotB.title, 'Renumbered')
  assert.equal(player.getTime(), 1)
  player.clearComparison()
  assert.equal(state().slotA, null)
  assert.equal(state().playing, true)
})

test('blind playback and project reset do not reveal previous takes', () => {
  player.play(first)
  player.compareWithCurrent(second)
  player.play({ id: 'hidden', blind: true, title: 'Candidate A', url: 'b.wav', dur: 4 })
  player.toggleAB()
  assert.equal(state().track.title, 'Candidate A')
  assert.equal(state().slotA, null)
  player.reset()
  assert.equal(state().playing, false)
  assert.equal(state().track, null)
})

// Simulate the browser clock while exercising the real buffer loading and transport logic.
test('rendered playback keeps seeks, loops, speed changes and A/B in source seconds', async (t) => {
  const sources = []
  let now = 0
  class TestBuffer {
    constructor(channels, length, sampleRate) {
      Object.assign(this, { numberOfChannels: channels, length, sampleRate, duration: length / sampleRate })
    }
    getChannelData() { return new Float32Array(this.length) }
    copyToChannel() {}
  }
  class TestContext {
    get currentTime() { return now }
    createMediaElementSource() { return { connect() {} } }
    createGain() {
      return {
        connect() {}, disconnect() {},
        gain: { cancelScheduledValues() {}, setValueAtTime() {}, setTargetAtTime() {}, linearRampToValueAtTime() {} },
      }
    }
    createBufferSource() {
      return {
        playbackRate: { value: 1 },
        connect() {}, disconnect() {}, stop() {},
        start(_at, offset) { sources.push({ node: this, offset }) },
      }
    }
    createBuffer(...args) { return new TestBuffer(...args) }
    async decodeAudioData() { return new TestBuffer(1, 4 * 24000, 24000) }
  }
  class TestWorker {
    terminate() {}
    postMessage({ channels, rate }) {
      const output = new Float32Array(Math.round(channels[0].length / rate))
      queueMicrotask(() => this.onmessage({ data: [output] }))
    }
  }
  globalThis.window = { AudioContext: TestContext, setTimeout }
  globalThis.Worker = TestWorker
  t.mock.method(globalThis, 'fetch', async () => ({ ok: true, arrayBuffer: async () => new ArrayBuffer(0) }))
  const settle = () => new Promise(resolve => setImmediate(resolve))
  t.after(() => {
    player.reset()
    delete globalThis.Worker
    delete globalThis.window
  })

  player.setPlaybackRate(0.75)
  player.play(first)
  player.seek(1.5)
  await settle()
  assert.equal(sources.at(-1).offset, 2)
  assert.equal(sources.at(-1).node.playbackRate.value, 1)
  assert.equal(state().duration, 4)
  now = 1
  assert.equal(player.getTime(), 2.25)
  player.setLoop(2, 3)
  player.setPlaybackRate(1.5)
  await settle()
  assert.equal(sources.at(-1).offset, 1.5)
  assert.equal(state().loopStart, 2)

  player.compareWithCurrent(second)
  await settle()
  assert.equal(state().activeSlot, 'B')
  assert.equal(sources.at(-1).offset, 1.5)
  assert.equal(sources.at(-2).offset, 1.5)
  player.toggleAB()
  assert.equal(state().track, first)
  now = 1.25
  assert.equal(player.getTime(), 2.625)
  player.setPlaybackRate(0.9)
  player.setPlaybackRate(1)
  player.togglePlayPause()
  await settle()
  assert.equal(state().playing, false)
  player.togglePlayPause()
  assert.equal(sources.at(-1).offset, 2.625)
  assert.equal(sources.at(-1).node.buffer.duration, 4)

  player.setPlaybackRate(1.15)
  player.playQueue([second, third])
  await settle()
  assert.equal(state().queueIndex, 0)
  sources.at(-1).node.onended()
  assert.equal(state().playing, false)
  await new Promise(resolve => setTimeout(resolve, 350))
  assert.equal(state().track, third)
  assert.equal(state().queueIndex, 1)
  assert.equal(state().playing, true)
  player.setPlaybackRate(1.3)
  player.reset()
  await settle()
  assert.equal(state().track, null)
})
