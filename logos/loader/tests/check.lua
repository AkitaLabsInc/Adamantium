-- Run from package root using host Lua 5.3+ and a stock FreeBSD Lua tree.
-- No mounts, loader writes or real boot actions. Mock only host bindings.
local root = assert(arg[1], "supply /boot/lua or /usr/src/stand/lua")
package.path = root .. "/?.lua;" .. package.path
local env = {
    console="efi", ["screen.depth"]="32", kernel="kernel", kernels_autodetect="NO",
    ["acpi.rsdp"]="yes", COLUMNS="80", LINES="25", currdev="zfs:z/ROOT/a:",
    zfs_be_active="zfs:z/ROOT/a", bootenvs_count="2",
    ["bootenvs[0]"]="zfs:z/ROOT/a", ["bootenvs[1]"]="zfs:z/ROOT/b"
}
local now, key, output, command = 0, nil, "", nil
loader = {
    version=3000, lua_path="boot/lua",
    getenv=function(k) return env[k] end,
    setenv=function(k,v) env[k]=v return 0 end,
    unsetenv=function(k) env[k]=nil return 0 end,
    time=function() return now end,
    delay=function() now=now+1 end,
    perform=function(s) error("unexpected command "..s) end
}
lfs = {attributes=function(f) if f=="boot/lua/adamantium.lua" then return "file" end end}
gfx = {term_drawrect=function() end}
function printc(s) output=output..s end
io.ischar=function() return key ~= nil end
io.getchar=function() local result=assert(key) key=nil return result end
require("cli")
local core, menu, drawer, config=require("core"), require("menu"), require("drawer"), require("config")
local stock=drawer.drawscreen
local fallbacks=0
drawer.drawscreen=function(d)
    fallbacks=fallbacks+1
    return {stock=true}
end
local fallback = drawer.drawscreen
function cli_execute_unparsed(s) command=s end
env.adamanium_theme="NO"
dofile("boot/lua/local.lua")
assert(drawer.drawscreen==fallback)
env.adamantium_theme="NO"
env.adamanium_theme="YES"
dofile("boot/lua/local.lua")
assert(drawer.drawscreen==fallback)
env.adamantium_theme="YES"
env.adamanium_theme="NO"
drawer.adamanium=true
dofile("boot/lua/local.lua")
assert(drawer.drawscreen==fallback)
drawer.adamanium=nil
dofile("boot/lua/local.lua")
assert(drawer.adamantium)
env.adamantium_theme=nil
env.adamanium_theme=nil
local wrapped=drawer.drawscreen
dofile("boot/lua/local.lua")
assert(drawer.drawscreen==wrapped)
local function draw(def)
    output=""
    menu.draw(def or menu.welcome)
    return menu.current_alias_table
end
local a = draw()
assert(a["8"] and a["8"]==a.e and a["1"]==a.b and a["2"]==a.s and a["3"]==a["\027"])
assert(a["4"]==a.r and a["5"]==a.c and a["6"]==a.k and a["7"]==a.o)
assert(output:find("38;5;202m",1,true))
assert(output:find("Welcome to Adamantium",1,true))
env.adamanium_palette="16"
draw()
assert(output:find("1;31m",1,true))
env.adamantium_palette="256"
draw()
assert(output:find("38;5;202m",1,true))
env.adamantium_palette=nil
env.adamanium_palette=nil
env.adamanium_frame="ascii"
draw()
assert(output:find("+------",1,true))
env.adamantium_frame="unicode"
draw()
assert(output:find("┌",1,true))
env.adamanium_frame=nil
env.adamantium_frame=nil
key = 32
local first
io.ischar=function()
    first=first or output
    return key ~= nil
end
assert(menu.autoboot(10)==32 and command==nil)
assert(first:find("Autoboot in ",1,true) and first:find("BARE-METAL HYPERVISOR",1,true))
key=13
env.menu_timeout_command="test-command"
assert(menu.autoboot(10)==nil and command=="test-command")
command=nil
env.menu_timeout_command=nil
menu.autoboot(2)
assert(command=="boot" and now==2)
env.bootenvs_count="1"
assert(not draw()["8"])
env.bootenvs_count="2"
env.boot_single="YES"
assert(draw()["1"]==menu.current_alias_table.s)
env.boot_single=nil
assert(draw(menu.boot_options)["1"])
assert(draw(menu.boot_environments).a)
env.console="comconsole"
env.loader_color="NO"
assert(draw().b and output:find("+------",1,true) and not output:find("\027%[[0-9;]*m"))
env.loader_color=nil
env.console="efi"
core.cached_kernels={"kernel","kernel.old"}
a=draw()
menu.handlers[a.k.entry_type](menu.welcome,a.k)
assert(config.getCarouselIndex("kernel")==2)
draw()
assert(output:find("kernel.old",1,true))
assert(fallbacks==0)
env.COLUMNS="79"
assert(draw().stock)
env.COLUMNS="80"
env.chain_disk=string.rep("x",50)
assert(draw().stock)
env.chain_disk=nil
env.zpool_checkpoint="yes"
assert(draw().stock)
env.zpool_checkpoint=nil
env.loader_menu="none"
assert(draw().stock)
assert(stock and fallbacks==4)
-- The first graphic must preserve direct hotkeys. A pause restores every
-- entry, including the current kernel and the boot environments menu.
env.loader_menu=nil
env["screen.width"], env["screen.height"]="3840", "2160"
env.COLUMNS, env.LINES="160","50"
local images=0
gfx.fb_putimage=function(path,x,y,x2,y2,flags)
    assert(path=="/boot/images/adamantium-hidpi.png")
    assert(x+x2==3840 and y+y2==2160 and flags==0)
    images=images+1
    return true
end
env.console="efi,comconsole"
assert(draw().b and images==0)
env.console="efi"
env.boot_verbose="YES"
assert(draw().b and images==0)
env.boot_verbose=nil
env.loader_gfx="NO"
assert(draw().b and images==0)
env.loader_gfx=nil
env.adamantium_quiet="YES"
assert(draw().b and images==1 and output:find("Options",1,true))
key=32
assert(menu.autoboot(5)==32 and output:find("Welcome to Adamantium",1,true))
assert(not env.boot_mute and not env.adamantium_splash_active)
env.adamantium_quiet=nil
env.COLUMNS, env.LINES="80","25"
env["screen.width"], env["screen.height"]=nil,nil
gfx.fb_putimage=nil
-- Optional preview frames use the same code as the loader, with a simulated
-- 80x25 terminal and the external RGB palette. The tests above use the
-- indexed palette used on real EFI consoles.
if arg[2] then
    env.loader_menu=nil
    env.adamantium_palette="rgb"
    config.setCarouselIndex("kernel",1)
    core.cached_kernels={"kernel"}
    key=32
    first=nil
    draw()
    assert(menu.autoboot(10)==32)
    local file=assert(io.open(arg[2],"wb"))
    file:write(first)
    file:close()
end
if arg[3] then
    draw(menu.boot_options)
    local file=assert(io.open(arg[3],"wb"))
    file:write(output)
    file:close()
end
print("PASS "..root)
