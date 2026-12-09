import re

from .prompt import REFUSAL

CITATION = re.compile(r"\[(\d{1,2}(?:\s*[,;]\s*\d{1,2})*)\]")


def parse_citations(answer: str, num_sources: int) -> tuple[str, list[int], int]:
    """
    Normalise citation markers and drop ones that point at sources that don't exist
    (models sometimes invent [7] when there were 6 sources).

    Returns (cleaned answer, cited source numbers in order of first use, invalid count).
    """
    cited: list[int] = []
    invalid = 0

    def replace(m: re.Match[str]) -> str:
        nonlocal invalid
        keep = []
        for part in re.split(r"[,;]", m.group(1)):
            n = int(part.strip())
            if 1 <= n <= num_sources:
                keep.append(n)
                if n not in cited:
                    cited.append(n)
            else:
                invalid += 1
        return "".join(f"[{n}]" for n in keep)

    return CITATION.sub(replace, answer), cited, invalid


def is_refusal(answer: str) -> bool:
    return answer.strip().lower().startswith(REFUSAL.lower().rstrip("."))
