function relativeTime(isoString) {
  if (typeof isoString !== "string" || !isoString.trim()) return "—";
  const value = isoString.trim();
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(value);
  const then = Date.parse(hasZone ? value : value + "Z");
  if (!Number.isFinite(then)) return "—";
  const diffMs = Date.now() - then;
  const mins = Math.round(diffMs / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.round(hours / 24);
  return `${days}d ago`;
}

function money(n) {
  if (n === null || n === undefined) return "—";
  return n.toLocaleString(undefined, { style: "currency", currency: "USD" });
}

function pct(n) {
  if (n === null || n === undefined) return "—";
  return `${Math.round(n * 100)}%`;
}

function priorityPill(priority) {
  const label = priority ? priority.toUpperCase() : "UNKNOWN";
  return `<span class="pill priority-${priority}">${label}</span>`;
}

function escapeHtml(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}
