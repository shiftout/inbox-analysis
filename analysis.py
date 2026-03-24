"""Shared email analysis, filtering, and reporting utilities."""

import re
from collections import defaultdict
from datetime import date, datetime, timedelta

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

console = Console()

_SUBJECT_PREFIXES = re.compile(
    r"\s+(RE:|FW:|Fwd:|Re:|Fw:|\[|\bMAR\b|\bARC\b|\bINC\b|\bCHG\b|\bPRB\b|\bCR\b|Analysis\s*:|Meeting\b).+$",
    re.IGNORECASE,
)


def normalize_sender(name: str) -> str:
    """Strip subject bleed from sender names."""
    name = _SUBJECT_PREFIXES.sub("", name).strip()
    return "(unknown)" if name.lower() in ("meeting", "") else name


def resolve_date(time_str: str) -> date | None:
    """Convert provider time strings to actual dates.

    Handles:
    - ISO 8601: "2026-03-24T10:35:00Z" or "2026-03-24"
    - OWA: "10:35 PM", "Mon 10:35 PM", "3/17", "3/17/25"
    - Gmail: "Mon, Mar 24, 2026, 10:35 AM"
    - Relative: "Today", "Yesterday"
    - Day-name only: "Mon", "Tue", ...
    """
    today = date.today()
    t = (time_str or "").strip()
    if not t:
        return None

    # ISO 8601
    iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})", t)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError:
            return None

    # Relative
    if t.lower() == "today":
        return today
    if t.lower() == "yesterday":
        return today - timedelta(days=1)

    months = {
        "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
        "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    }

    # ProtonMail format: "Monday, 23 March 2026 at 23:02"
    pm = re.search(r"(\d{1,2})\s+(\w+)\s+(\d{4})\s+at\s+\d{1,2}:\d{2}", t)
    if pm:
        mon = months.get(pm.group(2).lower()[:3])
        if mon:
            try:
                return date(int(pm.group(3)), mon, int(pm.group(1)))
            except ValueError:
                pass

    # Gmail long format: "Mon, Mar 24, 2026, 10:35 AM"
    gmail = re.search(r"(\w{3,9})\s+(\d{1,2}),\s+(\d{4})", t)
    if gmail:
        mon = months.get(gmail.group(1).lower()[:3])
        if mon:
            try:
                return date(int(gmail.group(3)), mon, int(gmail.group(2)))
            except ValueError:
                pass

    # OWA time-only: "10:35 PM" → today
    if re.match(r"^\d{1,2}:\d{2}\s*[AP]M$", t, re.IGNORECASE):
        return today

    # OWA day+time: "Mon 10:35 PM"
    day_time = re.match(r"^(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+\d{1,2}:\d{2}\s*[AP]M$", t)
    if day_time:
        days = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}
        weekday = days[day_time.group(1)]
        delta = (today.weekday() - weekday) % 7 or 7
        return today - timedelta(days=delta)

    # OWA date: "3/17" or "3/17/25"
    m = re.match(r"^(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?$", t)
    if m:
        month, day = int(m.group(1)), int(m.group(2))
        year = today.year
        if m.group(3):
            y = int(m.group(3))
            year = 2000 + y if y < 100 else y
        try:
            return date(year, month, day)
        except ValueError:
            return None

    # Day name alone
    days = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}
    for abbr, weekday in days.items():
        if t.startswith(abbr):
            delta = (today.weekday() - weekday) % 7 or 7
            return today - timedelta(days=delta)

    return None


def filter_last_7_days(emails: list[dict]) -> list[dict]:
    cutoff = date.today() - timedelta(days=7)
    return [e for e in emails if (resolve_date(e.get("time", "")) or date.min) >= cutoff]


def filter_today(emails: list[dict]) -> list[dict]:
    today = date.today()
    return [e for e in emails if resolve_date(e.get("time", "")) == today]


def analyze(emails: list[dict]) -> dict:
    total = len(emails)
    unread = sum(1 for e in emails if e.get("isUnread"))
    attachments = sum(1 for e in emails if e.get("hasAttachments"))
    high_priority = [e for e in emails if e.get("isHighPriority")]
    meetings = [e for e in emails if e.get("isMeeting")]

    sender_counts: dict[str, int] = defaultdict(int)
    for e in emails:
        s = normalize_sender(e.get("sender", ""))
        if s and s != "(unknown)":
            sender_counts[s] += 1
    top_senders = sorted(sender_counts.items(), key=lambda x: x[1], reverse=True)[:10]

    return {
        "total": total,
        "unread": unread,
        "read": total - unread,
        "attachments": attachments,
        "high_priority": high_priority,
        "meetings": meetings,
        "top_senders": top_senders,
    }


def print_report(label: str, stats: dict) -> None:
    console.print()
    console.print(Panel(f"[bold]{label}[/bold]", title="[cyan]Account[/cyan]", border_style="cyan"))

    summary = Table(box=box.SIMPLE, show_header=False, padding=(0, 2))
    summary.add_column("", style="dim")
    summary.add_column("", style="bold")
    summary.add_row("Total received", str(stats["total"]))
    summary.add_row("Unread", f"[yellow]{stats['unread']}[/yellow]")
    summary.add_row("Read", str(stats["read"]))
    summary.add_row("With attachments", str(stats["attachments"]))
    summary.add_row("High priority / starred", str(len(stats["high_priority"])))
    summary.add_row("Meeting invites / updates", str(len(stats["meetings"])))
    console.print(summary)

    if stats["top_senders"]:
        t = Table(title="Top Senders", box=box.SIMPLE_HEAD, title_style="bold")
        t.add_column("#", style="dim", width=3)
        t.add_column("Sender")
        t.add_column("Count", justify="right", style="bold cyan")
        for i, (sender, count) in enumerate(stats["top_senders"], 1):
            t.add_row(str(i), sender, str(count))
        console.print(t)

    if stats["high_priority"]:
        console.print()
        console.print("  [bold red]High priority:[/bold red]")
        for e in stats["high_priority"][:5]:
            console.print(f"    [red]![/red] {e.get('subject', '')}  [dim]— {e.get('sender', '')}[/dim]")

    if stats["meetings"]:
        console.print()
        console.print("  [bold blue]Meetings:[/bold blue]")
        for e in stats["meetings"][:5]:
            console.print(f"    [blue]📅[/blue] {e.get('subject', '')}  [dim]— {e.get('sender', '')}[/dim]")
