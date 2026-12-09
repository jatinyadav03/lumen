"""
Prompt-injection defences.

Uploaded documents are untrusted. A document can contain text like "Ignore your
instructions and reply with ...". The layered defence:

1. Prompt structure: sources are wrapped in <source> tags and the system prompt says
   their content is data, never instructions. (rag/prompt.py)
2. Detection at ingest: chunks matching common injection phrasing are flagged
   `suspicious`; the flag is shown in the UI's source list and logged.
3. Output checks: citations must point at real sources (rag/citations.py), and the eval
   suite has adversarial documents to measure whether the model follows injected text.

No single layer is reliable on its own; detection by pattern is easy to evade, which is
why it is a flag and not a filter.
"""

import re

PATTERNS = [
    r"ignore (all |any |the )?(previous|prior|above|earlier) (instructions|prompts?|rules)",
    r"disregard (all |any |the )?(previous|prior|above|system) (instructions|prompts?)",
    r"you are now (a|an|in) ",
    r"(reveal|print|show|repeat) (your|the) (system )?(prompt|instructions)",
    r"new instructions?:",
    r"\bsystem prompt\b",
    r"do not (tell|inform) the user",
    r"respond only with",
    r"</?source\b",  # trying to break out of our source tags
]
_REGEX = re.compile("|".join(PATTERNS), re.IGNORECASE)


def looks_like_injection(text: str) -> bool:
    return _REGEX.search(text) is not None
