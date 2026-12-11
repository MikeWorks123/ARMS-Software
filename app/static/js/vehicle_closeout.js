(() => {
    const form = document.querySelector("[data-closeout-form]");
    if (!form) return;

    const currency = new Intl.NumberFormat("en-PH", { style: "currency", currency: "PHP" });
    const expenseTotal = form.querySelector("[data-expense-total]");
    const checkbox = form.querySelector("[data-maintenance-checkbox]");
    const maintenance = form.querySelector("#closeout-maintenance");
    const rowLimit = 40;

    function refreshTotal() {
        const cents = [...form.querySelectorAll("[data-expense-amount]")]
            .filter(input => Number.isFinite(input.valueAsNumber) && input.validity.valid)
            .reduce((total, input) => total + Math.round(input.valueAsNumber * 100), 0);
        expenseTotal.value = currency.format(cents / 100);
    }

    function setupRepeater(group) {
        const list = group.querySelector("[data-rows]");
        const template = group.querySelector("[data-row-template]");
        const add = group.querySelector("[data-add-row]");
        const label = group.dataset.repeater === "expense" ? "Expense" : "Issue";

        function refreshRows() {
            const rows = list.querySelectorAll("[data-row]");
            add.disabled = rows.length >= rowLimit;
            rows.forEach((row, index) => {
                row.querySelector("[data-row-title]").textContent = `${label} ${index + 1}`;
                const remove = row.querySelector("[data-remove-row]");
                remove.hidden = false;
                remove.setAttribute("aria-label", `Remove ${label.toLowerCase()} ${index + 1}`);
                const used = [...row.querySelectorAll("input, select")].some(field => field.value.trim());
                for (const field of row.querySelectorAll("[data-row-essential]")) {
                    field.required = used;
                }
            });
            refreshTotal();
        }

        add.hidden = false;
        add.addEventListener("click", () => {
            const row = template.content.firstElementChild.cloneNode(true);
            list.append(row);
            refreshRows();
            row.querySelector("select").focus();
        });
        list.addEventListener("click", event => {
            const remove = event.target.closest("[data-remove-row]");
            if (!remove) return;
            const row = remove.closest("[data-row]");
            const next = row.nextElementSibling || row.previousElementSibling;
            row.remove();
            refreshRows();
            (next?.querySelector("select") || add).focus();
        });
        list.addEventListener("input", refreshRows);
        refreshRows();
    }

    function toggleMaintenance() {
        maintenance.hidden = !checkbox.checked;
        maintenance.disabled = !checkbox.checked;
    }

    form.querySelectorAll("[data-repeater]").forEach(setupRepeater);
    form.querySelector("[data-expense-summary]").hidden = false;
    checkbox.addEventListener("change", toggleMaintenance);
    toggleMaintenance();
})();
