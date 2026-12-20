
import sys
import json
import re
import subprocess
import shlex
from pathlib import Path

config = Path(__file__).with_name("pushover.json")

def notify(title, message):
    try:
        payload = json.loads(config.read_text())
        payload["title"] = title[:250]
        payload["message"] = message[:1024] or "(No output)"

        result = subprocess.run(
            [
                "/usr/bin/curl",
                "--silent",
                "--show-error",
                "--max-time", "20",
                "-H", "Content-Type: application/json",
                "--data-binary", "@-",
                "https://api.pushover.net/1/messages.json"
            ],
            input=json.dumps(payload),
            text=True,
            capture_output=True
        )

        if result.returncode:
            raise RuntimeError(result.stderr)

        response = json.loads(result.stdout)

        if response.get("status") != 1:
            raise RuntimeError(str(response))

        print("[Pushover] Notification accepted.", file=sys.stderr)
        return 0

    except Exception as error:
        print("[Pushover] ERROR:", error, file=sys.stderr)
        return 1

def stream(source):
    tail = bytearray()

    while True:
        chunk = source.read1(4096)
        if not chunk:
            break

        sys.stdout.buffer.write(chunk)
        sys.stdout.buffer.flush()

        tail.extend(chunk)
        if len(tail) > 8192:
            del tail[:-8192]

    text = tail.decode("utf-8", errors="replace")
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    return text.strip()[-750:] or "(No output)"

args = sys.argv[1:]

if args and args[0] == "--":
    command = args[1:]

    if not command:
        sys.exit("Missing command after --")

    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT
        )
        output = stream(process.stdout)
        code = process.wait()
    except OSError as error:
        code = 127
        output = str(error)

    title = "Command succeeded" if code == 0 else "Command failed"
    message = shlex.join(command)[:180]
    message += "\nExit code: " + str(code)
    message += "\n\n" + output

    sent = notify(title, message)
    sys.exit((128 - code if code < 0 else code) or sent)

elif args:
    sys.exit(notify("Terminal", " ".join(args)))

elif not sys.stdin.isatty():
    output = stream(sys.stdin.buffer)
    sys.exit(notify("Terminal pipeline finished", output))

else:
    print("Usage:")
    print("  command | phone_alert")
    print("  phone_alert -- command arguments")
    print("  phone_alert MESSAGE")

