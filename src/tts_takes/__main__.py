import os
import sys

# `python -m tts_takes` puts the folder it is started in first on the import path. In a project folder someone sent
# you, a json.py or numpy.py there would then be imported instead of the real one: tts-takes never looks there.
if sys.path and not getattr(sys.flags, 'safe_path', False) and os.path.abspath(sys.path[0] or os.curdir) == os.getcwd():
    del sys.path[0]

from .cli import main  # noqa: E402

main()
