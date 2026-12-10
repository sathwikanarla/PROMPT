const itemGrid = document.querySelector("#item-grid");
const searchForm = document.querySelector("#search-form");
const searchInput = searchForm.querySelector('input[name="search"]');
const reportForm = document.querySelector("#report-form");
const formMessage = document.querySelector("#form-message");
const categoryButtons = [...document.querySelectorAll(".category")];

const categoryNames = {
    electronics: "Electronics",
    bags: "Bags",
    "id-cards": "ID Cards",
    books: "Books",
    accessories: "Accessories",
    other: "Other"
};

const categoryIcons = {
    electronics: "📱",
    bags: "🎒",
    "id-cards": "🪪",
    books: "📚",
    accessories: "⌚",
    other: "🔎"
};

let activeCategory = "";
let searchTimer;
let listRequestId = 0;

function makeTextElement(tagName, className, value) {
    const element = document.createElement(tagName);
    element.className = className;
    element.textContent = value;
    return element;
}

function formatDate(value) {
    const itemDate = new Date(`${value}T00:00:00`);
    if (Number.isNaN(itemDate.getTime())) return value;
    return new Intl.DateTimeFormat(undefined, {
        month: "short",
        day: "numeric",
        year: "numeric"
    }).format(itemDate);
}

function createItemCard(item) {
    const card = document.createElement("article");
    card.className = "item-card";

    const image = document.createElement("div");
    image.className = `item-image ${item.category || "other"}`;
    if (item.photo) {
        const photo = document.createElement("img");
        photo.className = "item-photo";
        photo.src = item.photo;
        photo.alt = item.name;
        image.append(photo);
    } else {
        image.append(document.createTextNode(categoryIcons[item.category] || categoryIcons.other));
    }

    const status = makeTextElement("span", `item-status ${item.type}`, item.type);
    image.append(status);

    const info = document.createElement("div");
    info.className = "item-info";
    info.append(makeTextElement(
        "span",
        "item-category",
        (categoryNames[item.category] || "Other").toUpperCase()
    ));
    info.append(makeTextElement("h3", "", item.name));
    info.append(makeTextElement("p", "", item.description));
    info.append(makeTextElement("div", "item-location", `📍 ${item.location}`));

    const footer = document.createElement("div");
    footer.className = "item-footer";
    footer.append(makeTextElement("span", "", formatDate(item.date)));
    footer.append(makeTextElement("span", "item-type-label", item.type === "lost" ? "Lost item" : "Found item"));
    info.append(footer);

    card.append(image, info);
    return card;
}

function showListMessage(message) {
    itemGrid.replaceChildren(makeTextElement("p", "item-grid-message", message));
}

async function loadItems() {
    const requestId = ++listRequestId;
    const params = new URLSearchParams();
    const search = searchInput.value.trim();
    if (search) params.set("search", search);
    if (activeCategory) params.set("category", activeCategory);

    try {
        const response = await fetch(`/api/items?${params}`);
        const result = await response.json();
        if (requestId !== listRequestId) return;
        if (!response.ok) throw new Error(result.error || "Could not load reports.");

        if (!result.items.length) {
            showListMessage("No reports match your search.");
            return;
        }
        itemGrid.replaceChildren(...result.items.map(createItemCard));
    } catch (error) {
        if (requestId !== listRequestId) return;
        showListMessage(`${error.message} Start the FindIt server and try again.`);
    }
}

async function loadStats() {
    try {
        const response = await fetch("/api/stats");
        if (!response.ok) return;
        const stats = await response.json();
        document.querySelector("#items-reported").textContent = stats.total;
        document.querySelector("#items-reunited").textContent = stats.reunited;
    } catch {
        // Item listing shows the connection error when the server is unavailable.
    }
}

searchForm.addEventListener("submit", (event) => {
    event.preventDefault();
    clearTimeout(searchTimer);
    loadItems();
});

searchInput.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(loadItems, 250);
});

categoryButtons.forEach((button) => {
    button.addEventListener("click", () => {
        activeCategory = button.dataset.category;
        categoryButtons.forEach((categoryButton) => {
            categoryButton.classList.toggle("active", categoryButton === button);
        });
        loadItems();
    });
});

reportForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const submitButton = reportForm.querySelector('button[type="submit"]');
    submitButton.disabled = true;
    formMessage.textContent = "Submitting report...";
    formMessage.classList.remove("error");

    try {
        const response = await fetch("/api/items", {
            method: "POST",
            body: new FormData(reportForm)
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || "Could not submit the report.");

        reportForm.reset();
        formMessage.textContent = "Report saved. Thanks for helping reunite an item.";
        activeCategory = "";
        categoryButtons.forEach((button) => {
            button.classList.toggle("active", button.dataset.category === "");
        });
        await Promise.all([loadItems(), loadStats()]);
        document.querySelector("#item-list").scrollIntoView({ behavior: "smooth" });
    } catch (error) {
        formMessage.textContent = error.message;
        formMessage.classList.add("error");
    } finally {
        submitButton.disabled = false;
    }
});

loadItems();
loadStats();
