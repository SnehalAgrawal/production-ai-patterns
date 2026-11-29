"""Checks after the model call.

- The output must be the JSON the prompt asked for.
- Every citation must be a section that retrieval returned.
- Every number in a help-center answer must appear in a cited section, and every number in a reply about billing
  records must appear in the records the model was shown. This checks where a value came from, not whether the
  answer is right: a reply that misreads a section can pass.
- A streamed reply is checked one sentence at a time, against every retrieved section, before the sentence is shown
  (citations only arrive at the end); the whole reply is then checked as above.
"""

import json
import re

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers(text):
    return {n.replace(",", "").rstrip(".") for n in NUMBER.findall(text)}


def parse_answer(content):
    try:
        data = json.loads(content)
    except ValueError:
        return None, "invalid_json"
    if not isinstance(data, dict) or not isinstance(data.get("answer"), str):
        return None, "invalid_schema"
    citations = data.get("citations", [])
    if not isinstance(citations, list) or not all(isinstance(c, str) for c in citations):
        return None, "invalid_schema"
    return {"answer": data["answer"], "citations": citations}, None


def check_answer(parsed, sections):
    problems = []
    retrieved = {s["id"]: s["text"] for s in sections}
    for citation in parsed["citations"]:
        if citation not in retrieved:
            problems.append("citation_not_retrieved")
    cited_text = " ".join(retrieved.get(c, "") for c in parsed["citations"])
    if numbers(parsed["answer"]) - numbers(cited_text):
        problems.append("unsupported_value")
    return problems


def parse_json(content, required):
    try:
        data = json.loads(content)
    except ValueError:
        return None, "invalid_json"
    if not isinstance(data, dict) or not all(k in data for k in required):
        return None, "invalid_schema"
    return data, None


def check_values(answer, sources_text):
    """Every number in a reply about the customer's records must appear in the records the model was shown."""
    return ["unsupported_value"] if numbers(answer) - numbers(sources_text) else []


def check_sentence(sentence, sections):
    """For a streamed reply, before citations arrive: every number in the sentence must appear in a retrieved section."""
    return ["unsupported_value"] if numbers(sentence) - numbers(" ".join(s["text"] for s in sections)) else []
