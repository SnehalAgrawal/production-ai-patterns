"""Compare repeated runs: are their results.json files identical, byte for byte?

    python pressures/compare.py runs/<a> runs/<b> runs/<c>
"""

import hashlib
import sys
from pathlib import Path

digests = {}
for folder in sys.argv[1:]:
    digests[folder] = hashlib.sha256((Path(folder) / "results.json").read_bytes()).hexdigest()
    print(f"{digests[folder]}  {folder}/results.json")
same = len(set(digests.values())) == 1
print("identical" if same else "DIFFERENT")
sys.exit(0 if same else 1)
