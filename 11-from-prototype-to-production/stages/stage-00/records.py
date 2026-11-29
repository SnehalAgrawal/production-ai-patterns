"""One record per request: enough to find a request again, and to name what produced its reply.

It holds the request id, the time, the prompt version, the model, token counts and the outcome. It does not hold the
question, the reply, or what retrieval returned.
"""

import json


class Records:
    def __init__(self, path):
        self.path = path

    def write(self, record):
        with self.path.open("a") as f:
            f.write(json.dumps(record, sort_keys=True) + "\n")

    def get(self, request_id):
        if not self.path.exists():
            return None
        for line in self.path.read_text().splitlines():
            record = json.loads(line)
            if record["request_id"] == request_id:
                return record
        return None
