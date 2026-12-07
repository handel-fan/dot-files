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

    elif "focus-oldest-ghostty.py" in command:
        group = "APPLICATIONS & WORKSPACE"
        description = "Oldest Ghostty window"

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

def render_global():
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

    print(f"{cyan}  Z{reset}  ZenNotes TUI shortcuts")
    print(f"{dim}  Enter / Q: Close{reset}")


def render_zennotes():
    sections = {
        "NOTE MANAGEMENT": [
            ("Space d", "Today: daily note"),
            ("Ctrl + N / Space n", "New note"),
            ("Space l d", "Trash note"),
            ("Space l s", "Toggle favorite"),
            ("Space l r", "Rename note"),
            ("Space l m", "Move note"),
            ("Space l a", "Archive note"),
            ("Space q", "Quick capture"),
            ("Ctrl + S", "Save note"),
        ],
        "SEARCH & NAVIGATION": [
            ("Ctrl + P / Space f", "Find or create note"),
            ("Space s t", "Search vault text"),
            ("Space o", "Open buffers"),
            ("Ctrl + B", "Toggle sidebar"),
            ("Ctrl + W h/j/k/l", "Focus adjacent pane"),
            ("Ctrl + W v/s", "Split right / below"),
            ("gt / gT", "Next / previous tab"),
            ("Ctrl + O / Ctrl + I", "Note history"),
        ],
        "EDITOR & UTILITIES": [
            ("Space z e", "Editor"),
            ("Space z p", "Preview"),
            ("Space z s", "Split preview"),
            ("F2", "Context actions"),
            ("Ctrl + G", "Command palette"),
            ("?", "Current view shortcuts"),
            (":help", "Full manual"),
            (":qa", "Save and quit"),
        ],
    }

    print("\033[2J\033[H", end="")
    print()
    print(f"{bold}{cyan}  ZENNOTES TUI SHORTCUTS{reset}")
    print(f"{dim}  ────────────────────────────────────────────────{reset}")

    for group, entries in sections.items():
        print()
        print(f"  {bold}{group}{reset}")
        print()
        for key, description in entries:
            print(f"    {cyan}{key:<23}{reset} {description}")

    print()
    print(f"{dim}  B / Esc: Back   Q: Close{reset}")


def main():
    import termios
    import tty

    page = "zennotes" if "--zennotes" in sys.argv else "global"

    def render():
        if page == "zennotes":
            render_zennotes()
        else:
            render_global()
        sys.stdout.flush()

    render()

    if "--print-only" in sys.argv:
        return

    fd = sys.stdin.fileno()
    previous = termios.tcgetattr(fd)

    try:
        tty.setcbreak(fd)
        while True:
            key = sys.stdin.read(1)

            if key in ("q", "Q", "\r", "\n", ""):
                break

            if key.lower() == "z":
                page = "zennotes"
                render()
            elif key.lower() == "b" or key == "\033":
                page = "global"
                render()
    except KeyboardInterrupt:
        pass
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, previous)


if __name__ == "__main__":
    main()
