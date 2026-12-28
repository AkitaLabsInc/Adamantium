// SPDX-License-Identifier: BSD-2-Clause

// One window owner per PID. Multiple instances of the same desktop entry
// share a row. A child with a window of its own starts its own branch.
function applications(windows, processes) {
    const groups = new Map()
    const owners = new Map()
    for (const task of windows) {
        if (!processes.has(task.pid) || owners.has(task.pid))
            continue
        const id = task.id || ("pid:" + task.pid)
        if (!groups.has(id)) {
            groups.set(id, {name: task.name || processes.get(task.pid).name,
                             icon: task.icon, pid: task.pid, cpu: 0, memory: 0, count: 0})
        }
        owners.set(task.pid, groups.get(id))
    }

    // Cache each path, including unrelated daemons. A stale parent or a
    // cycle in a changing process table must never pin the UI thread.
    processes.forEach((process, pid) => {
        let current = pid
        const path = []
        while (processes.has(current) && !owners.has(current)) {
            owners.set(current, null)
            path.push(current)
            current = processes.get(current).parent
        }
        const app = owners.get(current)
        if (!app)
            return
        for (const child of path)
            owners.set(child, app)
        app.count += 1
        for (const key of ["cpu", "memory"]) {
            if (!Number.isFinite(process[key]) || process[key] < 0)
                app[key] = null
            else if (app[key] !== null)
                app[key] += process[key]
        }
    })
    return Array.from(groups.values())
}

// Compositors can withhold window PIDs. Count each of the user's processes
// once under its reported program name without inferring window ownership.
function programs(processes) {
    const items = []
    processes.forEach((process, pid) => {
        items.push({pid, name: process.name, id: process.name})
    })
    return applications(items, processes)
}

function sorted(apps, search, key, ascending) {
    const query = search.trim().toLowerCase()
    const result = apps.filter(app => app.name.toLowerCase().includes(query))
    return result.sort((a, b) => {
        const byName = a.name.localeCompare(b.name)
        if (a[key] === b[key])
            return byName
        if (a[key] === null || b[key] === null)
            return a[key] === null ? 1 : -1
        const delta = key === "name" ? byName : a[key] - b[key]
        return ascending ? delta : -delta
    })
}
