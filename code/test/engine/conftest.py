import sys
from pathlib import Path

import pytest

CODE_DIR = Path(__file__).resolve().parents[2]
for path in (CODE_DIR, Path(__file__).resolve().parent):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from src.engine.dataset import load_dataset  # noqa: E402


@pytest.fixture(scope="session")
def dataset():
    try:
        return load_dataset()
    except FileNotFoundError as exc:  # the image must COPY data.zip or set RECOVERREADY_DATA_ZIP
        pytest.skip(f"organisers' data not available: {exc}")
