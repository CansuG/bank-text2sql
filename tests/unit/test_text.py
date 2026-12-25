from app.core.text import normalize


def test_normalize_keeps_turkish_letters_and_positions() -> None:
    text = "İSTANBUL'DA ISPARTA’DA"
    assert normalize(text) == "istanbul'da ısparta'da"
    assert len(normalize(text)) == len(text)
