"""ProtonMail extractor — browser DOM scraper for mail.proton.me."""

import json
import time

from rich.console import Console

from .base import EmailExtractor
from .browsers.base import Browser

console = Console()

PM_DOMAINS = ["mail.proton.me", "beta.protonmail.com", "mail.protonmail.com"]

# ── DOM scraper scripts ─────────────────────────────────────────────────────────

_SCRAPER_JS = r"""
(function() {
    if (!window.location.hostname.includes('proton')) {
        return JSON.stringify({status: 'wrong_page'});
    }

    window.__pmSeen = new Set();  // reset on each fresh scrape
    var results = [];

    function extractItem(item) {
        // Unread: presence of .item-unread-dot element
        var isUnread = !!item.querySelector('.item-unread-dot');

        // Sender: first [data-testid="message-column:sender-address"] span
        var senderEl = item.querySelector('[data-testid="message-column:sender-address"]');
        var sender = senderEl ? senderEl.textContent.trim() : '';

        // Subject + date encoded in data-testid:
        // "message-item:SUBJECT | YYYY-MM-DD HH:MM:SS"
        var testid = item.getAttribute('data-testid') || '';
        var raw = testid.replace(/^message-item:/, '');
        var pipeIdx = raw.lastIndexOf(' | ');
        var subject = pipeIdx !== -1 ? raw.substring(0, pipeIdx).trim() : raw.trim();

        // Date: [data-testid="item-date-simple"] datetime attribute
        // Format: "Monday, 23 March 2026 at 23:02"
        var dateEl = item.querySelector('[data-testid="item-date-simple"]');
        var timeStr = dateEl ? (dateEl.getAttribute('datetime') || dateEl.textContent.trim()) : '';

        // Attachments
        var hasAttachments = !!item.querySelector(
            '[data-testid="item-attachments"], [data-testid*="attach"], [class*="attachment"]'
        );

        // Starred = high priority
        var isHighPriority = !!item.querySelector('[data-testid="item-star-true"]');

        return {
            isUnread: isUnread,
            isHighPriority: isHighPriority,
            hasAttachments: hasAttachments,
            isMeeting: false,
            sender: sender,
            subject: subject,
            time: timeStr,
            preview: ''
        };
    }

    function collectVisible() {
        document.querySelectorAll('[data-testid^="message-item:"]').forEach(function(item) {
            var key = item.getAttribute('data-testid') || '';
            if (!key || window.__pmSeen.has(key)) return;
            window.__pmSeen.add(key);
            results.push(extractItem(item));
        });
    }

    function findScrollContainer() {
        var container = null;
        var maxGap = 200;
        Array.from(document.querySelectorAll(
            '.items-column-list-inner, [data-testid="items-list-container"], [class*="list-container"]'
        )).forEach(function(el) {
            var gap = el.scrollHeight - el.clientHeight;
            if (gap > maxGap) { maxGap = gap; container = el; }
        });
        if (!container) {
            Array.from(document.querySelectorAll('*')).forEach(function(el) {
                var gap = el.scrollHeight - el.clientHeight;
                if (gap > maxGap + 100) { maxGap = gap; container = el; }
            });
        }
        return container;
    }

    var scrollContainer = findScrollContainer();
    if (scrollContainer) scrollContainer.scrollTop = 0;

    setTimeout(function(){}, 300);
    collectVisible();

    return JSON.stringify({
        status: 'ok',
        emails: results,
        hasScrollContainer: !!scrollContainer,
        totalVisible: results.length
    });
})()
"""

_SCROLL_JS = r"""
(function() {
    window.__pmSeen = window.__pmSeen || new Set();
    var results = [];

    function extractItem(item) {
        var isUnread = !!item.querySelector('.item-unread-dot');

        var senderEl = item.querySelector('[data-testid="message-column:sender-address"]');
        var sender = senderEl ? senderEl.textContent.trim() : '';

        var testid = item.getAttribute('data-testid') || '';
        var raw = testid.replace(/^message-item:/, '');
        var pipeIdx = raw.lastIndexOf(' | ');
        var subject = pipeIdx !== -1 ? raw.substring(0, pipeIdx).trim() : raw.trim();

        var dateEl = item.querySelector('[data-testid="item-date-simple"]');
        var timeStr = dateEl ? (dateEl.getAttribute('datetime') || dateEl.textContent.trim()) : '';

        return {
            isUnread: isUnread,
            isHighPriority: !!item.querySelector('[data-testid="item-star-true"]'),
            hasAttachments: !!item.querySelector(
                '[data-testid="item-attachments"], [data-testid*="attach"], [class*="attachment"]'
            ),
            isMeeting: false,
            sender: sender,
            subject: subject,
            time: timeStr,
            preview: ''
        };
    }

    document.querySelectorAll('[data-testid^="message-item:"]').forEach(function(item) {
        var key = item.getAttribute('data-testid') || '';
        if (!key || window.__pmSeen.has(key)) return;
        window.__pmSeen.add(key);
        results.push(extractItem(item));
    });

    var container = null;
    var maxGap = 200;
    Array.from(document.querySelectorAll(
        '.items-column-list-inner, [data-testid="items-list-container"], [class*="list-container"]'
    )).forEach(function(el) {
        var gap = el.scrollHeight - el.clientHeight;
        if (gap > maxGap) { maxGap = gap; container = el; }
    });
    if (!container) {
        Array.from(document.querySelectorAll('*')).forEach(function(el) {
            var gap = el.scrollHeight - el.clientHeight;
            if (gap > maxGap + 100) { maxGap = gap; container = el; }
        });
    }

    var atBottom = true;
    if (container) {
        var before = container.scrollTop;
        container.scrollTop += 1500;
        atBottom = container.scrollTop === before ||
                   container.scrollTop + container.clientHeight >= container.scrollHeight - 5;
    }

    var today = new Date().toISOString().substring(0, 10);
    var hasTodayEmails = results.some(function(e) {
        var t = (e.time || '').trim();
        return t.startsWith(today) || /^\d{1,2}:\d{2}/.test(t);
    });

    return JSON.stringify({
        newEmails: results,
        atBottom: atBottom,
        hasTodayEmails: hasTodayEmails,
        scrollHeight: container ? container.scrollHeight : 0
    });
})()
"""


class ProtonMailExtractor(EmailExtractor):
    name = "protonmail"

    def __init__(self, browser: Browser) -> None:
        super().__init__(browser)

    def find_tabs(self) -> list[dict]:
        tabs = self.browser.find_tabs(PM_DOMAINS)
        for tab in tabs:
            tab["label"] = "ProtonMail"
        return tabs

    def scrape_tab(self, tab: dict, today_only: bool = False) -> list[dict]:
        w, t, label = tab["window"], tab["tab"], tab.get("label", "ProtonMail")
        console.print(f"  [dim]Scraping {label}...[/dim]")

        raw = self.browser.run_js(_SCRAPER_JS, w, t)
        data = json.loads(raw)

        if data.get("status") == "wrong_page":
            console.print(f"  [yellow]Not a ProtonMail page, skipping.[/yellow]")
            return []

        emails = data.get("emails", [])
        console.print(f"  [dim]Initial batch: {len(emails)} emails[/dim]")

        if not data.get("hasScrollContainer"):
            return emails

        time.sleep(1.0)

        max_scrolls = 60
        at_bottom_streak = no_today_streak = 0
        prev_scroll_height = 0

        for i in range(max_scrolls):
            time.sleep(0.8)
            raw = self.browser.run_js(_SCROLL_JS, w, t)
            scroll_data = json.loads(raw)

            new_batch = scroll_data.get("newEmails", [])
            emails.extend(new_batch)
            cur_scroll_height = scroll_data.get("scrollHeight", 0)

            if new_batch:
                at_bottom_streak = 0
                console.print(f"  [dim]Scroll {i+1}: +{len(new_batch)} ({len(emails)} total)[/dim]")

            if today_only:
                if new_batch and not scroll_data.get("hasTodayEmails"):
                    no_today_streak += 1
                else:
                    no_today_streak = 0
                if no_today_streak >= 3:
                    console.print("  [dim]No more today emails, stopping.[/dim]")
                    break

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
