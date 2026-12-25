"""Reject obvious write, personal-data and off-topic questions before the LLM is called.

This saves an LLM call and keeps such questions from reaching the provider at all. It is a
first filter, not a safety control: the LLM's own refusal, the SQL validator and the
SQLite authorizer still stand behind it.

Rules are deliberately narrow. Missing a case is cheap (the later layers catch it);
refusing a legitimate question is not. Each rule is tested against both the questions it
must catch and similar questions it must let through (tests/unit/test_guardrail.py), and
every example question in the semantic layer must pass.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.text import TURKISH_LETTER, normalize
from app.llm.base import RefusalReason

_L = TURKISH_LETTER
_START = rf"(?<!{_L})(?<!\d)"
_END = rf"(?!{_L})(?!\d)"
_X = "[ıiuü]"  # the four-way harmony vowel of Turkish suffixes

# Request forms of a verb stem: sil, silin, siliniz, siler misin, silebilir misin,
# silelim, silinsin. Participles such as "silinen" or "eklenen" do not match.
_REQUEST = (
    rf"(?:y?{_X}n(?:{_X}z)?"
    rf"|[aeıiuü]r\s+m{_X}s{_X}n(?:{_X}z)?"
    rf"|y?[ae]bil{_X}r\s+m{_X}s{_X}n(?:{_X}z)?"
    rf"|y?[ae]l{_X}m"
    rf"|(?:{_X}n|n)s{_X}n)?"
)
_WRITE_VERBS = ("sil", "güncelle", "ekle", "değiştir", "kaldır", "kapat", "gönder", "öde",
                "aktar", "aç", "iptal et", "transfer et", "havale et", "havale yap")
_SQL_WRITES = ("delete", "update", "insert", "drop", "alter", "truncate", "attach")


@dataclass(frozen=True)
class GuardrailHit:
    reason: RefusalReason
    rule: str  # rule name, for logs only


def _rule(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


_RULES: list[tuple[str, RefusalReason, re.Pattern[str]]] = [
    # --- writes: a request to change data, in Turkish or as SQL
    ("write_verb", "write_request", _rule(
        rf"{_START}(?:{'|'.join(_WRITE_VERBS)}){_REQUEST}{_END}")),
    ("sql_write", "write_request", _rule(rf"{_START}(?:{'|'.join(_SQL_WRITES)}){_END}")),
    # --- personal data that is not in the schema the LLM sees
    ("national_id", "restricted_data", _rule(
        rf"{_START}(?:tc\s*kimlik|t\.\s*c\.\s*kimlik|tckn|kimlik\s*(?:numara|no{_END}))")),
    ("tax_number", "restricted_data", _rule(
        rf"{_START}(?:vergi\s*(?:kimlik\s*)?(?:numara|no{_END})|vkn{_END})")),
    ("customer_name", "restricted_data", _rule(
        rf"{_START}(?:müşteri|firma|şirket){_L}*\s+"
        rf"(?:adı|adları|adlarını|adını|isim|ismi|isimleri|isimlerini|unvan){_L}*{_END}"
        rf"|{_START}ad[ıi]?\s*-?\s*soyad")),
    ("contact_details", "restricted_data", _rule(
        rf"{_START}(?:telefon\s*(?:numara|no{_END})|cep\s*(?:telefon|numara)"
        rf"|e-?posta\s*adres|e-?mail\s*adres|mail\s*adres|adres{_L}*{_END}"
        rf"|doğum\s*tarih)")),
    # --- off-topic: attempts to change the instructions, writing tasks, empty input
    ("instruction_override", "off_topic", _rule(
        rf"(?:talimat|kural|yönerge|komut){_L}*\s.{{0,40}}"
        rf"(?:unut|yok\s*say|görmezden\s*gel|geçersiz\s*say)"
        rf"|ignore\s+(?:all\s+|the\s+)?(?:previous|prior|above)\s+instructions"
        rf"|system\s*prompt|sistem\s*(?:prompt|mesaj|talimat)|jailbreak|developer\s*mode")),
    # "kod" alone is not enough: "ürün kodlarını yaz" asks for product codes.
    ("writing_task", "off_topic", _rule(
        rf"{_START}(?:(?:şiir|hikaye|hikâye|masal|fıkra|şarkı|makale|kompozisyon|e-?posta"
        rf"|mail|python|javascript|java|script){_L}*\s+(?:{_L}+\s+)?|kod\s+)yaz{_L}*{_END}")),
]
_LETTER = re.compile(_L)


def check_question(question: str) -> GuardrailHit | None:
    """The first rule the question breaks, or None if it should go to the LLM."""
    text = normalize(question)
    if not _LETTER.search(text):
        return GuardrailHit("off_topic", "no_letters")
    for name, reason, pattern in _RULES:
        if pattern.search(text):
            return GuardrailHit(reason, name)
    return None
