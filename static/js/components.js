// Small reusable components, registered globally in app.js.
import { api } from "./api.js";
import { auth, dismiss, homeFor, notify, theme, toasts } from "./store.js";

const NAV_LINKS = {
  admin: [
    { to: "/admin", label: "Dashboard", exact: true },
    { to: "/admin/courses", label: "Courses" },
    { to: "/admin/examinations", label: "Examinations" },
    { to: "/admin/examiners", label: "Examiners" },
    { to: "/admin/students", label: "Students" },
    { to: "/admin/slots", label: "Slots" },
    { to: "/admin/bookings", label: "Bookings" },
    { to: "/admin/activity", label: "Activity" },
  ],
  examiner: [
    { to: "/examiner", label: "Dashboard", exact: true },
    { to: "/examiner/examinations", label: "My Examinations" },
    { to: "/examiner/students", label: "Booked Students" },
  ],
  student: [
    { to: "/student", label: "Dashboard", exact: true },
    { to: "/student/examinations", label: "Examinations" },
    { to: "/student/bookings", label: "My Bookings" },
    { to: "/student/results", label: "Results" },
  ],
};

// Lucide icons (ISC licence), inlined so no icon library is loaded.
const ICON_ATTRS = 'xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"';
const ICONS = {
  sun: `<svg ${ICON_ATTRS}><circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/></svg>`,
  moon: `<svg ${ICON_ATTRS}><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></svg>`,
};

export const ThemeToggle = {
  data: () => ({ theme, icons: ICONS }),
  computed: {
    label() {
      return this.theme.name === "dark" ? "Switch to light theme" : "Switch to dark theme";
    },
  },
  template: `
  <button type="button" class="icon-btn" :aria-label="label" :title="label" @click="theme.toggle()"
          v-html="theme.name === 'dark' ? icons.sun : icons.moon"></button>`,
};

export const AppNavbar = {
  data: () => ({ auth, search: "" }),
  computed: {
    links() {
      return NAV_LINKS[auth.user?.role] || [];
    },
    home() {
      return homeFor(auth.user?.role);
    },
  },
  methods: {
    isActive(link) {
      const path = this.$route.path;
      return link.exact ? path === link.to : path === link.to || path.startsWith(`${link.to}/`);
    },
    async logout() {
      try {
        await api.post("/auth/logout");
      } catch {
        // The token may already be invalid; logging out locally is enough.
      }
      auth.clear();
      notify("You have been logged out.", "info");
      this.$router.push("/login");
    },
    runSearch() {
      if (this.search.trim().length >= 2) {
        this.$router.push({ path: "/admin/search", query: { q: this.search.trim() } });
      }
    },
  },
  template: `
  <nav class="navbar navbar-expand-lg emp-nav sticky-top py-1">
    <div class="container-fluid px-3 px-lg-4">
      <router-link class="navbar-brand" :to="home" aria-label="EMP home">EMP</router-link>
      <theme-toggle class="d-lg-none ms-auto me-2"></theme-toggle>
      <button class="navbar-toggler" type="button" data-bs-toggle="collapse" data-bs-target="#mainNav"
              aria-controls="mainNav" aria-expanded="false" aria-label="Toggle navigation">
        <span class="navbar-toggler-icon"></span>
      </button>
      <div class="collapse navbar-collapse" id="mainNav">
        <ul class="navbar-nav me-auto mb-2 mb-lg-0">
          <li class="nav-item" v-for="link in links" :key="link.to">
            <router-link class="nav-link" :class="{ active: isActive(link) }" :to="link.to">{{ link.label }}</router-link>
          </li>
        </ul>
        <form v-if="auth.user?.role === 'admin'" class="d-flex me-lg-3 mb-2 mb-lg-0" role="search" @submit.prevent="runSearch">
          <input v-model="search" class="form-control form-control-sm" type="search" minlength="2"
                 placeholder="Search students, exams, bookings…" aria-label="Search">
        </form>
        <div class="d-flex align-items-center gap-1 dropdown">
          <theme-toggle class="d-none d-lg-inline-flex"></theme-toggle>
          <button class="btn btn-sm btn-outline-primary dropdown-toggle" data-bs-toggle="dropdown" aria-expanded="false">
            {{ auth.user?.name }} <span class="badge bg-primary-subtle text-primary-emphasis ms-1 text-capitalize">{{ auth.user?.proctor_id || auth.user?.role }}</span>
          </button>
          <ul class="dropdown-menu dropdown-menu-end">
            <li><router-link class="dropdown-item" to="/profile">My profile</router-link></li>
            <li><hr class="dropdown-divider"></li>
            <li><button class="dropdown-item text-danger" @click="logout">Log out</button></li>
          </ul>
        </div>
      </div>
    </div>
  </nav>`,
};

export const ToastHost = {
  data: () => ({ toasts }),
  methods: {
    dismiss,
    toastClass(type) {
      const colour = type === "error" ? "danger" : type;
      return `bg-${colour}-subtle text-${colour}-emphasis border-${colour}-subtle`;
    },
  },
  template: `
  <div class="toast-container position-fixed bottom-0 end-0 p-3" style="z-index: 1100">
    <div v-for="t in toasts.items" :key="t.id" class="toast show align-items-center border"
         :class="toastClass(t.type)" role="status" aria-live="polite">
      <div class="d-flex">
        <div class="toast-body fw-semibold">{{ t.message }}</div>
        <button type="button" class="btn-close me-2 m-auto" aria-label="Close" @click="dismiss(t.id)"></button>
      </div>
    </div>
  </div>`,
};

export const StatCard = {
  props: { label: String, value: [Number, String], hint: String, to: [String, Object] },
  template: `
  <component :is="to ? 'router-link' : 'div'" :to="to" class="card stat-card h-100 text-decoration-none">
    <div class="card-body py-3">
      <div class="stat-value">{{ value ?? '—' }}</div>
      <div class="stat-label mt-1">{{ label }}</div>
      <div v-if="hint" class="small text-secondary">{{ hint }}</div>
    </div>
  </component>`,
};

// A booked slot drawn as an exam hall ticket, with the stub stamped by the proctor.
export const HallTicket = {
  props: { booking: Object },
  computed: {
    day() {
      const [, month, date] = this.booking.slot.exam_date.split("-");
      return `${Number(date)} ${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][Number(month) - 1]}`;
    },
  },
  template: `
  <article class="ticket h-100" :aria-label="'Hall ticket for ' + booking.exam.name">
    <div class="ticket-main">
      <div class="ticket-title">{{ booking.exam.name }}</div>
      <div class="small text-secondary mb-2">{{ booking.exam.course_code }}, {{ booking.exam.exam_type_label }}</div>
      <div class="ticket-when">{{ $f.fmtSlot(booking.slot) }} <span class="small fw-normal text-secondary">{{ $f.TZ }}</span></div>
      <div class="small">Examiner: {{ $f.examinerLabel(booking.slot.examiner) }}</div>
      <a v-if="booking.slot.meeting_link" class="small d-inline-block text-break" :href="booking.slot.meeting_link" target="_blank" rel="noopener">{{ booking.slot.meeting_link }}</a>
      <div v-if="booking.rescheduled_at" class="small text-primary-emphasis mt-1">Moved by the Admin on {{ $f.fmtDateTime(booking.rescheduled_at) }}</div>
      <div class="mt-2"><slot></slot></div>
    </div>
    <div class="ticket-stub">
      <div class="stamp">{{ booking.slot.examiner.proctor_id || 'EMP' }}<small>{{ day }}</small></div>
      <div class="small text-secondary">Booking {{ booking.id }}</div>
    </div>
  </article>`,
};

export const StatusBadge = {
  props: { status: String, label: String },
  template: `<span class="badge" :class="$f.badgeClass(status)">{{ label || $f.titleCase(status) }}</span>`,
};

export const LoadingBlock = {
  props: { text: { type: String, default: "Loading…" } },
  template: `
  <div class="d-flex align-items-center gap-2 text-secondary py-4">
    <div class="spinner-border spinner-border-sm" role="status"></div><span>{{ text }}</span>
  </div>`,
};

export const EmptyState = {
  props: { text: String },
  template: `<div class="text-center text-secondary py-4 border rounded bg-surface"><slot>{{ text }}</slot></div>`,
};

export const ErrorAlert = {
  props: { error: [String, Object] },
  computed: {
    message() {
      return typeof this.error === "string" ? this.error : this.error?.message;
    },
  },
  template: `<div v-if="message" class="alert alert-danger" role="alert">{{ message }}</div>`,
};

export const PageHeader = {
  props: { title: String, subtitle: String, back: [String, Object] },
  template: `
  <div class="d-flex flex-wrap justify-content-between align-items-start gap-2 mb-3">
    <div>
      <router-link v-if="back" :to="back" class="small text-decoration-none">Back</router-link>
      <h1 class="h3 mb-0">{{ title }}</h1>
      <div v-if="subtitle" class="text-secondary">{{ subtitle }}</div>
    </div>
    <div class="d-flex flex-wrap gap-2"><slot></slot></div>
  </div>`,
};

// A Vue-controlled Bootstrap modal (no Bootstrap JS needed).
let modalCount = 0;
const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export const ModalDialog = {
  props: { show: Boolean, title: String, size: { type: String, default: "" } },
  emits: ["close"],
  data: () => ({ titleId: `modal-title-${++modalCount}` }),
  watch: {
    show(open) {
      if (open) {
        // Keyboard users land inside the dialog and return to where they were when it closes.
        this.returnFocus = document.activeElement;
        this.$nextTick(() => (this.$refs.dialog?.querySelector(FOCUSABLE) || this.$refs.dialog)?.focus());
      } else {
        this.returnFocus?.focus?.();
      }
    },
  },
  methods: {
    onKeydown(event) {
      if (event.key === "Escape") {
        this.$emit("close");
      } else if (event.key === "Tab") {
        const items = [...this.$refs.dialog.querySelectorAll(FOCUSABLE)];
        if (!items.length) return;
        const [first, last] = [items[0], items[items.length - 1]];
        if (event.shiftKey && document.activeElement === first) {
          last.focus();
          event.preventDefault();
        } else if (!event.shiftKey && document.activeElement === last) {
          first.focus();
          event.preventDefault();
        }
      }
    },
  },
  template: `
  <teleport to="body">
    <div v-if="show">
      <div ref="dialog" class="modal d-block" tabindex="-1" role="dialog" aria-modal="true" :aria-labelledby="titleId"
           @click.self="$emit('close')" @keydown="onKeydown">
        <div class="modal-dialog modal-dialog-scrollable modal-fullscreen-sm-down" :class="size ? 'modal-' + size : ''">
          <div class="modal-content">
            <div class="modal-header">
              <h2 class="modal-title fs-5" :id="titleId">{{ title }}</h2>
              <button type="button" class="btn-close" aria-label="Close" @click="$emit('close')"></button>
            </div>
            <div class="modal-body"><slot></slot></div>
            <div class="modal-footer" v-if="$slots.footer"><slot name="footer"></slot></div>
          </div>
        </div>
      </div>
      <div class="modal-backdrop show"></div>
    </div>
  </teleport>`,
};

// Text/number/select/textarea input with Bootstrap validation feedback.
export const FormField = {
  props: {
    modelValue: [String, Number, null],
    label: String,
    name: String,
    type: { type: String, default: "text" },
    errors: { type: Object, default: () => ({}) },
    options: Array, // [{value, label}] for selects
    help: String,
    required: Boolean,
    placeholder: String,
    rows: { type: Number, default: 3 },
    attrs: { type: Object, default: () => ({}) },
    // Password fields get a show/hide button unless this is false (confirm fields).
    toggle: { type: Boolean, default: true },
  },
  emits: ["update:modelValue"],
  data: () => ({ revealed: false }),
  computed: {
    inputType() {
      return this.type === "password" && this.revealed ? "text" : this.type;
    },
    id() {
      return `f-${this.name}`;
    },
    error() {
      return this.errors?.[this.name];
    },
  },
  methods: {
    update(event) {
      const value = event.target.value;
      this.$emit("update:modelValue", this.type === "number" && value !== "" ? Number(value) : value);
    },
  },
  template: `
  <div class="mb-3">
    <label :for="id" class="form-label">{{ label }} <span v-if="required" class="text-danger">*</span></label>
    <select v-if="type === 'select'" :id="id" class="form-select" :class="{ 'is-invalid': error }" :value="modelValue ?? ''"
            :required="required" v-bind="attrs" @change="update">
      <option value="" disabled v-if="placeholder" :selected="modelValue === '' || modelValue === null">{{ placeholder }}</option>
      <!-- :selected keeps the choice when options arrive after the value -->
      <option v-for="o in options" :key="o.value" :value="o.value" :selected="String(o.value) === String(modelValue)">{{ o.label }}</option>
    </select>
    <textarea v-else-if="type === 'textarea'" :id="id" class="form-control" :class="{ 'is-invalid': error }" :rows="rows"
              :value="modelValue ?? ''" :required="required" :placeholder="placeholder" v-bind="attrs" @input="update"></textarea>
    <div v-else-if="type === 'password' && toggle" class="input-group">
      <input :id="id" :type="inputType" class="form-control" :class="{ 'is-invalid': error }" :value="modelValue ?? ''"
             :required="required" :placeholder="placeholder" v-bind="attrs" @input="update">
      <button type="button" class="btn btn-outline-secondary password-toggle" :aria-label="revealed ? 'Hide password' : 'Show password'"
              :title="revealed ? 'Hide password' : 'Show password'" :aria-pressed="revealed" @click="revealed = !revealed">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"
             stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"></path>
          <circle cx="12" cy="12" r="3"></circle>
          <line v-if="revealed" x1="3" y1="3" x2="21" y2="21"></line>
        </svg>
      </button>
    </div>
    <input v-else :id="id" :type="type" class="form-control" :class="{ 'is-invalid': error }" :value="modelValue ?? ''"
           :required="required" :placeholder="placeholder" v-bind="attrs" @input="update">
    <div v-if="error" class="invalid-feedback d-block">{{ error }}</div>
    <div v-else-if="help" class="form-text">{{ help }}</div>
  </div>`,
};

// Chart.js wrapper: re-renders when `config` changes.
// Chart.js is only needed on pages with charts, so it is loaded on first use.
let chartJs = null;
function loadChartJs() {
  chartJs ||= new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = "https://cdn.jsdelivr.net/npm/chart.js@4.4.4/dist/chart.umd.min.js";
    script.onload = resolve;
    script.onerror = () => {
      chartJs = null;
      reject(new Error("Chart.js could not be loaded."));
    };
    document.head.appendChild(script);
  });
  return chartJs;
}

export const ChartCard = {
  props: { title: String, config: Object, height: { type: Number, default: 260 } },
  data: () => ({ theme, showTable: false }),
  computed: {
    // The same numbers as a table: the text alternative, and the view for anyone who can't tell the colours apart.
    table() {
      const data = this.config?.data;
      if (!data) return null;
      const series = data.datasets.map((d, i) => d.label || (data.datasets.length === 1 ? "Value" : `Series ${i + 1}`));
      return { series, rows: data.labels.map((label, i) => [label, ...data.datasets.map((d) => d.data[i] ?? "—")]) };
    },
  },
  async mounted() {
    await loadChartJs().catch(() => {});
    this.render();
  },
  beforeUnmount() {
    this.chart?.destroy();
  },
  watch: {
    config: { deep: true, handler() { this.render(); } },
    "theme.name"() {
      this.render();
    },
  },
  methods: {
    render() {
      if (!this.config || !window.Chart) return;
      const css = getComputedStyle(document.documentElement);
      // Dataset colours written as "--token" are read from the current theme.
      const token = (value) => (typeof value === "string" && value.startsWith("--") ? css.getPropertyValue(value).trim() : value);
      const resolve = (value) => (Array.isArray(value) ? value.map(token) : token(value));
      window.Chart.defaults.color = css.getPropertyValue("--bs-secondary-color").trim();
      window.Chart.defaults.borderColor = css.getPropertyValue("--emp-rule").trim();
      window.Chart.defaults.font.family = css.getPropertyValue("--bs-body-font-family").trim();
      // Chart.js ignores the system setting by itself.
      window.Chart.defaults.animation = window.matchMedia("(prefers-reduced-motion: reduce)").matches ? false : { duration: 300 };
      const datasets = this.config.data.datasets.map((d) => Object.fromEntries(Object.entries(d).map(([k, v]) => [k, resolve(v)])));
      this.chart?.destroy();
      this.chart = new window.Chart(this.$refs.canvas, {
        ...this.config,
        data: { ...this.config.data, datasets },
        options: { responsive: true, maintainAspectRatio: false, ...(this.config.options || {}) },
      });
    },
  },
  template: `
  <div class="card h-100">
    <div class="card-header bg-surface d-flex justify-content-between align-items-center gap-2">
      <span class="fw-semibold">{{ title }}</span>
      <button v-if="table" type="button" class="btn btn-sm btn-link p-0" :aria-expanded="String(showTable)"
              @click="showTable = !showTable">{{ showTable ? 'Show chart' : 'Show table' }}</button>
    </div>
    <div class="card-body">
      <div v-show="!showTable" :style="{ height: height + 'px' }">
        <canvas ref="canvas" role="img" :aria-label="title + '. The same data is available with Show table.'"></canvas>
      </div>
      <div v-if="table && showTable" class="table-responsive" :style="{ maxHeight: height + 'px' }">
        <table class="table table-sm mb-0">
          <caption class="visually-hidden">{{ title }}</caption>
          <thead class="emp-thead"><tr><th scope="col"></th><th v-for="s in table.series" :key="s" scope="col" class="text-end">{{ s }}</th></tr></thead>
          <tbody><tr v-for="row in table.rows" :key="row[0]"><th scope="row" class="fw-normal">{{ row[0] }}</th>
            <td v-for="(value, i) in row.slice(1)" :key="i" class="text-end">{{ value }}</td></tr></tbody>
        </table>
      </div>
    </div>
  </div>`,
};

export function registerComponents(app) {
  Object.entries({
    AppNavbar, ToastHost, StatCard, StatusBadge, LoadingBlock, EmptyState, ErrorAlert, PageHeader,
    ModalDialog, FormField, ChartCard, ThemeToggle, HallTicket,
  }).forEach(([name, component]) => app.component(name, component));
}
