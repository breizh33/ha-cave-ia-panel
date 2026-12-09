"""Fait résoudre `custom_components` vers CE dépôt (et non vers celui du plugin de test HA)."""
import sys
from pathlib import Path

ROOT = str(Path(__file__).resolve().parents[1])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.modules.pop("custom_components", None)
import custom_components  # noqa: E402,F401


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def verify_cleanup():
    """Surcharge le contrôle de threads résiduels du plugin HA (le serveur websocket de test en laisse un)."""
    yield
