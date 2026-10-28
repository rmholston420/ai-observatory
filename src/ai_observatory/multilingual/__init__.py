"""Multilingual pipeline (Step 09):

- increment 1: language detection + assessment (detect.py, assess.py)
- increment 2: terminology glossary (glossary.py, spec §13.6) and
  deterministic protected-token handling (protect.py, spec §13.5)
"""

from ai_observatory.multilingual.assess import (
    DocumentAssessment,
    VersionNotFound,
    assess_document,
    effective_language,
    override_language,
)
from ai_observatory.multilingual.detect import (
    DETECTOR_NAME,
    DETECTOR_VERSION,
    SUPPORTED_TAGS,
    LanguageDetection,
    detect_language,
    is_code_like,
)
from ai_observatory.multilingual.glossary import (
    GlossarySnapshot,
    active_snapshot,
    upsert_glossary_entry,
)
from ai_observatory.multilingual.protect import (
    ProtectedText,
    protect,
    restore,
    validate_preservation,
)

__all__ = [
    "DETECTOR_NAME",
    "DETECTOR_VERSION",
    "SUPPORTED_TAGS",
    "DocumentAssessment",
    "GlossarySnapshot",
    "LanguageDetection",
    "ProtectedText",
    "VersionNotFound",
    "assess_document",
    "active_snapshot",
    "detect_language",
    "effective_language",
    "is_code_like",
    "override_language",
    "protect",
    "restore",
    "upsert_glossary_entry",
    "validate_preservation",
]
