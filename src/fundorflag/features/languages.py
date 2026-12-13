"""Identify supported languages in the served ad catalog."""

import re

_SPANISH = re.compile(r"\b(?:crea|crear|enlace|pago|pagos|completa|prueba|tu|para|sin|clientes|modo|una|comerciantes)\b", re.I)


def copy_language(copy: str | None) -> str | None:
    """Identify scripts and clear English/Spanish copy in the supplied catalog."""
    if not copy:
        return None
    for language, pattern in (("te", r"[\u0c00-\u0c7f]"), ("mr", r"[\u0900-\u097f]")):
        if re.search(pattern, copy):
            # The localized Devanagari examples are Marathi when these markers are present.
            if language == "mr" and not re.search(r"आहात|मध्ये|करा|नाशिक|तुमच्या|निवडा|जवळ", copy):
                return None
            return language
    if len(set(_SPANISH.findall(copy.lower()))) >= 3:
        return "es"
    if re.search(r"\b(?:the|your|you|in|for|and|to|now|shop|find|check|get)\b", copy, re.I):
        return "en"
    return None
