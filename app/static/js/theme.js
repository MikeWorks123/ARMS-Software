(() => {
    const storageKey = "requesthub.theme";
    const preferences = new Set(["light", "dark", "system"]);
    const root = document.documentElement;
    const system = window.matchMedia("(prefers-color-scheme: dark)");

    function storedPreference() {
        try {
            return localStorage.getItem(storageKey);
        } catch {
            return null;
        }
    }

    function applyTheme(selected) {
        const preference = preferences.has(selected) ? selected : "system";
        root.dataset.themePreference = preference;
        root.dataset.theme = preference === "system" ? (system.matches ? "dark" : "light") : preference;
        for (const choice of document.querySelectorAll("[data-theme-select]")) {
            choice.value = preference;
        }
    }

    applyTheme(storedPreference());
    system.addEventListener("change", () => {
        if (root.dataset.themePreference === "system") applyTheme("system");
    });
    window.addEventListener("storage", (event) => {
        if (event.key === storageKey || event.key === null) applyTheme(storedPreference());
    });
    document.addEventListener("DOMContentLoaded", () => applyTheme(root.dataset.themePreference));
    document.addEventListener("change", (event) => {
        if (!event.target.matches("[data-theme-select]")) return;
        const selected = event.target.value;
        if (!preferences.has(selected)) return;
        try {
            localStorage.setItem(storageKey, selected);
        } catch {
            // The current page can still switch themes when browser storage is unavailable.
        }
        applyTheme(selected);
    });
})();
