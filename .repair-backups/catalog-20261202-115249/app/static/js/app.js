const container = document.querySelector("#items-container");
const addButton = document.querySelector("#add-item");

if (container && addButton) {
    addButton.addEventListener("click", () => {
        const row = document.querySelector("#item-template").content.cloneNode(true);
        container.append(row);
        container.lastElementChild.querySelector("input").focus();
    });
    container.addEventListener("click", (event) => {
        const button = event.target.closest(".remove-item");
        if (button) button.closest(".item-row").remove();
    });
}
