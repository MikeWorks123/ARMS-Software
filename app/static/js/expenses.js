const lines = document.querySelector("#expense-lines");
const addExpense = document.querySelector("#add-expense");
if (lines && addExpense) {
    addExpense.addEventListener("click", () => {
        if (lines.children.length >= 40) return;
        lines.append(document.querySelector("#expense-template").content.cloneNode(true));
        lines.lastElementChild.querySelector("input").focus();
    });
    lines.addEventListener("click", event => {
        const remove = event.target.closest("[data-remove-line]");
        if (!remove) return;
        const fieldset = remove.closest("fieldset");
        if (lines.children.length > 1) fieldset.remove();
        else for (const input of fieldset.querySelectorAll("input")) input.value = "";
        addExpense.focus();
    });
}
