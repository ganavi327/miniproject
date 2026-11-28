const dashboardRoot = document.body.dataset.dashboard;
const dashboardCharts = new Map();
const escapeText = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[char]));
const smsStatusLabel = (status) => ({
    pending: "Pending", accepted: "Accepted", delivered: "Delivered",
    failed: "Failed", skipped: "Skipped",
}[status] || status);

function statusBadgeHtml(status) {
    const raw = String(status || "—");
    const slug = raw.toLowerCase().replace(/[^a-z0-9]+/g, "-");
    return `<span class="badge-status is-${escapeText(slug)}">${escapeText(raw)}</span>`;
}

async function dashboardApi(url, options = {}) {
    const headers = new Headers(options.headers || {});
    const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content;
    if (csrfToken && !["GET", "HEAD", "OPTIONS"].includes((options.method || "GET").toUpperCase())) {
        headers.set("X-CSRFToken", csrfToken);
    }
    const response = await fetch(url, { ...options, headers });
    const contentType = response.headers.get("content-type") || "";
    const result = contentType.includes("application/json") ? await response.json() : {};
    if (!response.ok) throw new Error(result.message || `Request failed (${response.status}).`);
    return result;
}

function dashboardToast(message) {
    const toast = document.getElementById("toast");
    if (!toast) return;
    toast.textContent = message;
    toast.classList.add("show");
    window.setTimeout(() => toast.classList.remove("show"), 3600);
}

function formValues(form) {
    return Object.fromEntries(new FormData(form).entries());
}

function formatCurrency(value) {
    return new Intl.NumberFormat("en-IN", {
        style: "currency", currency: "INR", maximumFractionDigits: 0,
    }).format(Number(value || 0));
}

function renderMetricCards(containerId, cards) {
    const container = document.getElementById(containerId);
    if (!container) return;
    container.innerHTML = cards.map(([label, value, icon, accent]) =>
        `<div class="col-6 col-md-4 col-xl-3">
            <div class="metric-card ${escapeText(accent || "")}">
                <div class="metric-head"><span>${escapeText(label)}</span><span class="metric-icon" aria-hidden="true">${icon || "✦"}</span></div>
                <strong>${escapeText(value)}</strong>
            </div>
        </div>`
    ).join("");
}

function renderChart(canvasId, type, labels, values, label, currency = false) {
    const canvas = document.getElementById(canvasId);
    if (!canvas) return;
    const safeLabels = labels && labels.length ? labels : ["No data"];
    const safeValues = values && values.length ? values : [0];

    if (typeof Chart === "undefined") {
        const width = Math.max(280, canvas.clientWidth || 320);
        const height = 240;
        const ratio = window.devicePixelRatio || 1;
        canvas.width = width * ratio;
        canvas.height = height * ratio;
        const context = canvas.getContext("2d");
        context.scale(ratio, ratio);
        context.clearRect(0, 0, width, height);
        const palette = ["#6d54d8", "#3b6ef5", "#0ea5a4", "#d97706", "#ec4899"];
        const max = Math.max(1, ...safeValues.map(Number));
        const rows = Math.max(1, safeValues.length);
        safeValues.forEach((value, index) => {
            const y = 16 + index * (height - 30) / rows;
            const barWidth = Math.max(4, (width - 175) * Number(value) / max);
            context.fillStyle = palette[index % palette.length];
            context.fillRect(118, y + 3, barWidth, 14);
            context.fillStyle = "#334155";
            context.font = "600 11px system-ui, sans-serif";
            context.fillText(String(safeLabels[index] ?? "").slice(0, 16), 6, y + 14);
            context.fillText(currency ? formatCurrency(value) : String(value), 126 + barWidth, y + 14);
        });
        return;
    }

    if (dashboardCharts.has(canvasId)) dashboardCharts.get(canvasId).destroy();
    const chart = new Chart(canvas, {
        type,
        data: {
            labels: safeLabels,
            datasets: [{
                label,
                data: safeValues,
                backgroundColor: type === "line"
                    ? "rgba(109, 84, 216, 0.16)"
                    : ["#6d54d8", "#3b6ef5", "#10b981", "#f59e0b", "#ec4899", "#8b5cf6"],
                borderColor: type === "doughnut" ? "#ffffff" : "#6d54d8",
                borderWidth: 2,
                borderRadius: type === "bar" ? 8 : 0,
                fill: type === "line",
                tension: 0.35,
            }],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: { display: type === "doughnut", position: "bottom" },
                tooltip: {
                    callbacks: {
                        label: (context) => `${label}: ${currency
                            ? formatCurrency(context.parsed.y)
                            : context.formattedValue}`,
                    },
                },
            },
            scales: type === "doughnut" ? {} : {
                y: { beginAtZero: true, grid: { color: "#eef2f7" }, ticks: { color: "#64748b" } },
                x: { grid: { display: false }, ticks: { color: "#64748b" } },
            },
        },
    });
    dashboardCharts.set(canvasId, chart);
}

async function loadTopbarNotifications() {
    const list = document.getElementById("topbar-notif-list");
    const badge = document.getElementById("topbar-notif-count");
    if (!list || !badge) return;
    try {
        const items = await dashboardApi("/api/notifications");
        badge.textContent = String(items.length);
        list.innerHTML = items.slice(0, 6).map((item) =>
            `<div class="notif-mini-item">
                <strong>${escapeText(item.title)}</strong>
                <small>${escapeText(item.detail)}</small>
            </div>`
        ).join("") || '<p class="small text-muted mb-0">No recent notifications.</p>';
        const adminNotifs = document.getElementById("admin-notifications");
        if (adminNotifs) {
            adminNotifs.innerHTML = items.slice(0, 8).map((item) =>
                `<div class="data-row"><div><strong>${escapeText(item.title)}</strong><small>${escapeText(item.detail)}</small></div>${statusBadgeHtml(item.status)}</div>`
            ).join("") || '<p class="text-muted mb-0">No recent notifications yet.</p>';
        }
    } catch {
        // Ignore silent background notification refresh failure
    }
}

/* ==================== ADMIN DASHBOARD ==================== */
async function loadAdminSummary() {
    const data = await dashboardApi("/api/admin/summary");
    renderMetricCards("admin-metrics", [
        ["Total Customers", data.total_customers, "♙", ""],
        ["Total Events", data.total_events, "✦", "accent-blue"],
        ["Total Concerts", data.total_concerts, "♫", "accent-teal"],
        ["Total Bookings", data.total_bookings, "▤", "accent-amber"],
        ["Total Revenue (Est.)", formatCurrency(data.estimated_revenue), "₹", "accent-teal"],
        ["Pending Requests", data.pending_requests, "◷", "accent-rose"],
        ["Active Employees", data.total_employees, "✓", "accent-blue"],
        ["Event Expenses", formatCurrency(data.estimated_expenses), "♧", "accent-amber"],
    ]);

    const concertNames = data.concert_bookings.concert_names || {};
    renderChart("events-chart", "bar", data.popular_events.labels, data.popular_events.values, "Bookings");
    renderChart(
        "concerts-chart",
        "bar",
        data.concert_bookings.labels.map((id) => concertNames[id] || `Concert ${id}`),
        data.concert_bookings.values,
        "Tickets",
    );
    renderChart("monthly-chart", "line", data.monthly_bookings.labels, data.monthly_bookings.values, "Bookings");
    renderChart("revenue-chart", "line", data.monthly_revenue.labels, data.monthly_revenue.values, "Estimated revenue", true);
    renderChart("comparison-chart", "bar", ["Event bookings", "Concert tickets"], [data.event_bookings, data.concert_tickets], "Count");
    renderChart("sentiment-chart", "doughnut", data.sentiment.labels, data.sentiment.values, "Reviews");

    const countdownBox = document.getElementById("admin-countdowns");
    if (countdownBox) {
        const today = new Date(new Date().toDateString());
        const upcomingConcerts = (data.concerts || [])
            .filter((item) => {
                const dt = new Date(`${item.event_date}T00:00:00`);
                return !Number.isNaN(dt.getTime()) && dt >= today;
            })
            .sort((a, b) => a.event_date.localeCompare(b.event_date))
            .slice(0, 6);
        countdownBox.innerHTML = upcomingConcerts.map((item) => {
            const days = Math.max(0, Math.ceil((new Date(`${item.event_date}T00:00:00`) - today) / 86400000));
            return `<div class="data-row">
                <div><strong>${escapeText(item.title)} · ${escapeText(item.artist)}</strong><small>${escapeText(item.event_date)} · ${escapeText(item.city)} · ${escapeText(item.booked)}/${escapeText(item.capacity)} sold</small></div>
                <span class="countdown-chip">${days === 0 ? "Today" : `${days} day(s)`}</span>
            </div>`;
        }).join("") || '<p class="text-muted mb-0">No upcoming concerts scheduled.</p>';
    }

    const syncLabel = document.getElementById("admin-live-sync");
    if (syncLabel) {
        syncLabel.textContent = `Updated ${new Date().toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" })}`;
    }
}

let adminData = {
    events: [], artists: [], concerts: [], users: [], smsDeliveries: [],
    vendors: [], expenses: [], tasks: [], reviews: [], activity: {},
    bookings: { event_bookings: [], concert_bookings: [] },
};

async function loadAdminRecords() {
    const [events, artists, concerts, users, smsDeliveries, bookings, vendors, expenses, tasks, reviews, activity] = await Promise.all([
        dashboardApi("/api/admin/events"),
        dashboardApi("/api/admin/artists"),
        dashboardApi("/api/admin/concerts"),
        dashboardApi("/api/admin/users"),
        dashboardApi("/api/admin/sms-deliveries"),
        dashboardApi("/api/admin/bookings"),
        dashboardApi("/api/admin/vendors"),
        dashboardApi("/api/admin/expenses"),
        dashboardApi("/api/admin/tasks"),
        dashboardApi("/api/admin/reviews"),
        dashboardApi("/api/admin/activity"),
    ]);
    adminData = { events, artists, concerts, users, smsDeliveries, bookings, vendors, expenses, tasks, reviews, activity };

    document.getElementById("admin-events").innerHTML = events.filter((item) => item.active).map((item) =>
        `<tr><td><strong>${escapeText(item.name)}</strong></td><td>${escapeText(item.description)}</td><td>${escapeText(item.image_path)}</td>
        <td><div class="action-buttons"><button class="btn btn-sm btn-outline-secondary" data-action="edit-event" data-id="${item.id}">Edit</button><button class="btn btn-sm btn-outline-danger" data-action="archive-event" data-id="${item.id}">Archive</button></div></td></tr>`
    ).join("") || '<tr><td colspan="4">No active event types.</td></tr>';

    document.getElementById("admin-artists").innerHTML = artists.filter((item) => item.active).map((item) =>
        `<tr><td><strong>${escapeText(item.name)}</strong></td><td>${escapeText(item.genre)}</td><td>${escapeText(item.bio)}</td><td>${escapeText(item.popularity)}</td>
        <td><div class="action-buttons"><button class="btn btn-sm btn-outline-secondary" data-action="edit-artist" data-id="${item.id}">Edit</button><button class="btn btn-sm btn-outline-danger" data-action="archive-artist" data-id="${item.id}">Archive</button></div></td></tr>`
    ).join("") || '<tr><td colspan="5">No active artist profiles.</td></tr>';

    document.getElementById("admin-concerts").innerHTML = concerts.filter((item) => item.active).map((item) =>
        `<tr><td><strong>${escapeText(item.title)}</strong></td><td>${escapeText(item.artist)}</td><td>${escapeText(item.event_date)} ${escapeText(item.event_time)}</td>
        <td>${escapeText(item.venue)}, ${escapeText(item.city)}</td><td>${escapeText(item.capacity)} / ${formatCurrency(item.base_price)}</td>
        <td><div class="action-buttons"><button class="btn btn-sm btn-outline-secondary" data-action="edit-concert" data-id="${item.id}">Edit</button><button class="btn btn-sm btn-outline-danger" data-action="archive-concert" data-id="${item.id}">Archive</button></div></td></tr>`
    ).join("") || '<tr><td colspan="6">No active concerts.</td></tr>';

    document.getElementById("admin-users").innerHTML = users.map((item) =>
        `<tr><td><strong>${escapeText(item.full_name)}</strong></td><td>${escapeText(item.email)}</td><td>${escapeText(item.phone)}</td><td>${escapeText(item.role)}</td><td>${statusBadgeHtml(item.status)}</td>
        <td><div class="action-buttons"><button class="btn btn-sm btn-outline-secondary" data-action="edit-user" data-id="${item.id}">Edit</button><button class="btn btn-sm btn-outline-danger" data-action="deactivate-user" data-id="${item.id}">Deactivate</button></div></td></tr>`
    ).join("") || '<tr><td colspan="6">No accounts found.</td></tr>';

    document.getElementById("admin-sms-deliveries").innerHTML = smsDeliveries.map((item) =>
        `<tr><td>${escapeText(item.created_at)}</td><td>${escapeText(item.customer_name || "Unavailable")}</td>
        <td>${escapeText(item.recipient)}</td><td>${escapeText(item.purpose)} / ${escapeText(item.related_type || "—")} #${escapeText(item.related_id || "—")}</td>
        <td>${escapeText(item.provider_status || "—")}</td><td>${escapeText(item.attempt_count)}</td>
        <td>${escapeText(item.message_sid || "—")}</td>
        <td>${escapeText(item.error_code || "")} ${escapeText(item.error_message || "")}</td>
        <td>${statusBadgeHtml(smsStatusLabel(item.status))}</td></tr>`
    ).join("") || '<tr><td colspan="9">No SMS delivery attempts yet.</td></tr>';

    document.getElementById("admin-reviews").innerHTML = reviews.map((item) =>
        `<tr><td><strong>${escapeText(item.customer_name)}</strong></td><td>${escapeText(item.module)} · ${escapeText(item.subject)}</td>
        <td>${escapeText(item.rating)} / 5</td><td>${escapeText(item.comment)}</td>
        <td>${statusBadgeHtml(item.sentiment)}</td><td>${escapeText(item.created_at)}</td></tr>`
    ).join("") || '<tr><td colspan="6">No customer feedback yet.</td></tr>';

    document.getElementById("admin-vendors").innerHTML = vendors.map((item) =>
        `<tr><td><strong>${escapeText(item.name)}</strong></td><td>${escapeText(item.category)}</td>
        <td>${escapeText(item.phone || "—")}<br><small>${escapeText(item.email || "—")}</small></td>
        <td>${escapeText(item.service_area || "—")}</td><td>${escapeText(item.rating)} / 5</td>
        <td>${formatCurrency(item.estimated_price)}</td>
        <td><div class="action-buttons"><button class="btn btn-sm btn-outline-secondary" data-action="edit-vendor" data-id="${item.id}">Edit</button><button class="btn btn-sm btn-outline-danger" data-action="archive-vendor" data-id="${item.id}">Archive</button></div></td></tr>`
    ).join("") || '<tr><td colspan="7">No active vendors yet.</td></tr>';

    const expenseTotal = expenses.reduce((sum, item) => sum + Number(item.amount || 0), 0);
    const expenseTotalBadge = document.getElementById("admin-expense-total");
    if (expenseTotalBadge) expenseTotalBadge.textContent = `Total Spent: ${formatCurrency(expenseTotal)}`;
    const expenseVendor = document.getElementById("expense-vendor");
    if (expenseVendor) {
        expenseVendor.innerHTML = '<option value="">No vendor</option>' + vendors.map((v) =>
            `<option value="${v.id}">${escapeText(v.name)} (${escapeText(v.category)})</option>`
        ).join("");
    }

    document.getElementById("admin-expenses").innerHTML = expenses.map((item) =>
        `<tr><td><strong>${escapeText(item.event_name)}</strong></td><td>${escapeText(item.category)}</td>
        <td>${escapeText(item.description || "—")}</td><td>${escapeText(item.vendor_name || "—")}</td>
        <td>${formatCurrency(item.amount)}</td><td>${escapeText(item.spent_on)}</td>
        <td>${escapeText(item.created_by_name || "—")}</td>
        <td><button class="btn btn-sm btn-outline-danger" data-action="delete-expense" data-id="${item.id}">Remove</button></td></tr>`
    ).join("") || '<tr><td colspan="8">No event expenses recorded.</td></tr>';

    document.getElementById("admin-tasks").innerHTML = tasks.map((item) =>
        `<tr><td><strong>${escapeText(item.employee_name)}</strong></td>
        <td><strong>${escapeText(item.title)}</strong><br><small>${escapeText(item.event_type || item.description || "General task")}</small></td>
        <td>${escapeText(item.due_date || "—")}</td>
        <td><select class="form-select form-select-sm" data-action="update-task-status" data-id="${item.id}" aria-label="Task status">
            ${["Pending", "In Progress", "Completed"].map((status) => `<option ${item.status === status ? "selected" : ""}>${status}</option>`).join("")}
        </select></td>
        <td><button class="btn btn-sm btn-outline-danger" data-action="delete-task" data-id="${item.id}">Remove</button></td></tr>`
    ).join("") || '<tr><td colspan="5">No tasks assigned yet.</td></tr>';

    const employeeSelect = document.getElementById("task-employee");
    employeeSelect.innerHTML = '<option value="">Choose employee</option>' + users
        .filter((user) => user.role === "employee" && user.status === "Active")
        .map((user) => `<option value="${user.id}">${escapeText(user.full_name)}</option>`).join("");
    const bookingSelect = document.getElementById("task-booking");
    bookingSelect.innerHTML = '<option value="">No linked event booking</option>' + bookings.event_bookings
        .map((item) => `<option value="${item.id}">#${item.id} · ${escapeText(item.event_type)} · ${escapeText(item.customer_name)}</option>`).join("");

    const activeEmployeeCount = document.getElementById("active-employee-count");
    activeEmployeeCount.textContent = `${activity.active_employees} active employee(s) · ${activity.checkins.length} recent recorded check-in(s)`;
    document.getElementById("admin-activity").innerHTML = activity.checkins.map((item) =>
        `<tr><td><strong>${escapeText(item.employee_name)}</strong></td><td>${escapeText(item.concert_title)}</td>
        <td>${escapeText(item.customer_name)}</td><td>${escapeText(item.ticket_code)}</td>
        <td>${escapeText(item.checked_in_at)}</td></tr>`
    ).join("") || '<tr><td colspan="5">No employee check-ins have been recorded yet.</td></tr>';

    renderAdminBookings(bookings);
}

function renderAdminBookings(bookings) {
    document.getElementById("admin-event-bookings").innerHTML = bookings.event_bookings.map((item) =>
        `<tr><td>#${escapeText(item.id)}</td><td><strong>${escapeText(item.customer_name)}</strong></td>
        <td>${escapeText(item.email || "—")}<br><small>${escapeText(item.phone || "—")}</small></td>
        <td>${escapeText(item.event_type)}</td><td>${escapeText(item.event_date || "—")}</td>
        <td>${escapeText(item.guests ?? "—")}</td>
        <td>${escapeText(item.venue_option)}${item.location ? `<br><small>${escapeText(item.location)}</small>` : ""}</td>
        <td><select class="form-select form-select-sm" data-action="update-booking-status" data-id="${item.id}" aria-label="Booking status">
            ${["Pending", "Confirmed", "Completed", "Cancelled"].map((s) => `<option ${item.status === s ? "selected" : ""}>${s}</option>`).join("")}
        </select></td>
        <td>${escapeText(item.created_at || "—")}</td></tr>`
    ).join("") || '<tr><td colspan="9">No event bookings yet.</td></tr>';

    document.getElementById("admin-concert-bookings").innerHTML = bookings.concert_bookings.map((item) =>
        `<tr><td>#${escapeText(item.id)}</td><td><strong>${escapeText(item.customer_name)}</strong></td>
        <td>${escapeText(item.email || "—")}<br><small>${escapeText(item.phone || "—")}</small></td>
        <td>${escapeText(item.concert_title)}</td>
        <td>${escapeText(item.event_date)} ${escapeText(item.event_time)}</td>
        <td>${escapeText(item.category)}<br><small>${escapeText(item.seat_numbers)}</small></td>
        <td>${escapeText(item.quantity)}</td>
        <td>${formatCurrency(item.total)}<br><small>${escapeText(item.payment_status)}</small></td>
        <td>${statusBadgeHtml(item.status)}</td><td><code>${escapeText(item.ticket_code)}</code></td>
        <td>${escapeText(item.created_at || "—")}</td></tr>`
    ).join("") || '<tr><td colspan="11">No concert bookings yet.</td></tr>';
}

function fillForm(form, record) {
    if (!form || !record) return;
    for (const [key, value] of Object.entries(record)) {
        if (form.elements.namedItem(key)) form.elements.namedItem(key).value = value ?? "";
    }
    form.scrollIntoView({ behavior: "smooth", block: "center" });
}

async function saveAdminForm(form, endpoint) {
    if (!form) return;
    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const values = formValues(form);
        const id = values.id;
        delete values.id;
        try {
            await dashboardApi(id ? `${endpoint}/${id}` : endpoint, {
                method: id ? "PATCH" : "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(values),
            });
            form.reset();
            if (form.elements.namedItem("id")) form.elements.namedItem("id").value = "";
            dashboardToast("Saved successfully.");
            await Promise.all([loadAdminRecords(), loadAdminSummary(), loadTopbarNotifications()]);
        } catch (error) {
            dashboardToast(error.message);
        }
    });
}

async function handleAdminAction(button) {
    const id = Number(button.dataset.id);
    const action = button.dataset.action;
    const recordsByAction = {
        "edit-event": ["events", "event-form"],
        "edit-artist": ["artists", "artist-form"],
        "edit-concert": ["concerts", "concert-form"],
        "edit-user": ["users", "user-form"],
        "edit-vendor": ["vendors", "vendor-form"],
    };
    if (recordsByAction[action]) {
        const [collection, formId] = recordsByAction[action];
        fillForm(document.getElementById(formId), adminData[collection].find((item) => item.id === id));
        return;
    }
    const actions = {
        "archive-event": ["/api/admin/events/", "Archive this event type?"],
        "archive-artist": ["/api/admin/artists/", "Archive this artist profile?"],
        "archive-concert": ["/api/admin/concerts/", "Archive this concert?"],
        "deactivate-user": ["/api/admin/users/", "Deactivate this account?"],
        "archive-vendor": ["/api/admin/vendors/", "Archive this vendor?"],
        "delete-expense": ["/api/admin/expenses/", "Remove this expense record?"],
        "delete-task": ["/api/admin/tasks/", "Remove this assigned task?"],
    };
    if (!actions[action] || !window.confirm(actions[action][1])) return;
    try {
        await dashboardApi(`${actions[action][0]}${id}`, { method: "DELETE" });
        await Promise.all([loadAdminRecords(), loadAdminSummary(), loadTopbarNotifications()]);
        dashboardToast("Updated.");
    } catch (error) {
        dashboardToast(error.message);
    }
}

/* ==================== CUSTOMER DASHBOARD ==================== */
async function loadCustomerExploreEvents() {
    const container = document.getElementById("customer-explore-events");
    if (!container) return;
    const events = await dashboardApi("/api/events");
    container.innerHTML = events.map((ev) =>
        `<div class="col-md-4 col-xl-3">
            <article class="explore-event-card">
                <span class="badge-status">Event Package</span>
                <h3 class="h6 mt-1 mb-0">${escapeText(ev.name)}</h3>
                <p class="small text-muted mb-2">${escapeText(ev.description)}</p>
                <div class="d-flex flex-wrap gap-2 mt-auto">
                    <button class="btn btn-sm btn-dark" type="button" data-action="quick-book-event" data-name="${escapeText(ev.name)}">Book Event</button>
                    <a class="btn btn-sm btn-outline-primary" href="/planner">Plan</a>
                </div>
            </article>
        </div>`
    ).join("") || '<div class="col-12"><p class="text-muted mb-0">No active events available.</p></div>';

    const budgetSelect = document.getElementById("budget-event-type");
    if (budgetSelect && events.length) {
        budgetSelect.innerHTML = events.map((ev) => `<option value="${escapeText(ev.name)}">${escapeText(ev.name)}</option>`).join("");
    }
}

async function loadCustomerHistory() {
    const data = await dashboardApi("/api/customer/history");
    document.getElementById("customer-bookings").innerHTML = data.event_bookings.map((item) =>
        `<tr><td>#${escapeText(item.id)}</td><td><strong>${escapeText(item.event_type)}</strong></td><td>${escapeText(item.date || "—")}</td>
        <td>${escapeText(item.guests ?? "—")}</td><td>${statusBadgeHtml(item.status)}</td>
        <td>${item.status !== "Cancelled" ? `<button class="btn btn-sm btn-outline-danger" data-action="cancel-booking" data-id="${item.id}">Cancel</button>` : ""}</td></tr>`
    ).join("") || '<tr><td colspan="6">No event bookings yet. Explore events above to book one!</td></tr>';

    document.getElementById("customer-tickets").innerHTML = data.concert_tickets.map((item) =>
        `<tr><td><strong>${escapeText(item.concert_title)}</strong></td><td>${escapeText(item.event_date)} ${escapeText(item.event_time)}</td>
        <td>${escapeText(item.category)}</td><td>${escapeText(item.seat_numbers)}</td><td>${formatCurrency(item.total)}</td>
        <td>${statusBadgeHtml(item.status)}</td>
        <td>${item.status !== "Cancelled" ? `<div class="action-buttons"><button class="btn btn-sm btn-outline-primary" type="button" data-action="view-qr" data-code="${escapeText(item.ticket_code)}" data-title="${escapeText(item.concert_title)}">View QR</button><button class="btn btn-sm btn-outline-danger" data-action="cancel-ticket" data-id="${item.id}">Cancel</button></div>` : ""}</td></tr>`
    ).join("") || '<tr><td colspan="7">No concert tickets yet. <a href="/concerts">Browse live concerts</a>.</td></tr>';

    document.getElementById("customer-notifications").innerHTML = data.notifications.map((item) =>
        `<div class="data-row"><div><strong>${escapeText(item.channel)}</strong><small>${escapeText(item.message)}</small></div>${statusBadgeHtml(item.status)}</div>`
    ).join("") || '<p class="text-muted mb-0">No notifications yet.</p>';

    document.getElementById("customer-sms-deliveries").innerHTML = data.sms_deliveries.map((item) =>
        `<tr><td>${escapeText(item.purpose)}</td><td>${escapeText(item.related_id || "—")}</td>
        <td>${escapeText(item.provider_status || "—")}</td><td>${statusBadgeHtml(smsStatusLabel(item.status))}</td><td>${escapeText(item.created_at)}</td></tr>`
    ).join("") || '<tr><td colspan="5">No SMS delivery attempts yet.</td></tr>';

    const activeEvents = data.event_bookings.filter((item) => item.status !== "Cancelled");
    const activeTickets = data.concert_tickets.filter((item) => item.status !== "Cancelled");
    const totalTickets = activeTickets.reduce((total, ticket) => total + Number(ticket.quantity || 0), 0);

    const loyaltyPoints = activeEvents.length * 10 + totalTickets * 5;
    renderMetricCards("customer-metrics", [
        ["Event Bookings", activeEvents.length, "✦", ""],
        ["Concert Tickets", totalTickets, "♫", "accent-blue"],
        ["Loyalty Points", `${loyaltyPoints} pts`, "★", "accent-amber"],
        ["Notifications", data.notifications.length + data.sms_deliveries.length, "◉", "accent-teal"],
    ]);

    const today = new Date(new Date().toDateString());
    const upcoming = [
        ...activeEvents.map((item) => ({ name: item.event_type, date: item.date, detail: `${item.guests || 0} guests` })),
        ...activeTickets.map((item) => ({ name: item.concert_title, date: item.event_date, detail: `${item.quantity} ticket(s)` })),
    ].filter((item) => {
        const eventDate = new Date(`${item.date || ""}T00:00:00`);
        return !Number.isNaN(eventDate.getTime()) && eventDate >= today;
    }).sort((a, b) => a.date.localeCompare(b.date));

    document.getElementById("event-countdowns").innerHTML = upcoming.map((item) => {
        const days = Math.max(0, Math.ceil((new Date(`${item.date}T00:00:00`) - today) / 86400000));
        return `<div class="data-row"><div><strong>${escapeText(item.name)}</strong><small>${escapeText(item.date)} · ${escapeText(item.detail)}</small></div><span class="countdown-chip">${days === 0 ? "Today" : `${days} day(s)`}</span></div>`;
    }).join("") || '<p class="text-muted mb-0">No upcoming event or concert bookings yet.</p>';
}

async function loadCustomerLoyalty() {
    const result = await dashboardApi("/api/customer/loyalty");
    const pts = Number(result.points || 0);
    const tier = pts >= 100 ? "Gold VIP" : pts >= 40 ? "Silver Member" : "Explorer";
    document.getElementById("loyalty-summary").innerHTML =
        `<div><strong>${escapeText(pts)} pts</strong><p class="mb-0">${escapeText(tier)} · ${escapeText(result.event_bookings)} event(s), ${escapeText(result.concert_tickets)} ticket(s)</p></div>
        <span class="small text-muted">${escapeText(result.message)}</span>`;
}

async function loadCustomerRecommendations(interests = "") {
    const query = new URLSearchParams({ interests });
    const data = await dashboardApi(`/api/customer/recommendations?${query}`);
    document.getElementById("recommendation-method").textContent = data.method;
    document.getElementById("customer-recommendations").innerHTML = data.recommendations.map((item) =>
        `<div class="col-md-4"><article class="recommendation-card h-100">
        <div>
            <span class="badge-status">Match · ${escapeText(item.similarity)}</span>
            <h3 class="h6 mt-2">${escapeText(item.name)}</h3>
            <p class="small text-muted mb-0">${escapeText(item.description)}</p>
        </div>
        <div class="d-flex flex-wrap gap-2 mt-3">
            <button class="btn btn-sm btn-outline-primary" data-action="add-recommended-event" data-id="${item.id}">Save</button>
            <button class="btn btn-sm btn-dark" data-action="quick-book-event" data-name="${escapeText(item.name)}">Book</button>
        </div>
        </article></div>`
    ).join("") || '<p class="text-muted">No event recommendations are available.</p>';
}

let wishlistOptions = { events: [], concerts: [] };
function updateWishlistOptions() {
    const form = document.getElementById("wishlist-form");
    if (!form) return;
    const itemType = form.elements.item_type.value;
    const select = form.elements.item_id;
    const selected = select.value;
    const options = itemType === "event" ? wishlistOptions.events : wishlistOptions.concerts;
    select.innerHTML = '<option value="">Choose something to save</option>' + options.map((item) =>
        `<option value="${item.id}">${escapeText(item.name)}${item.artist ? ` · ${escapeText(item.artist)}` : ""}</option>`
    ).join("");
    if (options.some((item) => String(item.id) === selected)) select.value = selected;
}

async function loadCustomerWishlist() {
    const result = await dashboardApi("/api/customer/wishlist");
    wishlistOptions = result.options;
    updateWishlistOptions();
    document.getElementById("customer-wishlist").innerHTML = result.items.map((item) =>
        `<div class="data-row"><div><strong>${escapeText(item.name)}</strong><small>${escapeText(item.item_type)} · Saved ${escapeText(item.created_at)}</small></div>
        <button class="btn btn-sm btn-outline-danger" data-action="remove-wishlist" data-id="${item.id}">Remove</button></div>`
    ).join("") || '<p class="text-muted mb-0">Your wishlist is empty. Save events or concerts to find them here.</p>';
}

function bindCustomerFeatures() {
    const recommendationForm = document.getElementById("event-recommendation-form");
    recommendationForm?.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
            await loadCustomerRecommendations(recommendationForm.elements.interests.value.trim());
        } catch (error) {
            dashboardToast(error.message);
        }
    });

    const budgetForm = document.getElementById("customer-budget-form");
    budgetForm?.addEventListener("submit", async (event) => {
        event.preventDefault();
        const values = formValues(budgetForm);
        try {
            const data = await dashboardApi("/api/features/planner", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(values),
            });
            document.getElementById("customer-budget-result").innerHTML = `
                <div class="budget-stat"><span>Estimated Cost</span><strong>${formatCurrency(data.predicted_budget)}</strong></div>
                <div class="budget-stat"><span>Expected Attendance</span><strong>${escapeText(data.predicted_attendance)} guests</strong></div>
                <div class="budget-stat"><span>Customer Segment</span><strong>${escapeText(data.customer_cluster)}</strong></div>
                <div class="budget-stat"><span>Readiness Score</span><strong>${escapeText(data.success_prediction)}%</strong></div>
            `;
        } catch (error) {
            dashboardToast(error.message);
        }
    });

    const quickBookPanel = document.getElementById("quick-book-panel");
    const quickBookForm = document.getElementById("customer-quick-book-form");
    document.getElementById("close-quick-book")?.addEventListener("click", () => {
        if (quickBookPanel) quickBookPanel.hidden = true;
    });
    quickBookForm?.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
            const result = await dashboardApi("/api/bookings", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(formValues(quickBookForm)),
            });
            dashboardToast(result.message);
            if (quickBookPanel) quickBookPanel.hidden = true;
            await Promise.all([loadCustomerHistory(), loadCustomerLoyalty(), loadTopbarNotifications()]);
        } catch (error) {
            dashboardToast(error.message);
        }
    });

    const profileForm = document.getElementById("customer-profile-form");
    profileForm?.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
            const res = await dashboardApi("/api/customer/profile", {
                method: "PATCH",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(formValues(profileForm)),
            });
            document.getElementById("profile-display-name").textContent = res.full_name;
            document.getElementById("profile-display-phone").textContent = res.phone;
            dashboardToast(res.message);
        } catch (error) {
            dashboardToast(error.message);
        }
    });

    const wishlistForm = document.getElementById("wishlist-form");
    wishlistForm?.elements.item_type.addEventListener("change", updateWishlistOptions);
    wishlistForm?.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
            await dashboardApi("/api/customer/wishlist", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    item_type: wishlistForm.elements.item_type.value,
                    item_id: wishlistForm.elements.item_id.value,
                }),
            });
            await loadCustomerWishlist();
            dashboardToast("Saved to your wishlist.");
        } catch (error) {
            dashboardToast(error.message);
        }
    });

    const qrModal = document.getElementById("qr-modal");
    document.getElementById("qr-modal-close")?.addEventListener("click", () => {
        if (qrModal) qrModal.hidden = true;
    });
    qrModal?.addEventListener("click", (event) => {
        if (event.target === qrModal) qrModal.hidden = true;
    });
}

function bindSmsPreferences() {
    const form = document.getElementById("sms-preferences-form");
    if (!form) return;
    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const result = document.getElementById("sms-preferences-result");
        const consent = form.elements.namedItem("sms_consent").checked;
        try {
            const response = await dashboardApi("/api/customer/sms-preferences", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ sms_consent: consent }),
            });
            result.textContent = response.message;
        } catch (error) {
            result.textContent = error.message;
        }
    });
}

/* ==================== EMPLOYEE DASHBOARD ==================== */
let cachedEmployeeOverview = null;

function renderEmployeeFeedback(filterSentiment = "") {
    const container = document.getElementById("employee-feedback");
    if (!container || !cachedEmployeeOverview) return;
    const rows = (cachedEmployeeOverview.feedback || []).filter(
        (item) => !filterSentiment || item.sentiment === filterSentiment
    );
    container.innerHTML = rows.map((item) =>
        `<div class="data-row flex-wrap">
            <div>
                <strong>${escapeText(item.customer_name)} · ${escapeText(item.subject)}</strong>
                <small>${escapeText(item.comment)} · ${escapeText(item.rating)} / 5 ${item.status ? `· ${escapeText(item.status)}` : ""}</small>
            </div>
            <div class="d-flex align-items-center gap-2">
                ${statusBadgeHtml(item.sentiment)}
                ${item.id ? `<button class="btn btn-sm btn-outline-primary" type="button" data-action="resolve-feedback" data-id="${item.id}">Mark Resolved</button>` : ""}
            </div>
        </div>`
    ).join("") || '<p class="text-muted mb-0">No matching feedback found.</p>';
}

async function loadEmployeeOverview() {
    const data = await dashboardApi("/api/employee/overview");
    cachedEmployeeOverview = data;
    const pending = data.event_bookings.filter((item) => item.status === "Pending").length;
    const activeTickets = data.concert_tickets.filter((item) => item.status !== "Cancelled");

    renderMetricCards("employee-metrics", [
        ["Event Bookings", data.event_bookings.length, "▤", ""],
        ["Pending Requests", pending, "◷", "accent-rose"],
        ["Concert Tickets", activeTickets.length, "♫", "accent-blue"],
        ["Customers", (data.customers || []).length, "♙", "accent-teal"],
    ]);

    document.getElementById("employee-bookings").innerHTML = data.event_bookings.map((item) =>
        `<tr><td><strong>${escapeText(item.name)}</strong></td><td>${escapeText(item.email || "—")}<br><small>${escapeText(item.phone || "—")}</small></td>
        <td>${escapeText(item.event_type)}</td><td>${escapeText(item.date || "—")}</td>
        <td>${escapeText(item.guests ?? "—")}</td><td>${escapeText(item.venue_option)}${item.location ? ` · ${escapeText(item.location)}` : ""}</td>
        <td>${statusBadgeHtml(item.status)}</td>
        <td><select class="form-select form-select-sm" data-action="update-booking-status" data-id="${item.id}" aria-label="Booking status">
            ${["Pending", "Confirmed", "Completed", "Cancelled"].map((s) => `<option ${item.status === s ? "selected" : ""}>${s}</option>`).join("")}
        </select></td></tr>`
    ).join("") || '<tr><td colspan="8">No event bookings.</td></tr>';

    document.getElementById("employee-tickets").innerHTML = data.concert_tickets.map((item) =>
        `<tr><td><strong>${escapeText(item.customer_name)}</strong></td><td>${escapeText(item.email)}<br><small>${escapeText(item.phone || "—")}</small></td>
        <td>${escapeText(item.concert_title)}</td><td>${escapeText(item.seat_numbers)}</td>
        <td><code>${escapeText(item.ticket_code)}</code></td><td>${statusBadgeHtml(item.status)}</td>
        <td>${item.checked_in
            ? statusBadgeHtml("Completed")
            : item.status !== "Cancelled"
                ? `<button class="btn btn-sm btn-outline-primary" type="button" data-action="quick-checkin" data-code="${escapeText(item.ticket_code)}">Check In</button>`
                : "Cancelled"}</td></tr>`
    ).join("") || '<tr><td colspan="7">No concert tickets.</td></tr>';

    const customersBody = document.getElementById("employee-customers");
    if (customersBody) {
        customersBody.innerHTML = (data.customers || []).map((c) =>
            `<tr><td><strong>${escapeText(c.full_name)}</strong></td><td>${escapeText(c.email)}</td>
            <td>${escapeText(c.phone)}</td><td>${c.sms_consent ? "Opted in" : "Off"}</td><td>${statusBadgeHtml(c.status)}</td></tr>`
        ).join("") || '<tr><td colspan="5">No customer accounts found.</td></tr>';
    }

    const updatesList = document.getElementById("employee-updates-list");
    if (updatesList) {
        updatesList.innerHTML = (data.event_updates || []).map((u) =>
            `<div class="data-row"><div><strong>${escapeText(u.event_name)}</strong><small>${escapeText(u.update_text)} · by ${escapeText(u.author_name || "Staff")}</small></div>${statusBadgeHtml(u.status)}</div>`
        ).join("") || '<p class="text-muted mb-0">No event updates posted yet.</p>';
    }

    document.getElementById("employee-vendors").innerHTML = data.vendors.map((item) =>
        `<tr><td><strong>${escapeText(item.name)}</strong></td><td>${escapeText(item.category)}</td>
        <td>${escapeText(item.phone || "—")}<br><small>${escapeText(item.email || "—")}</small></td>
        <td>${escapeText(item.service_area || "—")}</td><td>${escapeText(item.rating)} / 5</td>
        <td>${formatCurrency(item.estimated_price)}</td></tr>`
    ).join("") || '<tr><td colspan="6">No vendor details available.</td></tr>';

    document.getElementById("employee-expenses").innerHTML = data.expenses.map((item) =>
        `<tr><td><strong>${escapeText(item.event_name)}</strong></td><td>${escapeText(item.category)}</td>
        <td>${escapeText(item.description || "—")}</td><td>${escapeText(item.vendor_name || "—")}</td>
        <td>${formatCurrency(item.amount)}</td><td>${escapeText(item.spent_on)}</td>
        <td>${escapeText(item.created_by_name || "—")}</td></tr>`
    ).join("") || '<tr><td colspan="7">No event expenses recorded.</td></tr>';

    renderEmployeeFeedback(document.getElementById("employee-feedback-filter")?.value || "");

    const vendorSelect = document.getElementById("employee-expense-vendor");
    if (vendorSelect) {
        vendorSelect.innerHTML = '<option value="">No vendor</option>' + data.vendors.map((item) =>
            `<option value="${item.id}">${escapeText(item.name)}</option>`
        ).join("");
    }
    return data;
}

async function loadEmployeeTasks() {
    const tasks = await dashboardApi("/api/employee/tasks");
    document.getElementById("employee-tasks-list").innerHTML = tasks.map((item) =>
        `<div class="data-row"><div><strong>${escapeText(item.title)}</strong>
        <small>${escapeText(item.event_type || item.description || "General task")}
        ${item.event_date ? ` · Event date ${escapeText(item.event_date)}` : ""}
        ${item.due_date ? ` · Due ${escapeText(item.due_date)}` : ""}</small></div>
        <select class="form-select" style="max-width:155px" data-action="employee-task-status" data-id="${item.id}" aria-label="Update assigned task status">
            ${["Pending", "In Progress", "Completed"].map((status) => `<option ${item.status === status ? "selected" : ""}>${status}</option>`).join("")}
        </select></div>`
    ).join("") || '<p class="text-muted mb-0">No tasks are assigned to your account yet.</p>';
}

function bindEmployeeForms() {
    const updateForm = document.getElementById("employee-update-form");
    updateForm?.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
            const res = await dashboardApi("/api/employee/event-updates", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(formValues(updateForm)),
            });
            updateForm.reset();
            dashboardToast(res.message);
            await loadEmployeeOverview();
        } catch (error) {
            dashboardToast(error.message);
        }
    });
    document.getElementById("employee-feedback-filter")?.addEventListener("change", (event) => {
        renderEmployeeFeedback(event.target.value);
    });
}

/* ==================== QR SCANNER & OPERATIONS ==================== */
let qrCameraStream = null;
function stopQrScanner(message = "Scanner stopped.") {
    if (qrCameraStream) {
        qrCameraStream.getTracks().forEach((track) => track.stop());
        qrCameraStream = null;
    }
    const video = document.getElementById("qr-video");
    if (video) {
        video.pause();
        video.srcObject = null;
        video.hidden = true;
    }
    const button = document.getElementById("start-qr-scan");
    if (button) button.disabled = false;
    const result = document.getElementById("qr-scan-result");
    if (result && message) result.textContent = message;
}

async function checkInTicket(code) {
    if (!code) throw new Error("Enter or scan a ticket code.");
    const result = await dashboardApi(`/api/tickets/${encodeURIComponent(code)}/check-in`, { method: "POST" });
    const opResult = document.getElementById("operations-result");
    if (opResult) opResult.textContent = result.message;
    dashboardToast(result.message);
    const checkin = document.getElementById("checkin-form");
    if (checkin) checkin.reset();
    if (dashboardRoot === "employee") {
        await Promise.all([loadEmployeeOverview(), loadEmployeeTasks()]);
    } else {
        await Promise.all([loadAdminRecords(), loadAdminSummary()]);
    }
    return result;
}

async function startQrScanner() {
    const button = document.getElementById("start-qr-scan");
    const video = document.getElementById("qr-video");
    const result = document.getElementById("qr-scan-result");
    if (typeof BarcodeDetector === "undefined") {
        result.textContent = "This browser does not support built-in QR detection. Enter the ticket code manually.";
        return;
    }
    if (!navigator.mediaDevices?.getUserMedia) {
        result.textContent = "Camera access is unavailable in this browser. Enter the ticket code manually.";
        return;
    }
    button.disabled = true;
    try {
        qrCameraStream = await navigator.mediaDevices.getUserMedia({
            audio: false,
            video: { facingMode: { ideal: "environment" } },
        });
        video.srcObject = qrCameraStream;
        video.hidden = false;
        await video.play();
        result.textContent = "Point the camera at a Preravi ticket QR code.";
        const detector = new BarcodeDetector({ formats: ["qr_code"] });
        const scanFrame = async () => {
            if (!qrCameraStream) return;
            try {
                const codes = await detector.detect(video);
                if (codes.length && codes[0].rawValue) {
                    const ticketCode = codes[0].rawValue.trim();
                    stopQrScanner(`QR detected: ${ticketCode}`);
                    await checkInTicket(ticketCode);
                    return;
                }
            } catch (error) {
                stopQrScanner(`QR scan failed: ${error.message}`);
                return;
            }
            window.requestAnimationFrame(scanFrame);
        };
        window.requestAnimationFrame(scanFrame);
    } catch (error) {
        stopQrScanner(`Camera unavailable: ${error.message}. Enter the ticket code manually.`);
    }
}

async function bindTicketOperations() {
    const checkin = document.getElementById("checkin-form");
    if (checkin) checkin.addEventListener("submit", async (event) => {
        event.preventDefault();
        const code = new FormData(checkin).get("ticket_code");
        try {
            await checkInTicket(code);
        } catch (error) {
            document.getElementById("operations-result").textContent = error.message;
        }
    });
    document.getElementById("start-qr-scan")?.addEventListener("click", startQrScanner);
    const cancel = document.getElementById("cancel-ticket-form");
    if (cancel) cancel.addEventListener("submit", async (event) => {
        event.preventDefault();
        const id = new FormData(cancel).get("ticket_id");
        try {
            const result = await dashboardApi(`/api/concert-tickets/${encodeURIComponent(id)}/cancel`, { method: "POST" });
            document.getElementById("operations-result").textContent = result.waitlist_alert
                ? `${result.message} A demo alert was queued for ${result.waitlist_alert.email}.`
                : result.message;
            cancel.reset();
            if (dashboardRoot === "employee") {
                await Promise.all([loadEmployeeOverview(), loadEmployeeTasks()]);
            } else {
                await Promise.all([loadAdminRecords(), loadAdminSummary()]);
            }
        } catch (error) {
            document.getElementById("operations-result").textContent = error.message;
        }
    });
}

function bindDashboardChrome() {
    const date = document.getElementById("dashboard-date");
    if (date) {
        date.textContent = new Intl.DateTimeFormat("en-IN", {
            weekday: "long", day: "numeric", month: "long", year: "numeric",
        }).format(new Date());
    }
    const sidebar = document.getElementById("dashboard-sidebar");
    const backdrop = document.getElementById("sidebar-backdrop");
    const toggle = document.getElementById("dashboard-menu-toggle");
    const closeSidebar = () => {
        sidebar?.classList.remove("is-open");
        if (backdrop) backdrop.hidden = true;
        toggle?.setAttribute("aria-expanded", "false");
    };
    const toggleSidebar = () => {
        if (!sidebar) return;
        const isOpen = sidebar.classList.toggle("is-open");
        if (backdrop) backdrop.hidden = !isOpen;
        toggle?.setAttribute("aria-expanded", String(isOpen));
    };
    toggle?.addEventListener("click", toggleSidebar);
    document.querySelector('[data-mobile-menu="true"]')?.addEventListener("click", toggleSidebar);
    backdrop?.addEventListener("click", closeSidebar);
    sidebar?.querySelectorAll("a").forEach((link) => link.addEventListener("click", closeSidebar));
    document.addEventListener("keydown", (event) => {
        if (event.key === "Escape") closeSidebar();
    });
    document.getElementById("dashboard-search")?.addEventListener("input", (event) => {
        const query = event.target.value.trim().toLocaleLowerCase();
        document.querySelectorAll(".searchable-table tbody tr").forEach((row) => {
            row.hidden = query !== "" && !row.textContent.toLocaleLowerCase().includes(query);
        });
        document.querySelectorAll(".shortcut-card, .explore-event-card").forEach((card) => {
            card.hidden = query !== "" && !card.textContent.toLocaleLowerCase().includes(query);
        });
    });
}

function bindExpenseForm() {
    const form = document.getElementById("expense-form");
    if (!form) return;
    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const values = formValues(form);
        try {
            await dashboardApi("/api/admin/expenses", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(values),
            });
            form.reset();
            if (dashboardRoot === "employee") await loadEmployeeOverview();
            else await Promise.all([loadAdminRecords(), loadAdminSummary()]);
            dashboardToast("Expense saved.");
        } catch (error) {
            dashboardToast(error.message);
        }
    });
}

document.addEventListener("change", async (event) => {
    const bookingSelect = event.target.closest('[data-action="update-booking-status"]');
    if (bookingSelect) {
        try {
            const res = await dashboardApi(`/api/bookings/${bookingSelect.dataset.id}/status`, {
                method: "PATCH",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ status: bookingSelect.value }),
            });
            dashboardToast(res.message);
            if (dashboardRoot === "admin") await Promise.all([loadAdminSummary(), loadTopbarNotifications()]);
            else await loadEmployeeOverview();
        } catch (error) {
            dashboardToast(error.message);
        }
        return;
    }

    const control = event.target.closest('[data-action="update-task-status"], [data-action="employee-task-status"]');
    if (!control) return;
    const endpoint = control.dataset.action === "update-task-status"
        ? `/api/admin/tasks/${control.dataset.id}`
        : `/api/employee/tasks/${control.dataset.id}`;
    try {
        await dashboardApi(endpoint, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ status: control.value }),
        });
        if (dashboardRoot === "admin") await loadAdminRecords();
        else await loadEmployeeTasks();
        dashboardToast("Task status updated.");
    } catch (error) {
        dashboardToast(error.message);
    }
});

document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-action]");
    if (!button) return;
    const action = button.dataset.action;

    if (action === "quick-book-event") {
        const panel = document.getElementById("quick-book-panel");
        const typeInput = document.getElementById("quick-book-event-type");
        const titleEl = document.getElementById("quick-book-title");
        if (panel && typeInput && titleEl) {
            typeInput.value = button.dataset.name;
            titleEl.textContent = `Book ${button.dataset.name}`;
            panel.hidden = false;
            panel.scrollIntoView({ behavior: "smooth", block: "center" });
        }
        return;
    }

    if (action === "view-qr") {
        const modal = document.getElementById("qr-modal");
        if (modal) {
            const code = button.dataset.code;
            const qrUrl = `/api/tickets/${encodeURIComponent(code)}/qr`;
            document.getElementById("qr-modal-title").textContent = button.dataset.title || "Concert QR Pass";
            document.getElementById("qr-modal-code").textContent = `Ticket Code: ${code}`;
            document.getElementById("qr-modal-img").src = qrUrl;
            document.getElementById("qr-modal-download").href = qrUrl;
            modal.hidden = false;
        }
        return;
    }

    if (action === "quick-checkin") {
        try {
            await checkInTicket(button.dataset.code);
        } catch (error) {
            dashboardToast(error.message);
        }
        return;
    }

    if (action === "resolve-feedback") {
        try {
            const res = await dashboardApi(`/api/employee/feedback/${button.dataset.id}`, {
                method: "PATCH",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ status: "Resolved" }),
            });
            dashboardToast(res.message);
            await loadEmployeeOverview();
        } catch (error) {
            dashboardToast(error.message);
        }
        return;
    }

    if (action === "add-recommended-event") {
        try {
            await dashboardApi("/api/customer/wishlist", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ item_type: "event", item_id: button.dataset.id }),
            });
            await loadCustomerWishlist();
            dashboardToast("Recommendation saved to your wishlist.");
        } catch (error) {
            dashboardToast(error.message);
        }
        return;
    }

    if (dashboardRoot === "admin") {
        await handleAdminAction(button);
        return;
    }
    if (dashboardRoot === "employee") return;

    if (action === "remove-wishlist") {
        try {
            await dashboardApi(`/api/customer/wishlist/${button.dataset.id}`, { method: "DELETE" });
            await loadCustomerWishlist();
            dashboardToast("Removed from your wishlist.");
        } catch (error) {
            dashboardToast(error.message);
        }
        return;
    }
    if (!["cancel-booking", "cancel-ticket"].includes(action)) return;
    const id = Number(button.dataset.id);
    const endpoint = action === "cancel-booking"
        ? `/api/customer/bookings/${id}/cancel`
        : `/api/customer/tickets/${id}/cancel`;
    if (!window.confirm("Cancel this booking or ticket?")) return;
    try {
        const result = await dashboardApi(endpoint, { method: "POST" });
        dashboardToast(result.message);
        await Promise.all([loadCustomerHistory(), loadCustomerLoyalty(), loadTopbarNotifications()]);
    } catch (error) {
        dashboardToast(error.message);
    }
});

async function initializeDashboard() {
    bindDashboardChrome();
    loadTopbarNotifications();
    try {
        if (dashboardRoot === "admin") {
            await Promise.all([loadAdminSummary(), loadAdminRecords()]);
            document.getElementById("refresh-bookings")?.addEventListener("click", async () => {
                try {
                    await Promise.all([loadAdminSummary(), loadAdminRecords(), loadTopbarNotifications()]);
                    dashboardToast("Live stats refreshed.");
                } catch (error) {
                    dashboardToast(error.message);
                }
            });
            saveAdminForm(document.getElementById("event-form"), "/api/admin/events");
            saveAdminForm(document.getElementById("artist-form"), "/api/admin/artists");
            saveAdminForm(document.getElementById("concert-form"), "/api/admin/concerts");
            saveAdminForm(document.getElementById("user-form"), "/api/admin/users");
            saveAdminForm(document.getElementById("vendor-form"), "/api/admin/vendors");
            saveAdminForm(document.getElementById("task-form"), "/api/admin/tasks");
            bindExpenseForm();
            window.setInterval(() => {
                loadAdminSummary().catch(() => {});
                loadTopbarNotifications().catch(() => {});
            }, 25000);
        } else if (dashboardRoot === "customer") {
            await Promise.all([
                loadCustomerExploreEvents(),
                loadCustomerHistory(),
                loadCustomerLoyalty(),
                loadCustomerWishlist(),
                loadCustomerRecommendations(),
            ]);
            bindCustomerFeatures();
            bindSmsPreferences();
        } else if (dashboardRoot === "employee") {
            await Promise.all([loadEmployeeOverview(), loadEmployeeTasks()]);
            bindEmployeeForms();
            bindExpenseForm();
            window.setInterval(() => {
                loadTopbarNotifications().catch(() => {});
            }, 30000);
        }
        await bindTicketOperations();
    } catch (error) {
        dashboardToast(error.message);
    }
}

initializeDashboard();
