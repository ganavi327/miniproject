const escapeText = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[char]));
const smsStatusLabel = (status) => ({
    pending: "Pending", accepted: "Accepted", delivered: "Delivered",
    failed: "Failed", skipped: "Skipped",
}[status] || status);

async function loadSmsHistory() {
    const body = document.getElementById("admin-sms-deliveries");
    try {
        const response = await fetch("/api/admin/sms-deliveries");
        const deliveries = await response.json();
        if (!response.ok) {
            throw new Error(deliveries.message || "SMS history could not be loaded.");
        }
        body.innerHTML = deliveries.map((item) =>
            `<tr><td>${escapeText(item.created_at)}</td><td>${escapeText(item.customer_name || "Unavailable")}</td>
            <td>${escapeText(item.recipient)}</td><td>${escapeText(item.purpose)} / ${escapeText(item.related_type || "—")} #${escapeText(item.related_id || "—")}</td>
            <td>${escapeText(item.provider_status || "—")}</td><td>${escapeText(item.attempt_count)}</td>
            <td>${escapeText(item.message_sid || "—")}</td>
            <td>${escapeText(item.error_code || "")} ${escapeText(item.error_message || "")}</td>
            <td>${escapeText(smsStatusLabel(item.status))}</td></tr>`
        ).join("") || '<tr><td colspan="9">No SMS delivery attempts yet.</td></tr>';
    } catch (error) {
        body.innerHTML = `<tr><td colspan="9">${escapeText(error.message)}</td></tr>`;
    }
}

document.getElementById("refresh-sms-history").addEventListener("click", loadSmsHistory);
loadSmsHistory();
