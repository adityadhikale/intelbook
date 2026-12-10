import sys
from pathlib import Path

# Make `main` and `app` importable when pytest runs from apps/api.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
