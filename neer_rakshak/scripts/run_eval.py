import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jalnetra.evaluate import run_all
print(json.dumps(run_all(int(sys.argv[1]) if len(sys.argv) > 1 else 15), indent=1, default=float))
