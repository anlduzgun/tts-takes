import type { ActiveTrack } from '@/types'
import { audioEngine } from '@/lib/audioEngine'

/**
 * Pin `a` as Slot A and `b` as Slot B and start listening (from A, like pinning by hand); B flips between them.
 * Used by "Compare with parent (A/B)": parent → A, the agent's take → B.
 */
export function compareAB(a: ActiveTrack, b: ActiveTrack) {
  if (a.id === b.id || a.url === b.url) return
  const s = audioEngine.getSnapshot()
  if (s.slotA?.id === a.id && s.slotB?.id === b.id) {
    audioEngine.selectSlot('A')
    if (!audioEngine.getSnapshot().playing) audioEngine.togglePlayPause()
    return
  }
  // setSlot toggles a track that already sits in that slot, so start from empty slots.
  if (s.slotA || s.slotB) audioEngine.clearComparison()
  audioEngine.setSlot('A', a)
  audioEngine.setSlot('B', b) // completing the pair starts playback
}
