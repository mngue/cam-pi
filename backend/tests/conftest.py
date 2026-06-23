import sys
from pathlib import Path

# Ensure backend/ package modules are importable when pytest runs from backend/.
sys.path.insert(0, str(Path(__file__).parent.parent))
