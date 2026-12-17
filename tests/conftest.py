import sys
from pathlib import Path

import pytest

# Add project root to Python path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

# Also add the src directory
src_path = project_root / "src"
sys.path.insert(0, str(src_path))

# Print paths for debugging
print(f"Python path: {sys.path}")


@pytest.fixture(autouse=True)
def aat_fixture_tables(monkeypatch: pytest.MonkeyPatch) -> None:
    """The AAT tables live in paa_vocabularies; unit tests read a small fixture of them, whatever
    PAA_AAT_TABLES says in the developer's shell."""
    monkeypatch.setenv("PAA_AAT_TABLES", str(project_root / "tests" / "fixtures" / "aat"))
