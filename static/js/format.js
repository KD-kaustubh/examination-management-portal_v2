// Display helpers shared by the views.

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export const TZ = (window.EMP_CONFIG && window.EMP_CONFIG.timezone) || "";

// "2026-10-22" -> "22 Oct 2026"
export function fmtDate(value) {
  if (!value) return "—";
  const [y, m, d] = value.slice(0, 10).split("-");
  return `${Number(d)} ${MONTHS[Number(m) - 1]} ${y}`;
}

// "2026-10-22T10:30" (local) -> "22 Oct 2026, 10:30"
export function fmtDateTime(value) {
  if (!value) return "—";
  return `${fmtDate(value)}, ${value.slice(11, 16)}`;
}

export function fmtSlot(slot) {
  if (!slot) return "—";
  return `${fmtDate(slot.exam_date)} · ${slot.start_time}–${slot.end_time}`;
}

export function fmtMarks(value) {
  if (value === null || value === undefined) return "—";
  return Number.isInteger(value) ? String(value) : value.toFixed(2).replace(/\.?0+$/, "");
}

export function titleCase(value) {
  if (!value) return "";
  return value.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

const BADGES = {
  // examination
  draft: "secondary",
  slot_creation: "info",
  booking_open: "success",
  closed: "warning",
  completed: "dark",
  // slot
  available: "success",
  full: "danger",
  cancelled: "secondary",
  // booking
  booked: "primary",
  // evaluation
  not_started: "light",
  submitted: "info",
  published: "success",
  // course / account
  active: "success",
  archived: "secondary",
  inactive: "secondary",
  // windows
  open: "success",
  upcoming: "info",
  not_set: "light",
  // exports
  pending: "secondary",
  running: "info",
  done: "success",
  failed: "danger",
};

export function badgeClass(status) {
  const colour = BADGES[status] || "secondary";
  return colour === "light" ? "text-bg-light border" : `text-bg-${colour}`;
}

export const EXAM_TYPES = [
  { value: "viva", label: "Viva" },
  { value: "practical", label: "Practical" },
  { value: "project_demo", label: "Project Demo" },
  { value: "assessment", label: "Assessment" },
];

export const EXAM_STATUSES = [
  { value: "draft", label: "Draft" },
  { value: "slot_creation", label: "Slot Creation" },
  { value: "booking_open", label: "Booking Open" },
  { value: "closed", label: "Closed" },
  { value: "completed", label: "Completed" },
];

// HTML pattern attribute (valid in both "u" and "v" regex modes).
export const PHONE_PATTERN = String.raw`[0-9 +\-\(\)]{7,20}`;

export const formatters = { fmtDate, fmtDateTime, fmtSlot, fmtMarks, titleCase, badgeClass, TZ, PHONE_PATTERN };
