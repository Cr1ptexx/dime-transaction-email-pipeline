import sys
from pathlib import Path

# allow `import tests.pdf_factory` and `src/` imports without installing
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
