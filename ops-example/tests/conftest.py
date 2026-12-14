"""Put ops-example on the import path, as it is when its scripts run.

ops-example is a folder of scripts, not a package: verify.py imports extract.py by name.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
