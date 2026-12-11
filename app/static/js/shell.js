(() => {
    const root = document.documentElement;
    const sidebar = document.querySelector("#rh-sidebar");
    const toggle = document.querySelector("[data-nav-toggle]");
    const backdrop = document.querySelector("[data-nav-backdrop]");
    const page = document.querySelector(".page-content");
    const toolbar = document.querySelector(".rh-topbar-actions");
    if (!sidebar || !toggle || !backdrop || !page || !toolbar) return;
    const compact = window.matchMedia("(max-width: 820px)");

    function setOpen(open, restoreFocus = false) {
        const overlay = compact.matches && open;
        root.dataset.navigation = overlay ? "open" : "closed";
        toggle.setAttribute("aria-expanded", String(overlay));
        backdrop.hidden = !overlay;
        sidebar.inert = compact.matches && !overlay;
        page.inert = overlay;
        toolbar.inert = overlay;
        if (overlay) sidebar.querySelector("a")?.focus();
        if (restoreFocus && compact.matches) toggle.focus();
    }

    toggle.addEventListener("click", () => {
        const open = toggle.getAttribute("aria-expanded") === "true";
        setOpen(!open, open);
    });
    backdrop.addEventListener("click", () => setOpen(false, true));
    document.addEventListener("keydown", (event) => {
        if (event.key !== "Escape" || root.dataset.navigation !== "open") return;
        event.preventDefault();
        setOpen(false, true);
    });
    compact.addEventListener("change", () => setOpen(false));
    setOpen(false);
})();
