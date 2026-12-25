"""Turkish text helpers shared by the rule-based pipeline steps."""

TURKISH_LETTER = "[a-zçğıöşü]"  # one lowercase Turkish letter, for use in regex patterns


def normalize(text: str) -> str:
    """Lowercase with Turkish rules, keeping every character at its index.

    str.lower() turns 'İ' into two characters ('i' + combining dot) and 'I' into 'i';
    both are wrong for Turkish and the first would shift the match positions.
    """
    text = text.replace("İ", "i").replace("I", "ı").replace("’", "'").replace("‘", "'")
    return text.lower()
