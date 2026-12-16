import pytest


@pytest.fixture(autouse=True)
def _studio_globals(monkeypatch):
    """TestClient sends `Host: testserver`. The studio answers only names that always mean this computer, so the
    tests add that one; outside the tests it is a name a network's DNS could point anywhere (see api/app.py).
    create_app() turns on specs.configured_classes_only for the process: back to off after every test."""
    from tts_takes import specs
    from tts_takes.api import app as studio

    monkeypatch.setattr(studio, 'LOCAL_HOSTS', studio.LOCAL_HOSTS | {'testserver'})
    monkeypatch.setattr(specs, 'configured_classes_only', False)
