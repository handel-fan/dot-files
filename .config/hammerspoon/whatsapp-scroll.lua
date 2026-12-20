local types = hs.eventtap.event.types
local keys = hs.keycodes.map

local function log(message)
    local f = io.open("/tmp/whatsapp-scroll-events.log", "a")
    if f then
        f:write(os.date("%H:%M:%S") .. " " .. message .. "
")
        f:close()
    end
end

log("=== CONFIGURATION LOADED ===")
log("Accessibility: " .. tostring(hs.accessibilityState(false)))
log("Secure input: " .. tostring(hs.eventtap.isSecureInputEnabled()))

if whatsappScrollTap then
    whatsappScrollTap:stop()
end

whatsappScrollTap = hs.eventtap.new(
    {types.keyDown, types.keyUp},
    function(event)
        local app = hs.application.frontmostApplication()
        local key = event:getKeyCode()

        if key ~= keys.pageup and key ~= keys.pagedown
            and key ~= keys.up and key ~= keys.down then
            return false
        end

        if not app then return false end

        if event:getType() == types.keyDown then
            log("App: " .. app:name()
                .. " | Key: " .. tostring(keys[key])
                .. " | Code: " .. tostring(key))
        end

        if app:name() ~= "WhatsApp" then return false end

        if key ~= keys.pageup and key ~= keys.pagedown then
            return false
        end

        local flags = event:getFlags()

        if flags.cmd or flags.ctrl or flags.alt or flags.shift then
            log("Skipped: modifier present")
            return false
        end

        if event:getType() == types.keyUp then
            return true
        end

        local window = app:focusedWindow()
        if not window then
            log("ERROR: No focused window")
            return false
        end

        local distance = math.floor(window:frame().h * 0.80)
        local delta = key == keys.pageup and distance or -distance

        local scroll = hs.eventtap.event.newScrollEvent(
            {0, delta}, {}, "pixel"
        )

        scroll:location(hs.mouse.absolutePosition())

        log("INTERCEPTED: " .. tostring(keys[key])
            .. " | Vertical scroll: " .. tostring(delta))

        return true, {scroll}
    end
)

whatsappScrollTap:start()
log("Event tap enabled: " .. tostring(whatsappScrollTap:isEnabled()))
