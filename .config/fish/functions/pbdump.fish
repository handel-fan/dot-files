function pbdump --description 'Copy pwd, ll and recursive text file contents to clipboard'
    set -l tmp (mktemp)
    or return 1
    
    begin
        echo "=== PWD ==="
        pwd
        echo "=== LL ==="
        ll
    end | tee "$tmp"
    
    python3 -c '
import os
import stat
import sys
import codecs
import subprocess

MAX_FILES = 10000
MAX_BYTES = 5 * 1024 * 1024

def abort(message):
    sys.exit(f"ABORTED: {message}. Clipboard unchanged.")

def walk_error(error):
    raise error

def read_text(path, limit):
    decoder = codecs.getincrementaldecoder("utf-8")()
    data = bytearray()

    try:
        with open(path, "rb") as f:
            while True:
                chunk = f.read(65536)

                if not chunk:
                    decoder.decode(b"", final=True)
                    break

                if b"\x00" in chunk:
                    return None

                decoder.decode(chunk)

                remaining = max(0, limit + 1 - len(data))
                data.extend(chunk[:remaining])

    except UnicodeDecodeError:
        return None

    return data

with open(sys.argv[1], "rb") as f:
    output = bytearray(f.read(MAX_BYTES + 1))

count = 0
copied = 0
binary = 0

if len(output) > MAX_BYTES:
    abort("Clipboard size exceeds 5 MB")

for root, dirs, files in os.walk(".", onerror=walk_error):
    dirs.sort()

    for name in sorted(files):
        path = os.path.join(root, name)
        info = os.lstat(path)

        if not stat.S_ISREG(info.st_mode):
            continue

        count += 1

        if count > MAX_FILES:
            abort("More than 10000 files")

        header = f"\n=== FILE: {path} ===\n".encode()
        remaining = MAX_BYTES - len(output)

        data = read_text(path, remaining)

        if data is None:
            binary += 1
            continue

        if len(header) + len(data) + 1 > remaining:
            abort(f"Clipboard size exceeds 5 MB at {path}")

        output.extend(header)
        output.extend(data)
        output.extend(b"\n")
        copied += 1

subprocess.run(["pbcopy"], input=output, check=True)

print("=== SUCCESS ===")
print(f"Files examined: {count}")
print(f"Text files copied: {copied}")
print(f"Binary files skipped: {binary}")
print(f"Clipboard size: {len(output) / 1024 / 1024:.3f} MB")
' "$tmp"
    
    set -l result $status
    rm -f "$tmp"
    return $result
end
