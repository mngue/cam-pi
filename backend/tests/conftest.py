import sys
from pathlib import Path

# Ensure backend/ modules (detection, state, settings, etc.) are importable
sys.path.insert(0, str(Path(__file__).parent.parent))
