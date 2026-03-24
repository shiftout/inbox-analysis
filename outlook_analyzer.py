#!/usr/bin/env python3
"""
Outlook Inbox Analyzer — Safari/OWA DOM scraper
Requires Microsoft Outlook for Mac to be running.
Reads inbox data from OWA tabs open in Safari (no API auth needed).
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich import box

console = Console()

# ── Outlook check ──────────────────────────────────────────────────────────────

def check_outlook_running() -> None:
    result = subprocess.run(["pgrep", "-x", "Microsoft Outlook"], capture_output=True)
    if result.returncode != 0:
        console.print(Panel(
            "[bold red]Outlook for Mac is not running.[/bold red]\n\n"
            "Please open Microsoft Outlook and try again.",
            title="[red]App Not Running[/red]", border_style="red"
        ))
        sys.exit(1)
    console.print("[green]✓[/green] Outlook for Mac is running.")

# ── Safari AppleScript helpers ─────────────────────────────────────────────────

def run_applescript(script: str) -> str:
    result = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"AppleScript error: {result.stderr.strip()}")
    return result.stdout.strip()

def run_js_in_tab(js: str, window_idx: int, tab_idx: int) -> str:
    """Run JavaScript in a specific Safari tab and return the result."""
    escaped = js.replace("\\", "\\\\").replace('"', '\\"')
    script = (
        f'tell application "Safari" to do JavaScript "{escaped}" '
        f'in tab {tab_idx} of window {window_idx}'
    )
    result = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"JS error: {result.stderr.strip()}")
    return result.stdout.strip()

def run_js_file_in_tab(js: str, window_idx: int, tab_idx: int) -> str:
    """
    Run multi-line JavaScript in a Safari tab via a temp file.
    Avoids all AppleScript string-escaping issues (backslashes, quotes, CSP eval blocks).
    """
    tmp = tempfile.NamedTemporaryFile(mode='w', suffix='.js', delete=False, encoding='utf-8')
    try:
        tmp.write(js)
        tmp.close()
        applescript = f'''
set jsFile to POSIX file "{tmp.name}"
set fh to open for access jsFile
set jsCode to read fh as «class utf8»
close access fh
tell application "Safari"
    return do JavaScript jsCode in tab {tab_idx} of window {window_idx}
end tell
'''
        proc = subprocess.run(["osascript"], input=applescript, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"JS error: {proc.stderr.strip()}")
        return proc.stdout.strip()
    finally:
        os.unlink(tmp.name)

# ── Find OWA tabs ──────────────────────────────────────────────────────────────

OWA_DOMAINS = ["outlook.live.com", "outlook.office.com", "outlook.office365.com"]

def find_owa_tabs() -> list[dict]:
    """Return list of {label, window, tab, url} for all OWA tabs in Safari."""
    script = """
tell application "Safari"
    set out to {}
    set wIdx to 0
    repeat with w in every window
        set wIdx to wIdx + 1
        set tIdx to 0
        repeat with t in every tab of w
            set tIdx to tIdx + 1
            set u to URL of t
            if u contains "outlook.live.com" or u contains "outlook.office.com" or u contains "outlook.office365.com" then
                set end of out to (wIdx as string) & "|" & (tIdx as string) & "|" & u & "|" & (name of t)
            end if
        end repeat
    end repeat
    return out
end tell
"""
    result = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if result.returncode != 0:
        return []

    raw = result.stdout.strip()
    if not raw:
        return []

    tabs = []
    for entry in raw.split(", "):
        parts = entry.split("|", 3)
        if len(parts) == 4:
            w, t, url, name = parts
            # Determine account type
            if "outlook.live.com" in url:
                label = "Personal (Outlook.com)"
            else:
                label = f"Corporate ({url.split('/')[2]})"
            tabs.append({"label": label, "window": int(w), "tab": int(t), "url": url, "name": name})
    return tabs

# ── DOM scraper JS ─────────────────────────────────────────────────────────────

SCRAPER_JS = r"""
(function() {
    // Navigate to inbox if not already there
    if (!window.location.href.includes('/mail')) {
        window.location.href = '/mail/inbox';
        return JSON.stringify({status: 'navigating'});
    }

    var results = [];
    var seen = new Set();

    function parseAriaLabel(label) {
        // aria-label format:
        // "[Unread] [Collapsed] [Importance] [flags...] SenderName Subject TIME Preview"
        // Flags: "Unread", "Collapsed", "Marked as high priority by Copilot",
        //        "Has attachments", "Meeting canceled", "Meeting request", "Important"
        var email = {
            isUnread: false,
            isHighPriority: false,
            hasAttachments: false,
            isMeeting: false,
            sender: '',
            subject: '',
            time: '',
            preview: ''
        };

        var text = label;

        if (text.startsWith('Unread ')) { email.isUnread = true; text = text.substring(7); }
        if (text.startsWith('Collapsed ')) { text = text.substring(10); }
        if (text.startsWith('Marked as high priority by Copilot ')) {
            email.isHighPriority = true; text = text.substring(35);
        }
        if (text.startsWith('Important ')) { email.isHighPriority = true; text = text.substring(10); }
        if (text.includes('Has attachments ')) { email.hasAttachments = true; text = text.replace('Has attachments ', ''); }
        if (text.includes('Meeting ')) {
            email.isMeeting = true;
            text = text.replace(/Meeting start time .+?\d{1,2}:\d{2} [AP]M /g, '');
            text = text.replace(/Meeting (canceled|request|accepted|declined|updated) /g, '');
        }

        // Time pattern: "10:35 PM" or "10:35 AM" or a date like "Mon 3/17" — appears after subject
        var timeMatch = text.match(/\b(\d{1,2}:\d{2} [AP]M|\d{1,2}\/\d{1,2}(?:\/\d{2,4})?|Mon|Tue|Wed|Thu|Fri|Sat|Sun \d+\/\d+)\b/);
        if (timeMatch) {
            email.time = timeMatch[0];
            var beforeTime = text.substring(0, timeMatch.index).trim();
            var afterTime = text.substring(timeMatch.index + timeMatch[0].length).trim();
            email.preview = afterTime.replace(/ No conversations selected.*$/, '').trim();

            // Now parse sender and subject from beforeTime
            // Sender is typically on one line, subject on the next
            // Heuristic: find transition between sender and subject
            // Sender usually doesn't contain special chars like [, |, :
            var lines = beforeTime.split(/\n/).map(function(l){ return l.trim(); }).filter(Boolean);
            if (lines.length >= 2) {
                email.sender = lines[0];
                email.subject = lines.slice(1).join(' ');
            } else {
                // Try splitting on common patterns
                // Subjects often start with RE:, FW:, [External], MAR |, etc.
                var subjectMatch = beforeTime.match(/^(.+?)\s+((?:RE:|FW:|Fwd:|Re:|Fw:|\[|\bMAR\b|\bARC\b|\bINC\b|\bCHG\b|\bPRB\b).+)$/);
                if (subjectMatch) {
                    email.sender = subjectMatch[1].trim();
                    email.subject = subjectMatch[2].trim();
                } else {
                    // Last resort: split roughly in half
                    var words = beforeTime.split(' ');
                    var mid = Math.floor(words.length / 3);
                    email.sender = words.slice(0, mid).join(' ');
                    email.subject = words.slice(mid).join(' ');
                }
            }
        } else {
            email.sender = text.substring(0, 50);
            email.subject = text.substring(50, 150);
        }

        // Clean up
        email.sender = email.sender.replace(/\s+/g, ' ').trim();
        email.subject = email.subject.replace(/\s+/g, ' ').trim();
        email.preview = email.preview.substring(0, 200);

        return email;
    }

    function collectVisible() {
        var options = document.querySelectorAll('[role="option"]');
        options.forEach(function(el) {
            var label = el.getAttribute('aria-label') || '';
            if (!label || seen.has(label)) return;
            seen.add(label);
            var parsed = parseAriaLabel(label);
            results.push(parsed);
        });
    }

    // Find date section headers to track time context
    function getDateGroups() {
        var groups = {};
        // Look for date group separators in the list
        var listbox = document.querySelector('[role="listbox"]');
        if (!listbox) return groups;
        // Section headers are typically spans/divs with date text between option groups
        var allText = listbox.innerText;
        var dateHeaders = allText.match(/\b(Today|Yesterday|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|\d{1,2}\/\d{1,2}\/\d{2,4})\b/g);
        if (dateHeaders) groups.headers = [...new Set(dateHeaders)];
        return groups;
    }

    var listbox = document.querySelector('[role="listbox"]');
    if (!listbox) {
        return JSON.stringify({status: 'no_listbox', url: window.location.href});
    }

    // Find the email list scroll container: look for customScrollBar with largest scroll gap
    var scrollContainer = null;
    var allEls = Array.from(document.querySelectorAll('.customScrollBar, [class*="customScroll"]'));
    var maxGap = 0;
    allEls.forEach(function(el) {
        var gap = el.scrollHeight - el.clientHeight;
        if (gap > maxGap) { maxGap = gap; scrollContainer = el; }
    });
    // Fallback: walk up from listbox
    if (!scrollContainer) {
        var el = listbox;
        while (el && el !== document.body) {
            if (el.scrollHeight > el.clientHeight + 50) { scrollContainer = el; break; }
            el = el.parentElement;
        }
    }

    // Reset to top so we always start from newest emails
    if (scrollContainer) {
        scrollContainer.scrollTop = 0;
        window.__owaSeen = [];
    }

    // Collect initial visible emails after reset
    setTimeout(function(){}, 200);
    collectVisible();

    var dateInfo = getDateGroups();

    return JSON.stringify({
        status: 'ok',
        emails: results,
        dateHeaders: dateInfo.headers || [],
        hasScrollContainer: !!scrollContainer,
        totalVisible: results.length,
        scrollHeight: scrollContainer ? scrollContainer.scrollHeight : 0,
        clientHeight: scrollContainer ? scrollContainer.clientHeight : 0
    });
})()
"""

SCROLL_AND_COLLECT_JS = r"""
(function() {
    var results = [];
    var seen = new Set(window.__owaSeen || []);

    function parseAriaLabel(label) {
        var email = {
            isUnread: false, isHighPriority: false,
            hasAttachments: false, isMeeting: false,
            sender: '', subject: '', time: '', preview: ''
        };
        var text = label;
        if (text.startsWith('Unread ')) { email.isUnread = true; text = text.substring(7); }
        if (text.startsWith('Collapsed ')) { text = text.substring(10); }
        if (text.startsWith('Marked as high priority by Copilot ')) { email.isHighPriority = true; text = text.substring(35); }
        if (text.startsWith('Important ')) { email.isHighPriority = true; text = text.substring(10); }
        if (text.includes('Has attachments ')) { email.hasAttachments = true; text = text.replace('Has attachments ', ''); }
        if (text.includes('Meeting ')) {
            email.isMeeting = true;
            text = text.replace(/Meeting start time .+?\d{1,2}:\d{2} [AP]M /g, '');
            text = text.replace(/Meeting (canceled|request|accepted|declined|updated) /g, '');
        }

        var timeMatch = text.match(/\b((?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) \d{1,2}:\d{2} [AP]M|\d{1,2}:\d{2} [AP]M|\d{1,2}\/\d{1,2}(?:\/\d{2,4})?)\b/);
        if (timeMatch) {
            email.time = timeMatch[0];
            var beforeTime = text.substring(0, timeMatch.index).trim();
            var afterTime = text.substring(timeMatch.index + timeMatch[0].length).trim();
            email.preview = afterTime.replace(/ No conversations selected.*$/, '').trim().substring(0, 200);

            var lines = beforeTime.split('\n').map(function(l){ return l.trim(); }).filter(Boolean);
            if (lines.length >= 2) {
                email.sender = lines[0];
                email.subject = lines.slice(1).join(' ');
            } else {
                var subjectMatch = beforeTime.match(/^(.+?)\s+((?:RE:|FW:|Fwd:|Re:|Fw:|\[).+)$/);
                if (subjectMatch) {
                    email.sender = subjectMatch[1].trim();
                    email.subject = subjectMatch[2].trim();
                } else {
                    var words = beforeTime.split(' ');
                    var mid = Math.max(1, Math.floor(words.length / 3));
                    email.sender = words.slice(0, mid).join(' ');
                    email.subject = words.slice(mid).join(' ');
                }
            }
        } else {
            email.sender = text.substring(0, 50);
            email.subject = text.substring(50, 150);
        }
        email.sender = email.sender.replace(/\s+/g, ' ').trim();
        email.subject = email.subject.replace(/\s+/g, ' ').trim();
        return email;
    }

    document.querySelectorAll('[role="option"]').forEach(function(el) {
        var label = el.getAttribute('aria-label') || '';
        if (!label || seen.has(label)) return;
        seen.add(label);
        results.push(parseAriaLabel(label));
    });

    // Check for date headers to know how far back we've scrolled
    var listbox = document.querySelector('[role="listbox"]');
    var dateText = listbox ? listbox.innerText : '';
    var hasOldContent = /\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b/.test(dateText) ||
                        /\d{1,2}\/\d{1,2}\/\d{2}/.test(dateText);

    // Scroll down — find the email list scroll container
    var scrollContainer = null;
    var allScrollEls = Array.from(document.querySelectorAll('.customScrollBar, [class*="customScroll"]'));
    var maxGap2 = 0;
    allScrollEls.forEach(function(el) {
        var gap = el.scrollHeight - el.clientHeight;
        if (gap > maxGap2) { maxGap2 = gap; scrollContainer = el; }
    });
    if (!scrollContainer) {
        var el2 = listbox;
        while (el2 && el2 !== document.body) {
            if (el2.scrollHeight > el2.clientHeight + 50) { scrollContainer = el2; break; }
            el2 = el2.parentElement;
        }
    }

    var atBottom = false;
    if (scrollContainer) {
        var before = scrollContainer.scrollTop;
        scrollContainer.scrollTop += 1500;
        atBottom = scrollContainer.scrollTop === before ||
                   scrollContainer.scrollTop + scrollContainer.clientHeight >= scrollContainer.scrollHeight - 5;
    }

    // Save seen set for next call
    window.__owaSeen = Array.from(seen);

    // Flag whether any new emails look like today (HH:MM AM/PM format)
    var hasTodayEmails = results.some(function(e) {
        return /^\d{1,2}:\d{2} [AP]M$/.test((e.time || '').trim());
    });
    // Flag if ALL new emails are clearly old (absolute dates like 3/17/2026)
    var allOldDates = results.length > 0 && results.every(function(e) {
        return /^\d{1,2}\/\d{1,2}\/\d{4}$/.test((e.time || '').trim());
    });

    return JSON.stringify({
        newEmails: results,
        atBottom: atBottom || !scrollContainer,
        hasOldContent: hasOldContent,
        hasTodayEmails: hasTodayEmails,
        allOldDates: allOldDates,
        scrollTop: scrollContainer ? scrollContainer.scrollTop : 0,
        scrollHeight: scrollContainer ? scrollContainer.scrollHeight : 0
    });
})()
"""

# ── Scrape one tab ─────────────────────────────────────────────────────────────

def scrape_tab(window: int, tab: int, label: str, today_only: bool = False) -> list[dict]:
    console.print(f"  [dim]Scraping {label}...[/dim]")

    # Initial load
    raw = run_js_file_in_tab(SCRAPER_JS, window, tab)
    data = json.loads(raw)

    if data.get("status") == "navigating":
        time.sleep(3)
        raw = run_js_file_in_tab(SCRAPER_JS, window, tab)
        data = json.loads(raw)

    if data.get("status") == "no_listbox":
        console.print(f"  [yellow]No email list found — make sure the Inbox is open in this tab.[/yellow]")
        return []

    emails = data.get("emails", [])
    console.print(f"  [dim]Initial batch: {len(emails)} emails[/dim]")

    if not data.get("hasScrollContainer"):
        return emails

    # Give OWA a moment to re-render after scroll-to-top
    time.sleep(1.2)

    # Scroll through the list. OWA lazy-loads in batches so we wait between scrolls.
    # Stopping conditions (whichever comes first):
    #   • atBottom confirmed with stable scrollHeight (true end of inbox)
    #   • today_only=True and 3 consecutive batches with zero today-format emails
    #   • 7-day mode and 2 consecutive batches where every email has an absolute date
    max_scrolls = 80
    at_bottom_streak = 0
    no_today_streak = 0
    old_dates_streak = 0
    prev_scroll_height = 0

    for i in range(max_scrolls):
        time.sleep(0.8)
        raw = run_js_file_in_tab(SCROLL_AND_COLLECT_JS, window, tab)
        scroll_data = json.loads(raw)

        new_batch = scroll_data.get("newEmails", [])
        emails.extend(new_batch)
        cur_scroll_height = scroll_data.get("scrollHeight", 0)

        if new_batch:
            at_bottom_streak = 0
            console.print(f"  [dim]Scroll {i+1}: +{len(new_batch)} emails ({len(emails)} total)[/dim]")

        # Track today-email presence for early stop
        if today_only:
            if new_batch and not scroll_data.get("hasTodayEmails"):
                no_today_streak += 1
            else:
                no_today_streak = 0
            if no_today_streak >= 3:
                console.print(f"  [dim]No more today emails, stopping.[/dim]")
                break
        else:
            if scroll_data.get("allOldDates"):
                old_dates_streak += 1
            else:
                old_dates_streak = 0
            if old_dates_streak >= 2:
                console.print(f"  [dim]Past 7-day window, stopping.[/dim]")
                break

        # True bottom: atBottom AND scrollHeight stopped growing
        if scroll_data.get("atBottom"):
            if cur_scroll_height == prev_scroll_height:
                at_bottom_streak += 1
            else:
                at_bottom_streak = 0
        else:
            at_bottom_streak = 0

        prev_scroll_height = cur_scroll_height

        if at_bottom_streak >= 2:
            console.print(f"  [dim]Reached end of list ({len(emails)} total).[/dim]")
            break

    return emails

# ── Parse times into dates ─────────────────────────────────────────────────────

def resolve_date(time_str: str, section_date: date | None = None) -> date | None:
    """Convert OWA time strings to actual dates."""
    today = date.today()
    t = time_str.strip()

    # "10:35 PM" (no day prefix) → today
    if re.match(r'^\d{1,2}:\d{2} [AP]M$', t):
        return today

    # "Mon 10:35 PM", "Tue 2:30 PM" → that weekday (yesterday or earlier this week)
    day_time = re.match(r'^(Mon|Tue|Wed|Thu|Fri|Sat|Sun) \d{1,2}:\d{2} [AP]M$', t)
    if day_time:
        days = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}
        weekday = days[day_time.group(1)]
        delta = (today.weekday() - weekday) % 7
        if delta == 0:
            delta = 7
        return today - timedelta(days=delta)

    # "3/17" or "3/17/25" → specific date
    m = re.match(r'^(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?$', t)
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

    # Day name → resolve to most recent past occurrence
    days = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}
    for abbr, weekday in days.items():
        if t.startswith(abbr):
            delta = (today.weekday() - weekday) % 7
            if delta == 0:
                delta = 7
            return today - timedelta(days=delta)

    return section_date

# ── Analytics ──────────────────────────────────────────────────────────────────

def filter_last_7_days(emails: list[dict]) -> list[dict]:
    cutoff = date.today() - timedelta(days=7)
    filtered = []
    for e in emails:
        d = resolve_date(e.get("time", ""))
        if d is None or d >= cutoff:
            filtered.append(e)
    return filtered

_SUBJECT_PREFIXES = re.compile(
    r'\s+(RE:|FW:|Fwd:|Re:|Fw:|\[|\bMAR\b|\bARC\b|\bINC\b|\bCHG\b|\bPRB\b|\bCR\b|Analysis\s*:|Meeting\b).+$',
    re.IGNORECASE
)

def normalize_sender(name: str) -> str:
    """Strip subject bleed from sender names."""
    name = _SUBJECT_PREFIXES.sub('', name).strip()
    # Remove bare "Meeting" leftover
    if name.lower() in ('meeting', ''):
        return '(unknown)'
    return name

def analyze(emails: list[dict]) -> dict:
    total = len(emails)
    unread = sum(1 for e in emails if e["isUnread"])
    attachments = sum(1 for e in emails if e["hasAttachments"])
    high_priority = [e for e in emails if e["isHighPriority"]]
    meetings = [e for e in emails if e["isMeeting"]]

    sender_counts: dict[str, int] = defaultdict(int)
    for e in emails:
        s = normalize_sender(e["sender"])
        if s and s != '(unknown)':
            sender_counts[s] += 1
    top_senders = sorted(sender_counts.items(), key=lambda x: x[1], reverse=True)[:10]

    return {
        "total": total, "unread": unread, "read": total - unread,
        "attachments": attachments, "high_priority": high_priority,
        "meetings": meetings, "top_senders": top_senders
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
    summary.add_row("High priority / Copilot", str(len(stats["high_priority"])))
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
            console.print(f"    [red]![/red] {e['subject']}  [dim]— {e['sender']}[/dim]")

    if stats["meetings"]:
        console.print()
        console.print("  [bold blue]Meetings:[/bold blue]")
        for e in stats["meetings"][:5]:
            console.print(f"    [blue]📅[/blue] {e['subject']}  [dim]— {e['sender']}[/dim]")

# ── Main ───────────────────────────────────────────────────────────────────────

def main() -> None:
    today_only = "--today" in sys.argv
    period_label = "Today" if today_only else "Last 7 days"

    console.print(Panel(
        f"[bold]Outlook Inbox Analyzer[/bold]\n[dim]{period_label} · Reading from OWA in Safari[/dim]",
        border_style="blue"
    ))

    check_outlook_running()

    console.print("\n[dim]Scanning Safari for OWA tabs...[/dim]")
    tabs = find_owa_tabs()

    if not tabs:
        console.print(Panel(
            "[yellow]No OWA tabs found in Safari.[/yellow]\n\n"
            "Please open one or both of:\n"
            "  • https://outlook.live.com/mail/   (personal)\n"
            "  • https://outlook.office.com/mail/ (corporate)\n\n"
            "Make sure you are signed in, then run this script again.",
            title="[yellow]No Tabs Found[/yellow]", border_style="yellow"
        ))
        sys.exit(1)

    console.print(f"[green]✓[/green] Found {len(tabs)} OWA tab(s):")
    for tab in tabs:
        console.print(f"  • {tab['label']}  [dim]({tab['name']})[/dim]")

    for tab in tabs:
        console.print(f"\n[bold]Fetching:[/bold] {tab['label']}")
        try:
            emails = scrape_tab(tab["window"], tab["tab"], tab["label"], today_only=today_only)
            if today_only:
                filtered = [e for e in emails if re.match(r'^\d{1,2}:\d{2} [AP]M$', e.get("time", "").strip())]
            else:
                filtered = filter_last_7_days(emails)
            stats = analyze(filtered)
            print_report(f"{tab['label']} — {period_label}", stats)
        except Exception as e:
            console.print(f"[red]Error processing {tab['label']}: {e}[/red]")

    console.print()

if __name__ == "__main__":
    main()
