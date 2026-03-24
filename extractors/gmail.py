"""Gmail extractor — browser DOM scraper for mail.google.com."""

import json
import re
import time

from rich.console import Console

from .base import EmailExtractor
from .browsers.base import Browser

console = Console()

GMAIL_DOMAINS = ["mail.google.com"]

# ── DOM scraper scripts ─────────────────────────────────────────────────────────

_SCRAPER_JS = r"""
(function() {
    if (!window.location.hostname.includes('mail.google.com')) {
        return JSON.stringify({status: 'wrong_page'});
    }

    window.__gmailSeen = new Set();  // always reset on initial scrape
    var results = [];

    function extractRow(row) {
        // Read rows have class 'yO'; unread rows do not
        var isUnread = !row.classList.contains('yO');

        // Sender — span.yP carries the 'name' attribute (display name)
        var seen = new Set();
        var sender = Array.from(row.querySelectorAll('span.yP')).map(function(el) {
            var name = el.getAttribute('name') || el.textContent.trim();
            return name;
        }).filter(function(n) {
            if (!n || seen.has(n)) return false;
            seen.add(n);
            return true;
        }).join(', ');

        // Subject — .y6 .bog holds the subject; .y2 inside it is the preview snippet
        var bogEl = row.querySelector('.y6 .bog');
        var previewSpan = bogEl && bogEl.querySelector('.y2');
        var subject = bogEl ? bogEl.textContent.trim() : '';
        var preview = '';
        if (previewSpan) {
            preview = previewSpan.textContent.replace(/^[\s\u00a0-]+/, '').trim();
            subject = subject.replace(previewSpan.textContent, '').trim();
        }

        // Date — .xW span has a title="Sun, Mar 22, 2026, 3:21 PM" attribute
        var dateSpan = row.querySelector('.xW span[title]');
        var timeStr = dateSpan ? dateSpan.getAttribute('title') : '';
        if (!timeStr) {
            var fallback = row.querySelector('.xW span');
            timeStr = fallback ? fallback.textContent.trim() : '';
        }

        // Attachment indicator
        var hasAttachments = !!row.querySelector(
            '.bN .bzk, [aria-label*="Has attachment"], [data-tooltip*="Attachment"], .bzl'
        );

        // Important marker — div.pG aria-label="Important" (not "Not important")
        var impEl = row.querySelector('div.pG');
        var isHighPriority = impEl ? impEl.getAttribute('aria-label') === 'Important' : false;

        // Meeting / calendar invite
        var isMeeting = subject.toLowerCase().includes('invitation') ||
                        subject.toLowerCase().includes('invite') ||
                        !!row.querySelector('[data-tooltip*="Calendar"]');

        return {
            isUnread: isUnread,
            isHighPriority: isHighPriority,
            hasAttachments: hasAttachments,
            isMeeting: isMeeting,
            sender: sender,
            subject: subject,
            time: timeStr,
            preview: preview.substring(0, 200)
        };
    }

    function collectVisible() {
        document.querySelectorAll('tr.zA').forEach(function(row) {
            var key = row.getAttribute('id') ||
                      (row.getAttribute('class') || '') + (row.textContent || '').substring(0, 60);
            if (window.__gmailSeen.has(key)) return;
            window.__gmailSeen.add(key);
            results.push(extractRow(row));
        });
    }

    function findScrollContainer() {
        // Gmail's actual scrollable list container is .Tm.aeJ
        var container = document.querySelector('.Tm.aeJ');
        if (!container || container.scrollHeight <= container.clientHeight) {
            var maxGap = 100;
            Array.from(document.querySelectorAll('div')).forEach(function(el) {
                var ov = window.getComputedStyle(el).overflowY;
                if ((ov === 'auto' || ov === 'scroll') && el.scrollHeight > el.clientHeight) {
                    var gap = el.scrollHeight - el.clientHeight;
                    if (gap > maxGap) { maxGap = gap; container = el; }
                }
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
    window.__gmailSeen = window.__gmailSeen || new Set();
    var results = [];

    function extractRow(row) {
        var isUnread = !row.classList.contains('yO');

        var seen2 = new Set();
        var sender = Array.from(row.querySelectorAll('span.yP')).map(function(el) {
            var name = el.getAttribute('name') || el.textContent.trim();
            return name;
        }).filter(function(n) {
            if (!n || seen2.has(n)) return false;
            seen2.add(n);
            return true;
        }).join(', ');

        var bogEl = row.querySelector('.y6 .bog');
        var previewSpan = bogEl && bogEl.querySelector('.y2');
        var subject = bogEl ? bogEl.textContent.trim() : '';
        var preview = '';
        if (previewSpan) {
            preview = previewSpan.textContent.replace(/^[\s\u00a0-]+/, '').trim();
            subject = subject.replace(previewSpan.textContent, '').trim();
        }

        var dateSpan = row.querySelector('.xW span[title]');
        var timeStr = dateSpan ? dateSpan.getAttribute('title') : '';
        if (!timeStr) {
            var fb = row.querySelector('.xW span');
            timeStr = fb ? fb.textContent.trim() : '';
        }

        var impEl = row.querySelector('div.pG');
        return {
            isUnread: isUnread,
            isHighPriority: impEl ? impEl.getAttribute('aria-label') === 'Important' : false,
            hasAttachments: !!row.querySelector('.bN .bzk, [aria-label*="Has attachment"], .bzl'),
            isMeeting: subject.toLowerCase().includes('invitation') ||
                       subject.toLowerCase().includes('invite'),
            sender: sender,
            subject: subject,
            time: timeStr,
            preview: preview.substring(0, 200)
        };
    }

    document.querySelectorAll('tr.zA').forEach(function(row) {
        var key = row.getAttribute('id') ||
                  (row.getAttribute('class') || '') + (row.textContent || '').substring(0, 60);
        if (window.__gmailSeen.has(key)) return;
        window.__gmailSeen.add(key);
        results.push(extractRow(row));
    });

    // Scroll — use .Tm.aeJ or find largest scrollable div
    var container = document.querySelector('.Tm.aeJ');
    if (!container || container.scrollHeight <= container.clientHeight) {
        var maxGap2 = 100;
        Array.from(document.querySelectorAll('div')).forEach(function(el) {
            var ov = window.getComputedStyle(el).overflowY;
            if ((ov === 'auto' || ov === 'scroll') && el.scrollHeight > el.clientHeight) {
                var gap = el.scrollHeight - el.clientHeight;
                if (gap > maxGap2) { maxGap2 = gap; container = el; }
            }
        });
    }

    var atBottom = true;
    if (container) {
        var before = container.scrollTop;
        container.scrollTop += 1500;
        atBottom = container.scrollTop === before ||
                   container.scrollTop + container.clientHeight >= container.scrollHeight - 5;
    }

    // Click "Older" pagination button if at bottom
    var loadMoreBtn = document.querySelector('[aria-label*="Older"], .T-I-J3[gh="nm"]');
    if (loadMoreBtn && atBottom) loadMoreBtn.click();

    var today = new Date().toISOString().substring(0, 10);
    var hasTodayEmails = results.some(function(e) {
        var t = (e.time || '').trim();
        return /^\d{1,2}:\d{2}/.test(t) || t.includes(today);
    });

    return JSON.stringify({
        newEmails: results,
        atBottom: atBottom && !loadMoreBtn,
        hasTodayEmails: hasTodayEmails,
        scrollHeight: container ? container.scrollHeight : 0
    });
})()
"""


class GmailExtractor(EmailExtractor):
    name = "gmail"

    def __init__(self, browser: Browser) -> None:
        super().__init__(browser)

    def find_tabs(self) -> list[dict]:
        tabs = self.browser.find_tabs(GMAIL_DOMAINS)
        for tab in tabs:
            m = re.search(r"/u/(\d+)/", tab["url"])
            slot = m.group(1) if m else "0"
            tab["label"] = f"Gmail (slot {slot})"
        return tabs

    def scrape_tab(self, tab: dict, today_only: bool = False) -> list[dict]:
        w, t, label = tab["window"], tab["tab"], tab.get("label", "Gmail")
        console.print(f"  [dim]Scraping {label}...[/dim]")

        raw = self.browser.run_js(_SCRAPER_JS, w, t)
        data = json.loads(raw)

        if data.get("status") == "wrong_page":
            console.print(f"  [yellow]Not a Gmail page, skipping.[/yellow]")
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
