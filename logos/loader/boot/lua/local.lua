-- Adamantium loader hook. Keep this block before any top-level return.
do
    local ok, err = pcall(try_include, "adamantium")
    if not ok then
        print("Adamantium theme skipped: " .. tostring(err))
    end
end
