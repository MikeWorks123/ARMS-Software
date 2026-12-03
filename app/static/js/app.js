function setupSupplies(container) {
    const addButton = document.querySelector("#add-item");
    const template = document.querySelector("#item-template");

    function refresh() {
        const selects = [...container.querySelectorAll("select")];
        const selected = new Set(selects.map(select => select.value).filter(Boolean));
        for (const select of selects) {
            for (const option of select.options) {
                option.disabled = Boolean(option.value && option.value !== select.value && selected.has(option.value));
            }
            const input = select.closest(".item-row").querySelector("[name=quantity]");
            const available = select.selectedOptions[0]?.dataset.available;
            if (available) input.max = available;
            else input.removeAttribute("max");
        }
        addButton.disabled = selects.length >= template.content.querySelector("select").options.length - 1;
    }

    addButton.addEventListener("click", () => {
        container.append(template.content.cloneNode(true));
        container.lastElementChild.querySelector("select").focus();
        refresh();
    });
    container.addEventListener("change", refresh);
    container.addEventListener("click", event => {
        const button = event.target.closest(".remove-item");
        if (button) {
            button.closest(".item-row").remove();
            refresh();
        }
    });
    refresh();
}


function setupVehicle(select) {
    const form = select.form;
    const status = document.querySelector("#vehicle-options-status");
    const fields = ["departure_at", "return_at", "passengers"].map(name => form.elements.namedItem(name));
    const submit = form.querySelector("[type=submit]");
    let version = 0;

    async function refresh(preferred) {
        const current = ++version;
        select.replaceChildren(new Option("Choose a vehicle", ""));
        select.disabled = true;
        submit.disabled = true;
        if (fields.some(field => !field.value || !field.validity.valid)) {
            status.textContent = "Enter departure, return and passenger count to see available vehicles.";
            return;
        }
        status.textContent = "Checking vehicles…";
        const params = new URLSearchParams(fields.map(field => [field.name, field.value]));
        if (select.dataset.exclude) params.set("exclude", select.dataset.exclude);
        try {
            const response = await fetch(select.dataset.url + "?" + params, {cache: "no-store"});
            if (current !== version) return;
            if (response.status === 400) {
                const result = await response.json();
                if (current === version) status.textContent = result.error;
                return;
            }
            if (!response.ok || response.redirected) throw new Error("unavailable");
            const {vehicles} = await response.json();
            if (current !== version) return;
            for (const vehicle of vehicles) select.add(new Option(vehicle.label, vehicle.id));
            if (vehicles.some(vehicle => String(vehicle.id) === preferred)) select.value = preferred;
            select.disabled = vehicles.length === 0;
            submit.disabled = !select.value;
            status.textContent = vehicles.length ? "" : "No vehicles are available for these times and passenger count.";
        } catch {
            if (current === version) status.textContent = "Could not load vehicles. Refresh the page to try again.";
        }
    }

    for (const field of fields) field.addEventListener("input", () => refresh(select.value));
    select.addEventListener("change", () => { submit.disabled = !select.value; });
    refresh(select.dataset.selected);
}

const supplyRows = document.querySelector("#items-container");
if (supplyRows) setupSupplies(supplyRows);
const vehicleSelect = document.querySelector("#vehicle-id");
if (vehicleSelect) setupVehicle(vehicleSelect);
