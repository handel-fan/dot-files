from pathlib import Path
import re
import sys

config = Path.home() / ".config/skhd/skhdrc"

groups = {
    "APPLICATIONS & WORKSPACE": [],
    "DISPLAY & DESKTOPS": [],
    "UTILITIES": [],
    "OTHER SHORTCUTS": []
}

for line in config.read_text().splitlines():
    line = line.strip()
    if not line or line.startswith(("#", ".")) or ":" not in line:
        continue

    key, command = map(str.strip, line.split(":", 1))
    shortcut = key.replace(" - ", " + ").replace("0x32", "`").title()
    group = "OTHER SHORTCUTS"
    description = command

    if "focus-workspace.py" in command:
        group = "APPLICATIONS & WORKSPACE"
        for tab, name in [
            ("flowmo", "Flowmodoro"),
            ("zennotes", "ZenNotes"),
            ("scratch", "Scratch terminal")
        ]:
            if re.search(r"\b" + tab + r"\b", command):
                description = name
                break

    elif "open -a Discord" in command:
        group = "APPLICATIONS & WORKSPACE"
        description = "Discord"

    elif "open -a Music" in command:
        group = "APPLICATIONS & WORKSPACE"
        description = "Apple Music"

    elif "brightness=" in command:
        group = "DISPLAY & DESKTOPS"
        description = "Decrease brightness" if "brightness=-" in command else "Increase brightness"

    elif "window --space" in command:
        group = "DISPLAY & DESKTOPS"
        description = "Move window to desktop " + command.split()[-1]

    elif "space --focus" in command and "shortcuts run" not in command:
        group = "DISPLAY & DESKTOPS"
        description = "Switch to desktop " + command.split()[-1]

    elif "ephemeral_ghostty" in command:
        group = "UTILITIES"
        description = "Ephemeral Ghostty terminal"

    elif "show-shortcuts.py" in command:
        group = "UTILITIES"
        description = "Show global shortcuts"

    groups[group].append((shortcut, description))

bold = "\033[1m"
cyan = "\033[36m"
dim = "\033[2m"
reset = "\033[0m"

print("\033[2J\033[H", end="")
print()
print(f"{bold}{cyan}  GLOBAL MACOS SHORTCUTS{reset}")
print(f"{dim}  ────────────────────────────────────────────────{reset}")

for group, entries in groups.items():
    if not entries:
        continue
    print()
    print(f"  {bold}{group}{reset}")
    print()
    for shortcut, description in entries:
        print(f"    {cyan}{shortcut:<23}{reset} {description}")

print()
print(f"{dim}  Source: {config}{reset}")
print(f"{dim}  Press Enter to close.{reset}")

if "--print-only" not in sys.argv:
    input()
