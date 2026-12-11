"""Phone basics: how to get to the screen with all the little pictures, and how to find an app, for
each kind of phone. This is written by hand and checked, not guessed by a model each time, because
it is the step she needs most often and the one the models got wrong (e.g. "slide up from the
bottom" on a Samsung, which needs the button at the bottom middle).
"""

import re

# Apps she is likely to look for. A step that opens one of these can be turned into search steps.
APPS = ["Google Photos", "Play Store", "App Store", "WhatsApp", "Messages", "Gallery", "Settings", "Phone",
        "Camera", "Photos", "YouTube", "Contacts", "Chrome", "Internet", "Facebook", "Gmail", "Mail",
        "Clock", "Calendar", "FaceTime", "Safari", "Netflix", "Zoom", "Messenger", "Instagram", "Maps"]
_APP_RX = re.compile(r"\b(" + "|".join(re.escape(a) for a in APPS) + r")\b", re.I)
_OPEN_RX = re.compile(r"\b(open|start|launch|find|go to|get to|touch|tap|press|select)\b", re.I)

# iPhones that still have a round Home button under the screen.
_IPHONE_HOME_BUTTON = re.compile(r"\b(4s?|5s?|5c|6s?|7|8)( plus)?\b|\bse\b", re.I)
# Older Android phones where all the apps are behind a picture called "Apps".
_ANDROID_APPS_PICTURE = re.compile(r"\b(android ([4-8])(\.\d)?)\b|\bgalaxy (j[1-7]|s[3-7]|a[3-5]|grand|core)\b", re.I)


def app_in(step: str) -> str:
    """'Open the Messages app' -> 'Messages'. Empty if the step doesn't open a known app."""
    if not _OPEN_RX.search(step or ""):
        return ""
    m = _APP_RX.search(step)
    if not m:
        return ""
    return next(a for a in APPS if a.lower() == m.group(1).lower())


def _is_iphone(device: dict) -> bool:
    return "apple" in (device.get("brand") or "").lower() or "iphone" in (device.get("model") or "").lower()


def home_step(device: dict) -> str:
    """One action that gets her to the screen with all the little pictures."""
    if _is_iphone(device):
        if _IPHONE_HOME_BUTTON.search(device.get("model") or ""):
            return "Press the round button below the screen, at the bottom middle of your phone"
        return "Slide your finger up from the very bottom edge of the screen"
    # Samsung and other Android phones: the circle (or button) at the bottom middle.
    return "Press the circle at the bottom middle of your phone"


def find_app_steps(device: dict, app: str) -> list[str]:
    """Search steps, in the order a person would look, ending with opening the app.
    Each is one action."""
    steps = [
        home_step(device),
        f'Look on this screen for the picture with the word "{app}" under it',
        # Finger moves right to left; the pictures move over and the next page comes in.
        f'Slide your finger across the screen from right to left to see the next page, and look for "{app}"',
    ]
    if _is_iphone(device):
        steps.append(f'Keep sliding until the last page, where the pictures are in groups, and look for "{app}"')
    elif _ANDROID_APPS_PICTURE.search(f"{device.get('model', '')} {device.get('os', '')}"):
        steps.append(f'Touch the picture with the word "Apps" under it to see all of them, and look for "{app}"')
    else:
        steps.append(f'Slide your finger up from the middle of the screen to see all of them, and look for "{app}"')
    steps.append(f'Touch the picture with the word "{app}" under it')
    return steps


def guide_text(device: dict) -> str:
    """Short reference for the agents' prompts."""
    return (f"How to get to the screen with all the little pictures on her phone: {home_step(device)}. "
            "To find an app: look on that screen, then slide across to see more pictures"
            + (", then the last page where they are in groups." if _is_iphone(device) else
               ", then open the list of all of them."))


# ---------------------------------------------------------------- before anything: is the screen on?

SCREEN_CHECK = "First, look at your phone. Is the screen on, or is it dark?"
HOLD = "Press and hold the button on the right side of your phone until the screen lights up"
# Newer Samsungs have two buttons on the right: the long volume button on top and the short side
# button below it. The steps name the short one.
WAKE_SAMSUNG = "Press the short button on the right side, just below the long volume button, once so the screen lights up"
HOLD_SAMSUNG = "Press and hold the short button on the right side, just below the long volume button, until the screen lights up"
CODE = "Type the code you use to open your phone"


def _two_right_buttons(device: dict) -> bool:
    return _newer_samsung(device)


def wake_step(device: dict) -> str:
    if _two_right_buttons(device):
        return WAKE_SAMSUNG
    return "Press the button on the right side of your phone once, so the screen lights up"


def hold_step(device: dict) -> str:
    return HOLD_SAMSUNG if _two_right_buttons(device) else HOLD


def explain(step: str, device: dict) -> str:
    """Her answer to "which button?" / "where?" on one of the getting-started steps."""
    if is_wake(step) or is_hold(step):
        if _two_right_buttons(device):
            return ("There are two buttons on the right side of your phone. The long one on top is the volume. "
                    "Use the short one just below it.")
        if _is_iphone(device):
            return "It's the only button on the right side of your phone. The volume buttons are on the left."
        return "It's the button on the right side of your phone, about halfway down."
    if is_home(step):
        if _is_iphone(device):
            return "Put your finger right at the bottom edge of the screen and slide it up."
        return ("Look at the very bottom of the screen, in the middle. There is a small circle or a short line there. "
                "Press it once.")
    if is_unlock(step):
        return "Put your finger in the middle of the screen and slide it up toward the top."
    if step == CODE:
        return "It's the numbers or pattern you use every time you open your phone."
    return ""


def unlock_step(device: dict) -> str:
    if _is_iphone(device):
        if _IPHONE_HOME_BUTTON.search(device.get("model") or ""):
            return "Press the round button below the screen to open your phone"
        return "Slide your finger up from the very bottom edge of the screen to open your phone"
    return "Slide your finger up from the middle of the screen to open your phone"


# ---------------------------------------------------------------- ringtone volume

_ANDROID_VERSION = re.compile(r"android (\d+)", re.I)


def _newer_samsung(device: dict) -> bool:
    """Samsung on Android 9 or later: the side buttons change media volume, not the ringtone,
    unless she opens the full volume panel."""
    if "samsung" not in (device.get("brand") or "").lower():
        return False
    m = _ANDROID_VERSION.search(device.get("os") or "")
    if m:
        return int(m.group(1)) >= 9
    return bool(re.search(r"\b(s(2\d|1\d|9)|a\d\d|z ?(fold|flip)|note ?(9|1\d|20))\b", device.get("model") or "", re.I))


def ringtone_steps(device: dict) -> list[str]:
    """Turning the ringtone up with the side button. Empty if the plain volume button already does it."""
    if not _newer_samsung(device):
        return []
    return ["Press the top half of the long button on the right side of your phone once",
            "Right away, touch the three little dots on the bar that pops up, to see more volume bars",
            'Find the bar with the word "Ringtone" and slide it all the way up']


_FIXED = (SCREEN_CHECK, HOLD, CODE, WAKE_SAMSUNG, HOLD_SAMSUNG,
          "Press the button on the right side of your phone once, so the screen lights up",
          "Press the round button below the screen to open your phone",
          "Slide your finger up from the very bottom edge of the screen to open your phone",
          "Slide your finger up from the middle of the screen to open your phone",
          "Press the top half of the long button on the right side of your phone once",
          "Right away, touch the three little dots",
          'Find the bar with the word "Ringtone"',
          "Press the circle at the bottom middle of your phone",
          "Press the round button below the screen, at the bottom middle of your phone",
          "Slide your finger up from the very bottom edge of the screen",
          "Look on this screen for the picture with the word ",
          "Slide your finger across the screen from right to left to see the next page",
          "Keep sliding until the last page",
          'Touch the picture with the word "Apps" under it to see all of them',
          "Slide your finger up from the middle of the screen to see all of them",
          'Touch the picture with the word "')


def is_basic(step: str) -> bool:
    """A step from this guide: already plain, so it is shown as written."""
    return (step or "").startswith(_FIXED)


def is_home(step: str) -> bool:
    return (step or "") in ("Press the circle at the bottom middle of your phone",
                            "Press the round button below the screen, at the bottom middle of your phone",
                            "Slide your finger up from the very bottom edge of the screen")


def is_wake(step: str) -> bool:
    return (step or "").startswith("Press the button on the right side of your phone once") or step == WAKE_SAMSUNG


def is_hold(step: str) -> bool:
    return step in (HOLD, HOLD_SAMSUNG)


def is_unlock(step: str) -> bool:
    return (step or "").endswith("to open your phone")


def is_screen_step(step: str) -> bool:
    """The steps that get her phone on and open, before the real task."""
    return step in (SCREEN_CHECK, CODE) or is_hold(step) or is_wake(step) or is_unlock(step)
