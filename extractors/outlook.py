"""Outlook Web Access (OWA) extractor — browser DOM scraper, no API auth needed."""

import json
import time

from rich.console import Console

from .base import EmailExtractor
from .browsers.base import Browser

console = Console()

OWA_DOMAINS = ["outlook.live.com", "outlook.office.com", "outlook.office365.com"]

# ── DOM scraper scripts ─────────────────────────────────────────────────────────

_SCRAPER_JS = r"""
(function() {
    if (!window.location.href.includes('/mail')) {
        window.location.href = '/mail/inbox';
        return JSON.stringify({status: 'navigating'});
    }

    var results = [];
    var seen = new Set();

    function parseAriaLabel(label) {
        var email = {
            isUnread: false, isHighPriority: false,
            hasAttachments: false, isMeeting: false,
            sender: '', subject: '', time: '', preview: ''
        };
        var text = label;

        if (text.startsWith('Unread ')) { email.isUnread = true; text = text.substring(7); }
        if (text.startsWith('Collapsed ')) { text = text.substring(10); }
        if (text.startsWith('Marked as high priority by Copilot ')) {
            email.isHighPriority = true; text = text.substring(35);
        }
        if (text.startsWith('Important ')) { email.isHighPriority = true; text = text.substring(10); }
        if (text.includes('Has attachments ')) {
            email.hasAttachments = true; text = text.replace('Has attachments ', '');
        }
        if (text.includes('Meeting ')) {
            email.isMeeting = true;
            text = text.replace(/Meeting start time .+?\d{1,2}:\d{2} [AP]M /g, '');
            text = text.replace(/Meeting (canceled|request|accepted|declined|updated) /g, '');
        }

        var timeMatch = text.match(/\b(\d{1,2}:\d{2} [AP]M|\d{1,2}\/\d{1,2}(?:\/\d{2,4})?|Mon|Tue|Wed|Thu|Fri|Sat|Sun \d+\/\d+)\b/);
        if (timeMatch) {
            email.time = timeMatch[0];
            var beforeTime = text.substring(0, timeMatch.index).trim();
            var afterTime = text.substring(timeMatch.index + timeMatch[0].length).trim();
            email.preview = afterTime.replace(/ No conversations selected.*$/, '').trim();

            var lines = beforeTime.split(/\n/).map(function(l){ return l.trim(); }).filter(Boolean);
            if (lines.length >= 2) {
                email.sender = lines[0];
                email.subject = lines.slice(1).join(' ');
            } else {
                var subjectMatch = beforeTime.match(/^(.+?)\s+((?:RE:|FW:|Fwd:|Re:|Fw:|\[|\bMAR\b|\bARC\b|\bINC\b|\bCHG\b|\bPRB\b).+)$/);
                if (subjectMatch) {
                    email.sender = subjectMatch[1].trim();
                    email.subject = subjectMatch[2].trim();
                } else {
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

        email.sender = email.sender.replace(/\s+/g, ' ').trim();
        email.subject = email.subject.replace(/\s+/g, ' ').trim();
        email.preview = email.preview.substring(0, 200);
        return email;
    }

    function collectVisible() {
        document.querySelectorAll('[role="option"]').forEach(function(el) {
            var label = el.getAttribute('aria-label') || '';
            if (!label || seen.has(label)) return;
            seen.add(label);
            results.push(parseAriaLabel(label));
        });
    }

    var listbox = document.querySelector('[role="listbox"]');
    if (!listbox) {
        return JSON.stringify({status: 'no_listbox', url: window.location.href});
    }

    var scrollContainer = null;
    var allEls = Array.from(document.querySelectorAll('.customScrollBar, [class*="customScroll"]'));
    var maxGap = 0;
    allEls.forEach(function(el) {
        var gap = el.scrollHeight - el.clientHeight;
        if (gap > maxGap) { maxGap = gap; scrollContainer = el; }
    });
    if (!scrollContainer) {
        var el = listbox;
        while (el && el !== document.body) {
            if (el.scrollHeight > el.clientHeight + 50) { scrollContainer = el; break; }
            el = el.parentElement;
        }
    }

    if (scrollContainer) {
        scrollContainer.scrollTop = 0;
        window.__owaSeen = [];
    }

    setTimeout(function(){}, 200);
    collectVisible();

    return JSON.stringify({
        status: 'ok',
        emails: results,
        hasScrollContainer: !!scrollContainer,
        totalVisible: results.length,
        scrollHeight: scrollContainer ? scrollContainer.scrollHeight : 0,
        clientHeight: scrollContainer ? scrollContainer.clientHeight : 0
    });
})()
"""

_SCROLL_JS = r"""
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

    var listbox = document.querySelector('[role="listbox"]');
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

    window.__owaSeen = Array.from(seen);

    var hasTodayEmails = results.some(function(e) {
        return /^\d{1,2}:\d{2} [AP]M$/.test((e.time || '').trim());
    });
    var allOldDates = results.length > 0 && results.every(function(e) {
        return /^\d{1,2}\/\d{1,2}\/\d{4}$/.test((e.time || '').trim());
    });

    return JSON.stringify({
        newEmails: results,
        atBottom: atBottom || !scrollContainer,
        hasTodayEmails: hasTodayEmails,
        allOldDates: allOldDates,
        scrollHeight: scrollContainer ? scrollContainer.scrollHeight : 0
    });
})()
"""


class OutlookExtractor(EmailExtractor):
    name = "outlook"

    def __init__(self, browser: Browser) -> None:
        super().__init__(browser)

    def find_tabs(self) -> list[dict]:
        tabs = self.browser.find_tabs(OWA_DOMAINS)
        for tab in tabs:
            url = tab["url"]
            if "outlook.live.com" in url:
                tab["label"] = "Outlook Personal"
            else:
                tab["label"] = f"Outlook Corporate ({url.split('/')[2]})"
        return tabs

    def scrape_tab(self, tab: dict, today_only: bool = False) -> list[dict]:
        w, t, label = tab["window"], tab["tab"], tab.get("label", tab["name"])
        console.print(f"  [dim]Scraping {label}...[/dim]")

        raw = self.browser.run_js(_SCRAPER_JS, w, t)
        data = json.loads(raw)

        if data.get("status") == "navigating":
            time.sleep(3)
            raw = self.browser.run_js(_SCRAPER_JS, w, t)
            data = json.loads(raw)

        if data.get("status") == "no_listbox":
            console.print(f"  [yellow]No email list found in {label} — make sure Inbox is open.[/yellow]")
            return []

        emails = data.get("emails", [])
        console.print(f"  [dim]Initial batch: {len(emails)} emails[/dim]")

        if not data.get("hasScrollContainer"):
            return emails

        time.sleep(1.2)

        max_scrolls = 80
        at_bottom_streak = no_today_streak = old_dates_streak = 0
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
            else:
                if scroll_data.get("allOldDates"):
                    old_dates_streak += 1
                else:
                    old_dates_streak = 0
                if old_dates_streak >= 2:
                    console.print("  [dim]Past 7-day window, stopping.[/dim]")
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
