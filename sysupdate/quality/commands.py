"""Command and procedure checks: catch steps that cannot work where the reader is.

The fact check skips code, so commands were never checked. These rules come from real mistakes:
- `DISM /Online` or plain `sfc /scannow` in a guide for a PC that can't start (WinRE needs
  `/Image:C:\\` and `/offbootdir`); DISM then fails with error 50.
- `/PackageName:KB5xxxxxx` (DISM needs the full package name from /Get-Packages).
- "Shift + Restart" at the boot logo (it is only in Windows menus and the sign-in screen).
- Recovery guides that never mention the BitLocker recovery key or Uninstall Updates.
- Malformed KB numbers (Microsoft KB numbers have 6 or 7 digits).
Each issue is a plain sentence; any issue keeps the article as a draft.
"""

import re

RECOVERY_TOPIC = re.compile(
    r"boot ?loop|won'?t (?:boot|start)|(?:doesn'?t|does not|fails? to|can'?t|cannot|not) (?:boot|start up)|"
    r"stuck (?:on|at|in) (?:the )?(?:logo|boot|restart|restarting|automatic repair|startup|spinning)|"
    r"\bwinre\b|recovery environment|automatic repair|startup repair|inaccessible.boot.device|"
    r"0xc0000001|0xc000000e|0xc0000098|blue screen (?:at|on) (?:startup|boot)|black screen after (?:update|boot)",
    re.I)
# Signs a section runs in the recovery environment. Plain "Troubleshoot" or "Advanced options" are
# not enough (Settings has an audio troubleshooter and Windows Update > Advanced options).
RECOVERY_SECTION = re.compile(
    r"\bwinre\b|recovery environment|troubleshoot\W{1,6}advanced options|"
    r"command prompt from (?:the )?(?:recovery|advanced|winre)|repair your computer|"
    r"boot(?:ed)? from (?:a |the )?(?:usb|installation|install)|installation media", re.I)
RUNNING_WINDOWS = re.compile(
    r"safe mode|if (?:you can|windows) (?:still )?(?:sign in|start|reach the desktop|boot)|"
    r"from the desktop|signed in to windows|once windows (?:starts|loads)", re.I)
UPDATE_TOPIC = re.compile(r"\bKB\d{6,7}\b|\bupdate\b", re.I)


def _sections(md: str):
    """Split Markdown into (heading, text) blocks on ## headings."""
    parts = re.split(r"(?m)^(?=##\s)", md)
    out = []
    for p in parts:
        m = re.match(r"##+\s+(.*)", p)
        out.append((m.group(1).strip() if m else "", p))
    return out


def check(md: str, topic: str = "") -> list:
    issues = []
    body = re.split(r"(?mi)^##\s+Sources\s*$", md)[0]
    recovery = bool(RECOVERY_TOPIC.search(topic))     # topic = article title + research topic

    for heading, text in _sections(body):
        in_recovery = RECOVERY_SECTION.search(text) and not RUNNING_WINDOWS.search(heading)
        if recovery and not RUNNING_WINDOWS.search(text):
            in_recovery = True
        if in_recovery and re.search(r"dism(?:\.exe)?\s+/online", text, re.I):
            issues.append(f"'{heading or 'opening'}': DISM /Online in a recovery/won't-boot context "
                          r"(WinRE needs DISM /Image:C:\ ...)")
        if in_recovery and re.search(r"sfc\s+/scannow(?![^\n`]*offbootdir)", text, re.I):
            issues.append(f"'{heading or 'opening'}': sfc /scannow without /offbootdir in a "
                          "recovery/won't-boot context")
        if (in_recovery or re.search(r"recovery environment|\bwinre\b", text, re.I)) and \
                re.search(r"(?:`|^)\s*(?:sc(?:\.exe)?\s+(?:stop|start|config|delete)|net\s+(?:stop|start))\b",
                          text, re.I | re.M):
            if not re.search(r"\bsafe mode\b", text, re.I) or re.search(r"safe mode or (?:the )?(?:windows )?recovery|"
                                                                       r"recovery environment|\bwinre\b", text, re.I):
                issues.append(f"'{heading or 'opening'}': sc/net service commands only work in a running "
                              "Windows (Safe Mode), not in WinRE")

    if re.search(r"/PackageName:\s*KB\d+", body, re.I):
        issues.append("DISM /PackageName uses a bare KB number; the full package name from "
                      "/Get-Packages is required")

    for sent in re.split(r"(?<=[.!?])\s+", body):
        if re.search(r"shift\s*\+\s*restart|hold(?:ing)? shift", sent, re.I) and \
                re.search(r"boot logo|logo screen|manufacturer logo|while (?:it'?s )?booting|during (?:boot|startup)|"
                          r"spinning dots", sent, re.I):
            issues.append("Shift + Restart is described at the boot logo; it only works from Windows "
                          "menus or the sign-in screen")
            break

    for kb in re.findall(r"\bKB\s?(\d+)\b", body, re.I):
        if len(kb) not in (6, 7):
            issues.append(f"malformed KB number KB{kb} (KB numbers have 6 or 7 digits)")

    if recovery:
        if not re.search(r"bitlocker", body, re.I):
            issues.append("recovery guide never mentions the BitLocker recovery key")
        if UPDATE_TOPIC.search(topic) and not re.search(r"uninstall (?:the )?(?:latest )?(?:quality |feature )?updates?",
                                                       body, re.I):
            issues.append("update-caused boot problem but the Uninstall Updates recovery option is missing")
    return list(dict.fromkeys(issues))
