import assert from 'node:assert/strict'
import { test } from 'node:test'
import { keyboardLabels } from '../src/lib/shortcuts.ts'

test('Shortcut badges follow the keyboard platform', () => {
  const linux = keyboardLabels('Linux x86_64')
  assert.equal(linux.shortcut('K'), 'Ctrl+K')
  assert.equal(linux.alt, 'Alt')
  const mac = keyboardLabels('MacIntel')
  assert.equal(mac.shortcut('K'), '⌘K')
  assert.equal(mac.alt, '⌥')
})
