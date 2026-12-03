"""Messages between the person listening and Claude (or any other assistant connected through `tts-takes mcp`).

Kept in <out>/messages.json: [{id, from: "you"|"claude", text, line, variant, takes, answers, time, done}].
A message from you stays open until Claude answers it or you mark it done. A message from Claude can name the takes it
made (`takes`), which the page turns into buttons that play them or compare them with the take they came from.
"""

import time


def add(project, sender, text, line=None, variant=None, answers=None, takes=None):
    text = (text or '').strip()
    if not text:
        raise SystemExit('empty message')

    def f(msgs):
        mid = max([m['id'] for m in msgs] + [0]) + 1
        msgs.append(
            {
                'id': mid,
                'from': sender,
                'text': text,
                'line': line,
                'variant': variant,
                'takes': list(takes or []),
                'answers': sorted(answers or []),
                'time': time.strftime('%Y-%m-%d %H:%M:%S'),
                'done': sender != 'you',
            }
        )
        for m in msgs:
            if answers and m['id'] in answers:
                m['done'] = True
        return mid

    return project.update('messages.json', [], f)


def set_done(project, ids, done=True):
    def f(msgs):
        for m in msgs:
            if m['id'] in ids:
                m['done'] = done

    project.update('messages.json', [], f)


def all_messages(project):
    return project.load('messages.json', [])


def open_messages(project):
    return [m for m in all_messages(project) if m['from'] == 'you' and not m['done']]
