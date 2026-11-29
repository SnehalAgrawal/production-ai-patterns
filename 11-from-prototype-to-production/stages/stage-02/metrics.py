"""What the stage can measure about itself, from its own records. Revisit conditions in `adr/` may name only these.

Each metric is computed from the store over a window ending now.
"""

import json
from pathlib import Path

DAY = 86400.0
HERE = Path(__file__).resolve().parent

CATALOGUE = {
    "requests_over_60s": "requests in the last 30 days whose handler ran longer than 60 s (request records)",
    "repeated_question_share_7d": "share of chat requests in the last 7 days whose normalized question was asked "
                                  "before in that window (traces)",
    "hand_labelled_cases": "cases in the frozen evaluation set (eval_set.json)",
}


def compute(store):
    now = store.now()
    over = store.db.execute("SELECT COUNT(*) FROM requests WHERE at >= ? AND elapsed > 60",
                            (now - 30 * DAY,)).fetchone()[0]
    shas = [r[0] for r in store.db.execute("SELECT question_sha FROM traces WHERE at >= ? ORDER BY at",
                                           (now - 7 * DAY,)).fetchall()]
    seen, repeats = set(), 0
    for sha in shas:
        repeats += sha in seen
        seen.add(sha)
    labelled = len(json.loads((HERE / "eval_set.json").read_text())["cases"])
    return {"requests_over_60s": over,
            "repeated_question_share_7d": round(repeats / len(shas), 4) if shas else 0.0,
            "hand_labelled_cases": labelled}
