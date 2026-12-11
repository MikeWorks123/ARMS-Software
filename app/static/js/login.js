(() => {
    const password = document.querySelector("#password");
    const toggle = document.querySelector("#show-password");
    if (!password || !toggle) return;

    function hidePassword() {
        toggle.checked = false;
        password.type = "password";
    }

    toggle.addEventListener("change", () => {
        password.type = toggle.checked ? "text" : "password";
    });
    toggle.form.addEventListener("submit", hidePassword);
    window.addEventListener("pageshow", hidePassword);

    hidePassword();
    toggle.closest("label").hidden = false;
})();
