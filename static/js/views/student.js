// Student: dashboard (with CSV export), browse/search examinations, book slots,
// bookings and history, results with examiner feedback.
import { api, qs } from "../api.js";
import { EXAM_TYPES, liveSearch } from "../format.js";
import { auth, notify } from "../store.js";

const EXPORT_KEY = "emp.exportJob";

export const StudentDashboard = {
  data: () => ({ data: null, error: null, exportJob: null, exporting: false, timer: null }),
  async created() {
    this.load();
    let saved = null;
    try {
      saved = JSON.parse(sessionStorage.getItem(EXPORT_KEY) || "null");
    } catch {
      saved = null;
    }
    if (saved) this.poll(saved);
  },
  beforeUnmount() {
    clearTimeout(this.timer);
  },
  methods: {
    async load() {
      try {
        this.data = await api.get("/student/dashboard");
      } catch (err) {
        this.error = err.message;
      }
    },
    remember(id) {
      try {
        if (id) sessionStorage.setItem(EXPORT_KEY, JSON.stringify(id));
        else sessionStorage.removeItem(EXPORT_KEY);
      } catch {
        // Only used to resume polling after a reload.
      }
    },
    async startExport() {
      this.exporting = true;
      try {
        const data = await api.post("/student/exports");
        notify(data.message, "info");
        this.exportJob = data.export;
        this.poll(data.export.id);
      } catch (err) {
        notify(err.message, "danger");
        this.exporting = false;
      }
    },
    async poll(id) {
      this.remember(id);
      try {
        const { export: job } = await api.get(`/student/exports/${id}`);
        const wasRunning = !this.exportJob || !this.exportJob.ready;
        this.exportJob = job;
        if (job.status === "done") {
          this.exporting = false;
          this.remember(null);
          if (wasRunning) notify(`Your CSV is ready (${job.row_count} record(s)). It was also emailed to you.`, "success", 7000);
        } else if (job.status === "failed") {
          this.exporting = false;
          this.remember(null);
          notify(`Export failed: ${job.error || "unknown error"}`, "danger");
        } else {
          this.exporting = true;
          this.timer = setTimeout(() => this.poll(id), 1500);
        }
      } catch {
        this.exporting = false;
        this.remember(null);
      }
    },
    download() {
      api.download(`/student/exports/${this.exportJob.id}/download`, "examination_history.csv").catch((err) => notify(err.message, "danger"));
    },
  },
  template: `
  <div>
    <page-header title="Student dashboard" subtitle="Book examination slots, track bookings and see your results.">
      <button class="btn btn-sm btn-outline-primary" :disabled="exporting" @click="startExport">
        <span v-if="exporting" class="spinner-border spinner-border-sm me-1"></span>{{ exporting ? 'Exporting…' : 'Export history (CSV)' }}</button>
      <button v-if="exportJob && exportJob.ready" class="btn btn-sm btn-success" @click="download">Download CSV</button>
    </page-header>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="!data && !error"></loading-block>
    <template v-if="data">
      <div class="row g-3 mb-3">
        <div class="col-6 col-lg"><stat-card label="Available examinations" :value="data.counts.available_exams" to="/student/examinations" tone="success"></stat-card></div>
        <div class="col-6 col-lg"><stat-card label="Available slots" :value="data.counts.available_slots" tone="info"></stat-card></div>
        <div class="col-6 col-lg"><stat-card label="Upcoming examinations" :value="data.counts.upcoming" to="/student/bookings"></stat-card></div>
        <div class="col-6 col-lg"><stat-card label="Completed" :value="data.counts.completed" tone="secondary"></stat-card></div>
        <div class="col-12 col-lg"><stat-card label="Published results" :value="data.counts.results" to="/student/results" tone="success"></stat-card></div>
      </div>
      <div class="row g-3">
        <div class="col-lg-7">
          <div class="card mb-3"><div class="card-header bg-surface fw-semibold d-flex justify-content-between">Upcoming / booked slots
            <router-link to="/student/bookings" class="small">All bookings</router-link></div>
            <ul class="list-group list-group-flush">
              <li v-for="b in data.upcoming" :key="b.id" class="list-group-item">
                <div class="d-flex justify-content-between flex-wrap gap-1"><span class="fw-semibold">{{ b.exam.name }}</span><status-badge :status="b.status"></status-badge></div>
                <div class="small">{{ $f.fmtSlot(b.slot) }} {{ $f.TZ }} · {{ $f.examinerLabel(b.slot.examiner) }}</div>
                <a v-if="b.slot.meeting_link" class="small" :href="b.slot.meeting_link" target="_blank" rel="noopener">Meeting link</a>
              </li>
              <li v-if="!data.upcoming.length" class="list-group-item text-secondary">No upcoming examinations. <router-link to="/student/examinations">Book a slot</router-link></li>
            </ul>
          </div>
          <div class="card"><div class="card-header bg-surface fw-semibold">Open for booking</div>
            <div class="list-group list-group-flush">
              <router-link v-for="e in data.available_exams" :key="e.id" :to="'/student/examinations/' + e.id" class="list-group-item list-group-item-action">
                <div class="d-flex justify-content-between"><span class="fw-semibold">{{ e.name }}</span><span class="small">Book by {{ $f.fmtDateTime(e.booking_end) }}</span></div>
                <div class="small text-secondary">{{ e.course.code }} · {{ e.exam_type_label }} · {{ e.duration_minutes }} min</div>
              </router-link>
              <div v-if="!data.available_exams.length" class="list-group-item text-secondary">Nothing is open for booking right now.</div>
            </div>
          </div>
        </div>
        <div class="col-lg-5">
          <div class="card mb-3"><div class="card-header bg-surface fw-semibold">Available slots</div>
            <div class="list-group list-group-flush">
              <router-link v-for="s in data.available_slots" :key="s.id" :to="'/student/examinations/' + s.examination_id" class="list-group-item list-group-item-action">
                <div class="d-flex justify-content-between"><span>{{ $f.fmtSlot(s) }}</span><span class="small text-success">{{ s.available_seats }} seat(s) left</span></div>
                <div class="small text-secondary">{{ s.exam_name }} · {{ $f.examinerLabel(s.examiner) }}</div>
              </router-link>
              <div v-if="!data.available_slots.length" class="list-group-item text-secondary">No free slots right now.</div>
            </div>
          </div>
          <div class="card"><div class="card-header bg-surface fw-semibold d-flex justify-content-between">Latest results
            <router-link to="/student/results" class="small">All results</router-link></div>
            <div class="list-group list-group-flush">
              <router-link v-for="r in data.results" :key="r.id" :to="'/student/results/' + r.id" class="list-group-item list-group-item-action">
                <div class="d-flex justify-content-between"><span>{{ r.exam.name }}</span>
                  <span class="fw-semibold">{{ $f.fmtMarks(r.total_marks) }} / {{ r.exam.maximum_marks }}</span></div>
                <div class="progress mt-1" style="height: 6px"><div class="progress-bar" :style="{ width: r.percentage + '%' }"></div></div>
              </router-link>
              <div v-if="!data.results.length" class="list-group-item text-secondary">No results published yet.</div>
            </div>
          </div>
        </div>
      </div>
    </template>
  </div>`,
};

export const StudentExams = {
  mixins: [liveSearch("exams", (vm) => vm.filters.q, (e) => [e.name, e.course.code, e.course.name, e.exam_type_label, e.status_label])],
  data: () => ({ exams: null, courses: [], error: null, filters: { q: "", course_id: "", exam_type: "", status: "", bookable: "" }, EXAM_TYPES }),
  async created() {
    Object.assign(this.filters, this.$route.query);
    try {
      this.courses = (await api.get("/student/courses")).courses;
    } catch {
      this.courses = [];
    }
    this.load();
  },
  methods: {
    async load() {
      try {
        this.exams = (await api.get(`/student/examinations${qs(this.filters)}`)).examinations;
        this.error = null;
        this.$router.replace({ query: Object.fromEntries(Object.entries(this.filters).filter(([, v]) => v)) });
      } catch (err) {
        this.error = err.message;
      }
    },
  },
  template: `
  <div>
    <page-header title="Examinations" subtitle="Search and filter examinations; book a slot while booking is open."></page-header>
    <form class="row g-2 mb-3" @submit.prevent="load">
      <div class="col-12 col-md-4"><input v-model="filters.q" type="search" class="form-control" placeholder="Search examination or course"></div>
      <div class="col-6 col-md-2"><select v-model="filters.course_id" class="form-select" @change="load"><option value="">All courses</option>
        <option v-for="c in courses" :key="c.id" :value="String(c.id)">{{ c.code }}</option></select></div>
      <div class="col-6 col-md-2"><select v-model="filters.exam_type" class="form-select" @change="load"><option value="">All types</option>
        <option v-for="t in EXAM_TYPES" :key="t.value" :value="t.value">{{ t.label }}</option></select></div>
      <div class="col-6 col-md-2"><select v-model="filters.status" class="form-select" @change="load"><option value="">Any status</option>
        <option value="slot_creation">Opening soon</option><option value="booking_open">Booking open</option>
        <option value="closed">Closed</option><option value="completed">Completed</option></select></div>
      <div class="col-6 col-md-2 d-flex align-items-center">
        <div class="form-check"><input id="bookable" class="form-check-input" type="checkbox" true-value="1" false-value="" v-model="filters.bookable" @change="load">
          <label class="form-check-label" for="bookable">Bookable now</label></div>
      </div>
    </form>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="!exams && !error"></loading-block>
    <empty-state v-else-if="exams && !shown.length" text="No examinations match your search."></empty-state>
    <div v-else-if="exams" class="row g-3">
      <div v-for="e in shown" :key="e.id" class="col-md-6 col-xl-4">
        <div class="card h-100">
          <div class="card-body">
            <div class="d-flex justify-content-between align-items-start gap-2 mb-1">
              <h2 class="h6 mb-0">{{ e.name }}</h2><status-badge :status="e.status" :label="e.status_label"></status-badge>
            </div>
            <div class="small text-secondary mb-2">{{ e.course.code }} – {{ e.course.name }}</div>
            <div class="small">{{ e.exam_type_label }} · {{ e.duration_minutes }} min · {{ e.maximum_marks }} marks</div>
            <div class="small">Booking: {{ $f.fmtDateTime(e.booking_start) }} → {{ $f.fmtDateTime(e.booking_end) }}</div>
            <div v-if="e.my_booking" class="small mt-2 text-success fw-semibold">You have a {{ e.my_booking.status }} booking.</div>
          </div>
          <div class="card-footer bg-surface">
            <router-link :to="'/student/examinations/' + e.id" class="btn btn-sm" :class="e.bookable && !e.my_booking ? 'btn-primary' : 'btn-outline-secondary'">
              {{ e.bookable && !e.my_booking ? 'View slots & book' : 'View details' }}</router-link>
          </div>
        </div>
      </div>
    </div>
  </div>`,
};

export const StudentExamSlots = {
  props: ["id"],
  data: () => ({ data: null, error: null, busy: null }),
  created() {
    this.load();
  },
  methods: {
    async load() {
      try {
        this.data = await api.get(`/student/examinations/${this.id}`);
      } catch (err) {
        this.error = err.message;
      }
    },
    async book(slot) {
      if (!confirm(`Book ${this.$f.fmtSlot(slot)} with ${this.$f.examinerLabel(slot.examiner)}?`)) return;
      this.busy = slot.id;
      try {
        notify((await api.post(`/student/slots/${slot.id}/book`)).message);
        this.load();
      } catch (err) {
        notify(err.message, "danger");
        this.load();
      } finally {
        this.busy = null;
      }
    },
    async cancel() {
      if (!confirm("Cancel this booking? The seat will be released.")) return;
      try {
        notify((await api.post(`/student/bookings/${this.data.my_booking.id}/cancel`)).message);
        this.load();
      } catch (err) {
        notify(err.message, "danger");
      }
    },
    waitPosition(slot) {
      return this.data.my_waitlist[String(slot.id)];
    },
    async toggleWaitlist(slot) {
      this.busy = slot.id;
      try {
        const leaving = Boolean(this.waitPosition(slot));
        const data = leaving ? await api.del(`/student/slots/${slot.id}/waitlist`) : await api.post(`/student/slots/${slot.id}/waitlist`);
        notify(data.message);
      } catch (err) {
        notify(err.message, "danger");
      } finally {
        this.busy = null;
        this.load();
      }
    },
  },
  template: `
  <div>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="!data && !error"></loading-block>
    <template v-if="data">
      <page-header :title="data.examination.name" :subtitle="data.examination.course.code + ' – ' + data.examination.course.name" back="/student/examinations"></page-header>
      <div class="row g-3">
        <div class="col-lg-4 order-lg-2">
          <div class="card mb-3"><div class="card-body small">
            <div class="mb-1"><status-badge :status="data.examination.status" :label="data.examination.status_label"></status-badge></div>
            <div>{{ data.examination.exam_type_label }} · {{ data.examination.duration_minutes }} minutes · {{ data.examination.maximum_marks }} marks</div>
            <div class="mt-1">Booking deadline: <strong>{{ $f.fmtDateTime(data.examination.booking_end) }} {{ $f.TZ }}</strong></div>
            <div v-if="data.examination.instructions" class="mt-2"><div class="fw-semibold">Instructions</div><div class="pre-line">{{ data.examination.instructions }}</div></div>
          </div></div>
          <div v-if="data.my_booking" class="card border-success"><div class="card-body">
            <div class="fw-semibold text-success mb-1">Your booking</div>
            <div>{{ $f.fmtSlot(data.my_booking.slot) }} {{ $f.TZ }}</div>
            <div class="small">Examiner: {{ $f.examinerLabel(data.my_booking.slot.examiner) }}</div>
            <div class="small mb-2">Status: <status-badge :status="data.my_booking.status"></status-badge></div>
            <button v-if="data.my_booking.can_cancel" class="btn btn-sm btn-outline-danger" @click="cancel">Cancel booking</button>
            <div v-else class="small text-secondary">{{ data.my_booking.cancel_block_reason }}</div>
          </div></div>
        </div>
        <div class="col-lg-8 order-lg-1">
          <div v-if="data.block_reason" class="alert alert-secondary">{{ data.block_reason }}</div>
          <empty-state v-else-if="!data.slots.length" text="No slots are available for this examination yet."></empty-state>
          <div v-else class="list-group">
            <div v-for="s in data.slots" :key="s.id" class="list-group-item d-flex flex-wrap align-items-center gap-2">
              <div class="flex-grow-1">
                <div class="fw-semibold">{{ $f.fmtSlot(s) }} <span class="small text-secondary">{{ $f.TZ }}</span></div>
                <div class="small text-secondary">{{ $f.examinerLabel(s.examiner) }} · {{ s.available_seats }} of {{ s.capacity }} seat(s) left
                  <span v-if="s.waitlist_count"> · {{ s.waitlist_count }} waiting</span></div>
              </div>
              <status-badge :status="s.status"></status-badge>
              <button v-if="s.status === 'full' && !data.my_booking" class="btn btn-sm"
                      :class="waitPosition(s) ? 'btn-outline-secondary' : 'btn-outline-primary'" :disabled="busy === s.id" @click="toggleWaitlist(s)">
                {{ waitPosition(s) ? 'Leave waitlist (#' + waitPosition(s) + ')' : 'Join waitlist' }}</button>
              <button v-else class="btn btn-sm btn-primary" :disabled="Boolean(data.my_booking) || s.status === 'full' || busy === s.id" @click="book(s)">
                {{ data.my_booking?.slot_id === s.id || data.my_booking?.slot?.id === s.id ? 'Booked' : 'Book' }}</button>
            </div>
          </div>
          <p class="small text-secondary mt-2">You can book one slot per examination and cancel it until the booking deadline.
            If a slot is full, join its waitlist: when a seat opens you are booked automatically and emailed.</p>
        </div>
      </div>
    </template>
  </div>`,
};

export const StudentBookings = {
  data: () => ({ data: null, error: null }),
  created() {
    this.load();
  },
  methods: {
    async load() {
      try {
        this.data = await api.get("/student/bookings");
      } catch (err) {
        this.error = err.message;
      }
    },
    async cancel(b) {
      if (!confirm(`Cancel your booking for ${b.exam.name}?`)) return;
      try {
        notify((await api.post(`/student/bookings/${b.id}/cancel`)).message);
        this.load();
      } catch (err) {
        notify(err.message, "danger");
      }
    },
    async leaveWaitlist(w) {
      try {
        notify((await api.del(`/student/slots/${w.slot.id}/waitlist`)).message);
        this.load();
      } catch (err) {
        notify(err.message, "danger");
      }
    },
  },
  template: `
  <div>
    <page-header title="My bookings" subtitle="Upcoming examinations and your full examination history."></page-header>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="!data && !error"></loading-block>
    <template v-if="data">
      <h2 class="h5">Upcoming</h2>
      <empty-state v-if="!data.upcoming.length" text="No upcoming bookings."></empty-state>
      <div v-else class="row g-3 mb-4">
        <div v-for="b in data.upcoming" :key="b.id" class="col-md-6">
          <div class="card h-100"><div class="card-body">
            <div class="d-flex justify-content-between"><span class="fw-semibold">{{ b.exam.name }}</span><status-badge :status="b.status"></status-badge></div>
            <div class="small text-secondary">{{ b.exam.course_code }} · {{ b.exam.exam_type_label }}</div>
            <div class="mt-2">{{ $f.fmtSlot(b.slot) }} {{ $f.TZ }}</div>
            <div class="small">Examiner: {{ $f.examinerLabel(b.slot.examiner) }}</div>
            <a v-if="b.slot.meeting_link" class="small" :href="b.slot.meeting_link" target="_blank" rel="noopener">{{ b.slot.meeting_link }}</a>
            <div v-if="b.rescheduled_at" class="small text-info-emphasis">Rescheduled by the Admin on {{ $f.fmtDateTime(b.rescheduled_at) }}</div>
          </div>
          <div class="card-footer bg-surface">
            <button v-if="b.can_cancel" class="btn btn-sm btn-outline-danger" @click="cancel(b)">Cancel booking</button>
            <span v-else class="small text-secondary">{{ b.cancel_block_reason }}</span>
          </div></div>
        </div>
      </div>
      <template v-if="data.waitlist.length">
        <h2 class="h5">Waitlist</h2>
        <div class="list-group mb-4">
          <div v-for="w in data.waitlist" :key="w.slot.id" class="list-group-item d-flex flex-wrap align-items-center gap-2">
            <div class="flex-grow-1">
              <div class="fw-semibold">{{ w.slot.exam_name }} <span class="small text-secondary">{{ w.slot.course_code }}</span></div>
              <div class="small">{{ $f.fmtSlot(w.slot) }} {{ $f.TZ }} · {{ $f.examinerLabel(w.slot.examiner) }}</div>
            </div>
            <span class="badge bg-secondary-subtle text-secondary-emphasis border border-secondary-subtle">Number {{ w.position }} in line</span>
            <button class="btn btn-sm btn-outline-secondary" @click="leaveWaitlist(w)">Leave</button>
          </div>
        </div>
      </template>
      <h2 class="h5">History</h2>
      <empty-state v-if="!data.history.length" text="No past bookings."></empty-state>
      <div v-else class="table-responsive bg-surface border rounded">
        <table class="table align-middle mb-0">
          <thead class="emp-thead"><tr><th>Examination</th><th>Slot</th><th>Examiner</th><th>Booked on</th><th>Evaluation</th><th>Status</th></tr></thead>
          <tbody><tr v-for="b in data.history" :key="b.id">
            <td>{{ b.exam.name }}<div class="small text-secondary">{{ b.exam.course_code }}</div></td>
            <td class="small text-nowrap">{{ $f.fmtSlot(b.slot) }}</td><td>{{ $f.examinerLabel(b.slot.examiner) }}</td>
            <td class="small">{{ $f.fmtDateTime(b.booked_at) }}</td>
            <td><status-badge :status="b.evaluation_status === 'published' ? 'published' : (b.status === 'cancelled' ? 'cancelled' : 'pending')"
                              :label="b.evaluation_status === 'published' ? 'Result published' : (b.status === 'cancelled' ? '—' : 'Awaiting result')"></status-badge></td>
            <td><status-badge :status="b.status"></status-badge></td>
          </tr></tbody>
        </table>
      </div>
    </template>
  </div>`,
};

export const StudentResults = {
  data: () => ({ results: null, error: null }),
  async created() {
    try {
      this.results = (await api.get("/student/results")).results;
    } catch (err) {
      this.error = err.message;
    }
  },
  computed: {
    trendConfig() {
      const rows = [...(this.results || [])].reverse();  // oldest first, so the chart reads left to right
      if (!rows.length) return null;
      const bar = (label, data, colour) => ({ label, data, backgroundColor: colour, borderRadius: 4, maxBarThickness: 28,
                                              categoryPercentage: 0.5, barPercentage: 0.9 });  // keep each pair together
      return {
        type: "bar",
        data: {
          labels: rows.map((r) => r.exam.course_code),
          datasets: [bar("You", rows.map((r) => r.percentage), "#2a78d6"),
                     bar("Class average", rows.map((r) => r.class_average_percent), "#eb6834")],
        },
        options: {
          plugins: { legend: { position: "bottom", labels: { boxWidth: 12, usePointStyle: true } },
                     tooltip: { callbacks: { title: (items) => rows[items[0].dataIndex].exam.name, label: (i) => `${i.dataset.label}: ${i.raw}%` } } },
          scales: { y: { beginAtZero: true, max: 100, ticks: { callback: (v) => v + "%" } }, x: { grid: { display: false } } },
        },
      };
    },
  },
  template: `
  <div>
    <page-header title="Results" subtitle="Published results and examiner feedback."></page-header>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="!results && !error"></loading-block>
    <empty-state v-else-if="results && !results.length" text="No results have been published for you yet."></empty-state>
    <div v-if="results && results.length" class="mb-3">
      <chart-card title="Your performance vs the class average (%)" :config="trendConfig" :height="220"></chart-card>
    </div>
    <div v-if="results && results.length" class="row g-3">
      <div v-for="r in results" :key="r.id" class="col-md-6 col-xl-4">
        <router-link :to="'/student/results/' + r.id" class="card h-100 text-decoration-none text-body">
          <div class="card-body">
            <div class="fw-semibold">{{ r.exam.name }} <span v-if="r.is_absent" class="badge bg-danger-subtle text-danger-emphasis border border-danger-subtle">Absent</span></div>
            <div class="small text-secondary">{{ r.exam.course_code }} · {{ $f.fmtDate(r.slot.exam_date) }}</div>
            <div class="fs-4 fw-bold mt-2">{{ $f.fmtMarks(r.total_marks) }} <span class="fs-6 text-secondary">/ {{ r.exam.maximum_marks }}</span></div>
            <div class="progress" style="height: 6px"><div class="progress-bar" :style="{ width: r.percentage + '%' }"></div></div>
            <div v-if="r.class_average_percent !== null" class="small text-secondary mt-1">Class average {{ r.class_average_percent }}%</div>
            <div class="small text-secondary mt-2 text-truncate">{{ r.remarks || 'No remarks' }}</div>
          </div>
        </router-link>
      </div>
    </div>
  </div>`,
};

export const StudentResultDetail = {
  props: ["id"],
  data: () => ({ result: null, error: null }),
  async created() {
    try {
      this.result = (await api.get(`/student/results/${this.id}`)).result;
    } catch (err) {
      this.error = err.message;
    }
  },
  template: `
  <div>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="!result && !error"></loading-block>
    <template v-if="result">
      <page-header :title="result.exam.name" :subtitle="result.exam.course_code + ' – ' + result.exam.course_name" back="/student/results">
        <router-link :to="'/student/results/' + id + '/scorecard'" class="btn btn-sm btn-primary">Download scorecard</router-link>
      </page-header>
      <div class="row g-3">
        <div class="col-lg-4">
          <div class="card text-center"><div class="card-body">
            <div class="small text-secondary text-uppercase">Total marks</div>
            <div class="display-6 fw-bold text-primary">{{ $f.fmtMarks(result.total_marks) }}</div>
            <div class="text-secondary">out of {{ result.exam.maximum_marks }} ({{ result.percentage }}%)</div>
            <div v-if="result.is_absent" class="badge bg-danger-subtle text-danger-emphasis border border-danger-subtle mt-1">Marked absent</div>
            <hr>
            <div class="small">{{ $f.fmtSlot(result.slot) }}</div>
            <div class="small">Examiner: {{ $f.examinerLabel(result.examiner || result.slot.examiner) }}</div>
            <div class="small text-secondary">Published {{ $f.fmtDateTime(result.published_at) }}</div>
          </div></div>
        </div>
        <div class="col-lg-8">
          <div class="card mb-3"><div class="card-header bg-surface fw-semibold">Rubric breakdown</div>
            <div class="table-responsive"><table class="table mb-0 align-middle">
              <thead class="emp-thead"><tr><th>Criterion</th><th class="text-end">Weightage</th><th class="text-end">Marks</th></tr></thead>
              <tbody><tr v-for="s in result.scores" :key="s.criterion_id">
                <td>{{ s.criterion_name }}<div class="small text-secondary">{{ s.description }}</div></td>
                <td class="text-end">{{ s.weightage }}%</td><td class="text-end">{{ $f.fmtMarks(s.marks_awarded) }} / {{ s.maximum_marks }}</td>
              </tr></tbody>
            </table></div>
          </div>
          <div class="card"><div class="card-header bg-surface fw-semibold">Examiner feedback</div>
            <div class="card-body pre-line">{{ result.remarks || 'No remarks were added.' }}</div></div>
        </div>
      </div>
    </template>
  </div>`,
};

// Printable scorecard: the browser's Print dialog saves it as a PDF.
export const StudentScorecard = {
  props: ["id"],
  data: () => ({ result: null, error: null, auth }),
  async created() {
    try {
      this.result = (await api.get(`/student/results/${this.id}`)).result;
    } catch (err) {
      this.error = err.message;
    }
  },
  methods: {
    print() {
      window.print();
    },
  },
  template: `
  <div class="scorecard mx-auto" style="max-width: 760px">
    <error-alert :error="error"></error-alert>
    <loading-block v-if="!result && !error"></loading-block>
    <template v-if="result">
      <div class="d-flex justify-content-between align-items-center mb-3 d-print-none">
        <router-link :to="'/student/results/' + id" class="small text-decoration-none">&larr; Back to result</router-link>
        <button class="btn btn-primary btn-sm" @click="print">Print / Save as PDF</button>
      </div>
      <div class="card"><div class="card-body p-4">
        <div class="d-flex justify-content-between align-items-start border-bottom pb-3 mb-3">
          <div>
            <h1 class="h4 mb-1">Examination Scorecard</h1>
            <div class="text-secondary">Examination Management Portal</div>
          </div>
          <div class="brand-mark">EMP</div>
        </div>
        <div class="row g-3 mb-3">
          <div class="col-sm-6">
            <div class="small text-secondary">Student</div>
            <div class="fw-semibold">{{ auth.user.name }}</div>
            <div class="small">{{ auth.user.email }} · ID {{ auth.user.id }}</div>
          </div>
          <div class="col-sm-6">
            <div class="small text-secondary">Examination</div>
            <div class="fw-semibold">{{ result.exam.name }}</div>
            <div class="small">{{ result.exam.course_code }} – {{ result.exam.course_name }} · {{ result.exam.exam_type_label }}</div>
          </div>
          <div class="col-sm-6">
            <div class="small text-secondary">Date</div>
            <div>{{ $f.fmtSlot(result.slot) }} {{ $f.TZ }}</div>
          </div>
          <div class="col-sm-6">
            <div class="small text-secondary">Examiner</div>
            <div>{{ $f.examinerLabel(result.examiner || result.slot.examiner) }}</div>
          </div>
        </div>
        <table class="table table-bordered align-middle">
          <thead class="emp-thead"><tr><th>Criterion</th><th class="text-end">Weightage</th><th class="text-end">Marks</th></tr></thead>
          <tbody>
            <tr v-for="s in result.scores" :key="s.criterion_id">
              <td>{{ s.criterion_name }}<div v-if="s.description" class="small text-secondary">{{ s.description }}</div></td>
              <td class="text-end">{{ s.weightage }}%</td>
              <td class="text-end">{{ $f.fmtMarks(s.marks_awarded) }} / {{ s.maximum_marks }}</td>
            </tr>
          </tbody>
          <tfoot>
            <tr class="table-primary fw-semibold">
              <td colspan="2">Total (weighted)</td>
              <td class="text-end">{{ $f.fmtMarks(result.total_marks) }} / {{ result.exam.maximum_marks }} ({{ result.percentage }}%)</td>
            </tr>
          </tfoot>
        </table>
        <div v-if="result.is_absent" class="alert alert-danger py-2">Marked absent for this examination.</div>
        <div class="mb-3">
          <div class="small text-secondary">Examiner remarks</div>
          <div class="pre-line">{{ result.remarks || '—' }}</div>
        </div>
        <div class="small text-secondary border-top pt-2">Published {{ $f.fmtDateTime(result.published_at) }} {{ $f.TZ }}</div>
      </div></div>
    </template>
  </div>`,
};
