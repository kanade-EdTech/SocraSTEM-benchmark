from pathlib import Path

import pytest

from socrastem.core.config import ModelsConfig, PersonasConfig, ScriptsConfig, load_config
from socrastem.core.snapshot import RunSnapshot
from socrastem.models.problem import load_problems


@pytest.fixture
def snapshot() -> RunSnapshot:
    return RunSnapshot(
        models=load_config(Path("configs/models.yaml"), ModelsConfig),
        personas=load_config(Path("configs/personas.yaml"), PersonasConfig),
        scripts=load_config(Path("configs/adversarial_scripts.yaml"), ScriptsConfig),
        problems=load_problems(Path("data/dev"))[:1],
        is_mock=True,
    )
