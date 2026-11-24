import json
from pathlib import Path
from types import SimpleNamespace

import pytest

SAMPLE = Path(__file__).resolve().parents[3] / "sample_data" / "out"


@pytest.fixture(scope="session")
def sample():
    return SimpleNamespace(dir=SAMPLE, gt=json.loads((SAMPLE / "ground_truth.json").read_text()))
