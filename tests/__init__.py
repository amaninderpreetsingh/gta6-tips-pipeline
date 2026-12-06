import sys
from pathlib import Path

# Tests import the top-level scripts (gta6_tips, tips_store, migrate_digests).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
