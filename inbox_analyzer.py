#!/usr/bin/env python3
"""
Inbox Analyzer — multi-provider, multi-browser Safari/Chrome DOM scraper.
Supports: Outlook (personal + corporate), ProtonMail, Gmail
No API auth needed — reads from open browser tabs.

Usage:
    python3 inbox_analyzer.py                    # all providers, all browsers, last 7 days
    python3 inbox_analyzer.py --today            # today only
    python3 inbox_analyzer.py --outlook          # Outlook tabs only
    python3 inbox_analyzer.py --protonmail       # ProtonMail tabs only
    python3 inbox_analyzer.py --gmail            # Gmail tabs only
    python3 inbox_analyzer.py --safari           # Safari only
    python3 inbox_analyzer.py --chrome           # Chrome only
"""

import sys

from rich.console import Console
from rich.panel import Panel

from analysis import analyze, filter_last_7_days, filter_today, print_report
from extractors import REGISTRY
from extractors.browsers import SafariBrowser, ChromeBrowser, available_browsers

console = Console()

PROVIDER_FLAGS = {
    "--outlook": "outlook",
    "--protonmail": "protonmail",
    "--gmail": "gmail",
}

BROWSER_FLAGS = {
    "--safari": SafariBrowser,
    "--chrome": ChromeBrowser,
}


def main() -> None:
    args = set(sys.argv[1:])
    today_only = "--today" in args

    # Determine providers
    requested_providers = [v for flag, v in PROVIDER_FLAGS.items() if flag in args]
    providers = requested_providers if requested_providers else list(REGISTRY.keys())

    # Determine browsers
    requested_browsers = [cls() for flag, cls in BROWSER_FLAGS.items() if flag in args]
    browsers = requested_browsers if requested_browsers else available_browsers()

    period_label = "Today" if today_only else "Last 7 days"
    browser_names = ", ".join(b.name.capitalize() for b in browsers) or "none running"

    console.print(Panel(
        f"[bold]Inbox Analyzer[/bold]\n"
        f"[dim]{period_label} · Providers: {', '.join(providers)} · Browsers: {browser_names}[/dim]",
        border_style="blue",
    ))

    if not browsers:
        console.print(Panel(
            "[yellow]No supported browsers are running.[/yellow]\n\n"
            "Please open Safari or Google Chrome with at least one inbox tab.",
            title="[yellow]No Browsers Found[/yellow]",
            border_style="yellow",
        ))
        sys.exit(1)

    total_tabs_found = 0

    for browser in browsers:
        console.print(f"\n[bold white on blue] {browser.name.upper()} [/bold white on blue]")

        for provider_name in providers:
            extractor_cls = REGISTRY[provider_name]
            extractor = extractor_cls(browser)

            console.print(f"\n  [bold cyan]{provider_name.capitalize()}[/bold cyan] — scanning tabs...")
            try:
                tabs = extractor.find_tabs()
            except Exception as exc:
                console.print(f"  [red]Error finding tabs: {exc}[/red]")
                continue

            if not tabs:
                console.print(f"  [dim]No {provider_name} tabs found.[/dim]")
                continue

            total_tabs_found += len(tabs)
            for tab in tabs:
                console.print(f"  [green]✓[/green] {tab.get('label', tab['name'])}  [dim]({tab['name']})[/dim]")

            for tab in tabs:
                label = tab.get("label", tab["name"])
                console.print(f"\n  [bold]Fetching:[/bold] {label}")
                try:
                    emails = extractor.scrape_tab(tab, today_only=today_only)
                    filtered = filter_today(emails) if today_only else filter_last_7_days(emails)
                    stats = analyze(filtered)
                    print_report(f"{browser.name.capitalize()} · {label} — {period_label}", stats)
                except Exception as exc:
                    console.print(f"  [red]Error scraping {label}: {exc}[/red]")

    if total_tabs_found == 0:
        console.print(Panel(
            "[yellow]No inbox tabs found in any running browser.[/yellow]\n\n"
            "Open one or more of:\n"
            "  • https://outlook.live.com/mail/      (Outlook personal)\n"
            "  • https://outlook.office.com/mail/    (Outlook corporate)\n"
            "  • https://mail.proton.me/             (ProtonMail)\n"
            "  • https://mail.google.com/            (Gmail)\n\n"
            "Make sure you are signed in, then run this script again.",
            title="[yellow]No Tabs Found[/yellow]",
            border_style="yellow",
        ))
        sys.exit(1)

    console.print()


if __name__ == "__main__":
    main()
