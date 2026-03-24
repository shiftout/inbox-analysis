"""Abstract browser interface used by all extractors."""

from abc import ABC, abstractmethod


class Browser(ABC):
    """Abstraction over a desktop browser that can run JavaScript via AppleScript."""

    name: str = "unknown"

    @abstractmethod
    def is_running(self) -> bool:
        """Return True if this browser application is currently running."""

    @abstractmethod
    def find_tabs(self, url_patterns: list[str]) -> list[dict]:
        """Return tabs whose URLs contain any of the given patterns.

        Each dict contains: {window: int, tab: int, url: str, name: str}
        """

    @abstractmethod
    def run_js(self, js: str, window: int, tab: int) -> str:
        """Execute JavaScript in the specified tab and return the result string."""
