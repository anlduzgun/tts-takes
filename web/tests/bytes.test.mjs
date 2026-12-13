import assert from 'node:assert/strict'
import { test } from 'node:test'
import { diskFootprint, formatBytes, shortenHome } from '../src/lib/bytes.ts'

test('formatBytes uses decimal units like Finder', () => {
  assert.equal(formatBytes(0), '0 B')
  assert.equal(formatBytes(999), '999 B')
  assert.equal(formatBytes(1500), '2 KB')
  assert.equal(formatBytes(5000), '5 KB')
  assert.equal(formatBytes(2_400_000), '2.4 MB')
  assert.equal(formatBytes(63_000_000), '63 MB')
  assert.equal(formatBytes(353_000_000), '353 MB')
  assert.equal(formatBytes(352_600_000), '353 MB')
  assert.equal(formatBytes(1_300_000_000), '1.3 GB')
  assert.equal(formatBytes(2_000_000_000), '2 GB')
  assert.equal(formatBytes(12_345_678_901), '12.3 GB')
  assert.equal(formatBytes(123_000_000_000), '123 GB')
  assert.equal(formatBytes(4_200_000_000_000), '4.2 TB')
})

test('formatBytes moves up a unit instead of showing 1000', () => {
  assert.equal(formatBytes(999_600), '1 MB')
  assert.equal(formatBytes(999_960_000), '1 GB')
})

test('formatBytes treats missing, negative and fractional sizes as zero', () => {
  for (const n of [undefined, null, -5, 0.4, NaN, Infinity]) assert.equal(formatBytes(n), '0 B', String(n))
})

test('diskFootprint names the parts that take space', () => {
  assert.equal(diskFootprint(353_000_000, 130_000_000), '353 MB weights · 130 MB env')
  assert.equal(diskFootprint(353_000_000, 0), '353 MB weights')
  assert.equal(diskFootprint(0, 130_000_000), '130 MB env')
  assert.equal(diskFootprint(0, 0), '')
  assert.equal(diskFootprint(undefined, null), '')
})

test('shortenHome replaces the home folder with ~', () => {
  assert.equal(shortenHome('/Users/ada/.tts-takes/models/piper'), '~/.tts-takes/models/piper')
  assert.equal(shortenHome('/home/ada/.cache/tts-takes'), '~/.cache/tts-takes')
  assert.equal(shortenHome('/Users/ada'), '~')
  assert.equal(shortenHome('/Volumes/Models/piper'), '/Volumes/Models/piper')
  assert.equal(shortenHome('/Users/ada.lovelace/x', '/Users/ada.lovelace/'), '~/x')
  assert.equal(shortenHome('/srv/me/models', '/srv/me'), '~/models')
  assert.equal(shortenHome('/srv/meow/models', '/srv/me'), '/srv/meow/models')
  assert.equal(shortenHome(null), '')
  assert.equal(shortenHome(''), '')
})
