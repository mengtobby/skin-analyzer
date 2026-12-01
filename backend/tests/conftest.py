import pytest

from skin_analyzer import __main__ as cli

REAL_EXISTING_SERVER = cli._existing_server


@pytest.fixture(autouse=True)
def _no_port_probe(monkeypatch):
    """CLI tests must not depend on whatever happens to listen on this machine's ports."""
    monkeypatch.setattr(cli, "_existing_server", lambda url: "free")
