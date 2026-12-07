// Admin: all slots (reschedule, reassign examiner), all bookings (reschedule,
// cancel), examination results (progress, publish) and the activity log.
import { api, qs } from "../../api.js";
import { liveSearch } from "../../format.js";
import { notify } from "../../store.js";

export const AdminSlots = {
  mixins: [liveSearch("slots", (vm) => vm.filters.q, (s) => [s.exam_name, s.course_code, s.examiner.name, s.exam_date, s.start_time, s.status])],
  data: () => ({
    slots: [], exams: [], examiners: [], loading: true, error: null,
    filters: { exam_id: "", examiner_id: "", status: "", date: "", q: "" },
    editSlot: null, form: {}, errors: {}, formError: null,
    reassignSlot: null, reassignOptions: [], reassignTo: "", reassignError: null,
  }),
  async created() {
    Object.assign(this.filters, this.$route.query);
    try {
      const [exams, examiners] = await Promise.all([api.get("/admin/examinations"), api.get("/admin/examiners")]);
      this.exams = exams.examinations;
      this.examiners = examiners.examiners;
    } catch {
      // Filters are optional; the list still loads.
    }
    this.load();
  },
  methods: {
    async load() {
      this.loading = true;
      try {
        this.slots = (await api.get(`/admin/slots${qs(this.filters)}`)).slots;
        this.error = null;
      } catch (err) {
        this.error = err.message;
      } finally {
        this.loading = false;
      }
    },
    openEdit(slot) {
      this.editSlot = slot;
      this.form = { exam_date: slot.exam_date, start_time: slot.start_time, end_time: slot.end_time, capacity: slot.capacity,
                    meeting_link: slot.meeting_link || "", notes: slot.notes || "" };
      this.errors = {};
      this.formError = null;
    },
    async saveEdit() {
      try {
        notify((await api.put(`/admin/slots/${this.editSlot.id}`, this.form)).message);
        this.editSlot = null;
        this.load();
      } catch (err) {
        this.errors = err.errors;
        this.formError = err.message;
      }
    },
    async openReassign(slot) {
      this.reassignSlot = slot;
      this.reassignTo = "";
      this.reassignError = null;
      try {
        const data = await api.get(`/admin/slots/${slot.id}`);
        this.reassignOptions = data.examiners.filter((e) => e.id !== slot.examiner.id);
      } catch (err) {
        this.reassignError = err.message;
      }
    },
    async saveReassign() {
      try {
        notify((await api.post(`/admin/slots/${this.reassignSlot.id}/reassign`, { examiner_id: Number(this.reassignTo) })).message);
        this.reassignSlot = null;
        this.load();
      } catch (err) {
        this.reassignError = err.message;
      }
    },
    async remove(slot) {
      if (!confirm("Remove this slot? Slots with active bookings cannot be removed.")) return;
      try {
        notify((await api.del(`/admin/slots/${slot.id}`)).message);
        this.load();
      } catch (err) {
        notify(err.message, "danger");
      }
    },
  },
  template: `
  <div>
    <page-header title="Examination slots" subtitle="Every examiner's slots. Reschedule or reassign in exceptional situations."></page-header>
    <form class="row g-2 mb-3" @submit.prevent="load">
      <div class="col-12 col-md-3"><input v-model="filters.q" type="search" class="form-control" aria-label="Search exam, course, examiner" placeholder="Search exam, course, examiner"></div>
      <div class="col-6 col-md-3"><select aria-label="Examination" v-model="filters.exam_id" class="form-select" @change="load"><option value="">All examinations</option>
        <option v-for="e in exams" :key="e.id" :value="String(e.id)">{{ e.course.code }}, {{ e.name }}</option></select></div>
      <div class="col-6 col-md-2"><select aria-label="Examiner" v-model="filters.examiner_id" class="form-select" @change="load"><option value="">All examiners</option>
        <option v-for="e in examiners" :key="e.id" :value="String(e.id)">{{ e.name }}</option></select></div>
      <div class="col-6 col-md-2"><select aria-label="Status" v-model="filters.status" class="form-select" @change="load"><option value="">All statuses</option>
        <option v-for="s in ['available','full','cancelled','completed']" :key="s" :value="s">{{ $f.titleCase(s) }}</option></select></div>
      <div class="col-6 col-md-2"><input v-model="filters.date" type="date" class="form-control" @change="load" aria-label="Date"></div>
    </form>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="loading"></loading-block>
    <empty-state v-else-if="!shown.length" text="No slots match."></empty-state>
    <div v-else class="table-responsive bg-surface border rounded">
      <table class="table table-hover align-middle mb-0">
        <thead class="emp-thead"><tr><th>Date &amp; time</th><th>Examination</th><th>Examiner</th><th>Seats</th><th>Status</th><th class="text-end">Actions</th></tr></thead>
        <tbody>
          <tr v-for="s in shown" :key="s.id">
            <td class="text-nowrap">{{ $f.fmtSlot(s) }}</td>
            <td>{{ s.exam_name }}<div class="small text-secondary">{{ s.course_code }}</div></td>
            <td>{{ s.examiner.name }}</td>
            <td><router-link :to="{ path: '/admin/bookings', query: { slot_id: s.id } }">{{ s.booked }} / {{ s.capacity }}</router-link></td>
            <td><status-badge :status="s.status"></status-badge></td>
            <td class="text-end text-nowrap">
              <template v-if="s.status === 'available' || s.status === 'full'">
                <button class="btn btn-sm btn-outline-primary" @click="openEdit(s)">Reschedule</button>
                <button class="btn btn-sm btn-outline-secondary ms-1" @click="openReassign(s)">Reassign</button>
                <button class="btn btn-sm btn-outline-danger ms-1" :disabled="s.booked > 0" @click="remove(s)">Remove</button>
              </template>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <modal-dialog :show="Boolean(editSlot)" title="Reschedule slot" @close="editSlot = null">
      <p class="small text-secondary" v-if="editSlot">{{ editSlot.exam_name }} with {{ editSlot.examiner.name }}, {{ editSlot.booked }} booked.
        Booked students are emailed when the time changes.</p>
      <error-alert :error="formError"></error-alert>
      <form id="slot-edit" @submit.prevent="saveEdit">
        <div class="row g-2">
          <div class="col-sm-4"><form-field v-model="form.exam_date" label="Date" name="exam_date" type="date" :errors="errors" required></form-field></div>
          <div class="col-6 col-sm-4"><form-field v-model="form.start_time" label="Start" name="start_time" type="time" :errors="errors" required></form-field></div>
          <div class="col-6 col-sm-4"><form-field v-model="form.end_time" label="End" name="end_time" type="time" :errors="errors" required></form-field></div>
        </div>
        <form-field v-model="form.capacity" label="Capacity" name="capacity" type="number" :errors="errors" required :attrs="{ min: Math.max(1, editSlot?.booked || 1), max: 500 }"></form-field>
        <form-field v-model="form.meeting_link" label="Meeting link" name="meeting_link" type="url" :errors="errors" :attrs="{ maxlength: 500 }"></form-field>
        <form-field v-model="form.notes" label="Notes" name="notes" type="textarea" :rows="2" :errors="errors" :attrs="{ maxlength: 1000 }"></form-field>
      </form>
      <template #footer>
        <button class="btn btn-secondary" @click="editSlot = null">Cancel</button>
        <button class="btn btn-primary" form="slot-edit">Save</button>
      </template>
    </modal-dialog>

    <modal-dialog :show="Boolean(reassignSlot)" title="Change the assigned examiner" @close="reassignSlot = null">
      <p class="small" v-if="reassignSlot">{{ reassignSlot.exam_name }}, {{ $f.fmtSlot(reassignSlot) }}<br>Currently: <strong>{{ reassignSlot.examiner.name }}</strong>.
        {{ reassignSlot.booked }} booked student(s) move with the slot.</p>
      <error-alert :error="reassignError"></error-alert>
      <label class="form-label" for="reassign-to">New examiner</label>
      <select id="reassign-to" v-model="reassignTo" class="form-select" required>
        <option value="" disabled>Choose an examiner assigned to this examination</option>
        <option v-for="e in reassignOptions" :key="e.id" :value="e.id">{{ e.name }}</option>
      </select>
      <div class="form-text" v-if="!reassignOptions.length">Assign another examiner to the examination first.</div>
      <template #footer>
        <button class="btn btn-secondary" @click="reassignSlot = null">Cancel</button>
        <button class="btn btn-primary" :disabled="!reassignTo" @click="saveReassign">Reassign</button>
      </template>
    </modal-dialog>
  </div>`,
};

export const AdminBookings = {
  mixins: [liveSearch("bookings", (vm) => vm.filters.q, (b) => [b.student.name, b.student.email, b.exam.name, b.exam.course_code, b.slot.examiner.name, b.status])],
  data: () => ({
    bookings: [], exams: [], loading: true, error: null,
    filters: { q: "", status: "", exam_id: "", slot_id: "" },
    moving: null, options: [], target: "", moveError: null,
  }),
  async created() {
    Object.assign(this.filters, this.$route.query);
    try {
      this.exams = (await api.get("/admin/examinations")).examinations;
    } catch {
      this.exams = [];
    }
    this.load();
  },
  watch: {
    "$route.query": function (query) {
      Object.assign(this.filters, { q: "", status: "", exam_id: "", slot_id: "" }, query);
      this.load();
    },
  },
  methods: {
    async load() {
      this.loading = true;
      try {
        this.bookings = (await api.get(`/admin/bookings${qs(this.filters)}`)).bookings;
        this.error = null;
      } catch (err) {
        this.error = err.message;
      } finally {
        this.loading = false;
      }
    },
    async openMove(booking) {
      this.moving = booking;
      this.target = "";
      this.moveError = null;
      try {
        this.options = (await api.get(`/admin/bookings/${booking.id}`)).reschedule_options;
      } catch (err) {
        this.moveError = err.message;
      }
    },
    async move() {
      try {
        notify((await api.post(`/admin/bookings/${this.moving.id}/reschedule`, { slot_id: Number(this.target) })).message);
        this.moving = null;
        this.load();
      } catch (err) {
        this.moveError = err.message;
      }
    },
    async cancel(booking) {
      if (!confirm(`Cancel ${booking.student.name}'s booking for ${booking.exam.name}?`)) return;
      try {
        notify((await api.post(`/admin/bookings/${booking.id}/cancel`)).message);
        this.load();
      } catch (err) {
        notify(err.message, "danger");
      }
    },
  },
  template: `
  <div>
    <page-header title="Bookings" subtitle="Search bookings, reschedule students to another slot or examiner."></page-header>
    <form class="row g-2 mb-3" @submit.prevent="load">
      <div class="col-12 col-md-4"><input v-model="filters.q" type="search" class="form-control" aria-label="Student, examiner, exam or booking #" placeholder="Student, examiner, exam or booking #"></div>
      <div class="col-6 col-md-4"><select aria-label="Examination" v-model="filters.exam_id" class="form-select" @change="load"><option value="">All examinations</option>
        <option v-for="e in exams" :key="e.id" :value="String(e.id)">{{ e.course.code }}, {{ e.name }}</option></select></div>
      <div class="col-6 col-md-2"><select aria-label="Status" v-model="filters.status" class="form-select" @change="load"><option value="">All statuses</option>
        <option v-for="s in ['booked','completed','cancelled']" :key="s" :value="s">{{ $f.titleCase(s) }}</option></select></div>
      <div class="col-12 col-md-2"><button class="btn btn-outline-primary w-100">Search</button></div>
    </form>
    <div v-if="filters.slot_id" class="alert alert-info py-2 d-flex justify-content-between align-items-center">
      Showing the bookings of one slot
      <router-link to="/admin/bookings" class="btn btn-sm btn-outline-secondary">Show all</router-link>
    </div>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="loading"></loading-block>
    <empty-state v-else-if="!shown.length" text="No bookings match."></empty-state>
    <div v-else class="table-responsive bg-surface border rounded">
      <table class="table table-hover align-middle mb-0">
        <thead class="emp-thead"><tr><th>S.No</th><th>Student</th><th>Examination</th><th>Slot</th><th>Examiner</th><th>Evaluation</th><th>Status</th><th class="text-end">Actions</th></tr></thead>
        <tbody>
          <tr v-for="(b, i) in shown" :key="b.id">
            <td class="text-secondary">{{ i + 1 }}</td>
            <td><router-link :to="'/admin/students/' + b.student.id">{{ b.student.name }}</router-link><div class="small text-secondary">{{ b.student.email }}</div></td>
            <td>{{ b.exam.name }}<div class="small text-secondary">{{ b.exam.course_code }}</div></td>
            <td class="small text-nowrap">{{ $f.fmtSlot(b.slot) }}<div v-if="b.rescheduled_at" class="text-info-emphasis">rescheduled</div></td>
            <td>{{ b.slot.examiner.name }}</td>
            <td><status-badge :status="b.evaluation_status"></status-badge></td>
            <td><status-badge :status="b.status"></status-badge></td>
            <td class="text-end text-nowrap">
              <template v-if="b.status === 'booked' && b.evaluation_status === 'not_started'">
                <button v-if="!b.slot.started" class="btn btn-sm btn-outline-primary me-1" @click="openMove(b)">Reschedule</button>
                <button class="btn btn-sm btn-outline-danger" @click="cancel(b)">Cancel</button>
              </template>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <modal-dialog :show="Boolean(moving)" title="Reschedule booking" size="lg" @close="moving = null">
      <p v-if="moving" class="small"><strong>{{ moving.student.name }}</strong>, {{ moving.exam.name }}<br>
        Current slot: {{ $f.fmtSlot(moving.slot) }} with {{ moving.slot.examiner.name }}</p>
      <error-alert :error="moveError"></error-alert>
      <empty-state v-if="!options.length" text="No other slot of this examination has free seats."></empty-state>
      <div v-else class="list-group">
        <label v-for="s in options" :key="s.id" class="list-group-item d-flex gap-2 align-items-center">
          <input class="form-check-input" type="radio" name="target" :value="s.id" v-model="target">
          <span class="flex-grow-1">{{ $f.fmtSlot(s) }}, {{ s.examiner.name }}</span>
          <span class="small text-secondary">{{ s.available_seats }} seat(s) left</span>
        </label>
      </div>
      <template #footer>
        <button class="btn btn-secondary" @click="moving = null">Close</button>
        <button class="btn btn-primary" :disabled="!target" @click="move">Move booking</button>
      </template>
    </modal-dialog>
  </div>`,
};

export const AdminExamResults = {
  props: ["id"],
  data: () => ({ data: null, error: null, busy: false, viewing: null }),
  created() {
    this.load();
  },
  methods: {
    async load() {
      try {
        this.data = await api.get(`/admin/examinations/${this.id}/results`);
      } catch (err) {
        this.error = err.message;
      }
    },
    async publish() {
      if (!confirm("Publish results? Students will see their marks and receive an email.")) return;
      this.busy = true;
      try {
        notify((await api.post(`/admin/examinations/${this.id}/publish`)).message);
        this.load();
      } catch (err) {
        notify(err.message, "danger");
      } finally {
        this.busy = false;
      }
    },
  },
  template: `
  <div>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="!data && !error"></loading-block>
    <template v-if="data">
      <page-header :title="'Results: ' + data.examination.name" :subtitle="data.examination.course.code + ', max ' + data.examination.maximum_marks + ' marks'"
                   :back="'/admin/examinations/' + data.examination.id">
        <button class="btn btn-success" :disabled="Boolean(data.block_reason) || busy" @click="publish">Publish results</button>
      </page-header>
      <div v-if="data.examination.results_published" class="alert alert-success">Results are published.</div>
      <div v-else-if="data.block_reason" class="alert alert-warning">{{ data.block_reason }}</div>
      <div class="row g-3 mb-3">
        <div class="col-6 col-md"><stat-card label="Eligible" :value="data.counts.eligible"></stat-card></div>
        <div class="col-6 col-md"><stat-card label="Submitted" :value="data.counts.submitted"></stat-card></div>
        <div class="col-6 col-md"><stat-card label="Drafts" :value="data.counts.draft"></stat-card></div>
        <div class="col-6 col-md"><stat-card label="Not started" :value="data.counts.not_started"></stat-card></div>
        <div class="col-6 col-md"><stat-card label="Cancelled" :value="data.counts.cancelled"></stat-card></div>
      </div>
      <div v-if="data.stats.evaluated" class="row g-3 mb-3">
        <div class="col-6 col-md-3"><stat-card label="Average" :value="data.stats.average === null ? '—' : $f.fmtMarks(data.stats.average)"
             :hint="data.stats.average_percent === null ? 'no students present' : data.stats.average_percent + '% of ' + data.examination.maximum_marks"></stat-card></div>
        <div class="col-6 col-md-3"><stat-card label="Highest" :value="data.stats.highest === null ? '—' : $f.fmtMarks(data.stats.highest)"></stat-card></div>
        <div class="col-6 col-md-3"><stat-card label="Lowest" :value="data.stats.lowest === null ? '—' : $f.fmtMarks(data.stats.lowest)"></stat-card></div>
        <div class="col-6 col-md-3"><stat-card label="Absent" :value="data.stats.absent"></stat-card></div>
      </div>
      <empty-state v-if="!data.bookings.length" text="No bookings for this examination."></empty-state>
      <div v-else class="table-responsive bg-surface border rounded">
        <table class="table align-middle mb-0">
          <thead class="emp-thead"><tr><th>Student</th><th>Slot</th><th>Examiner</th><th>Marks</th><th>Evaluation</th><th></th></tr></thead>
          <tbody><tr v-for="b in data.bookings" :key="b.id">
            <td>{{ b.student.name }}<div class="small text-secondary">{{ b.student.email }}</div></td>
            <td class="small">{{ $f.fmtSlot(b.slot) }}</td>
            <td>{{ b.evaluation?.examiner?.name || b.slot.examiner.name }}</td>
            <td>{{ b.evaluation && b.evaluation.total_marks !== null ? $f.fmtMarks(b.evaluation.total_marks) : '—' }}</td>
            <td><status-badge :status="b.evaluation_status"></status-badge>
              <span v-if="b.evaluation?.is_absent" class="badge bg-danger-subtle text-danger-emphasis border border-danger-subtle ms-1">Absent</span></td>
            <td class="text-end"><button v-if="b.evaluation" class="btn btn-sm btn-outline-secondary" @click="viewing = b">Details</button></td>
          </tr></tbody>
        </table>
      </div>
    </template>
    <modal-dialog :show="Boolean(viewing)" :title="viewing ? viewing.student.name : ''" @close="viewing = null">
      <template v-if="viewing">
        <table class="table table-sm">
          <tr v-for="s in viewing.evaluation.scores" :key="s.criterion_id"><td>{{ s.criterion_name }} <span class="text-secondary small">({{ s.weightage }}%)</span></td>
            <td class="text-end">{{ $f.fmtMarks(s.marks_awarded) }} / {{ s.maximum_marks }}</td></tr>
        </table>
        <div class="fw-semibold">Total: {{ $f.fmtMarks(viewing.evaluation.total_marks) }} / {{ viewing.exam.maximum_marks }}</div>
        <div class="mt-2 small text-secondary">Remarks</div><div class="pre-line">{{ viewing.evaluation.remarks || '—' }}</div>
      </template>
    </modal-dialog>
  </div>`,
};

export const AdminActivity = {
  mixins: [liveSearch("entries", (vm) => vm.filters.q, (e) => [e.action, e.details, e.path, e.actor.name])],
  data: () => ({ entries: [], actions: [], loading: true, error: null, filters: { q: "", action: "" } }),
  created() {
    this.load();
  },
  methods: {
    async load() {
      this.loading = true;
      try {
        const data = await api.get(`/admin/audit${qs({ action: this.filters.action })}`);
        this.entries = data.entries;
        this.actions = data.actions;
        this.error = null;
      } catch (err) {
        this.error = err.message;
      } finally {
        this.loading = false;
      }
    },
  },
  template: `
  <div>
    <page-header title="Activity log" subtitle="Every change made by the Admin, newest first."></page-header>
    <div class="row g-2 mb-3">
      <div class="col-12 col-md-8"><input v-model="filters.q" type="search" class="form-control" placeholder="Search the log" aria-label="Search the log"></div>
      <div class="col-12 col-md-4"><select v-model="filters.action" class="form-select" aria-label="Action" @change="load"><option value="">All actions</option>
        <option v-for="a in actions" :key="a" :value="a">{{ $f.titleCase(a) }}</option></select></div>
    </div>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="loading"></loading-block>
    <empty-state v-else-if="!shown.length" text="Nothing logged yet. Changes such as stage moves, reschedules and publishing results appear here."></empty-state>
    <div v-else class="table-responsive bg-surface border rounded">
      <table class="table align-middle mb-0">
        <thead class="emp-thead"><tr><th>When</th><th>Action</th><th>Details</th><th>By</th></tr></thead>
        <tbody><tr v-for="e in shown" :key="e.id">
          <td class="small text-nowrap">{{ $f.fmtDateTime(e.created_at) }}</td>
          <td class="text-nowrap"><span class="badge bg-body-tertiary text-body border">{{ $f.titleCase(e.action) }}</span></td>
          <td>{{ e.details || '—' }}<div class="small text-secondary font-monospace">{{ e.path }}</div></td>
          <td class="small">{{ e.actor.name }}</td>
        </tr></tbody>
      </table>
    </div>
  </div>`,
};
