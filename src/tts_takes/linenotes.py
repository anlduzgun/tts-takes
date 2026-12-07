"""A line's note, `lines/<id>.md`: its pick and state, your notes on its takes, and a part tts-takes writes itself.

    ---
    line: "03"
    status: picked          # draft | picked (proposed and locked come later; a status you set is kept)
    pick: cb-onyx-s107
    hidden: [cb-default]
    max: 4.5
    tags: [tts-takes]
    ---

    <!-- tts-takes:text -->
    > Some are so far away that their light left them before you were **born**.
    <!-- /tts-takes:text -->

    ## Notes
    - cb-onyx-s7: "born" is swallowed
    - cb-onyx-s107: the calmest reading

    <!-- tts-takes:takes (written by tts-takes; changes between these marks are replaced) -->
    ## Takes
    | | take | made with | length | LUFS | by | |
    ...
    ## History
    - 2026-12-04 10:20 · you picked cb-onyx-s107 (before: none)
    <!-- /tts-takes:takes -->

The file is yours as much as tts-takes': edit `pick`, `status` or `hidden` (in Obsidian's properties too), write
notes as `- take: text` under `## Notes`, add anything else anywhere. tts-takes only changes its own keys in the
front matter and what lies between its marks, and reads the file again right before every change it makes.

Only the keys tts-takes owns are read, with a small reader for what Obsidian and people write (`key: value`,
quoted values, `[a, b]` lists and lists of `- item` lines); everything else in the front matter is left as it is.
"""

import json
import re

KEYS = ('line', 'status', 'pick', 'proposed', 'hidden', 'max')
NOTE = re.compile(r'^\s*[-*]\s+([A-Za-z0-9_.~-]+)\s*:\s?(.*)$')


def _value(raw):
    s = raw.strip()
    if s in ('', '~', 'null', 'Null', 'NULL'):
        return None
    if s.startswith('"'):
        try:
            return json.loads(s)
        except ValueError:
            return s.strip('"')
    if s.startswith("'") and s.endswith("'") and len(s) > 1:
        return s[1:-1].replace("''", "'")
    if s.startswith('[') and s.endswith(']'):
        inner = s[1:-1].strip()
        return [v for v in (_value(x) for x in re.findall(r'"(?:[^"\\]|\\.)*"|\'[^\']*\'|[^,]+', inner)) if v is not None]
    s = re.sub(r'\s+#.*$', '', s)  # a comment after the value
    try:
        return float(s) if '.' in s else int(s)
    except ValueError:
        return s


def _yaml(v):
    if v is None:
        return ''
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if isinstance(v, (int, float)):
        return f'{v:g}' if isinstance(v, float) else str(v)
    if isinstance(v, (list, tuple)):
        return '[' + ', '.join(_yaml(x) for x in v) + ']'
    s = str(v)
    plain = re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.~-]*', s) and s.lower() not in YAML_WORDS
    return s if plain else json.dumps(s, ensure_ascii=False)  # quoted only when it would read as something else


YAML_WORDS = {'true', 'false', 'yes', 'no', 'on', 'off', 'null', 'y', 'n'}


class LineNote:
    def __init__(self, text=''):
        text = text.replace('\r\n', '\n')
        m = re.match(r'---\n(.*?\n)?---[ \t]*(\n|$)', text, re.S)
        if m:
            self.front = (m.group(1) or '').splitlines()
            self.body = text[m.end() :]
        else:
            self.front, self.body = [], text

    # --- front matter ----------------------------------------------------------------------------------------------
    def _span(self, key):
        """(start, end) of a top-level key's lines in the front matter, its list items included, or None."""
        for i, ln in enumerate(self.front):
            if re.match(rf'{re.escape(key)}\s*:', ln):
                j = i + 1
                while j < len(self.front) and self.front[j].startswith((' ', '\t', '- ')):  # its list items
                    j += 1
                return i, j
        return None

    def get(self, key):
        sp = self._span(key)
        if not sp:
            return None
        i, j = sp
        first = self.front[i].split(':', 1)[1]
        items = [ln.strip()[1:].strip() for ln in self.front[i + 1 : j] if ln.strip().startswith('-')]
        if items and not first.strip():
            return [v for v in (_value(x) for x in items) if v is not None]
        return _value(first)

    def set(self, key, value):
        """Set one of tts-takes' keys, writing only its own line(s); None or [] for a list removes the key."""
        sp = self._span(key)
        if (value is None and key in ('hidden', 'proposed', 'max')) or value == []:
            if sp:
                del self.front[sp[0] : sp[1]]
            return
        line = f'{key}: {_yaml(value)}'.rstrip()
        if sp:
            self.front[sp[0] : sp[1]] = [line]
        else:  # after the last of tts-takes' keys, so they stay together
            at = max([self._span(k)[1] for k in KEYS if self._span(k)] + [0])
            self.front.insert(at, line)

    # --- notes -----------------------------------------------------------------------------------------------------
    def _notes_span(self):
        lines = self.body.split('\n')
        for i, ln in enumerate(lines):
            if re.match(r'##\s+notes\s*$', ln.strip(), re.I):
                j = i + 1
                while j < len(lines) and not lines[j].startswith(('## ', '<!-- tts-takes:')):
                    j += 1
                return lines, i, j
        return lines, None, None

    def notes(self):
        """{take: text} from the `- take: text` lines under ## Notes."""
        lines, i, j = self._notes_span()
        out = {}
        if i is None:
            return out
        for ln in lines[i + 1 : j]:
            m = NOTE.match(ln)
            if m and m.group(2).strip():
                out[m.group(1)] = m.group(2).strip()
        return out

    def set_note(self, take, text):
        """Write a take's note as its own `- take: text` line; empty text removes it. Other lines stay."""
        text = ' '.join((text or '').split())
        lines, i, j = self._notes_span()
        if i is None:
            if not text:
                return
            at = self.body.find('<!-- tts-takes:takes')
            block = '## Notes\n\n'
            self.body = (self.body[:at] + block + self.body[at:]) if at >= 0 else (self.body.rstrip('\n') + '\n\n' + block)
            lines, i, j = self._notes_span()
        mine = [k for k in range(i + 1, j) if (m := NOTE.match(lines[k])) and m.group(1) == take]
        new = f'- {take}: {text}'
        if mine:
            if text:
                lines[mine[0]] = new
            for k in reversed(mine[1:] if text else mine):
                del lines[k]
        elif text:
            last = max([k for k in range(i + 1, j) if lines[k].strip()] + [i])
            lines.insert(last + 1, new)
        self.body = '\n'.join(lines)

    # --- tts-takes' own parts --------------------------------------------------------------------------------------
    def set_block(self, name, content, top=False):
        """Replace what lies between <!-- tts-takes:name --> and <!-- /tts-takes:name -->, or add the part."""
        rx = re.compile(rf'<!-- tts-takes:{name}\b[^>]*-->.*?<!-- /tts-takes:{name} -->', re.S)
        label = ' (written by tts-takes; changes between these marks are replaced)' if name in ('takes', 'summary') else ''
        block = f'<!-- tts-takes:{name}{label} -->\n{content.strip()}\n<!-- /tts-takes:{name} -->'
        if rx.search(self.body):
            self.body = rx.sub(lambda m: block, self.body, count=1)
        elif top:
            self.body = '\n' + block + '\n' + ('\n' + self.body.lstrip('\n') if self.body.strip() else '')
        else:
            self.body = self.body.rstrip('\n') + '\n\n' + block + '\n'

    def text(self):
        out = '---\n' + ''.join(ln + '\n' for ln in self.front) + '---\n' + self.body
        return out if out.endswith('\n') else out + '\n'


def new_note(line_id):
    n = LineNote()
    n.front = [f'line: {_yaml(line_id)}', 'status: draft', 'pick:', 'tags: [tts-takes]']
    n.body = '\n## Notes\n'
    return n
