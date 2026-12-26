-- Adamantium 80 x 25. Loaded by /boot/lua/local.lua after config.load().
-- Only the drawing and countdown functions change. FreeBSD handles all actions.
local core = require("core")
local function env(k) return loader.getenv(k) end
-- The new name takes precedence, including an explicit enable over a
-- disabled legacy setting. Keep existing loader.conf files usable.
local function setting(k)
    local value = env("adamantium_" .. k)
    if value == nil then value = env("adamanium_" .. k) end
    return value
end
local function off(k)
    local s = (setting(k) or ""):lower()
    return s == "no" or s == "0" or s == "off"
end
if off("theme") or core.isMenuSkipped() or core.loaderTooOld() then return end
local menu = require("menu")
local drawer = require("drawer")
local screen = require("screen")
local config = require("config")
local color = require("color")
local draw_default, timer_default = drawer.drawscreen, menu.autoboot
if drawer.adamantium or drawer.adamanium or not (draw_default and timer_default and menu.welcome
    and menu.welcome.all_entries and cli_execute_unparsed) then return end

local banner = {
    "  ###   ######    ###   ##   ##   ###   ##   ## ####### ## ##   ## ##   ##",
    " ## ##  ##   ##  ## ##  ### ###  ## ##  ###  ##   ###   ## ##   ## ### ###",
    "##   ## ##   ## ##   ## ####### ##   ## #### ##   ###   ## ##   ## #######",
    "####### ##   ## ####### ## # ## ####### ## ####   ###   ## ##   ## ## # ##",
    "##   ## ##   ## ##   ## ##   ## ##   ## ##  ###   ###   ## ##   ## ##   ##",
    "##   ## ######  ##   ## ##   ## ##   ## ##   ##   ###   ##  #####  ##   ##",
}
local emblem = {
    "              ______",
    "             /######\\",
    "            /########\\",
    "           /####/\\####\\",
    "          /####/  \\####\\",
    "         /####/    \\####\\",
    "        /####/      \\####\\",
    "       /####/ ====== \\####\\",
    "      /####/ ======== \\####\\",
    "     /####/ ========== \\####\\",
    "    /####/              \\####\\",
    "   /####/ ============== \\####\\",
    "  /####/ ================ \\####\\",
    " /####/ ================== \\####\\",
}

-- FreeBSD's teken recognises indexed SGR. RGB is opt-in for external terminals.
local esc = "\027["
local function palette()
    local mode = (setting("palette") or "auto"):lower()
    if not color.isEnabled() or mode == "mono" then return "", "", "", "", "", "" end
    if mode == "auto" then
        mode = core.isFramebufferConsole() and "256" or "16"
    end
    local function fg(code) return esc .. code .. "m" end
    if mode == "rgb" then
        return fg("38;2;247;249;252"), fg("38;2;255;79;16"), fg("38;2;198;207;217"),
            fg("38;2;127;144;163"), fg("38;2;153;170;191"), fg("48;2;9;13;18")
    elseif mode == "256" then
        return fg("38;5;231"), fg("38;5;202"), fg("38;5;252"),
            fg("38;5;245"), fg("38;5;248"), fg("48;5;232")
    end
    return fg("1;37"), fg("1;31"), fg("0;37"), fg("0;37"), fg("0;37"), ""
end

local reset = esc .. "0m"
local function plain(s) return (s:gsub("\027%[[0-9;]*m", "")) end
local function start()
    local w = tonumber(env("COLUMNS")) or 80
    local h = tonumber(env("LINES")) or 25
    if w < 80 or h < 25 or w > 1024 or h > 512 then return end
    if core.isSerialConsole() or not core.isFramebufferConsole() then w, h = 80, 25 end
    local xoff, yoff = (w - 80) // 2, (h - 25) // 2
    local function at(x, y, text)
        screen.setcursor(xoff + x, yoff + y)
        printc(text)
    end
    return at
end

-- Only the uninterrupted, graphical countdown gets the compact view.
-- The regular menu remains the authority for aliases and recovery actions.
local offered, graphical = false, false
local function intro()
    local width, height = tonumber(env("screen.width")), tonumber(env("screen.height"))
    local cols, rows = tonumber(env("COLUMNS")), tonumber(env("LINES"))
    local delay = (env("autoboot_delay") or "10"):lower()
    if offered or not (gfx and gfx.fb_putimage and width and height and cols and rows)
        or not core.isFramebufferConsole() or core.isSerialConsole()
        or width < 640 or height < 480 or rows < 25 or cols < 80
        or not color.isEnabled() or (setting("palette") or ""):lower() == "mono"
        or (env("loader_gfx") or ""):lower() == "no" or off("intro")
        or (env("loader_autoboot_show") or "yes"):lower() ~= "yes"
        or delay == "no" or (tonumber(delay) or 10) <= 0
        or env("boot_single") or env("boot_verbose") or env("menu_timeout_command") then
        return
    end
    offered = true
    local art = "/boot/images/adamantium.png"
    local h = 240
    if height >= 1440 and width >= 1200 then
        art = "/boot/images/adamantium-hidpi.png"
        h = 480
    end
    if h > height // 3 then h = height // 3 end
    local w = h * 8 // 5
    local x, y = (width - w) // 2, (height - h) // 2
    printc(reset .. esc .. "?25l")
    screen.clear()
    if not gfx.fb_putimage(art, x, y, x+w, y+h, 0) then
        printc(esc .. "?25h")
        return
    end
    -- Reading the PNG can leave the disk activity spinner at the origin.
    screen.setcursor(1, 1)
    printc("  ")
    local function center(row, s)
        screen.setcursor((cols - #plain(s)) // 2 + 1, row)
        printc(s .. reset)
    end
    local warm, bright, soft = esc.."38;5;215m", esc.."38;5;255m", esc.."38;5;250m"
    local action = env("loader_brand") == "install" and "Installer" or "Start"
    center(rows - 2, bright.."Enter  "..soft..action.."       "..bright.."Space  "..soft.."Options")
    graphical = art
    return function(left)
        if left == nil then
            printc(esc .. "?25h")
            graphical = false
            menu.draw(menu.welcome)
            return
        end
        local units = left == 1 and " second " or " seconds"
        center(rows * 72 // 100, soft.."  Autoboot in "..warm..left..soft..units.."  ")
        screen.defcursor()
    end
end

-- Use native labels, visibility predicates and aliases. Normalise the kernel
-- heading used by 15.x into the same row as the selection used by 14.x.
local function render(def)
    local main = def == menu.welcome
    if not main and def ~= menu.boot_options and def ~= menu.boot_environments then return end
    if off("theme") or (env("loader_menu") or ""):lower() == "none"
        or core.loaderTooOld() then return end
    local at = start()
    if not at then return end
    if main and (env("loader_menu_timeout_x") or env("loader_menu_timeout_y")) then return end
    local white, hot, text, edge, dim, bg = palette()
    local normal = white ~= "" and reset or ""
    local a = menu.welcome.all_entries
    local entries = def.entries
    if type(entries) == "function" then entries = entries() end
    local list, aliases = {}, {}
    local function highlight(s, ink)
        return (s:gsub("\027%[1m", hot):gsub("\027%[22m", ink))
    end
    local function label(e, ink)
        if e == a.kernel_options then
            local kernels = e.items
            if type(kernels) == "function" then kernels = kernels() end
            local i = config.getCarouselIndex(e.carousel_id)
            if #kernels < i then i = 1 end
            local suffix = ""
            if kernels[i] then
                suffix = white .. kernels[i] .. text .. " (" .. i .. " of " .. #kernels .. ")"
            end
            return hot .. "K" .. text .. "ernel: " .. suffix
        end
        if e == a.console then
            return hot .. "C" .. text .. "ons: " .. white .. core.getConsoleName()
        end
        local s = e.name
        if e.entry_type == core.MENU_CAROUSEL_ENTRY then
            local items = e.items
            if type(items) == "function" then items = items() end
            local i = config.getCarouselIndex(e.carousel_id)
            if #items < i then i = 1 end
            s = e.name(i, items[i], items)
        elseif type(s) == "function" then s = s() end
        if not s then return "" end
        if main then
            s = s:gsub("Multi user", "Multi User"):gsub("ingle user", "ingle User")
        end
        return highlight(s, ink)
    end
    local n, y = 0, 11
    for _,e in ipairs(entries) do
        if not e.visible or e.visible() then
            local sep = e.entry_type == core.MENU_SEPARATOR
            if sep and main then
                -- Preserve every unexpected message, especially upgrade warnings.
                if e.name and e.name ~= "Kernel:" and e.name ~= "Options:" then return end
            else
                local ink = main and n == 0 and white or text
                local s = label(e, ink)
                if not sep then
                    n = n + 1
                    if main and e == a.kernel_options then
                        y = y + 1
                        list[#list + 1] = { y, white .. "Options:" }
                        y = y + 1
                    end
                    aliases[tostring(n)] = e
                    for _,key in ipairs(e.alias or {}) do
                        if aliases[key] then return end
                        aliases[key] = e
                    end
                    s = hot .. n .. ". " .. ink .. s
                else s = white .. s end
                local clean = plain(s)
                if y > 21 or n > 9 or #clean > 33 or clean:find("[%c]") then return end
                list[#list + 1] = {y, s}
                y = y + 1
            end
        end
    end
    if n == 0 then return end
    if main then
        local splash = intro()
        if splash then return aliases, splash end
    end
    local unicode = core.hasUnicode() and not core.isSerialConsole()
    local style = (setting("frame") or "auto"):lower()
    if style ~= "auto" then unicode = style == "unicode" end
    local tl, tr, bl, br, h, v = "+", "+", "+", "+", "-", "|"
    if unicode then tl, tr, bl, br, h, v = "┌","┐","└","┘","─","│" end
    if bg ~= "" then printc(bg) screen.clear() end
    for i,s in ipairs(banner) do at(4,i+1,white .. s) end
    at(4,9,edge .. tl .. h:rep(6) .. white .. " Welcome to Adamantium " ..
        edge .. h:rep(6) .. tr)
    for row=10,21 do at(4,row,v) at(40,row,v) end
    at(4,22,bl .. h:rep(35) .. br)
    for _,line in ipairs(list) do at(6,line[1],line[2]) end
    for i,s in ipairs(emblem) do
        at(44,i+8,white .. s:gsub("=+",function(bar) return hot .. bar .. white end))
    end
    at(51,24,dim .. "BARE-METAL HYPERVISOR" .. normal)
    local function tick(left)
        local s = ""
        if left ~= nil then
            s = text .. "Autoboot in " .. hot .. left .. text .. " seconds. " ..
                hot .. "[Space]" .. text .. " pauses"
        end
        at(4,24,bg .. s .. (" "):rep(46 - #plain(s)) .. normal)
        screen.defcursor()
    end
    return aliases, tick
end

local countdown
local function draw(def)
    countdown = nil
    local ok, aliases, timer = pcall(render,def)
    if ok and aliases then
        if def == menu.welcome then countdown = timer end
        return aliases
    end
    if not ok then printc(reset .. esc .. "?25h") screen.clear() end
    return draw_default(def)
end

-- menu.run still owns skipped/disabled/immediate boot and menu.process still
-- dispatches the key returned here. Never interpret a timeout command as Lua.
local function autoboot(delay)
    if not countdown or delay < 0 or delay > 999999 then return timer_default(delay) end
    local show = (env("loader_autoboot_show") or "yes"):lower() == "yes"
    local deadline, previous = loader.time() + delay, nil
    while true do
        local left = deadline - loader.time()
        if left < 0 then left = 0 end
        if show and left ~= previous then countdown(left) end
        previous = left
        if io.ischar() then
            local key = io.getchar()
            if key == core.KEY_ENTER then break end
            if show then countdown(nil) end
            return key
        end
        if left == 0 then break end
        loader.delay(50000)
    end
    -- Only the installed graphical profile requests a quiet kernel.
    -- A paused menu, a serial console and explicit boot flags keep diagnostics.
    local quiet = graphical and setting("quiet") == "YES" and
        not env("boot_mute") and not env("boot_askname") and
        not env("boot_single") and not env("boot_verbose") and not env("boot_cdrom")
    if graphical then printc(esc .. "?25h") end
    if quiet then
        if env("splash") == "/boot/images/adamantium.png" then
            loader.setenv("splash", graphical)
        end
        if env("shutdown_splash") == "/boot/images/adamantium.png" then
            loader.setenv("shutdown_splash", graphical)
        end
        loader.setenv("adamantium_splash_active", "YES")
        loader.setenv("boot_mute", "YES")
    end
    cli_execute_unparsed(env("menu_timeout_command") or "boot")
    if quiet then
        loader.unsetenv("boot_mute")
        loader.unsetenv("adamantium_splash_active")
    end
end
drawer.drawscreen, menu.autoboot = draw, autoboot
drawer.adamantium = true
