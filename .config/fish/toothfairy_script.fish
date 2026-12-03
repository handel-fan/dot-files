#!/usr/bin/env fish
set device "Bose QC Ultra Headphones"
set switcher /opt/homebrew/bin/SwitchAudioSource

for i in (seq 40)
    $switcher -t output -s "$device" >/dev/null 2>&1
    if test ($switcher -t output -c) = "$device"
        exit 0
    end
    sleep 0.25
end
exit 1
