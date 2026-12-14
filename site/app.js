// tts-takes showcase: theme, navigation, copy buttons, tabs, the Model Hub filter, the file explorer and the
// interactive Studio preview (high-DPI canvas waveforms on a shared time axis, transport, timed notes, critiques,
// forks and a blind A/B arena). No dependencies, no build step.

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
if (/^Mac/.test(navigator.platform)) {
  for (const key of $$('[data-shortcut]')) key.textContent = '⌘' + key.dataset.shortcut;
}

const THEME_KEY = 'tts-takes-site-theme';
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

/** 0:01.20 — minutes, seconds, hundredths. */
function fmt(t) {
  const s = Math.max(0, t);
  const m = Math.floor(s / 60);
  return `${m}:${(s - m * 60).toFixed(2).padStart(5, '0')}`;
}

const signed = (v, digits = 1) => `${v < 0 ? '−' : '+'}${Math.abs(v).toFixed(digits)}`;
const lufsText = (v) => `${v < 0 ? '−' : ''}${Math.abs(v).toFixed(1)}`;

/* ============================== Theme ============================== */
function initTheme() {
  const btn = $('[data-theme-toggle]');
  const meta = $('meta[name="theme-color"]');
  const apply = (theme) => {
    document.documentElement.dataset.theme = theme;
    const next = theme === 'dark' ? 'Light' : 'Dark';
    btn.setAttribute('aria-label', `Switch to ${next} Studio`);
    btn.title = `Switch to ${next} Studio`;
    if (meta) meta.content = theme === 'dark' ? '#101017' : '#faf9f6';
    document.dispatchEvent(new CustomEvent('site:theme'));
  };
  apply(document.documentElement.dataset.theme === 'light' ? 'light' : 'dark');
  btn.addEventListener('click', () => {
    const next = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
    try {
      localStorage.setItem(THEME_KEY, next);
    } catch {
      /* private mode: the toggle still works for this visit */
    }
    apply(next);
  });
}

/* ============================== Navigation ============================== */
function initNav() {
  const toggle = $('.nav-toggle');
  const nav = $('#site-nav');
  const setOpen = (open) => {
    toggle.setAttribute('aria-expanded', String(open));
    toggle.setAttribute('aria-label', open ? 'Close menu' : 'Open menu');
    nav.classList.toggle('is-open', open);
  };
  toggle.addEventListener('click', () => setOpen(toggle.getAttribute('aria-expanded') !== 'true'));
  nav.addEventListener('click', (e) => {
    if (e.target.closest('a')) setOpen(false);
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && toggle.getAttribute('aria-expanded') === 'true') {
      setOpen(false);
      toggle.focus();
    }
  });
  window.matchMedia('(min-width: 921px)').addEventListener('change', (e) => {
    if (e.matches) setOpen(false);
  });

  // A shared deep link must also reveal its collapsed content.
  const reveal = hash => {
    const section = document.getElementById(hash.slice(1));
    if (section?.matches('details.drawer')) section.open = true;
  };
  reveal(location.hash);
  document.addEventListener('click', e => {
    const link = e.target.closest('a[href^="#"]');
    if (link) reveal(link.hash);
  });
  window.addEventListener('hashchange', () => reveal(location.hash));

  // Mark the section in view.
  const links = $$('a', nav);
  const byId = new Map(links.map((a) => [a.getAttribute('href').slice(1), a]));
  const io = new IntersectionObserver(
    (entries) => {
      for (const en of entries) {
        if (!en.isIntersecting) continue;
        for (const a of links) {
          a.classList.remove('is-current');
          a.removeAttribute('aria-current');
        }
        const a = byId.get(en.target.id);
        if (a) {
          a.classList.add('is-current');
          a.setAttribute('aria-current', 'location');
        }
      }
    },
    { rootMargin: '-45% 0px -50% 0px' },
  );
  for (const id of byId.keys()) {
    const el = document.getElementById(id);
    if (el) io.observe(el);
  }
}

/* ============================== Clipboard ============================== */
async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* fall through to the legacy path */
  }
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0;pointer-events:none';
    document.body.append(ta);
    ta.select();
    const ok = document.execCommand('copy');
    ta.remove();
    return ok;
  } catch {
    return false;
  }
}

function selectNode(node) {
  const range = document.createRange();
  range.selectNodeContents(node);
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
}

function flashCopied(btn, ok, failLabel = 'Select & copy') {
  const label = $('.copy-label', btn);
  if (label && btn.dataset.label === undefined) btn.dataset.label = label.textContent;
  btn.classList.toggle('is-copied', ok);
  if (label) label.textContent = ok ? 'Copied' : failLabel;
  clearTimeout(btn._copyTimer);
  btn._copyTimer = setTimeout(() => {
    btn.classList.remove('is-copied');
    if (label) label.textContent = btn.dataset.label;
  }, 1600);
}

function initCopyButtons() {
  document.addEventListener('click', async (e) => {
    const btn = e.target.closest('[data-copy-target]');
    if (!btn) return;
    const src = $(btn.dataset.copyTarget);
    if (!src) return;
    const ok = await copyText(src.textContent.trim());
    flashCopied(btn, ok);
    if (!ok) selectNode(src);
  });
}

/* ============================== Toasts ============================== */
function toast(message, { action, ttl = 4200, icon = 'i-check' } = {}) {
  const host = $('[data-toasts]');
  if (!host) return;
  const el = document.createElement('div');
  el.className = 'toast';
  el.innerHTML = `<svg class="ic" aria-hidden="true"><use href="#${icon}"/></svg><span class="toast-msg"></span>`;
  $('.toast-msg', el).textContent = message;
  let timer = 0;
  const close = () => {
    clearTimeout(timer);
    el.classList.add('is-out');
    setTimeout(() => el.remove(), 180);
  };
  if (action) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'toast-action';
    b.textContent = action.label;
    b.addEventListener('click', () => {
      action.run();
      close();
    });
    el.append(b);
  }
  const bar = document.createElement('span');
  bar.className = 'toast-bar';
  bar.style.animationDuration = `${ttl}ms`;
  el.append(bar);
  host.append(el);
  while (host.children.length > 3) host.firstElementChild.remove();
  timer = setTimeout(close, ttl);
}

/* ============================== Tabs ============================== */
/** Roving-tabindex tablist: click or ←/→/Home/End selects; `onSelect(tab)` does the rest. */
function initTablist(list, onSelect) {
  const tabs = $$('[role="tab"]', list);
  const select = (tab, focus) => {
    for (const t of tabs) {
      const on = t === tab;
      t.setAttribute('aria-selected', String(on));
      t.tabIndex = on ? 0 : -1;
    }
    if (focus) tab.focus();
    onSelect(tab);
  };
  for (const t of tabs) t.addEventListener('click', () => select(t, false));
  list.addEventListener('keydown', (e) => {
    const i = tabs.indexOf(document.activeElement);
    if (i < 0) return;
    const keys = { ArrowRight: (i + 1) % tabs.length, ArrowLeft: (i - 1 + tabs.length) % tabs.length, Home: 0, End: tabs.length - 1 };
    if (e.key in keys) {
      e.preventDefault();
      select(tabs[keys[e.key]], true);
    }
  });
}

function initConnectTabs() {
  const list = $('[data-tabs="connect"]');
  if (!list) return;
  initTablist(list, (tab) => {
    for (const t of $$('[role="tab"]', list)) {
      const panel = document.getElementById(t.getAttribute('aria-controls'));
      if (panel) panel.hidden = t !== tab;
    }
  });
}

/* ============================== Model Hub filter ============================== */
function initHub() {
  const list = $('[data-hub-tabs]');
  if (!list) return;
  const panel = $('#hub-panel');
  const rows = $$('.hub-table tbody tr');
  const count = $('[data-hub-count]');
  const empty = $('[data-hub-empty]');
  initTablist(list, (tab) => {
    const f = tab.dataset.filter;
    let shown = 0;
    for (const r of rows) {
      const match = f === 'all' || r.dataset.tags.split(' ').includes(f);
      const wasHidden = r.hidden;
      r.hidden = !match;
      r.classList.remove('is-first');
      if (!match) continue;
      if (shown === 0) r.classList.add('is-first');
      shown++;
      if (wasHidden && !reducedMotion.matches) {
        r.classList.remove('is-shown');
        void r.offsetWidth;
        r.classList.add('is-shown');
      }
    }
    count.textContent = `${shown} of ${rows.length} engines`;
    empty.hidden = shown > 0;
    panel.setAttribute('aria-labelledby', tab.id);
  });
}

/* ============================== File explorer ============================== */
// The highlighters escape only &, < and > so quotes stay matchable; every preview body is our own static text.
const escText = (s) => String(s).replace(/[&<>]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' })[c]);

const hlValue = (v) =>
  v.replace(/("[^"]*")|(-?\b\d+(?:\.\d+)?\b)|(#.*$)/g, (all, str, num, com) => {
    if (str) return `<span class="hl-str">${str}</span>`;
    if (num) return `<span class="hl-num">${num}</span>`;
    return `<span class="hl-com">${com}</span>`;
  });

const HL = {
  toml: (src) =>
    src
      .split('\n')
      .map((line) => {
        const e = escText(line);
        if (/^\s*#/.test(line)) return `<span class="hl-com">${e}</span>`;
        if (/^\s*\[/.test(line)) return `<span class="hl-head">${e}</span>`;
        const m = e.match(/^(\s*)([\w.-]+)(\s*=\s*)(.*)$/);
        return m ? `${m[1]}<span class="hl-key">${m[2]}</span>${m[3]}${hlValue(m[4])}` : e;
      })
      .join('\n'),
  json: (src) =>
    escText(src).replace(/("(?:[^"\\]|\\.)*")(\s*:)?|(-?\b\d+(?:\.\d+)?\b)|\b(true|false|null)\b/g, (all, str, colon, num, lit) => {
        if (str) return colon ? `<span class="hl-key">${str}</span>${colon}` : `<span class="hl-str">${str}</span>`;
        return `<span class="hl-num">${num ?? lit}</span>`;
      }),
  md: (src) => {
    let fences = 0;
    return src
      .split('\n')
      .map((line) => {
        const e = escText(line);
        if (line.trim() === '---') {
          fences++;
          return `<span class="hl-com">${e}</span>`;
        }
        if (fences === 1) {
          const m = e.match(/^([\w-]+)(:)(.*)$/);
          if (m) return `<span class="hl-key">${m[1]}</span>${m[2]}${hlValue(m[3])}`;
        }
        if (/^<!--/.test(line)) return `<span class="hl-com">${e}</span>`;
        if (/^#{1,6}\s/.test(line)) return `<span class="hl-head">${e}</span>`;
        return e.replace(/(\*\*[^*]+\*\*)/g, '<span class="hl-head">$1</span>');
      })
      .join('\n');
  },
  script: (src) =>
    src
      .split('\n')
      .map((line) => {
        const e = escText(line);
        if (/^\s*#/.test(line)) return `<span class="hl-com">${e}</span>`;
        return e
          .replace(/^(\[\w+\])/, '<span class="hl-key">$1</span>')
          .replace(/(\[\[\w+\]\])/g, '<span class="hl-str">$1</span>')
          .replace(/(\|\s*max\s*[\d.]+)/, '<span class="hl-num">$1</span>');
      })
      .join('\n'),
  props: (src) =>
    src
      .split('\n')
      .map((line) => {
        const m = line.match(/^(\S+)(\s{2,})(.*)$/);
        return m ? `<span class="hl-key">${escText(m[1])}</span>${m[2]}${escText(m[3])}` : `<span class="hl-com">${escText(line)}</span>`;
      })
      .join('\n'),
  jsonl: (src) =>
    src
      .split('\n')
      .map((l) => HL.json(l))
      .join('\n'),
};

const FILES = {
  toml: {
    path: 'tts-takes.toml',
    kind: 'TOML · config',
    hl: 'toml',
    body: `title = "Starlight"
script = "script.txt"
target_lufs = -18

[[takes]]
name = "kokoro-adam"
engine = "kokoro"
voice = "am_adam"
speed = 0.92

[[takes]]
name = "chatterbox-calm"
engine = "chatterbox"
exaggeration = 0.4
cfg = 0.5
seeds = [7]`,
  },
  script: {
    path: 'script.txt',
    kind: 'Text · the script',
    hl: 'script',
    body: `# Starlight, documentary narration
# [id] names a line · [[word]] is the word to lean on · | max is the longest it may run
[01]  Every star is a [[sun]], and most of them burn far beyond our sight.   | max 5.0
[02]  Some are so far away that their light left them before you were [[born]].   | max 4.5
[03]  Look up on a clear night.`,
  },
  notebook: {
    path: 'notebooks/voice-exploration.lab.json',
    kind: 'JSON · notebook (excerpt)',
    hl: 'json',
    body: `{
  "schema": 1,
  "id": "voice-exploration",
  "title": "Voice Exploration",
  "cells": [
    { "kind": "markdown", "title": "Direction brief",
      "markdown": "**Documentary narration** · calm, unhurried pacing" },
    { "kind": "synth", "title": "Run matrix",
      "text": "Every star is a [[sun]], and most of them burn far beyond our sight.",
      "max": 5.0,
      "outputs": [
        { "label": "chatterbox-calm", "engine": "chatterbox", "dur": 4.18, "lufs": -18.0,
          "regions": [
            { "start_s": 1.2, "end_s": 1.85, "text": "Slight rush on 'sun', add a brief breath before it" }
          ],
          "critiques": [
            { "by": "claude", "start_s": 1.2, "end_s": 1.85, "status": "open",
              "summary": "Try cfg 0.25 with a short pause before 'sun' for calmer pacing.",
              "suggested_settings": { "cfg": 0.25 } }
          ] },
        { "label": "chatterbox-calm (fork)", "by": "claude", "parent": "o_9c0d1e2f",
          "note": "slower delivery + pause before sun", "dur": 4.62 }
      ] },
    { "kind": "compare", "title": "A/B Blind Arena", "blind": true }
  ]
}`,
  },
  line: {
    path: 'lines/01.md',
    kind: 'Markdown · line note',
    hl: 'md',
    body: `---
line: "01"
status: picked
pick: kokoro-adam
max: 5.0
tags: [tts-takes]
---

<!-- tts-takes:text -->
> Every star is a **sun**, and most of them burn far beyond our sight.
<!-- /tts-takes:text -->

## Notes
- chatterbox-calm: rushes "sun"; calmer with cfg 0.25

<!-- tts-takes:takes (written by tts-takes; changes between these marks are replaced) -->
## Takes
| | take | made with | length | LUFS | by |
|---|---|---|---|---|---|
| ✓ | kokoro-adam | kokoro · am_adam · speed 0.92 | 3.94 s | -18.0 | you |
| | chatterbox-calm | chatterbox · cfg 0.5 · seed 7 | 4.18 s | -18.0 | you |
<!-- /tts-takes:takes -->`,
  },
  wav: {
    path: 'takes/audio/01/chatterbox-calm.wav',
    kind: 'WAV · audio',
    hl: 'props',
    body: `format    RIFF/WAVE · PCM 16-bit · mono · 24 kHz
duration  4.180 s
loudness  -18.0 LUFS (integrated, ITU-R BS.1770)
peak      -3.2 dBFS
size      196 KB

Plain audio: it plays in any player, editor or browser.
What made it is in chatterbox-calm.json, right next to it.`,
  },
  takejson: {
    path: 'takes/audio/01/chatterbox-calm.json',
    kind: 'JSON · how to make it again',
    hl: 'json',
    body: `{
  "line": "01",
  "take": "chatterbox-calm",
  "engine": "chatterbox",
  "provider_type": "local",
  "settings": { "exaggeration": 0.4, "cfg": 0.5, "temperature": 0.8 },
  "seed": 7,
  "text": "Every star is a sun, and most of them burn far beyond our sight.",
  "by": "you",
  "dur": 4.18,
  "lufs": -18.0,
  "peak_db": -3.2,
  "pauses": [[1.68, 1.86]],
  "pitch_hz": 142.0,
  "regions": [
    { "start_s": 1.2, "end_s": 1.85, "text": "Slight rush on 'sun', add a brief breath before it" }
  ]
}`,
  },
  log: {
    path: 'takes/log.jsonl',
    kind: 'JSON Lines · append-only history',
    hl: 'jsonl',
    body: `{"time": "2026-12-12T10:41:07", "who": "you", "what": "take", "line": "01", "take": "chatterbox-calm"}
{"time": "2026-12-12T10:44:52", "who": "you", "what": "region_note", "line": "01", "take": "chatterbox-calm", "count": 1}
{"time": "2026-12-12T10:47:15", "who": "claude", "what": "critique", "line": "01", "take": "chatterbox-calm"}
{"time": "2026-12-12T10:47:31", "who": "claude", "what": "take", "line": "01", "take": "chatterbox-calm~2", "parent": "chatterbox-calm"}
{"time": "2026-12-12T10:52:03", "who": "you", "what": "pick", "line": "01", "take": "kokoro-adam"}
{"time": "2026-12-12T10:58:40", "who": "you", "what": "export", "count": 3, "dest": "takes/export"}`,
  },
  manifest: {
    path: 'takes/export/manifest.json',
    kind: 'JSON · export manifest',
    hl: 'json',
    body: `{
  "generator": "tts-takes 0.5.0",
  "target_lufs": -18.0,
  "gain_applied": false,
  "lines": {
    "01": { "file": "01.wav", "dur": 3.94, "gain": 1.0, "lufs": -18.0, "peak_db": -2.9,
            "text": "Every star is a [[sun]], and most of them burn far beyond our sight.",
            "take": "kokoro-adam", "engine": "kokoro",
            "settings": { "voice": "am_adam", "speed": 0.92 } }
  }
}`,
  },
};

function initExplorer() {
  const tree = $('[data-tree]');
  if (!tree) return;
  const pre = $('[data-preview]');
  const path = $('[data-preview-path]');
  const kind = $('[data-preview-kind]');
  const show = (key) => {
    const f = FILES[key];
    if (!f) return;
    for (const b of $$('[data-file]', tree)) b.setAttribute('aria-pressed', String(b.dataset.file === key));
    path.textContent = f.path;
    kind.textContent = f.kind;
    pre.innerHTML = `<code>${HL[f.hl](f.body)}</code>`;
    pre.scrollTop = 0;
    pre.scrollLeft = 0;
    if (!reducedMotion.matches) {
      pre.classList.remove('is-swap');
      void pre.offsetWidth;
      pre.classList.add('is-swap');
    }
  };
  tree.addEventListener('click', (e) => {
    const b = e.target.closest('[data-file]');
    if (b) show(b.dataset.file);
  });
  show('toml');
}

/* ============================== Studio preview ============================== */
const AXIS = 5.4; // seconds across every lane: one shared time axis
const MAX_S = 5.0; // the line's `| max`
const TARGET_LUFS = -18;
const SPS = 400; // envelope samples per second
const BAR_W = 2;
const BAR_STEP = 3;
const TEXT = 'Every star is a [[sun]], and most of them burn far beyond our sight.';

// [word, syllables, stress 0..1, sibilant onset]
const WORDS = [
  ['Every', 2, 0.72, 0],
  ['star', 1, 0.86, 1],
  ['is', 1, 0.5, 0],
  ['a', 1, 0.42, 0],
  ['sun', 1, 1.0, 1],
  ['and', 1, 0.5, 0],
  ['most', 1, 0.8, 0],
  ['of', 1, 0.45, 0],
  ['them', 1, 0.58, 0],
  ['burn', 1, 0.9, 0],
  ['far', 1, 0.78, 0],
  ['beyond', 2, 0.82, 0],
  ['our', 1, 0.5, 0],
  ['sight', 1, 0.84, 1],
];
const SUN = 4;

// Word timings [start, end] in seconds. #1 runs into "sun"; the fork breathes before it; Kokoro is tighter.
const T1 = [[0.1, 0.38], [0.42, 0.74], [0.8, 0.92], [0.95, 1.04], [1.2, 1.66], [1.88, 2.0], [2.03, 2.3], [2.32, 2.4], [2.42, 2.6], [2.66, 2.96], [3.02, 3.24], [3.28, 3.62], [3.66, 3.76], [3.8, 4.1]];
const T2 = [[0.1, 0.42], [0.47, 0.83], [0.9, 1.03], [1.07, 1.16], [1.52, 2.02], [2.3, 2.43], [2.47, 2.76], [2.79, 2.88], [2.91, 3.1], [3.17, 3.49], [3.56, 3.8], [3.85, 4.2], [4.24, 4.35], [4.39, 4.56]];
const T3 = [[0.08, 0.34], [0.38, 0.68], [0.73, 0.84], [0.87, 0.95], [1.05, 1.45], [1.7, 1.81], [1.84, 2.09], [2.11, 2.19], [2.21, 2.38], [2.43, 2.71], [2.76, 2.96], [3.0, 3.32], [3.35, 3.45], [3.49, 3.86]];

const retime = (base, { scale = 1, preSun = 0 } = {}) => base.map(([a, b], i) => [a * scale + (i >= SUN ? preSun : 0), b * scale + (i >= SUN ? preSun : 0)]);

function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** A speech-like amplitude envelope: syllable bursts with attack and decay, sibilant onsets, a breath if asked. */
function buildEnvelope(times, dur, seed, { breath = false } = {}) {
  const n = Math.ceil(dur * SPS);
  const env = new Float32Array(n);
  const rnd = mulberry32(seed);
  for (let i = 0; i < n; i++) env[i] = 0.012 + rnd() * 0.018;
  const put = (i, v) => {
    if (i >= 0 && i < n && v > env[i]) env[i] = v;
  };
  WORDS.forEach(([, syl, stress, sib], w) => {
    const [a, b] = times[w];
    const len = b - a;
    const cuts = [a];
    for (let k = 1; k < syl; k++) cuts.push(a + len * (k / syl) + (rnd() - 0.5) * len * 0.12);
    cuts.push(b);
    for (let k = 0; k < syl; k++) {
      const s0 = cuts[k];
      const sl = cuts[k + 1] - s0;
      const peak = (0.42 + 0.52 * stress) * (k === 0 ? 1 : 0.86) * (0.92 + rnd() * 0.12);
      const ph = rnd() * Math.PI * 2;
      for (let i = Math.floor(s0 * SPS); i < Math.ceil((s0 + sl) * SPS); i++) {
        const x = (i / SPS - s0) / sl;
        if (x < 0 || x > 1) continue;
        const att = Math.sin((Math.min(1, x / 0.16) * Math.PI) / 2);
        const dec = x < 0.42 ? 1 : Math.cos((((x - 0.42) / 0.58) * Math.PI) / 2) ** 1.4;
        const flutter = 0.8 + 0.2 * Math.sin(i * 0.9 + ph) * Math.sin(i * 0.23 + ph * 2);
        put(i, peak * att * dec * flutter * (0.84 + rnd() * 0.28));
      }
    }
    if (sib) for (let i = Math.floor((a - 0.025) * SPS); i < Math.floor((a + 0.05) * SPS); i++) put(i, 0.14 + rnd() * 0.13);
  });
  if (breath) {
    const p0 = times[SUN - 1][1];
    const p1 = times[SUN][0];
    const half = Math.min(0.08, (p1 - p0) / 3);
    const c = (p0 + p1) / 2;
    for (let i = Math.floor((c - half) * SPS); i < Math.ceil((c + half) * SPS); i++) {
      const x = (i / SPS - (c - half)) / (2 * half);
      put(i, 0.1 * Math.sin(Math.PI * clamp(x, 0, 1)) * (0.7 + rnd() * 0.6));
    }
  }
  return env;
}

function findPauses(times, min = 0.18) {
  const out = [];
  for (let i = 1; i < times.length; i++) {
    const a = times[i - 1][1];
    const b = times[i][0];
    if (b - a >= min) out.push([a + 0.015, b - 0.015]);
  }
  return out;
}

function initStudio() {
  const studio = $('[data-studio]');
  if (!studio) return;

  const outputsEl = $('[data-outputs]', studio);
  const outCount = $('[data-output-count]');
  const runBtn = $('[data-run]', studio);
  const runStatus = $('[data-run-status]', studio);
  const runDot = $('[data-run-dot]');
  const briefBtn = $('[data-brief]', studio);
  const narration = $('[data-narration]', studio);
  const tp = {
    root: $('[data-transport]', studio),
    play: $('[data-tp-play]', studio),
    name: $('[data-tp-name]', studio),
    time: $('[data-tp-time]', studio),
    loop: $('[data-tp-loop]', studio),
    loopLabel: $('[data-tp-loop-label]', studio),
    loopClear: $('[data-tp-loop-clear]', studio),
    gain: $('[data-tp-gain]', studio),
    ab: $('.tp-ab', studio),
    slotA: $('[data-slot="a"]', studio),
    slotB: $('[data-slot="b"]', studio),
    speeds: $$('[data-speed]', studio),
  };

  /* ---------- Tracks (audio-like data) and lanes (notebook outputs) ---------- */
  const tracks = new Map();
  const addTrack = (id, times, seed, opts = {}) => {
    const dur = opts.dur ?? Math.round((times[times.length - 1][1] + 0.08) * 100) / 100;
    const t = { id, dur, times, env: buildEnvelope(times, dur, seed, opts), pauses: findPauses(times), regions: [] };
    tracks.set(id, t);
    return t;
  };
  addTrack('t1', T1, 7, { dur: 4.18 });
  addTrack('t2', T2, 42, { dur: 4.62, breath: true });
  addTrack('t3', T3, 11, { dur: 3.94 });

  const lanes = [
    {
      id: 't1',
      num: 1,
      name: 'chatterbox-calm',
      engine: 'chatterbox',
      kind: 'local',
      lufs: -18.0,
      hz: 142,
      notes: [{ s: 1.2, e: 1.85, text: 'Slight rush on “sun” — add a brief breath before it', by: 'you' }],
      critique: {
        by: 'Claude',
        s: 1.2,
        e: 1.85,
        text: 'Try cfg 0.25 with a short pause before “sun” for calmer pacing.',
        suggest: ['cfg 0.5 → 0.25', 'text: a — sun'],
        status: 'open',
      },
    },
    {
      id: 't2',
      num: 2,
      name: 'chatterbox-calm (fork)',
      engine: 'chatterbox',
      kind: 'local',
      parent: 't1',
      agent: 'Claude',
      diffs: ['cfg 0.25', 'seed 42'],
      rationale: 'slower delivery + pause before sun',
      compare: true,
      lufs: -19.1,
      hz: 136,
    },
    { id: 't3', num: 3, name: 'kokoro-adam', engine: 'kokoro', kind: 'local', inScript: '01', lufs: -18.0, hz: 118 },
  ];
  const syncRegions = (lane) => {
    const t = tracks.get(lane.id);
    if (t) t.regions = (lane.notes || []).map((n) => ({ s: n.s, e: n.e }));
  };
  lanes.forEach(syncRegions);
  const laneById = (id) => lanes.find((l) => l.id === id);
  const nextNum = () => Math.max(...lanes.map((l) => l.num)) + 1;

  /* ---------- Arena (blind) ---------- */
  const ARENA_MODELS = {
    t1: { name: 'Chatterbox', engine: 'chatterbox', meta: '4.18s · cfg 0.5 · seed 7' },
    t3: { name: 'Kokoro 82M', engine: 'kokoro', meta: '3.94s · am_adam · speed 0.92' },
  };
  const arena = { flip: Math.random() < 0.5, vote: null, revealed: false };
  const arenaSource = (slot) => ((slot === 'a') !== arena.flip ? 't1' : 't3');
  const linkArenaTracks = () => {
    for (const slot of ['a', 'b']) {
      const src = tracks.get(arenaSource(slot));
      tracks.set(`arena-${slot}`, { ...src, id: `arena-${slot}`, regions: [] });
    }
  };
  linkArenaTracks();

  /* ---------- Player ---------- */
  const player = { track: 't1', pos: 0, playing: false, speed: 1, loop: null, slots: { a: 't1', b: null }, active: 'a', raf: 0, last: 0 };
  let selection = null; // { lane, s, e, noting }

  /* ---------- Canvas views ---------- */
  let palette = null;
  const readPalette = () => {
    const cs = getComputedStyle(document.documentElement);
    const v = (n) => cs.getPropertyValue(n).trim();
    const dark = document.documentElement.dataset.theme !== 'light';
    palette = {
      base: v('--wave-base'),
      prog: v('--wave-prog'),
      accent: v('--accent'),
      accentSoft: v('--accent-soft'),
      warn: v('--warn'),
      warnSoft: v('--warn-soft'),
      fg: v('--fg'),
      pause: dark ? 'rgba(0, 0, 0, 0.34)' : 'rgba(15, 23, 42, 0.05)',
    };
  };
  readPalette();

  const viewsByTrack = new Map();
  const viewByCanvas = new WeakMap();
  const ro = new ResizeObserver((entries) => {
    for (const en of entries) {
      const view = viewByCanvas.get(en.target);
      if (view) {
        sizeView(view);
        drawView(view);
      }
    }
  });

  function sizeView(view) {
    const r = view.canvas.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 3);
    view.w = r.width;
    view.h = r.height;
    view.dpr = dpr;
    view.canvas.width = Math.max(1, Math.round(r.width * dpr));
    view.canvas.height = Math.max(1, Math.round(r.height * dpr));
  }

  function makeView(canvas, trackId, opts) {
    const view = { canvas, trackId, w: 0, h: 0, dpr: 1, hoverX: null, drag: null, ...opts };
    viewByCanvas.set(canvas, view);
    if (!viewsByTrack.has(trackId)) viewsByTrack.set(trackId, new Set());
    viewsByTrack.get(trackId).add(view);
    ro.observe(canvas);
    if (opts.interactive) attachPointer(view);
    return view;
  }

  function dropView(view) {
    ro.unobserve(view.canvas);
    viewsByTrack.get(view.trackId)?.delete(view);
  }

  const bar = (ctx, x, y, w, h) => {
    if (ctx.roundRect) {
      ctx.beginPath();
      ctx.roundRect(x, y, w, h, w / 2);
      ctx.fill();
    } else {
      ctx.fillRect(x, y, w, h);
    }
  };

  function drawView(view) {
    const tr = tracks.get(view.trackId);
    const { w, h, dpr } = view;
    if (!tr || w <= 0 || h <= 0) return;
    const ctx = view.canvas.getContext('2d');
    const pal = palette;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const scale = view.axis();
    const xOf = (t) => (t / scale) * w;
    const active = player.track === view.trackId;
    const t = active ? player.pos : null;
    const mid = h / 2;
    const maxBarH = h - 4;

    ctx.fillStyle = pal.pause;
    for (const [a, b] of tr.pauses) ctx.fillRect(xOf(a), 1, xOf(b) - xOf(a), h - 2);

    const loop = active && player.loop && player.loop.track === view.trackId ? player.loop : null;
    if (loop) {
      const x0 = xOf(loop.s);
      const x1 = xOf(loop.e);
      ctx.fillStyle = pal.accentSoft;
      ctx.fillRect(x0, 0, x1 - x0, h);
      ctx.fillStyle = pal.accent;
      ctx.fillRect(Math.round(x0), 0, 1, h);
      ctx.fillRect(Math.round(x1) - 1, 0, 1, h);
    }
    if (view.drag && view.drag.moved) {
      const x0 = xOf(Math.min(view.drag.t0, view.drag.t1));
      const x1 = xOf(Math.max(view.drag.t0, view.drag.t1));
      ctx.fillStyle = pal.accentSoft;
      ctx.fillRect(x0, 0, x1 - x0, h);
    }
    const maxX = view.showMax ? xOf(MAX_S) : null;
    if (maxX !== null) {
      ctx.fillStyle = pal.warnSoft;
      ctx.globalAlpha = 0.6;
      ctx.fillRect(maxX, 0, w - maxX, h);
      ctx.globalAlpha = 1;
    }

    const trackW = Math.min(1, tr.dur / scale) * w;
    const n = Math.max(1, Math.floor((trackW + 1) / BAR_STEP));
    const progX = t !== null ? xOf(t) : -1;
    for (let i = 0; i < n; i++) {
      const x = i * BAR_STEP;
      const j0 = Math.floor((x / w) * scale * SPS);
      const j1 = Math.max(j0 + 1, Math.floor(((x + BAR_STEP) / w) * scale * SPS));
      let amp = 0;
      for (let j = j0; j < j1 && j < tr.env.length; j++) if (tr.env[j] > amp) amp = tr.env[j];
      const center = x + BAR_W / 2;
      const tc = (center / w) * scale;
      let inPause = false;
      for (const [a, b] of tr.pauses) {
        if (tc >= a && tc <= b) {
          inPause = true;
          break;
        }
      }
      const bh = Math.max(2, Math.min(1, amp) * maxBarH);
      const played = progX >= 0 && center <= progX;
      const over = maxX !== null && center > maxX;
      ctx.fillStyle = over ? pal.warn : played ? pal.prog : pal.base;
      ctx.globalAlpha = (inPause ? 0.4 : 1) * (over && !played ? 0.55 : 1);
      bar(ctx, x, mid - bh / 2, BAR_W, bh);
    }
    ctx.globalAlpha = 1;

    if (maxX !== null) {
      const xl = Math.round(maxX) + 0.5;
      ctx.strokeStyle = pal.warn;
      ctx.lineWidth = 1;
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(xl, 0);
      ctx.lineTo(xl, h);
      ctx.stroke();
      ctx.setLineDash([]);
    }
    ctx.fillStyle = pal.warn;
    for (const r of tr.regions) {
      const left = xOf(r.s);
      ctx.fillRect(left, h - 3, Math.max(2, xOf(r.e) - left), 3);
    }
    if (t !== null) {
      ctx.fillStyle = pal.fg;
      ctx.globalAlpha = 0.9;
      ctx.fillRect(Math.round(progX) - 0.75, 0, 1.5, h);
      ctx.globalAlpha = 1;
    }
    if (view.hoverX !== null && !(view.drag && view.drag.moved)) {
      ctx.fillStyle = pal.fg;
      ctx.globalAlpha = 0.35;
      ctx.fillRect(Math.round(view.hoverX), 0, 1, h);
      ctx.globalAlpha = 1;
    }
  }

  const redrawTrack = (id) => {
    for (const v of viewsByTrack.get(id) || []) drawView(v);
  };
  const redrawAll = () => {
    for (const set of viewsByTrack.values()) for (const v of set) drawView(v);
  };

  /* ---------- Pointer: click to seek, drag to loop a range ---------- */
  function attachPointer(view) {
    const { canvas } = view;
    const tAt = (clientX) => {
      const r = canvas.getBoundingClientRect();
      return clamp(((clientX - r.left) / r.width) * view.axis(), 0, tracks.get(view.trackId).dur);
    };
    canvas.addEventListener('pointerdown', (e) => {
      if (e.button !== 0) return;
      const t = tAt(e.clientX);
      view.drag = { t0: t, t1: t, x0: e.clientX, moved: false };
      canvas.setPointerCapture(e.pointerId);
    });
    canvas.addEventListener('pointermove', (e) => {
      const r = canvas.getBoundingClientRect();
      if (view.drag) {
        view.drag.t1 = tAt(e.clientX);
        if (Math.abs(e.clientX - view.drag.x0) > 4) view.drag.moved = true;
      } else if (e.pointerType === 'mouse') {
        view.hoverX = e.clientX - r.left;
      }
      drawView(view);
    });
    const end = (e) => {
      const d = view.drag;
      view.drag = null;
      if (!d) return;
      if (e.type === 'pointercancel') {
        drawView(view);
        return;
      }
      if (d.moved) {
        const s = Math.min(d.t0, d.t1);
        const en = Math.max(d.t0, d.t1);
        if (en - s >= 0.08) {
          select(view.trackId, s, en);
          return;
        }
      }
      seekAndPlay(view.trackId, d.t0);
    };
    canvas.addEventListener('pointerup', end);
    canvas.addEventListener('pointercancel', end);
    canvas.addEventListener('pointerleave', () => {
      view.hoverX = null;
      drawView(view);
    });
  }

  /* ---------- Transport logic ---------- */
  const isArena = (id) => id.startsWith('arena-');
  const trackLabel = (id) => {
    if (isArena(id)) {
      const slot = id.slice(-1);
      const base = `Candidate ${slot.toUpperCase()}`;
      return arena.revealed ? `${base} · ${ARENA_MODELS[arenaSource(slot)].name}` : base;
    }
    const lane = laneById(id);
    return lane ? `#${lane.num} ${lane.name}` : id;
  };
  const trackLufs = (id) => {
    if (isArena(id)) return laneById(arenaSource(id.slice(-1))).lufs;
    return laneById(id)?.lufs ?? TARGET_LUFS;
  };

  function setTrack(id, { keepRatio = false } = {}) {
    const prev = player.track;
    if (prev === id) return;
    const from = tracks.get(prev);
    const to = tracks.get(id);
    player.pos = keepRatio && from ? clamp((player.pos / from.dur) * to.dur, 0, to.dur) : 0;
    if (player.loop && player.loop.track !== id) player.loop = null;
    player.track = id;
    redrawTrack(prev);
    redrawTrack(id);
  }

  /** Make `id` the current take. A take that is not in a slot starts a new solo context in slot A. */
  function focusTrack(id) {
    if (player.slots.a === id) player.active = 'a';
    else if (player.slots.b === id) player.active = 'b';
    else if (isArena(id)) {
      // The arena's two candidates are always the A/B pair, so B switches between them blind.
      player.slots = { a: 'arena-a', b: 'arena-b' };
      player.active = id.slice(-1);
    } else {
      player.slots = { a: id, b: null };
      player.active = 'a';
    }
    setTrack(id);
  }

  function tick(now) {
    const dt = Math.min(0.1, (now - player.last) / 1000);
    player.last = now;
    const tr = tracks.get(player.track);
    player.pos += dt * player.speed;
    if (player.loop && player.pos >= player.loop.e) player.pos = player.loop.s + ((player.pos - player.loop.e) % (player.loop.e - player.loop.s));
    if (player.pos >= tr.dur) {
      player.pos = tr.dur;
      pause();
      return;
    }
    redrawTrack(player.track);
    updateTime();
    player.raf = requestAnimationFrame(tick);
  }

  function play() {
    const tr = tracks.get(player.track);
    if (!tr) return;
    if (player.pos >= tr.dur - 0.005) player.pos = player.loop ? player.loop.s : 0;
    if (!player.playing) {
      player.playing = true;
      player.last = performance.now();
      player.raf = requestAnimationFrame(tick);
    }
    syncUI();
  }

  function pause() {
    player.playing = false;
    cancelAnimationFrame(player.raf);
    redrawTrack(player.track);
    syncUI();
  }

  const togglePlay = () => (player.playing ? pause() : play());

  function seekAndPlay(id, t) {
    focusTrack(id);
    const tr = tracks.get(id);
    player.pos = clamp(t, 0, tr.dur);
    if (player.loop && (player.pos < player.loop.s || player.pos > player.loop.e)) clearLoop(false);
    play();
  }

  function playTrack(id, { shift = false } = {}) {
    if (player.track === id && player.playing) return pause();
    if (shift && !isArena(id) && player.slots.a && player.slots.a !== id && !isArena(player.slots.a)) {
      player.slots.b = id;
      player.active = 'b';
      setTrack(id, { keepRatio: true });
      pulseAB();
      return play();
    }
    if (player.track !== id) focusTrack(id);
    play();
  }

  function compare(aId, bId) {
    player.slots = { a: aId, b: bId };
    player.active = 'a';
    setTrack(aId);
    player.pos = 0;
    player.loop = null;
    play();
    pulseAB();
    if (!reducedMotion.matches) {
      tp.root.classList.remove('is-flash');
      void tp.root.offsetWidth;
      tp.root.classList.add('is-flash');
    }
    toast(`A: ${trackLabel(aId)} · B: ${trackLabel(bId)} — press B to switch`, { icon: 'i-repeat' });
  }

  function pulseAB() {
    if (reducedMotion.matches) return;
    tp.ab.classList.remove('is-pulse');
    void tp.ab.offsetWidth;
    tp.ab.classList.add('is-pulse');
  }

  function setSlot(slot) {
    const id = player.slots[slot];
    if (!id) return;
    player.active = slot;
    setTrack(id, { keepRatio: true });
    syncUI();
  }

  const toggleAB = () => {
    if (player.slots.b) setSlot(player.active === 'a' ? 'b' : 'a');
  };

  function loopRange(id, s, e) {
    const same = player.loop && player.loop.track === id && Math.abs(player.loop.s - s) < 1e-6 && Math.abs(player.loop.e - e) < 1e-6;
    if (same) return clearLoop();
    focusTrack(id);
    player.loop = { track: id, s, e };
    player.pos = s;
    play();
    redrawTrack(id);
  }

  function clearLoop(withSync = true) {
    const had = player.loop;
    player.loop = null;
    if (selection) {
      const lane = selection.lane;
      selection = null;
      renderExtra(lane);
    }
    if (had) redrawTrack(had.track);
    if (withSync) syncUI();
  }

  /* ---------- Selection → timed note ---------- */
  function select(id, s, e) {
    const prev = selection?.lane;
    selection = { lane: id, s, e, noting: false };
    focusTrack(id);
    player.loop = { track: id, s, e };
    player.pos = s;
    if (prev && prev !== id) renderExtra(prev);
    renderExtra(id);
    play();
  }

  function openNote() {
    if (!selection) return;
    selection.noting = true;
    renderExtra(selection.lane);
    $(`[data-lane="${selection.lane}"] .note-input`, outputsEl)?.focus();
  }

  function saveNote(text) {
    if (!selection) return;
    const lane = laneById(selection.lane);
    const { s, e } = selection;
    const clean = text.trim();
    if (!clean) return;
    lane.notes = [...(lane.notes || []), { s: Math.round(s * 100) / 100, e: Math.round(e * 100) / 100, text: clean, by: 'you' }];
    syncRegions(lane);
    selection = null;
    renderExtra(lane.id);
    redrawTrack(lane.id);
    syncUI();
    toast(`Timed note saved · ${fmt(s)}–${fmt(e)}`, { icon: 'i-note' });
    $(`[data-lane="${lane.id}"] .note:last-child .time-pill`, outputsEl)?.focus();
  }

  /* ---------- Rendering lanes ---------- */
  const lanesHost = document.createElement('div');
  lanesHost.className = 'out-inner';
  const ticks = [0, 1, 2, 3, 4]
    .map((s) => `<span class="tick" style="left:${((s / AXIS) * 100).toFixed(3)}%">${s}s</span>`)
    .join('');
  lanesHost.innerHTML = `<div class="ruler-row" aria-hidden="true"><div class="ruler">${ticks}<span class="tick tick-max" style="left:${((MAX_S / AXIS) * 100).toFixed(3)}%">max 5.0s</span></div></div><div class="lanes" role="list" aria-label="Outputs on a shared time axis"></div>`;
  outputsEl.replaceChildren(lanesHost);
  const lanesEl = $('.lanes', lanesHost);
  let laneViews = [];

  function orderedLanes() {
    const out = [];
    for (const root of lanes.filter((l) => !l.parent)) {
      out.push({ lane: root, last: false });
      const kids = lanes.filter((l) => l.parent === root.id);
      kids.forEach((k, i) => out.push({ lane: k, last: i === kids.length - 1 }));
    }
    return out;
  }

  const icon = (id, cls = 'ic') => `<svg class="${cls}" aria-hidden="true"><use href="#${id}"/></svg>`;

  function laneHTML(lane, last) {
    const tr = tracks.get(lane.id);
    const lead = lane.parent ? `<span class="lin-v${last ? ' is-last' : ''}"></span><span class="lin-h"></span>` : '';
    const badges = [
      `<span class="badge ${lane.kind === 'cloud' ? 'badge-cloud' : 'badge-local'}">${esc(lane.engine)}</span>`,
      lane.agent ? `<span class="badge badge-agent">${icon('i-bot')}${esc(lane.agent)}</span>` : '',
      ...(lane.diffs || []).map((d) => `<span class="diff">${esc(d)}</span>`),
      lane.inScript ? `<span class="badge badge-script">In script · [${esc(lane.inScript)}]</span>` : '',
    ].join('');
    const readout = lane.pending
      ? `<div class="sub"><span class="pulse-dot" aria-hidden="true"></span> running…</div>`
      : `<div class="dur">${tr.dur.toFixed(2)}s <span class="faint">/ 5s</span></div><div class="sub">${lufsText(lane.lufs)} LUFS · ${lane.hz} Hz</div>`;
    const wave = lane.pending
      ? `<div class="shimmer" aria-hidden="true"></div>`
      : `<canvas role="img" aria-label="Waveform of #${lane.num} ${esc(lane.name)}, ${tr.dur.toFixed(2)} seconds. Click to play from a point, drag to loop a range."></canvas>`;
    return `<div class="lane-row">
        <div class="lane-lead" aria-hidden="true">${lead}</div>
        <button type="button" class="lane-play" data-play="${lane.id}" aria-label="Play #${lane.num} ${esc(lane.name)}" title="Play (Shift-click: load into slot B)"${lane.pending ? ' disabled' : ''}>${icon('i-play', 'ic ic-play')}${icon('i-pause', 'ic ic-pause')}</button>
        <div class="lane-label">
          <div class="lane-title"><span class="lane-num">#${lane.num}</span><span class="name">${esc(lane.name)}</span></div>
          <div class="lane-sub">${badges}</div>
        </div>
        <div class="lane-wave">${wave}</div>
        <div class="lane-readout">${readout}</div>
      </div>
      <div class="lane-extra" data-extra></div>`;
  }

  const timePill = (lane, s, e, label = '') =>
    `<button type="button" class="time-pill" data-loop="${lane}" data-s="${s}" data-e="${e}" aria-pressed="false" aria-label="Loop ${fmt(s)} to ${fmt(e)}${label}">${icon('i-play')}${fmt(s)}–${fmt(e)}</button>`;

  function extraHTML(lane) {
    if (lane.pending) return '';
    let html = '';
    if (lane.rationale || lane.compare) {
      html += `<div class="rationale">${lane.rationale ? `<q>${esc(lane.rationale)}</q>` : ''}${
        lane.compare
          ? `<button type="button" class="btn btn-secondary btn-xs" data-compare="${lane.id}">${icon('i-repeat', 'ic ic-xs')}Compare A/B</button>`
          : ''
      }</div>`;
    }
    if (lane.notes?.length) {
      html += `<div class="notes">${lane.notes
        .map((n) => `<div class="note">${timePill(lane.id, n.s, n.e)}<span class="note-text">${esc(n.text)}</span><span class="note-by">${esc(n.by)}</span></div>`)
        .join('')}</div>`;
    }
    if (selection && selection.lane === lane.id) {
      const range = `${fmt(selection.s)}–${fmt(selection.e)}`;
      html += selection.noting
        ? `<div class="selbar"><span class="mono">${range}</span><input class="note-input" type="text" maxlength="140" placeholder="What do you hear? Enter saves, Esc cancels" aria-label="Note for ${range}"></div>`
        : `<div class="selbar">${icon('i-repeat', 'ic ic-xs')}<span>Looping <span class="mono">${range}</span></span>
             <button type="button" class="btn btn-secondary btn-xs" data-addnote>${icon('i-note', 'ic ic-xs')}Add note <kbd class="kbd">N</kbd></button>
             <button type="button" class="btn btn-ghost btn-xs" data-clearsel>Clear</button></div>`;
    }
    const c = lane.critique;
    if (c && c.status !== 'dismissed') {
      html += `<div class="critique" role="group" aria-label="Critique from ${esc(c.by)}">
          <div class="crit-head">
            <span class="badge badge-agent">${icon('i-bot')}${esc(c.by)}</span>
            ${timePill(lane.id, c.s, c.e, ', the range of the critique')}
            <span class="crit-kind">Critique</span>
            <span class="crit-actions">${
              c.status === 'open'
                ? `<button type="button" class="btn btn-primary btn-xs" data-tryfix="${lane.id}">${icon('i-sparkles', 'ic ic-xs')}Try fix</button>
                   <button type="button" class="crit-x" data-dismiss="${lane.id}" aria-label="Dismiss critique" title="Dismiss">${icon('i-x', 'ic ic-sm')}</button>`
                : `<span class="crit-applied">${icon('i-check', 'ic ic-xs')}Applied · forked #${c.forkNum}</span>`
            }</span>
          </div>
          <p class="crit-text">${esc(c.text)}</p>
          <div class="crit-suggest">${c.suggest.map((s) => `<span class="diff">${esc(s)}</span>`).join('')}</div>
        </div>`;
    }
    return html;
  }

  function renderExtra(id) {
    const lane = laneById(id);
    const host = $(`[data-lane="${id}"] [data-extra]`, outputsEl);
    if (!lane || !host) return;
    host.innerHTML = extraHTML(lane);
    syncPills();
  }

  function renderLanes() {
    for (const v of laneViews) dropView(v);
    laneViews = [];
    const frag = document.createDocumentFragment();
    for (const { lane, last } of orderedLanes()) {
      const el = document.createElement('div');
      el.className = 'lane';
      el.setAttribute('role', 'listitem');
      el.dataset.lane = lane.id;
      if (lane.isNew && !reducedMotion.matches) el.classList.add('is-new');
      lane.isNew = false;
      el.innerHTML = laneHTML(lane, last);
      $('[data-extra]', el).innerHTML = extraHTML(lane);
      frag.append(el);
      const canvas = $('canvas', el);
      if (canvas) laneViews.push(makeView(canvas, lane.id, { axis: () => AXIS, showMax: true, interactive: true }));
    }
    lanesEl.replaceChildren(frag);
    outCount.textContent = `${lanes.filter((l) => !l.pending).length} outputs`;
    syncUI();
  }

  /* ---------- UI sync ---------- */
  function updateTime() {
    const tr = tracks.get(player.track);
    tp.time.textContent = `${fmt(player.pos)} / ${fmt(tr.dur)}`;
  }

  function syncPills() {
    for (const p of $$('[data-loop]', studio)) {
      const L = player.loop;
      const on = !!L && L.track === p.dataset.loop && Math.abs(L.s - Number(p.dataset.s)) < 1e-6 && Math.abs(L.e - Number(p.dataset.e)) < 1e-6;
      p.setAttribute('aria-pressed', String(on));
    }
  }

  function syncUI() {
    const playing = player.playing;
    tp.play.classList.toggle('is-playing', playing);
    tp.play.setAttribute('aria-label', playing ? 'Pause' : 'Play');
    tp.slotA.setAttribute('aria-pressed', String(player.active === 'a'));
    tp.slotB.disabled = !player.slots.b;
    tp.slotB.setAttribute('aria-pressed', String(player.active === 'b' && !!player.slots.b));
    tp.slotA.title = `Slot A: ${trackLabel(player.slots.a)}`;
    tp.slotB.title = player.slots.b ? `Slot B: ${trackLabel(player.slots.b)}` : 'Slot B: use Compare A/B, or Shift-click Play on a take';
    tp.name.textContent = player.slots.b ? `${player.active.toUpperCase()} · ${trackLabel(player.track)}` : trackLabel(player.track);
    const gain = TARGET_LUFS - trackLufs(player.track);
    tp.gain.textContent = `${signed(gain)} dB`;
    if (player.loop) {
      tp.loop.hidden = false;
      tp.loopLabel.textContent = `${fmt(player.loop.s)}–${fmt(player.loop.e)}`;
    } else {
      tp.loop.hidden = true;
    }
    updateTime();
    for (const b of $$('[data-play]', studio)) {
      const on = playing && player.track === b.dataset.play;
      b.classList.toggle('is-playing', on);
      const lane = laneById(b.dataset.play);
      if (lane) b.setAttribute('aria-label', `${on ? 'Pause' : 'Play'} #${lane.num} ${lane.name}`);
    }
    for (const el of $$('[data-lane]', outputsEl)) el.classList.toggle('is-active', el.dataset.lane === player.track);
    for (const c of $$('[data-cand]', studio)) {
      const id = `arena-${c.dataset.cand}`;
      const btn = $('[data-cand-play]', c);
      const on = playing && player.track === id;
      btn.setAttribute('aria-label', `${on ? 'Pause' : 'Play'} candidate ${c.dataset.cand.toUpperCase()}`);
    }
    syncPills();
  }

  /* ---------- Actions: Run, Brief, Try fix, Dismiss ---------- */
  const GEMINI = [
    { scale: 1.03, seed: 3, lufs: -16.4, hz: 124 },
    { scale: 1.055, seed: 11, lufs: -16.9, hz: 121 },
    { scale: 1.01, seed: 19, lufs: -16.1, hz: 127 },
  ];
  let running = false;

  function runCell() {
    if (running) return;
    running = true;
    runBtn.disabled = true;
    runDot.hidden = false;
    runStatus.innerHTML = '<span class="pulse-dot" aria-hidden="true"></span>Running · gemini-tts';
    let lane = laneById('t4');
    if (lane && (player.track === 't4' || player.slots.b === 't4')) {
      pause();
      player.slots = { a: 't1', b: null };
      player.active = 'a';
      setTrack('t1');
    }
    if (!lane) {
      lane = { id: 't4', num: nextNum(), name: 'gemini-charon', engine: 'gemini-tts', kind: 'cloud', diffs: [], runs: 0, lufs: -16.4, hz: 124 };
      lanes.push(lane);
    }
    lane.pending = true;
    renderLanes();
    const started = performance.now();
    setTimeout(() => {
      const v = GEMINI[lane.runs % GEMINI.length];
      lane.runs++;
      addTrack('t4', retime(T3, { scale: v.scale }), v.seed);
      Object.assign(lane, { pending: false, isNew: true, lufs: v.lufs, hz: v.hz, diffs: [`seed ${v.seed}`] });
      renderLanes();
      running = false;
      runBtn.disabled = false;
      runDot.hidden = true;
      const secs = ((performance.now() - started) / 1000).toFixed(1);
      runStatus.textContent = `Ran 1 target · ${secs}s`;
      toast(`gemini-charon ready · ${tracks.get('t4').dur.toFixed(2)}s · level-matched ${signed(TARGET_LUFS - v.lufs)} dB`, { icon: 'i-sparkles' });
    }, 1500);
  }

  function briefText() {
    const out = ['## Voice Exploration · cell 2 (synth)', '', `Text: ${TEXT} (max 5.0 s)`, 'Notebook: notebooks/voice-exploration.lab.json', '', '### Outputs'];
    for (const { lane } of orderedLanes()) {
      if (lane.pending) continue;
      const tr = tracks.get(lane.id);
      const extra = [lane.agent ? `by ${lane.agent.toLowerCase()}` : '', ...(lane.diffs || [])].filter(Boolean).join(', ');
      out.push(`- #${lane.num} ${lane.name} · ${lane.engine} · ${tr.dur.toFixed(2)} s · ${lane.lufs.toFixed(1)} LUFS · ${lane.hz} Hz${extra ? ` · ${extra}` : ''}`);
      if (lane.rationale) out.push(`  - Why: ${lane.rationale}`);
      for (const n of lane.notes || []) out.push(`  - Note ${fmt(n.s)}–${fmt(n.e)} (${n.by}): ${n.text}`);
      const c = lane.critique;
      if (c && c.status === 'open') out.push(`  - Open critique (${c.by.toLowerCase()}, ${fmt(c.s)}–${fmt(c.e)}): ${c.text}`);
    }
    return out.join('\n');
  }

  function tryFix(id) {
    const base = laneById(id);
    const c = base.critique;
    if (!c || c.status !== 'open') return;
    const num = nextNum();
    const forkId = `f${num}`;
    c.status = 'applied';
    c.forkNum = num;
    const lane = {
      id: forkId,
      num,
      name: `${base.name} (fork)`,
      engine: base.engine,
      kind: base.kind,
      parent: id,
      diffs: ['cfg 0.25', 'text: a — sun'],
      rationale: `from ${c.by}’s critique · original kept`,
      compare: true,
      pending: true,
      lufs: -18.6,
      hz: 134,
    };
    lanes.push(lane);
    renderLanes();
    toast('Forked with suggested settings — original kept', { icon: 'i-fork' });
    setTimeout(() => {
      addTrack(forkId, retime(T2, { preSun: 0.08 }), 101, { breath: true });
      Object.assign(lane, { pending: false, isNew: true });
      renderLanes();
      $(`[data-play="${forkId}"]`, outputsEl)?.focus({ preventScroll: true });
    }, 1100);
  }

  function dismiss(id) {
    const lane = laneById(id);
    if (!lane.critique) return;
    lane.critique.status = 'dismissed';
    renderExtra(id);
    $(`[data-play="${id}"]`, outputsEl)?.focus({ preventScroll: true });
    toast('Critique dismissed', {
      icon: 'i-x',
      action: {
        label: 'Undo',
        run: () => {
          lane.critique.status = 'open';
          renderExtra(id);
        },
      },
      ttl: 6000,
    });
  }

  /* ---------- Events ---------- */
  outputsEl.addEventListener('click', (e) => {
    const t = e.target;
    const playBtn = t.closest('[data-play]');
    if (playBtn) return playTrack(playBtn.dataset.play, { shift: e.shiftKey });
    const pill = t.closest('[data-loop]');
    if (pill) {
      if (selection) {
        const prev = selection.lane;
        selection = null;
        renderExtra(prev);
      }
      return loopRange(pill.dataset.loop, Number(pill.dataset.s), Number(pill.dataset.e));
    }
    const cmp = t.closest('[data-compare]');
    if (cmp) return compare(laneById(cmp.dataset.compare).parent, cmp.dataset.compare);
    const fix = t.closest('[data-tryfix]');
    if (fix) return tryFix(fix.dataset.tryfix);
    const dis = t.closest('[data-dismiss]');
    if (dis) return dismiss(dis.dataset.dismiss);
    if (t.closest('[data-addnote]')) return openNote();
    if (t.closest('[data-clearsel]')) return clearLoop();
  });

  outputsEl.addEventListener('keydown', (e) => {
    if (!e.target.matches('.note-input')) return;
    if (e.key === 'Enter') {
      e.preventDefault();
      saveNote(e.target.value);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      if (selection) {
        selection.noting = false;
        renderExtra(selection.lane);
        $('[data-addnote]', outputsEl)?.focus();
      }
    }
  });

  tp.play.addEventListener('click', togglePlay);
  tp.slotA.addEventListener('click', () => setSlot('a'));
  tp.slotB.addEventListener('click', () => setSlot('b'));
  tp.loopClear.addEventListener('click', () => clearLoop());
  for (const b of tp.speeds) {
    b.addEventListener('click', () => {
      player.speed = Number(b.dataset.speed);
      for (const o of tp.speeds) o.setAttribute('aria-pressed', String(o === b));
    });
  }

  runBtn.addEventListener('click', runCell);
  narration.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && e.shiftKey) {
      e.preventDefault();
      runCell();
    }
  });
  briefBtn.addEventListener('click', async () => {
    const ok = await copyText(briefText());
    flashCopied(briefBtn, ok, 'Copy failed');
    toast(ok ? 'Brief copied — paste it into any agent' : 'The browser blocked the clipboard', { icon: ok ? 'i-brief' : 'i-x' });
  });

  // Studio shortcuts, active while you work in the preview and it is on screen.
  let engaged = false;
  let visible = false;
  new IntersectionObserver(([en]) => {
    visible = en.isIntersecting;
    if (!visible && player.playing) pause();
  }).observe(studio);
  const inStudio = (node) => node instanceof Element && !!node.closest('[data-studio]');
  document.addEventListener('pointerdown', (e) => (engaged = inStudio(e.target)), true);
  document.addEventListener('focusin', (e) => (engaged = inStudio(e.target)));
  document.addEventListener('keydown', (e) => {
    if (!engaged || !visible || e.metaKey || e.ctrlKey || e.altKey) return;
    const el = e.target instanceof Element ? e.target : document.body;
    if (el.matches('input, textarea, select, [contenteditable="true"]')) return;
    const onControl = !!el.closest('button, a, [role="tab"]');
    const k = e.key;
    if (k === ' ' && !onControl) {
      e.preventDefault();
      togglePlay();
    } else if ((k === 'b' || k === 'B') && !e.shiftKey && player.slots.b) {
      e.preventDefault();
      toggleAB();
    } else if ((k === 'n' || k === 'N') && selection && !selection.noting) {
      e.preventDefault();
      openNote();
    } else if (k === 'Escape' && player.loop) {
      clearLoop();
    }
  });

  /* ---------- Arena ---------- */
  const arenaEl = $('[data-arena]', studio);
  const arenaStatus = $('[data-arena-status]', studio);
  const revealBtn = $('[data-reveal]', studio);
  const revealLabel = $('[data-reveal-label]', studio);
  const arenaAxis = () => Math.max(tracks.get('arena-a').dur, tracks.get('arena-b').dur) * 1.03;
  for (const c of $$('[data-cand]', arenaEl)) {
    const slot = c.dataset.cand;
    makeView($('[data-cand-canvas]', c), `arena-${slot}`, { axis: arenaAxis, showMax: false, interactive: false });
    $('[data-cand-play]', c).addEventListener('click', () => playTrack(`arena-${slot}`));
  }

  function renderArena() {
    for (const c of $$('[data-cand]', arenaEl)) {
      const slot = c.dataset.cand;
      const m = ARENA_MODELS[arenaSource(slot)];
      const name = $('[data-cand-name]', c);
      const badge = $('[data-cand-badge]', c);
      const meta = $('[data-cand-meta]', c);
      const vote = $('[data-vote]', c);
      name.textContent = arena.revealed ? m.name : `Candidate ${slot.toUpperCase()}`;
      name.classList.toggle('is-revealed', arena.revealed && !reducedMotion.matches);
      badge.hidden = !arena.revealed;
      badge.className = 'cand-badge badge badge-local';
      badge.textContent = m.engine;
      meta.textContent = arena.revealed ? m.meta : 'level-matched · settings hidden';
      c.classList.toggle('is-voted', arena.vote === slot);
      vote.setAttribute('aria-pressed', String(arena.vote === slot));
    }
    revealBtn.setAttribute('aria-pressed', String(arena.revealed));
    revealLabel.textContent = arena.revealed ? 'Hide models' : 'Reveal models';
    if (!arena.vote) {
      arenaStatus.textContent = arena.revealed
        ? 'Models revealed. Start a new round for a fresh blind comparison.'
        : 'Listen to both, then vote. Models stay hidden until you reveal them.';
    } else {
      const pick = ARENA_MODELS[arenaSource(arena.vote)].name;
      arenaStatus.innerHTML = arena.revealed
        ? `You preferred <b>${esc(pick)}</b>, without knowing which model it was.`
        : `Vote recorded: <b>Candidate ${arena.vote.toUpperCase()}</b>. Reveal to see which model you picked.`;
    }
    syncUI();
  }

  for (const b of $$('[data-vote]', arenaEl)) {
    b.addEventListener('click', () => {
      arena.vote = arena.vote === b.dataset.vote ? null : b.dataset.vote;
      renderArena();
    });
  }
  revealBtn.addEventListener('click', () => {
    arena.revealed = !arena.revealed;
    renderArena();
  });
  $('[data-arena-shuffle]', studio).addEventListener('click', () => {
    if (isArena(player.track)) {
      pause();
      player.slots = { a: 't1', b: null };
      player.active = 'a';
      setTrack('t1');
    }
    Object.assign(arena, { flip: Math.random() < 0.5, vote: null, revealed: false });
    linkArenaTracks();
    redrawTrack('arena-a');
    redrawTrack('arena-b');
    renderArena();
    toast('Shuffled · new blind round', { icon: 'i-shuffle' });
  });

  /* ---------- Start ---------- */
  renderLanes();
  renderArena();
  document.addEventListener('site:theme', () => {
    readPalette();
    redrawAll();
  });
  window.addEventListener('resize', () => {
    for (const set of viewsByTrack.values()) {
      for (const v of set) {
        sizeView(v);
        drawView(v);
      }
    }
  });
}

/* ============================== Boot ============================== */
initTheme();
initNav();
initCopyButtons();
initConnectTabs();
initHub();
initExplorer();
const sandbox = $('#sandbox');
if (sandbox.open) initStudio();
else sandbox.addEventListener('toggle', () => { if (sandbox.open) initStudio(); }, { once: true });
