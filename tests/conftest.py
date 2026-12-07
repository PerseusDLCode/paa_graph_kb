import os
import sys
from pathlib import Path

# Add project root to Python path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

# Also add the src directory
src_path = project_root / "src"
sys.path.insert(0, str(src_path))

# Print paths for debugging
print(f"Python path: {sys.path}")

# The AAT tables live in paa_vocabularies; the tests read a small fixture of them.
os.environ.setdefault("PAA_AAT_TABLES", str(project_root / "tests" / "fixtures" / "aat"))
