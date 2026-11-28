const toast = document.getElementById("toast");
const portal = document.querySelector(".portal-page");
let activeConcertId = null;
let selectedSeats = [];

function showToast(message) {
    if (!toast) return;
    toast.textContent = message;
    toast.classList.add("show");
    window.setTimeout(() => toast.classList.remove("show"), 4000);
}

function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, (character) => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[character]));
}

async function api(url, options = {}) {
    const headers = new Headers(options.headers || {});
    const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content;
    if (csrfToken && !["GET", "HEAD", "OPTIONS"].includes((options.method || "GET").toUpperCase())) {
        headers.set("X-CSRFToken", csrfToken);
    }
    const response = await fetch(url, { ...options, headers });
    const type = response.headers.get("content-type") || "";
    const result = type.includes("application/json") ? await response.json() : null;
    if (!response.ok) throw new Error(result?.message || `Request failed (${response.status}).`);
    return result;
}

function formBody(form) {
    return new FormData(form);
}

function money(value) {
    return "₹" + Number(value || 0).toLocaleString("en-IN");
}

function renderList(container, items, renderItem) {
    if (!container) return;
    container.innerHTML = items.length ? items.map(renderItem).join("") : '<p class="muted-copy">Nothing here yet.</p>';
}

const plannerForm = document.getElementById("planner-form");
const themeSelect = plannerForm?.elements.namedItem("theme");
if (themeSelect) {
    themeSelect.addEventListener("change", () => {
        const preview = document.getElementById("theme-preview");
        preview.src = `/static/images/themes/${encodeURIComponent(themeSelect.value)}.svg`;
        preview.alt = `${themeSelect.value} decoration theme preview`;
    });
}
if (plannerForm) {
    plannerForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const output = document.getElementById("planner-results");
        output.innerHTML = '<p class="muted-copy">Generating sample plan…</p>';
        try {
            const data = await api("/api/features/planner", { method: "POST", body: formBody(plannerForm) });
            output.innerHTML = `
                <div class="planner-summary">
                    <div><span>Demo Predictions · estimated budget</span><strong>${money(data.predicted_budget)}</strong></div>
                    <div><span>Demo Predictions · estimated attendance</span><strong>${escapeHtml(data.predicted_attendance)}</strong></div>
                    <div><span>Demo Predictions · event success estimate</span><strong>${escapeHtml(data.success_prediction)}%</strong></div>
                    <div><span>Customer segment (K-means demo)</span><strong>${escapeHtml(data.customer_cluster)}</strong></div>
                </div>
                <p class="model-note">${escapeHtml(data.budget_method)} ${escapeHtml(data.success_method)}</p>
                <div class="planner-columns">
                    <div><h3>Decoration theme preview</h3><div class="theme-preview" data-theme="${escapeHtml(plannerForm.elements.theme.value)}"><span>${escapeHtml(plannerForm.elements.theme.value)} style</span></div>${listHtml(data.theme_ideas)}</div>
                    <div><h3>Package comparison</h3>${data.package_recommendations.map((item) => `
                        <article class="package-option"><strong>${escapeHtml(item.name)} · ${money(item.price)}</strong><span class="package-fit">${item.price <= Number(plannerForm.elements.budget.value) ? "Within budget" : "Over budget"}</span><p>${escapeHtml(item.includes)}</p></article>`).join("")}</div>
                    <div><h3>Suggested vendors</h3>${data.vendors.map((vendor) => `
                        <article class="vendor-option"><strong>${escapeHtml(vendor.name)}</strong><span>${escapeHtml(vendor.type)} · ★${escapeHtml(vendor.rating)}</span><small>${money(vendor.price)}${vendor.type === "Caterer" ? " / person" : " estimate"}</small></article>`).join("")}</div>
                    <div><h3>Event timeline</h3>${data.timeline.map((item) => `<p class="timeline-item"><strong>${escapeHtml(item.time)}</strong> ${escapeHtml(item.task)}</p>`).join("")}</div>
                    <div><h3>Menu suggestions</h3>${listHtml(data.menu_ideas)}</div>
                    <div><h3>Related event ideas</h3>${listHtml(data.event_recommendations)}</div>
                </div>
                <p class="notice-box">${escapeHtml(data.venue_adjustment_note)} ${escapeHtml(data.weather_note)}</p>
                <p class="model-note">${escapeHtml(data.attendance_method)}</p>`;
        } catch (error) {
            output.textContent = error.message;
        }
    });
}

function listHtml(items) {
    return `<ul class="compact-list">${items.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>`;
}

const menuForm = document.getElementById("menu-form");
if (menuForm) {
    menuForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const data = new FormData(menuForm);
        const payload = {
            event_name: data.get("event_name"),
            items: data.getAll("menu"),
        };
        try {
            const result = await api("/api/features/menu", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
            });
            showToast(`${result.message} Selected ${result.items.length} menu items.`);
        } catch (error) {
            showToast(error.message);
        }
    });
}

const invitationForm = document.getElementById("invitation-form");
if (invitationForm) {
    invitationForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
            const result = await api("/api/features/invitation", { method: "POST", body: formBody(invitationForm) });
            const formData = new FormData(invitationForm);
            const eventName = formData.get("event_name") || "our celebration";
            const eventDate = formData.get("date") || "Date to be announced";
            const title = formData.get("title") || "You're invited";
            const cardSvg = `<svg xmlns="http://www.w3.org/2000/svg" width="600" height="380" viewBox="0 0 600 380"><rect width="600" height="380" rx="18" fill="#f8f5ef"/><rect x="18" y="18" width="564" height="344" rx="12" fill="none" stroke="#c79a55" stroke-width="2"/><circle cx="300" cy="112" r="44" fill="#1d2638"/><text x="300" y="124" text-anchor="middle" fill="#c79a55" font-family="Georgia,serif" font-size="38">P</text><text x="300" y="205" text-anchor="middle" fill="#1d2638" font-family="Georgia,serif" font-size="30">${escapeHtml(title)}</text><text x="300" y="258" text-anchor="middle" fill="#1d2638" font-family="Georgia,serif" font-size="24">${escapeHtml(eventName)}</text><text x="300" y="310" text-anchor="middle" fill="#697080" font-family="Arial,sans-serif" font-size="18">${escapeHtml(eventDate)}</text></svg>`;
            const cardUrl = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(cardSvg)}`;
            document.getElementById("invitation-result").innerHTML = `
                <p class="invitation-preview">${escapeHtml(result.message)}</p>
                <img class="invitation-card-image" src="${cardUrl}" alt="Invitation card preview">
                <a class="secondary-button" href="${cardUrl}" download="preravi-invitation.svg">Download invitation card</a>
                <a class="secondary-button" href="${escapeHtml(result.whatsapp_url)}" target="_blank" rel="noopener">Share on WhatsApp</a>
                <a class="secondary-button" href="${escapeHtml(result.sms_url)}">Open SMS draft</a>
                <a class="text-button" href="mailto:?subject=${encodeURIComponent(result.email_subject)}&body=${encodeURIComponent(result.email_body)}">Open email draft</a>`;
        } catch (error) {
            showToast(error.message);
        }
    });
}

function concertCard(concert) {
    return `<article class="concert-card">
        <div class="concert-cover"><span>♫</span><small>${escapeHtml(concert.genre)}</small></div>
        <div class="concert-card-body">
            <p class="eyebrow">${escapeHtml(concert.city)} · ${escapeHtml(concert.event_date)} at ${escapeHtml(concert.event_time)}</p>
            <h3>${escapeHtml(concert.title)}</h3><p>${escapeHtml(concert.artist)} · ${escapeHtml(concert.venue)}</p>
            ${concert.artist_profile ? `<p class="muted-copy">${escapeHtml(concert.artist_profile.bio)}</p>` : ""}
            <div class="concert-stats"><span>${escapeHtml(concert.tickets_left)} tickets left</span><span>${escapeHtml(concert.popularity_score)} popularity</span></div>
            <p class="concert-price">From ${money(concert.dynamic_price)} <small>dynamic demo price</small></p>
            <div class="concert-actions">
                <button class="primary-button seat-open-button" type="button" data-concert="${concert.id}">Choose seats</button>
                <button class="text-button waitlist-open-button" type="button" data-concert="${concert.id}">Join waitlist</button>
            </div>
        </div>
    </article>`;
}

async function loadConcerts(query = "") {
    const container = document.getElementById("concert-list");
    if (!container) return;
    try {
        const concerts = await api(`/api/concerts${query ? `?${query}` : ""}`);
        renderList(container, concerts, concertCard);
        container.querySelectorAll(".seat-open-button").forEach((button) => {
            button.addEventListener("click", () => openSeatPanel(concerts.find((concert) => concert.id === Number(button.dataset.concert))));
        });
        container.querySelectorAll(".waitlist-open-button").forEach((button) => {
            button.addEventListener("click", () => openWaitlist(Number(button.dataset.concert)));
        });
    } catch (error) {
        container.textContent = error.message;
    }
}

function openWaitlist(concertId) {
    activeConcertId = concertId;
    const form = document.getElementById("waitlist-form");
    document.getElementById("seat-panel").hidden = true;
    document.getElementById("ticket-form").hidden = true;
    form.hidden = false;
    form.elements.concert_id.value = concertId;
    form.scrollIntoView({ behavior: "smooth", block: "center" });
}

function openSeatPanel(concert) {
    if (!concert) return;
    activeConcertId = concert.id;
    selectedSeats = [];
    const panel = document.getElementById("seat-panel");
    const ticketForm = document.getElementById("ticket-form");
    const waitlistForm = document.getElementById("waitlist-form");
    document.getElementById("ticket-result").hidden = true;
    panel.hidden = false;
    ticketForm.hidden = false;
    waitlistForm.hidden = true;
    ticketForm.elements.concert_id.value = concert.id;
    panel.innerHTML = `<div class="seat-heading"><div><p class="eyebrow">Seat selection · sample map</p><h3>${escapeHtml(concert.title)}</h3><p>${escapeHtml(concert.event_date)} at ${escapeHtml(concert.event_time)} · ${escapeHtml(concert.venue)}, ${escapeHtml(concert.city)}</p>    <p>${escapeHtml(concert.artist)} · Demo Predictions: attendance ${escapeHtml(concert.predicted_attendance)}</p></div>
        <button id="recommend-seats" class="secondary-button" type="button">Recommend best seats</button></div>
        <div class="seat-legend"><span>Available</span><span>Booked</span><span>VIP front-row</span></div>
        <div class="seat-map">${concert.seats.map((seat) => `<button type="button" class="seat ${seat.status}" data-seat="${escapeHtml(seat.seat)}" ${seat.status === "booked" || seat.status === "reserved" ? "disabled" : ""} title="${escapeHtml(seat.status)}">${escapeHtml(seat.seat)}</button>`).join("")}</div>
        <p class="muted-copy">The displayed map is a 30-seat sample; concert capacity and attendance are separate sample estimates.</p>`;
    document.getElementById("recommend-seats").addEventListener("click", () => {
        selectedSeats = concert.recommended_seats.slice(0, 4);
        updateSelectedSeats();
    });
    panel.querySelectorAll(".seat.available, .seat.reserved").forEach((button) => {
        button.addEventListener("click", () => {
            const seat = button.dataset.seat;
            if (selectedSeats.includes(seat)) selectedSeats = selectedSeats.filter((item) => item !== seat);
            else if (selectedSeats.length < 6) selectedSeats.push(seat);
            else showToast("Group bookings are limited to six seats.");
            updateSelectedSeats();
        });
    });
    const categorySelect = ticketForm.elements.category;
    categorySelect.onchange = updateVipSeatAvailability;
    updateVipSeatAvailability();
    updateSelectedSeats();
    panel.scrollIntoView({ behavior: "smooth", block: "center" });
}

function updateVipSeatAvailability() {
    const category = document.getElementById("ticket-form")?.elements.category.value;
    const panel = document.getElementById("seat-panel");
    if (!panel) return;
    panel.querySelectorAll(".seat.reserved").forEach((button) => {
        button.disabled = category !== "VIP";
        if (category !== "VIP") selectedSeats = selectedSeats.filter((seat) => seat !== button.dataset.seat);
    });
    updateSelectedSeats();
}

function updateSelectedSeats() {
    const panel = document.getElementById("seat-panel");
    if (!panel) return;
    panel.querySelectorAll(".seat.available, .seat.reserved").forEach((button) => {
        button.classList.toggle("selected", selectedSeats.includes(button.dataset.seat));
    });
    const label = document.getElementById("ticket-selection-label");
    if (label) label.textContent = selectedSeats.length
        ? `Selected: ${selectedSeats.join(", ")} · ${selectedSeats.length} ticket(s)`
        : "Choose seats above (up to 6 for group booking).";
}

const concertSearch = document.getElementById("concert-search");
if (concertSearch) {
    concertSearch.addEventListener("submit", (event) => {
        event.preventDefault();
        loadConcerts(new URLSearchParams(new FormData(concertSearch)).toString());
    });
    loadConcerts();
}

const recommendationForm = document.getElementById("concert-recommendation-form");
if (recommendationForm) {
    recommendationForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const query = new URLSearchParams(new FormData(recommendationForm)).toString();
        try {
            const result = await api(`/api/concert-recommendations?${query}`);
            document.getElementById("concert-recommendations").innerHTML =
                `<p class="model-note">${escapeHtml(result.method)}</p>${result.recommendations.map((concert) => `<span class="recommendation-chip">${escapeHtml(concert.artist)} · ${escapeHtml(concert.city)} · ${escapeHtml(concert.genre)}</span>`).join("")}`;
        } catch (error) {
            showToast(error.message);
        }
    });
}

const ticketForm = document.getElementById("ticket-form");
if (ticketForm) {
    ticketForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (!selectedSeats.length) {
            showToast("Choose at least one available seat first.");
            return;
        }
        const data = Object.fromEntries(new FormData(ticketForm));
        data.concert_id = Number(data.concert_id);
        data.seats = selectedSeats;
        const resultPanel = document.getElementById("ticket-result");
        try {
            const result = await api("/api/concert-bookings", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(data),
            });
            resultPanel.hidden = false;
            resultPanel.innerHTML = `<h3>Ticket reservation recorded</h3><p>Ticket record #${escapeHtml(result.ticket_id)} · Ticket code: <strong>${escapeHtml(result.ticket_code)}</strong></p>
                <p>${escapeHtml(result.payment_note)} · Total: ${money(result.total)}</p>
                <img class="ticket-qr" src="${escapeHtml(result.qr_url)}" alt="QR code for ticket ${escapeHtml(result.ticket_code)}">
                <p>Save this pass for entry. Staff can check it in from the admin dashboard.</p>`;
            selectedSeats = [];
            ticketForm.reset();
            await loadConcerts();
            const refreshedConcerts = await api("/api/concerts");
            openSeatPanel(refreshedConcerts.find((concert) => concert.id === data.concert_id));
            resultPanel.hidden = false;
            resultPanel.scrollIntoView({ behavior: "smooth", block: "center" });
        } catch (error) {
            showToast(error.message);
        }
    });
}

const waitlistForm = document.getElementById("waitlist-form");
if (waitlistForm) {
    waitlistForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const concertId = waitlistForm.elements.concert_id.value;
        try {
            const result = await api(`/api/concerts/${concertId}/waitlist`, { method: "POST", body: formBody(waitlistForm) });
            showToast(result.message);
            waitlistForm.reset();
            waitlistForm.hidden = true;
        } catch (error) {
            showToast(error.message);
        }
    });
}

async function loadGuests() {
    const container = document.getElementById("guest-list");
    if (!container) return;
    try {
        const guests = await api("/api/features/guests");
        renderList(container, guests, (guest) => `<div class="data-row"><div><strong>${escapeHtml(guest.name)}</strong><small>${escapeHtml(guest.email || guest.phone || "")}</small></div>
            <select class="rsvp-select" data-id="${guest.id}" aria-label="RSVP for ${escapeHtml(guest.name)}">
                ${["Pending", "Accepted", "Declined"].map((status) => `<option ${guest.rsvp === status ? "selected" : ""}>${status}</option>`).join("")}
            </select><button class="icon-button guest-delete" data-id="${guest.id}" type="button" aria-label="Remove guest">×</button></div>`);
        container.querySelectorAll(".rsvp-select").forEach((select) => select.addEventListener("change", async () => {
            try {
                await api(`/api/features/guests/${select.dataset.id}`, {
                    method: "PATCH", headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ rsvp: select.value }),
                });
            } catch (error) { showToast(error.message); }
        }));
        container.querySelectorAll(".guest-delete").forEach((button) => button.addEventListener("click", async () => {
            try { await api(`/api/features/guests/${button.dataset.id}`, { method: "DELETE" }); loadGuests(); }
            catch (error) { showToast(error.message); }
        }));
    } catch (error) {
        container.textContent = error.message;
    }
}

const guestForm = document.getElementById("guest-form");
if (guestForm) {
    guestForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
            await api("/api/features/guests", { method: "POST", body: formBody(guestForm) });
            guestForm.reset();
            loadGuests();
        } catch (error) { showToast(error.message); }
    });
    loadGuests();
}

const checklistForm = document.getElementById("checklist-form");
async function loadChecklist() {
    const container = document.getElementById("checklist-list");
    if (!container) return;
    try {
        const tasks = await api("/api/features/checklist");
        renderList(container, tasks, (task) => `<div class="data-row checklist-row">
            <label class="${task.done ? "is-done" : ""}"><input type="checkbox" data-id="${task.id}" ${task.done ? "checked" : ""}> ${escapeHtml(task.task)}</label>
            <button class="icon-button checklist-delete" data-id="${task.id}" type="button" aria-label="Delete task">×</button></div>`);
        container.querySelectorAll('input[type="checkbox"]').forEach((checkbox) => checkbox.addEventListener("change", async () => {
            try {
                await api(`/api/features/checklist/${checkbox.dataset.id}`, {
                    method: "PATCH", headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ done: checkbox.checked }),
                });
                loadChecklist();
            } catch (error) { showToast(error.message); }
        }));
        container.querySelectorAll(".checklist-delete").forEach((button) => button.addEventListener("click", async () => {
            try { await api(`/api/features/checklist/${button.dataset.id}`, { method: "DELETE" }); loadChecklist(); }
            catch (error) { showToast(error.message); }
        }));
    } catch (error) {
        container.textContent = error.message;
    }
}
if (checklistForm) {
    checklistForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
            await api("/api/features/checklist", { method: "POST", body: formBody(checklistForm) });
            checklistForm.reset();
            loadChecklist();
        } catch (error) { showToast(error.message); }
    });
    loadChecklist();
}

const reviewForm = document.getElementById("review-form");
async function loadReviews() {
    const container = document.getElementById("review-list");
    if (!container) return;
    try {
        const reviews = await api("/api/features/reviews");
        renderList(container, reviews, (review) => `<article class="review-row"><div><strong>${escapeHtml(review.subject)}</strong>
            <span class="sentiment-badge sentiment-${review.sentiment.toLowerCase()}">${escapeHtml(review.sentiment)}</span></div>
            <p>${escapeHtml(review.comment)}</p><small>${escapeHtml(review.module)} · ${escapeHtml(review.rating)}/5</small></article>`);
    } catch (error) {
        container.textContent = error.message;
    }
}
if (reviewForm) {
    reviewForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
            const result = await api("/api/features/reviews", { method: "POST", body: formBody(reviewForm) });
            document.getElementById("sentiment-result").textContent = `Demo Predictions · keyword sentiment: ${result.sentiment}`;
            loadReviews();
        } catch (error) { showToast(error.message); }
    });
    loadReviews();
}

const shareButton = document.getElementById("invitation-share-button");
if (shareButton) {
    shareButton.addEventListener("click", () => {
        document.getElementById("invitation-form").scrollIntoView({ behavior: "smooth", block: "center" });
        showToast("Create an invitation above, then share it with your guest list.");
    });
}

async function loadAdminSummary() {
    if (portal?.dataset.admin !== "true") return;
    try {
        const summary = await api("/api/admin/summary");
        const metrics = [
            ["Event bookings", summary.event_bookings],
            ["Estimated event guests", summary.estimated_event_guests],
            ["Concert tickets", summary.concert_tickets],
            ["Estimated Revenue", money(summary.estimated_revenue)],
            ["Positive feedback", `${summary.positive_feedback_percent}%`],
        ];
        document.getElementById("admin-summary").innerHTML = metrics.map(([label, value]) =>
            `<article class="metric-card"><span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong></article>`).join("");
        renderList(document.getElementById("admin-concerts"), summary.concerts, (concert) =>
            `<div class="data-row"><div><strong>${escapeHtml(concert.title)} · ${escapeHtml(concert.artist)}</strong>
            <small>${escapeHtml(concert.city)} · ${escapeHtml(concert.booked)} tickets sold · ${escapeHtml(concert.demand_percent)}% current demand</small></div>
            <span>Demo Predictions · attendance estimate: ${escapeHtml(concert.predicted_attendance)}</span></div>`);
    } catch (error) {
        document.getElementById("admin-summary").textContent = error.message;
    }
}
loadAdminSummary();

const checkinForm = document.getElementById("checkin-form");
if (checkinForm) {
    checkinForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const code = checkinForm.elements.ticket_code.value.trim();
        try {
            const result = await api(`/api/tickets/${encodeURIComponent(code)}/check-in`, { method: "POST" });
            document.getElementById("operations-result").textContent = result.message;
            checkinForm.reset();
        } catch (error) {
            document.getElementById("operations-result").textContent = error.message;
        }
    });
}

const cancelTicketForm = document.getElementById("cancel-ticket-form");
if (cancelTicketForm) {
    cancelTicketForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
            const result = await api(`/api/concert-tickets/${cancelTicketForm.elements.ticket_id.value}/cancel`, { method: "POST" });
            document.getElementById("operations-result").textContent = result.waitlist_alert
                ? `Cancelled. Waitlist alert queued for ${result.waitlist_alert.name} (${result.waitlist_alert.email}). ${result.waitlist_alert.message}`
                : result.message;
            loadAdminSummary();
        } catch (error) {
            document.getElementById("operations-result").textContent = error.message;
        }
    });
}
