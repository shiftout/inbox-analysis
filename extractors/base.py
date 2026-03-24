from abc import ABC, abstractmethod

from .browsers.base import Browser


class EmailExtractor(ABC):
    """Base class for all email extractors.

    Each subclass must implement find_tabs() and scrape_tab(). The default
    extract() orchestrates them; subclasses may override for custom flow.

    Email dicts returned by scrape_tab() must contain at minimum:
        isUnread       bool
        isHighPriority bool
        hasAttachments bool
        isMeeting      bool
        sender         str
        subject        str
        time           str   — raw time/date string from the UI
        preview        str
    """

    name: str = "unknown"

    def __init__(self, browser: Browser) -> None:
        self.browser = browser

    @abstractmethod
    def find_tabs(self) -> list[dict]:
        """Return list of tab-info dicts for all open browser tabs of this provider."""

    @abstractmethod
    def scrape_tab(self, tab: dict, today_only: bool = False) -> list[dict]:
        """Scrape emails from a single tab and return a list of email dicts."""

    def extract(self, today_only: bool = False) -> list[tuple[dict, list[dict]]]:
        """Find all tabs and scrape each one.

        Returns list of (tab, emails) tuples so callers know which account each
        batch came from.
        """
        tabs = self.find_tabs()
        return [(tab, self.scrape_tab(tab, today_only)) for tab in tabs]
