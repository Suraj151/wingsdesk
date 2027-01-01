"""What counts as an answer to an agent's question: shared by the host of a team channel and its members."""
import re


def card_answer(body):
    """-> (the answer to a question card, whether it was typed), or None for anything else."""
    if not isinstance(body, dict) or ("choice" in body) == ("other" in body):
        return None
    custom = "other" in body
    chosen = body["other" if custom else "choice"]
    if not isinstance(chosen, str) or not chosen.strip() or custom and len(chosen) > 2000 or re.search("[\ud800-\udfff]", chosen):
        return None
    return chosen.strip() if custom else chosen, custom
