import assert from 'node:assert/strict'
import { test } from 'node:test'
import { stretchSpeech } from '../src/lib/stretch.ts'

const sampleRate = 48000
const tone = Float32Array.from({ length: sampleRate }, (_, i) => Math.sin(2 * Math.PI * 197 * i / sampleRate))

for (const rate of [0.75, 0.9, 1.15, 1.3, 1.5]) {
  test('speech at ' + rate + '× retains pitch, peak ceiling and stereo alignment', () => {
    const [left, right] = stretchSpeech([tone, tone.map(x => -x)], sampleRate, rate)
    assert.equal(left.length, Math.round(tone.length / rate))
    let crossings = 0
    for (let i = 1; i < left.length; i++) {
      if (left[i - 1] < 0 && left[i] >= 0) crossings++
      assert.ok(Math.abs(left[i]) <= 1)
      assert.equal(left[i] + right[i], 0)
    }
    const pitch = crossings * sampleRate / left.length
    assert.ok(Math.abs(pitch - 197) < 2, 'observed pitch ' + pitch)
  })
}

test('normal speed uses the original samples and silent passages stay silent', () => {
  assert.equal(stretchSpeech([tone], sampleRate, 1)[0], tone)
  const blank = new Float32Array(4800)
  const [left, right] = stretchSpeech([blank, tone.slice(0, 4800)], sampleRate, 0.75)
  assert.deepEqual(left, new Float32Array(6400))
  assert.ok(right.some(x => x !== 0))
  assert.deepEqual(stretchSpeech([blank], sampleRate, 0.75)[0], left)
})

test('short clips avoid gaps and invalid samples', () => {
  for (const n of [1, 17, 210, 513, 959, 1109, 1548]) {
    const [slow] = stretchSpeech([new Float32Array(n).fill(0.25)], sampleRate, 0.75)
    assert.ok(slow.every(x => x === 0.25), 'clip size ' + n)
  }
})
