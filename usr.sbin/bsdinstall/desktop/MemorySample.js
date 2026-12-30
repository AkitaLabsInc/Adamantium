// SPDX-License-Identifier: BSD-2-Clause
// Keep the definition of available memory in sync with Workstation Settings.
function parse(output) {
    const fields = String(output).trim().split(/\s+/)
    if (fields.length !== 4 || !fields.every(value => /^\d+$/.test(value)))
        return null
    const [total, page, free, inactive] = fields.map(Number)
    const available = page * (free + inactive)
    if (!Number.isSafeInteger(total) || !Number.isSafeInteger(available) ||
        total <= 0 || page <= 0 || available > total)
        return null
    return { total, used: total - available }
}
