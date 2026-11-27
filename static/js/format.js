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

// Students get only the proctor ID; staff views get the name.
export function examinerLabel(examiner) {
  if (!examiner) return "—";
  return examiner.name || (examiner.proctor_id ? `Proctor ${examiner.proctor_id}` : "—");
}

export function titleCase(value) {
  if (!value) return "";
  return value.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

const BADGES = {
  draft: "secondary",
  slot_creation: "info",
  booking_open: "success",
  closed: "warning",
  completed: "dark",
  available: "success",
  full: "danger",
  cancelled: "secondary",
  booked: "primary",
  not_started: "light",
  submitted: "info",
  published: "success",
  active: "success",
  archived: "secondary",
  inactive: "secondary",
  open: "success",
  upcoming: "info",
  not_set: "light",
  pending: "secondary",
  running: "info",
  done: "success",
  failed: "danger",
};

export function badgeClass(status) {
  const colour = BADGES[status] || "secondary";
  if (colour === "light") return "bg-body-tertiary text-body border";
  // Quiet tinted badges that keep AA contrast in both themes.
  return `bg-${colour}-subtle text-${colour}-emphasis border border-${colour}-subtle`;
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

// True when every typed word appears somewhere in the text.
export function matchesAll(text, query) {
  const words = (query || "").toLowerCase().split(/\s+/).filter(Boolean);
  const haystack = text.toLowerCase();
  return words.every((word) => haystack.includes(word));
}

// Mixin: `shown` is the loaded list filtered as the user types; Enter still
// runs the full server search.
export function liveSearch(listName, query, text) {
  return {
    computed: {
      shown() {
        const q = query(this);
        return (this[listName] || []).filter((row) => matchesAll(text(row).filter(Boolean).join(" "), q));
      },
    },
  };
}

// HTML pattern attribute (valid in both "u" and "v" regex modes).
export const PHONE_PATTERN = String.raw`(\d[ \-]?){9}\d`;

export const formatters = { fmtDate, fmtDateTime, fmtSlot, fmtMarks, titleCase, examinerLabel, badgeClass, TZ, PHONE_PATTERN };
