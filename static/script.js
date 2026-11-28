const dialog = document.getElementById("booking-dialog");

function openBooking(eventName) {
    if (!dialog) return;
    document.getElementById("booking-title").textContent = `Plan ${eventName}`;
    document.getElementById("event-type").value = eventName;
    dialog.showModal();
}

function closeBooking() {
    if (dialog) dialog.close();
}

document.querySelectorAll("[data-book-event]").forEach((button) => {
    button.addEventListener("click", () => openBooking(button.dataset.bookEvent));
});

function showToast(message) {
    const toast = document.getElementById("toast");
    if (!toast) return;
    toast.textContent = message;
    toast.classList.add("show");
    setTimeout(() => toast.classList.remove("show"), 3500);
}

function csrfHeaders(headers = {}) {
    const token = document.querySelector('meta[name="csrf-token"]')?.content;
    return token ? { ...headers, "X-CSRFToken": token } : headers;
}

const bookingForm = document.getElementById("booking-form");
if (bookingForm) {
    bookingForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const response = await fetch("/api/bookings", {
            method: "POST",
            headers: csrfHeaders(),
            body: new FormData(bookingForm),
        });
        const result = await response.json();
        if (response.ok) {
            showToast(result.message);
            bookingForm.reset();
            closeBooking();
        } else {
            showToast(result.message);
        }
    });
}

const contactForm = document.getElementById("contact-form");
if (contactForm) {
    contactForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const response = await fetch("/api/contact", {
            method: "POST",
            headers: csrfHeaders(),
            body: new FormData(contactForm),
        });
        const result = await response.json();
        showToast(result.message);
        if (response.ok) contactForm.reset();
    });
}

const loginForm = document.getElementById("login-form");
if (loginForm) {
    loginForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const response = await fetch("/api/login", {
            method: "POST",
            headers: csrfHeaders(),
            body: new FormData(loginForm),
        });
        const result = await response.json();
        showToast(result.message);
        if (response.ok) setTimeout(() => { window.location.href = result.redirect; }, 700);
    });
}
