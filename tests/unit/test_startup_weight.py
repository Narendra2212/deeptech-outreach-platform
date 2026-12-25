"""The website and the worker must not load a machine-learning stack to start.

PyTorch alone takes about 500 MB. The website's container is allowed 768 MB, and
it once ran at that limit because of a model that nothing used.
"""

import subprocess
import sys

import pytest

HEAVY = {"torch", "transformers", "sentence_transformers", "sklearn", "docling", "faster_whisper"}

# Records every attempt, so this fails even where the library is not installed.
PROBE = """
import importlib, sys
heavy = set({heavy!r})
class Watch:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in heavy:
            print("LOADED", name)
        return None
sys.meta_path.insert(0, Watch())
importlib.import_module({module!r})
print("STARTED")
"""


@pytest.mark.parametrize("module", ["src.dashboard.backend.main", "src.scheduler.celery_app"])
def test_starting_does_not_reach_for_a_heavy_library(module):
    code = PROBE.format(heavy=sorted(HEAVY), module=module)
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    assert "STARTED" in done.stdout
    assert "LOADED" not in done.stdout, done.stdout
