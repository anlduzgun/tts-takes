"""Messages between the person listening and Claude (or any other assistant connected through `tts-takes mcp`).

Each is {id, from: "you"|"claude", text, line, variant, takes, answers, time, done}. A message from you stays open until
Claude answers it or you mark it done. A message from Claude can name the takes it made (`takes`), which the page turns
into buttons that play them or compare them with the take they came from. They are kept by the project's store.
"""


def add(project, sender, text, line=None, variant=None, answers=None, takes=None):
    return project.store.message(sender, text, line, variant, answers, takes)


def set_done(project, ids, done=True):
    project.store.set_done(ids, done)


def all_messages(project):
    return project.store.messages()


def open_messages(project):
    return project.store.messages(open_only=True)
