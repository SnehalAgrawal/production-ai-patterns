"""Compare the results sections of several runs by SHA-256 (environment excluded).

    python compare.py runs/part-a-...-1/results.json runs/part-a-...-2/results.json ...
"""

import json
import sys

from common import canon, sha


def main():
    paths = sys.argv[1:]
    if len(paths) < 2:
        sys.exit("give two or more results.json files")
    digests = []
    for p in paths:
        doc = json.loads(open(p).read())
        h = sha(canon(doc["results"]))
        digests.append(h)
        print(f"{h}  held {doc.get('held')}/{doc.get('total')}  {p}")
    same = len(set(digests)) == 1
    print("identical results sections" if same else "RESULTS DIFFER")
    sys.exit(0 if same else 1)


if __name__ == "__main__":
    main()
