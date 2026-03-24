from .safari import SafariBrowser
from .chrome import ChromeBrowser
from .base import Browser

__all__ = ["Browser", "SafariBrowser", "ChromeBrowser", "available_browsers"]


def available_browsers() -> list[Browser]:
    """Return instances of all browsers that are currently running on this machine."""
    return [b for cls in (SafariBrowser, ChromeBrowser) for b in [cls()] if b.is_running()]
