from pathlib import Path

import pytest

from text_to_sql_agent.sample import create_sample_database


@pytest.fixture
def sample_path(tmp_path: Path) -> Path:
    path = tmp_path / "commerce ? report.sqlite"
    create_sample_database(path)
    return path
