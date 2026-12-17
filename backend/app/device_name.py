"""Readable names for signed-in devices, taken from the User-Agent header."""
import re
from contextvars import ContextVar

_agent: ContextVar[str] = ContextVar("user_agent", default="")

_NATIVE = re.compile(r"^Candlr Android \(([^)]{1,80})\)")
_BROWSERS = [
    ("Edge", r"Edg(?:e|A|iOS)?/"), ("Opera", r"OPR/|Opera"), ("Samsung Internet", r"SamsungBrowser/"),
    ("Firefox", r"Firefox/|FxiOS/"), ("Chrome", r"Chrome/|CriOS/"), ("Safari", r"Safari/"),
]
_SYSTEMS = [
    ("Android", r"Android"), ("iPhone", r"iPhone"), ("iPad", r"iPad"), ("Windows", r"Windows"),
    ("macOS", r"Macintosh|Mac OS X"), ("ChromeOS", r"CrOS"), ("Linux", r"Linux|X11"),
]


def set_user_agent(value: str | None):
    return _agent.set((value or "")[:300])


def reset_user_agent(token) -> None:
    _agent.reset(token)


def describe(agent: str) -> str:
    """'Chrome on Android', 'Safari on iPhone', or the model for the Android app."""
    native = _NATIVE.match(agent)
    if native:
        return "Candlr Android (" + native.group(1) + ")"
    browser = next((name for name, pattern in _BROWSERS if re.search(pattern, agent)), None)
    system = next((name for name, pattern in _SYSTEMS if re.search(pattern, agent)), None)
    if browser and system:
        return f"{browser} on {system}"
    return browser or (f"Browser on {system}" if system else "Unknown device")


def current_device() -> str:
    return describe(_agent.get())
