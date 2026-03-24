"""Safari browser implementation via AppleScript."""

import os
import subprocess
import tempfile

from .base import Browser


class SafariBrowser(Browser):
    name = "safari"

    def is_running(self) -> bool:
        return subprocess.run(["pgrep", "-x", "Safari"], capture_output=True).returncode == 0

    def find_tabs(self, url_patterns: list[str]) -> list[dict]:
        conditions = " or ".join(f'u contains "{p}"' for p in url_patterns)
        script = f"""
tell application "Safari"
    set out to {{}}
    set wIdx to 0
    repeat with w in every window
        set wIdx to wIdx + 1
        set tIdx to 0
        repeat with t in every tab of w
            set tIdx to tIdx + 1
            set u to URL of t
            if {conditions} then
                set end of out to (wIdx as string) & "|" & (tIdx as string) & "|" & u & "|" & (name of t)
            end if
        end repeat
    end repeat
    return out
end tell
"""
        result = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
        if result.returncode != 0 or not result.stdout.strip():
            return []
        return _parse_tab_list(result.stdout.strip())

    def run_js(self, js: str, window: int, tab: int) -> str:
        tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".js", delete=False, encoding="utf-8")
        try:
            tmp.write(js)
            tmp.close()
            applescript = f"""
set jsFile to POSIX file "{tmp.name}"
set fh to open for access jsFile
set jsCode to read fh as «class utf8»
close access fh
tell application "Safari"
    return do JavaScript jsCode in tab {tab} of window {window}
end tell
"""
            proc = subprocess.run(["osascript"], input=applescript, capture_output=True, text=True)
            if proc.returncode != 0:
                raise RuntimeError(f"Safari JS error: {proc.stderr.strip()}")
            return proc.stdout.strip()
        finally:
            os.unlink(tmp.name)


def _parse_tab_list(raw: str) -> list[dict]:
    tabs = []
    for entry in raw.split(", "):
        parts = entry.split("|", 3)
        if len(parts) == 4:
            w, t, url, name = parts
            tabs.append({"window": int(w), "tab": int(t), "url": url, "name": name})
    return tabs
