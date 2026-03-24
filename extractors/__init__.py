from .outlook import OutlookExtractor
from .protonmail import ProtonMailExtractor
from .gmail import GmailExtractor

# Maps provider name → extractor class.
# Each class is instantiated with a Browser object at runtime.
REGISTRY: dict[str, type] = {
    "outlook": OutlookExtractor,
    "protonmail": ProtonMailExtractor,
    "gmail": GmailExtractor,
}

__all__ = ["OutlookExtractor", "ProtonMailExtractor", "GmailExtractor", "REGISTRY"]
