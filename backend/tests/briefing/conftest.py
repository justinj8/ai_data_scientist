import json
from pathlib import Path
from types import SimpleNamespace

import pytest

SAMPLE = Path(__file__).resolve().parents[3] / "sample_data" / "out"


@pytest.fixture(scope="session")
def sample():
    return SimpleNamespace(dir=SAMPLE, gt=json.loads((SAMPLE / "ground_truth.json").read_text()))


class JSONTextAdapter:
    """Answers ``complete_json`` with fixed text parsed the way the real adapters parse it (``json.loads``),
    so malformed text raises just as it would from a provider."""

    provider = "fake"

    def __init__(self, text: str) -> None:
        self.text = text
        self.calls: list[dict] = []

    async def complete_json(self, *, model: str, system: str, prompt: str, schema: dict) -> dict:
        self.calls.append({"model": model, "system": system, "prompt": prompt, "schema": schema})
        return json.loads(self.text)


@pytest.fixture
def fake_adapter_returning():
    from adsci.llm.types import ModelInfo

    model = ModelInfo(id="fake-model", provider="fake", family="other", display_name="Fake")

    def make(text: str):
        return JSONTextAdapter(text), model

    return make
