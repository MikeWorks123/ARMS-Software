(() => {
    const form = document.querySelector(".event-request-form");
    if (!form) return;

    for (const section of form.querySelectorAll("[data-repeat-section]")) {
        const list = section.querySelector("[data-lines]");
        const add = section.querySelector("[data-add]");
        const template = section.querySelector("[data-line-template]");
        if (!template || !list || !add) continue;

        add.hidden = false;
        for (const remove of list.querySelectorAll("[data-remove]")) remove.hidden = false;
        const used = new Set(Array.from(list.querySelectorAll("[data-row-key]"), (input) => input.value));
        let next = 0;

        add.addEventListener("click", () => {
            let key;
            do {
                key = "row" + ++next;
            } while (used.has(key));
            used.add(key);
            const fragment = template.content.cloneNode(true);
            const row = fragment.querySelector("[data-row]");
            row.querySelector("[data-row-key]").value = key;
            for (const input of row.querySelectorAll("[data-name]")) {
                input.name = input.dataset.name + "_" + key;
            }
            row.querySelector("[data-remove]").hidden = false;
            list.append(fragment);
            row.querySelector("[data-name]").focus();
            updateStockPreviews();
        });

        list.addEventListener("click", (event) => {
            const remove = event.target.closest("[data-remove]");
            if (!remove) return;
            const row = remove.closest("[data-row]");
            const nextRow = row.nextElementSibling || row.previousElementSibling;
            row.remove();
            (nextRow?.querySelector("[data-name]") || add).focus();
        });
    }

    const venueSelect = form.elements.venue_id;
    const roomSelect = form.elements.venue_space_id;
    const venueOptions = JSON.parse(document.querySelector("#requesthub-venue-options").textContent);
    const roomField = document.querySelector("#event-room-field");
    const venueSummary = form.querySelector("[data-venue-summary]");
    const venueFacts = form.querySelector("[data-venue-facts]");
    const equipment = form.querySelector("[data-venue-equipment]");
    const resourceList = form.querySelector("[data-venue-resources]");

    function resourcesForVenue() {
        const site = venueOptions[venueSelect.value];
        return site?.resources.filter((resource) =>
            !resource.space_id || String(resource.space_id) === roomSelect.value) || [];
    }

    function updateStockPreviews() {
        const resources = resourcesForVenue();
        for (const preview of form.querySelectorAll("[data-stock-preview]")) {
            const row = preview.closest("[data-row]");
            const selected = row.querySelector('[data-name="stock_item"]').selectedOptions[0];
            const quantity = Number(row.querySelector('[data-name="stock_quantity"]').value);
            const potential = resources.reduce((total, resource) =>
                total + (String(resource.inventory_id) === selected?.value ? resource.quantity : 0), 0);
            if (!potential || !quantity) {
                preview.hidden = true;
                continue;
            }
            const offered = Math.min(quantity, potential);
            const remaining = quantity - offered;
            const shortage = Math.max(0, remaining - Number(selected.dataset.available));
            preview.textContent = "The venue could provide " + offered + " " + selected.dataset.unit
                + ". If confirmed, Admin Inventory would need " + remaining
                + (shortage ? ", with " + shortage + " currently short." : ".")
                + " Admin must record the confirmed amount.";
            preview.hidden = false;
        }
    }

    function updateVenue() {
        const site = venueOptions[venueSelect.value];
        for (const option of roomSelect.options) {
            if (!option.dataset.venue) continue;
            option.hidden = option.dataset.venue !== venueSelect.value;
            option.disabled = option.hidden;
            if (option.hidden && option.selected) roomSelect.value = "";
        }
        roomField.hidden = !site?.has_spaces;
        roomSelect.required = Boolean(site?.has_spaces);
        const room = site?.spaces.find((option) => String(option.id) === roomSelect.value);
        const capacity = room?.capacity || site?.capacity;
        const attendance = form.elements.expected_attendance;
        attendance.max = capacity || "1000000";
        form.elements.setup_minutes.min = site?.setup || 0;
        form.elements.teardown_minutes.min = site?.teardown || 0;
        if (site) {
            if (Number(form.elements.setup_minutes.value) < site.setup) form.elements.setup_minutes.value = site.setup;
            if (Number(form.elements.teardown_minutes.value) < site.teardown) form.elements.teardown_minutes.value = site.teardown;
        }
        venueSummary.hidden = !site;
        venueFacts.textContent = site ? site.address + " · Maximum capacity " + capacity
            + (site.opens ? " · Booking hours " + site.opens + "–" + site.closes : "")
            + (site.has_spaces && !site.spaces.length ? " · No active rooms are available." : "") : "";
        const resources = resourcesForVenue();
        resourceList.replaceChildren();
        for (const resource of resources) {
            const line = document.createElement("li");
            line.textContent = resource.name + " · Up to " + resource.quantity + " " + resource.unit
                + " · " + (resource.included ? "Included" : "Extra fee")
                + (resource.requires_confirmation ? " · Provider confirmation required" : "");
            resourceList.append(line);
        }
        equipment.hidden = !resources.length;
        updateStockPreviews();
    }

    venueSelect.addEventListener("change", updateVenue);
    roomSelect.addEventListener("change", updateVenue);
    form.addEventListener("input", (event) => {
        if (event.target.matches('[data-name="stock_item"], [data-name="stock_quantity"]')) updateStockPreviews();
    });
    form.addEventListener("change", (event) => {
        if (event.target.matches('[data-name="stock_item"]')) updateStockPreviews();
    });
    updateVenue();

    const start = form.elements.starts_at;
    const end = form.elements.ends_at;
    const earliest = end.min;
    const adjustEnd = () => {
        end.min = start.value > earliest ? start.value : earliest;
        end.setCustomValidity(end.value && end.value === start.value ? "The event must end after it starts." : "");
    };
    start.addEventListener("change", adjustEnd);
    end.addEventListener("change", adjustEnd);
    adjustEnd();
})();

