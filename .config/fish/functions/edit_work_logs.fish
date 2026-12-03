function edit_work_logs --description 'Open work log and fill missing days'
    set -l root /Users/handelmac/Dropbox/notes/work_logs
    mkdir -p "$root"; or return 1
    
    python3 -c '
from pathlib import Path
from datetime import date, timedelta
import re
import sys

root = Path(sys.argv[1])
today = date.today()

pattern = re.compile(
    r"^#{1,6} (\d{4}-\d{2}-\d{2})(?=[ \t(]|$)",
    re.MULTILINE
)

existing = set()

for path in root.glob("*.md"):
    text = path.read_text()
    for match in pattern.finditer(text):
        existing.add(date.fromisoformat(match.group(1)))

start = min(existing) if existing else today
day = start

while day <= today:
    if day not in existing:
        path = root / f"{day:%Y-%m}.md"

        if path.exists():
            text = path.read_text()
        else:
            text = f"# Work Log — {day:%B %Y}\n"

        entry = (
            f"## {day:%Y-%m-%d} ({day:%A})\n\n"
            "- Hours:\n"
            "- Notes:\n"
        )

        insertion = None

        for match in pattern.finditer(text):
            if date.fromisoformat(match.group(1)) > day:
                insertion = match.start()
                break

        if insertion is not None:
            text = (
                text[:insertion].rstrip("\n")
                + "\n\n"
                + entry
                + "\n"
                + text[insertion:]
            )
        else:
            text = text.rstrip("\n") + "\n\n" + entry + "\n"

        path.write_text(text)

    day += timedelta(days=1)
' "$root"
    or return 1
    
    set -l filename "$root/"(date +%Y-%m)".md"
    
    cd "$root"; or return 1
    nvim '+normal! G$k$' "$filename"
end
