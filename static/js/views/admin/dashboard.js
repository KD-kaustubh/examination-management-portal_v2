// Admin dashboard: totals, analytics charts, report and reminder jobs, global search.
import { api, qs } from "../../api.js";
import { notify } from "../../store.js";

// Validated categorical slots (fixed order), text and grid tokens.
const SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"];
const TEXT = "#52514e";
const GRID = "rgba(0, 0, 0, 0.06)";

function axes({ horizontal = false } = {}) {
  const value = { beginAtZero: true, ticks: { precision: 0, color: TEXT }, grid: { color: GRID }, border: { display: false } };
  const category = { ticks: { color: TEXT, autoSkip: true, maxRotation: 0 }, grid: { display: false } };
  return horizontal ? { x: value, y: category } : { x: category, y: value };
}

const legendBottom = { display: true, position: "bottom", labels: { color: TEXT, boxWidth: 12, usePointStyle: true } };

export const AdminDashboard = {
  data: () => ({ stats: null, cache: null, charts: null, error: null, busy: {}, report: null, reportMonth: "" }),
  async created() {
    await this.load();
  },
  computed: {
    trendConfig() {
      const c = this.charts?.booking_trend;
      if (!c) return null;
      return {
        type: "line",
        data: {
          labels: c.labels,
          datasets: [{ label: "Bookings", data: c.values, borderColor: SERIES[0], backgroundColor: SERIES[0],
                       borderWidth: 2, pointRadius: 0, pointHoverRadius: 5, tension: 0 }],
        },
        options: {
          interaction: { mode: "index", intersect: false },
          plugins: { legend: { display: false } },
          scales: axes(),
        },
      };
    },
    popularConfig() {
      const c = this.charts?.popular_exams;
      if (!c) return null;
      return {
        type: "bar",
        data: { labels: c.labels, datasets: [{ label: "Active bookings", data: c.values, backgroundColor: SERIES[0],
                                               borderRadius: 4, borderSkipped: "start", maxBarThickness: 22 }] },
        options: { indexAxis: "y", plugins: { legend: { display: false } }, scales: axes({ horizontal: true }) },
      };
    },
    workloadConfig() {
      const c = this.charts?.examiner_workload;
      if (!c) return null;
      const bar = (label, data, colour) => ({ label, data, backgroundColor: colour, borderRadius: 4, borderSkipped: "start",
                                              maxBarThickness: 18, borderColor: "#ffffff", borderWidth: { right: 2 } });
      return {
        type: "bar",
        data: { labels: c.labels, datasets: [bar("Booked students", c.booked, SERIES[0]), bar("Evaluated", c.evaluated, SERIES[1])] },
        options: { plugins: { legend: legendBottom }, scales: axes() },
      };
    },
    statusConfig() {
      const c = this.charts?.booking_status;
      if (!c) return null;
      return {
        type: "doughnut",
        data: { labels: c.labels, datasets: [{ data: c.values, backgroundColor: SERIES.slice(0, 3), borderColor: "#ffffff", borderWidth: 2 }] },
        options: { cutout: "62%", plugins: { legend: legendBottom } },
      };
    },
  },
  methods: {
    async load() {
      try {
        const [stats, charts] = await Promise.all([api.get("/admin/stats"), api.get("/admin/charts")]);
        this.stats = stats.stats;
        this.cache = stats.cache;
        this.charts = charts;
      } catch (err) {
        this.error = err.message;
      }
    },
    async run(key, request) {
      this.busy = { ...this.busy, [key]: true };
      try {
        const data = await request();
        notify(data.message);
      } catch (err) {
        notify(err.message, "danger");
      } finally {
        this.busy = { ...this.busy, [key]: false };
      }
    },
    sendReport() {
      this.run("report", () => api.post("/admin/reports/monthly", { month: this.reportMonth || null }));
    },
    sendReminders() {
      this.run("reminders", () => api.post("/admin/jobs/reminders"));
    },
    printReport() {
      // The preview iframe is same-origin (srcdoc), so it can open the Print dialog itself.
      this.$refs.reportFrame?.contentWindow?.print();
    },
    async previewReport() {
      try {
        this.report = await api.get(`/admin/reports/monthly${qs({ month: this.reportMonth })}`);
      } catch (err) {
        notify(err.message, "danger");
      }
    },
  },
  template: `
  <div>
    <page-header title="Admin dashboard" subtitle="Overview of courses, examinations, people and bookings.">
      <router-link to="/admin/examinations/new" class="btn btn-primary btn-sm">New examination</router-link>
    </page-header>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="!stats && !error"></loading-block>
    <template v-if="stats">
      <div class="row g-3 mb-3">
        <div class="col-6 col-md-4 col-xl-3"><stat-card label="Courses" :value="stats.courses" :hint="stats.active_courses + ' active'" to="/admin/courses"></stat-card></div>
        <div class="col-6 col-md-4 col-xl-3"><stat-card label="Examinations" :value="stats.examinations" :hint="stats.examinations_by_status.booking_open + ' open for booking'" to="/admin/examinations"></stat-card></div>
        <div class="col-6 col-md-4 col-xl-3"><stat-card label="Students" :value="stats.students" to="/admin/students"></stat-card></div>
        <div class="col-6 col-md-4 col-xl-3"><stat-card label="Examiners" :value="stats.examiners" to="/admin/examiners"></stat-card></div>
        <div class="col-6 col-md-4 col-xl-3"><stat-card label="Examination slots" :value="stats.slots" to="/admin/slots" tone="info"></stat-card></div>
        <div class="col-6 col-md-4 col-xl-3"><stat-card label="Bookings" :value="stats.bookings" :hint="stats.completed_bookings + ' completed'" to="/admin/bookings" tone="info"></stat-card></div>
        <div class="col-6 col-md-4 col-xl-3"><stat-card label="Pending evaluations" :value="stats.pending_evaluations" tone="warning"></stat-card></div>
        <div class="col-6 col-md-4 col-xl-3"><stat-card label="Published results" :value="stats.published_results" tone="success"></stat-card></div>
      </div>

      <div class="row g-3 mb-3">
        <div class="col-lg-8"><chart-card title="Bookings per day (last 30 days)" :config="trendConfig"></chart-card></div>
        <div class="col-lg-4"><chart-card title="Booking status" :config="statusConfig"></chart-card></div>
        <div class="col-lg-6"><chart-card title="Popular examinations" :config="popularConfig"></chart-card></div>
        <div class="col-lg-6"><chart-card title="Examiner workload" :config="workloadConfig"></chart-card></div>
      </div>

      <div class="card mb-3">
        <div class="card-header bg-white fw-semibold">Reports and background jobs</div>
        <div class="card-body">
          <div class="row g-3 align-items-end">
            <div class="col-sm-6 col-lg-3">
              <label class="form-label" for="report-month">Report month</label>
              <input id="report-month" type="month" class="form-control" v-model="reportMonth">
              <div class="form-text">Empty means last month.</div>
            </div>
            <div class="col-sm-6 col-lg-9 d-flex flex-wrap gap-2 mb-sm-4">
              <button class="btn btn-outline-primary" @click="previewReport">Preview monthly report</button>
              <button class="btn btn-primary" :disabled="busy.report" @click="sendReport">{{ busy.report ? 'Queuing…' : 'Email monthly report' }}</button>
              <button class="btn btn-outline-secondary" :disabled="busy.reminders" @click="sendReminders">{{ busy.reminders ? 'Queuing…' : 'Send daily reminders now' }}</button>
            </div>
          </div>
          <p class="small text-secondary mb-0" v-if="cache">
            Redis cache: <status-badge :status="cache.up ? 'active' : 'failed'" :label="cache.up ? 'connected' : 'unavailable'"></status-badge>
            · hits {{ cache.hits }} · misses {{ cache.misses }} (this process)
          </p>
        </div>
      </div>
    </template>

    <modal-dialog :show="Boolean(report)" :title="'Monthly report – ' + (report?.month || '')" size="xl" @close="report = null">
      <iframe v-if="report" ref="reportFrame" class="w-100 border-0" style="height: 70vh" :srcdoc="report.html" title="Monthly report preview"></iframe>
      <template #footer>
        <button class="btn btn-secondary" @click="report = null">Close</button>
        <button class="btn btn-primary" @click="printReport">Print / Save as PDF</button>
      </template>
    </modal-dialog>
  </div>`,
};

export const AdminSearch = {
  data: () => ({ results: null, error: null, loading: false }),
  watch: {
    "$route.query.q": { immediate: true, handler() { this.load(); } },
  },
  methods: {
    async load() {
      const q = this.$route.query.q;
      if (!q) return;
      this.loading = true;
      this.error = null;
      try {
        this.results = await api.get(`/admin/search${qs({ q })}`);
      } catch (err) {
        this.error = err.message;
      } finally {
        this.loading = false;
      }
    },
  },
  computed: {
    empty() {
      const r = this.results;
      return r && !r.students.length && !r.examiners.length && !r.examinations.length && !r.bookings.length;
    },
  },
  template: `
  <div>
    <page-header :title="'Search: ' + ($route.query.q || '')" subtitle="Students, examiners, examinations and bookings."></page-header>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="loading"></loading-block>
    <empty-state v-else-if="empty" text="Nothing matched your search."></empty-state>
    <div v-else-if="results" class="row g-3">
      <div class="col-lg-6">
        <div class="card h-100"><div class="card-header bg-white fw-semibold">Students ({{ results.students.length }})</div>
          <ul class="list-group list-group-flush">
            <li v-for="s in results.students" :key="s.id" class="list-group-item">
              <router-link :to="'/admin/students/' + s.id">{{ s.name }}</router-link> <span class="text-secondary small">{{ s.email }}</span>
            </li>
            <li v-if="!results.students.length" class="list-group-item text-secondary small">No students.</li>
          </ul></div>
      </div>
      <div class="col-lg-6">
        <div class="card h-100"><div class="card-header bg-white fw-semibold">Examiners ({{ results.examiners.length }})</div>
          <ul class="list-group list-group-flush">
            <li v-for="e in results.examiners" :key="e.id" class="list-group-item">
              <router-link :to="'/admin/examiners/' + e.id">{{ e.name }}</router-link> <span class="text-secondary small">{{ e.email }} · {{ e.department || '—' }}</span>
            </li>
            <li v-if="!results.examiners.length" class="list-group-item text-secondary small">No examiners.</li>
          </ul></div>
      </div>
      <div class="col-lg-6">
        <div class="card h-100"><div class="card-header bg-white fw-semibold">Examinations ({{ results.examinations.length }})</div>
          <ul class="list-group list-group-flush">
            <li v-for="e in results.examinations" :key="e.id" class="list-group-item d-flex justify-content-between">
              <span><router-link :to="'/admin/examinations/' + e.id">{{ e.name }}</router-link> <span class="text-secondary small">{{ e.course.code }}</span></span>
              <status-badge :status="e.status" :label="e.status_label"></status-badge>
            </li>
            <li v-if="!results.examinations.length" class="list-group-item text-secondary small">No examinations.</li>
          </ul></div>
      </div>
      <div class="col-lg-6">
        <div class="card h-100"><div class="card-header bg-white fw-semibold">Bookings ({{ results.bookings.length }})</div>
          <ul class="list-group list-group-flush">
            <li v-for="b in results.bookings" :key="b.id" class="list-group-item d-flex justify-content-between">
              <span>{{ b.student.name }} · {{ b.exam.name }} <span class="text-secondary small">{{ $f.fmtSlot(b.slot) }}</span></span>
              <status-badge :status="b.status"></status-badge>
            </li>
            <li v-if="!results.bookings.length" class="list-group-item text-secondary small">No bookings.</li>
          </ul></div>
      </div>
    </div>
  </div>`,
};
