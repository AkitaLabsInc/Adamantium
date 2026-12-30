// SPDX-License-Identifier: BSD-2-Clause
// The plain form also works with JavaScript or profile storage disabled.
(() => {
    "use strict";
    const provider = document.getElementById("provider");
    const form = provider.form;
    const field = form.querySelector('input[type="search"]');
    const key = "adamantium.searchProvider";

    function apply() {
        const option = provider.selectedOptions[0];
        form.action = option.dataset.url;
        field.name = option.dataset.query || "q";
    }

    function restore() {
        try {
            const saved = localStorage.getItem(key);
            // Stored data can only select one of the built-in destinations.
            provider.value = Array.from(provider.options).some(o => o.value === saved)
                ? saved : provider.options[0].value;
        } catch {
            // Keep this tab usable when local storage is blocked.
        }
        apply();
    }

    provider.addEventListener("change", () => {
        apply();
        try {
            localStorage.setItem(key, provider.value);
        } catch {
            // A private profile may only allow a per-tab selection.
        }
    });
    window.addEventListener("pageshow", restore);
    window.addEventListener("storage", event => {
        if (event.key === key || event.key === null) restore();
    });
    restore();
    provider.hidden = false;
})();
