"""
Device class, OS and browser from a User-Agent, without a parsing library.

Client hints win when the browser sends them (Chromium): Sec-CH-UA-Mobile ("?1" / "?0")
and Sec-CH-UA-Platform ('"Android"'). Chromium freezes the UA string's OS version, so
the hints are the more honest source; Safari and Firefox send none, so the UA decides.

Values are coarse on purpose: device_class mobile | tablet | desktop, os and browser a short
lowercase family name. Nothing here identifies a person.
"""
from __future__ import annotations

import re
from typing import Optional

_BOT_RE = re.compile(r"bot\b|crawler|spider|slurp|headless|lighthouse|pingdom|curl/|python-|wget", re.I)
_TABLET_RE = re.compile(r"iPad|Tablet|PlayBook|Silk/|Kindle|Nexus (7|9|10)\b|SM-[TX]\d", re.I)
_MOBILE_RE = re.compile(r"Mobi|iPhone|iPod|Windows Phone|BlackBerry|Opera Mini|IEMobile", re.I)

_PLATFORM_HINTS = {
    "android": "android",
    "ios": "ios",
    "windows": "windows",
    "macos": "macos",
    "mac os x": "macos",
    "linux": "linux",
    "chrome os": "chromeos",
    "chromeos": "chromeos",
}

# Order matters: in-app browsers and Chromium forks also say "Chrome" and "Safari".
_BROWSERS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("instagram", re.compile(r"Instagram", re.I)),
    ("facebook", re.compile(r"FBAN|FBAV|FB_IAB", re.I)),
    ("tiktok", re.compile(r"TikTok|musical_ly|BytedanceWebview", re.I)),
    ("snapchat", re.compile(r"Snapchat", re.I)),
    ("pinterest", re.compile(r"Pinterest", re.I)),
    ("edge", re.compile(r"Edg(e|A|iOS)?/")),
    ("opera", re.compile(r"OPR/|OPiOS/|Opera")),
    ("samsung", re.compile(r"SamsungBrowser/")),
    ("firefox", re.compile(r"Firefox/|FxiOS/")),
    ("chrome", re.compile(r"CriOS/|Chrome/|Chromium/")),
    ("safari", re.compile(r"Version/[\d.]+.*Safari/|Safari/")),
)


def _clean_hint(value: Optional[str]) -> str:
    return (value or "").strip().strip('"').strip().lower()


def parse_os(ua: str, ch_platform: Optional[str] = None) -> Optional[str]:
    hint = _clean_hint(ch_platform)
    if hint in _PLATFORM_HINTS:
        return _PLATFORM_HINTS[hint]
    if not ua:
        return None
    if re.search(r"iPhone|iPad|iPod", ua):
        return "ios"
    if "Android" in ua:
        return "android"
    if "Windows" in ua:
        return "windows"
    if "CrOS" in ua:
        return "chromeos"
    if "Macintosh" in ua or "Mac OS X" in ua:
        return "macos"
    if "Linux" in ua:
        return "linux"
    return None


def parse_browser(ua: str) -> Optional[str]:
    if not ua:
        return None
    for name, rx in _BROWSERS:
        if rx.search(ua):
            return name
    # iOS app web views say AppleWebKit and Mobile but not Safari.
    if "AppleWebKit" in ua:
        return "webview"
    return "other"


def parse_device_class(ua: str, ch_mobile: Optional[str] = None, os_name: Optional[str] = None) -> Optional[str]:
    hint = _clean_hint(ch_mobile)
    if hint == "?1":
        return "mobile"
    if ua and _TABLET_RE.search(ua):
        return "tablet"
    if hint == "?0":
        # Chromium on an Android tablet reports ?0; its UA has Android without "Mobile".
        if os_name == "android" or (ua and "Android" in ua):
            return "tablet"
        return "desktop"
    if not ua:
        return None
    if _MOBILE_RE.search(ua):
        return "mobile"
    if "Android" in ua:
        return "tablet"  # Android without "Mobile" is a tablet by Google's own convention
    return "desktop"


def parse_user_agent(
    ua: Optional[str],
    ch_mobile: Optional[str] = None,
    ch_platform: Optional[str] = None,
) -> dict[str, Optional[str]]:
    """{device_class, os, browser}; every value may be None. Bots get all None so they
    never count as a device."""
    ua = (ua or "")[:1024]
    if ua and _BOT_RE.search(ua):
        return {"device_class": None, "os": None, "browser": None}
    os_name = parse_os(ua, ch_platform)
    return {
        "device_class": parse_device_class(ua, ch_mobile, os_name),
        "os": os_name,
        "browser": parse_browser(ua),
    }


def parse_request_headers(headers) -> dict[str, Optional[str]]:
    """Same, from a Starlette headers mapping."""
    return parse_user_agent(
        headers.get("user-agent"),
        headers.get("sec-ch-ua-mobile"),
        headers.get("sec-ch-ua-platform"),
    )
