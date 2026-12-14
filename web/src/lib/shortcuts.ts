// Key labels follow the browser, even when the Studio server runs in a container.
export function keyboardLabels(platform: string) {
  const mac = /^Mac/.test(platform)
  const modifier = mac ? '⌘' : 'Ctrl'
  return {
    modifier,
    alt: mac ? '⌥' : 'Alt',
    shortcut: (key: string) => mac ? modifier + key : modifier + '+' + key,
  }
}

export const { modifier, alt, shortcut } = keyboardLabels(globalThis.navigator?.platform ?? '')
