// Examiner: dashboard, assigned examinations, slot management, booked students, evaluation.
import { api } from "../api.js";
import { notify } from "../store.js";

export const ExaminerDashboard = {
  data: () => ({ data: null, error: null }),
  async created() {
    try {
      this.data = await api.get("/examiner/dashboard");
    } catch (err) {
      this.error = err.message;
    }
  },
  template: `
  <div>
    <page-header title="Examiner dashboard" subtitle="Your examinations, slots and pending evaluations."></page-header>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="!data && !error"></loading-block>
    <template v-if="data">
      <div class="row g-3 mb-3">
        <div class="col-6 col-lg-3"><stat-card label="Assigned examinations" :value="data.counts.assigned_exams" to="/examiner/examinations"></stat-card></div>
        <div class="col-6 col-lg-3"><stat-card label="Created slots" :value="data.counts.slots" :hint="data.counts.upcoming_slots + ' upcoming'" tone="info"></stat-card></div>
        <div class="col-6 col-lg-3"><stat-card label="Booked students" :value="data.counts.booked_students" to="/examiner/students" tone="primary"></stat-card></div>
        <div class="col-6 col-lg-3"><stat-card label="Pending evaluations" :value="data.counts.pending_evaluations" :hint="data.counts.evaluated + ' evaluated'" tone="warning"></stat-card></div>
      </div>
      <div class="row g-3">
        <div class="col-lg-7">
          <div class="card h-100"><div class="card-header bg-surface fw-semibold">Assigned examinations</div>
            <div class="list-group list-group-flush">
              <router-link v-for="e in data.examinations" :key="e.id" :to="'/examiner/examinations/' + e.id" class="list-group-item list-group-item-action">
                <div class="d-flex justify-content-between"><span class="fw-semibold">{{ e.name }}</span><status-badge :status="e.status" :label="e.status_label"></status-badge></div>
                <div class="small text-secondary">{{ e.course.code }} · {{ e.exam_type_label }} · {{ e.my_slots }} slot(s) by you</div>
                <div class="small" :class="e.slot_creation_block_reason ? 'text-secondary' : 'text-success'">
                  {{ e.slot_creation_block_reason || 'Slot creation is open until ' + $f.fmtDateTime(e.slot_creation_end) }}</div>
              </router-link>
              <div v-if="!data.examinations.length" class="list-group-item text-secondary">The Admin has not assigned you to any examination yet.</div>
            </div>
          </div>
        </div>
        <div class="col-lg-5">
          <div class="card mb-3"><div class="card-header bg-surface fw-semibold">Pending evaluations</div>
            <div class="list-group list-group-flush">
              <router-link v-for="b in data.pending_evaluations" :key="b.id" :to="'/examiner/evaluate/' + b.id" class="list-group-item list-group-item-action">
                <div class="d-flex justify-content-between"><span>{{ b.student.name }}</span><status-badge :status="b.evaluation_status"></status-badge></div>
                <div class="small text-secondary">{{ b.exam.name }} · {{ $f.fmtSlot(b.slot) }}</div>
              </router-link>
              <div v-if="!data.pending_evaluations.length" class="list-group-item text-secondary">Nothing pending.</div>
            </div>
          </div>
          <div class="card"><div class="card-header bg-surface fw-semibold">Upcoming slots</div>
            <ul class="list-group list-group-flush">
              <li v-for="s in data.upcoming_slots" :key="s.id" class="list-group-item">
                <div class="d-flex justify-content-between"><span>{{ $f.fmtSlot(s) }}</span><span class="small">{{ s.booked }} / {{ s.capacity }}</span></div>
                <div class="small text-secondary">{{ s.exam_name }}</div>
              </li>
              <li v-if="!data.upcoming_slots.length" class="list-group-item text-secondary">No upcoming slots.</li>
            </ul>
          </div>
        </div>
      </div>
    </template>
  </div>`,
};

export const ExaminerExams = {
  data: () => ({ exams: null, error: null }),
  async created() {
    try {
      this.exams = (await api.get("/examiner/examinations")).examinations;
    } catch (err) {
      this.error = err.message;
    }
  },
  template: `
  <div>
    <page-header title="My examinations" subtitle="Examinations the Admin has assigned to you."></page-header>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="!exams && !error"></loading-block>
    <empty-state v-else-if="exams && !exams.length" text="No examinations assigned yet."></empty-state>
    <div v-else-if="exams" class="row g-3">
      <div v-for="e in exams" :key="e.id" class="col-md-6 col-xl-4">
        <div class="card h-100">
          <div class="card-body">
            <div class="d-flex justify-content-between align-items-start mb-1">
              <h2 class="h6 mb-0">{{ e.name }}</h2><status-badge :status="e.status" :label="e.status_label"></status-badge>
            </div>
            <div class="small text-secondary mb-2">{{ e.course.code }} – {{ e.course.name }}</div>
            <div class="small">{{ e.exam_type_label }} · {{ e.duration_minutes }} min · {{ e.maximum_marks }} marks</div>
            <div class="small">Slot creation: {{ $f.fmtDateTime(e.slot_creation_start) }} → {{ $f.fmtDateTime(e.slot_creation_end) }}</div>
            <div class="small">Booking: {{ $f.fmtDateTime(e.booking_start) }} → {{ $f.fmtDateTime(e.booking_end) }}</div>
            <div class="small mt-2"><strong>{{ e.my_slots }}</strong> slot(s) by you · rubric {{ e.rubric_total }}%
              <span v-if="e.my_completed" class="badge bg-secondary-subtle text-secondary-emphasis border border-secondary-subtle ms-1">Completed by you</span></div>
          </div>
          <div class="card-footer bg-surface d-flex gap-2">
            <router-link :to="'/examiner/examinations/' + e.id" class="btn btn-sm btn-primary">Slots</router-link>
            <router-link :to="'/examiner/examinations/' + e.id + '/students'" class="btn btn-sm btn-outline-primary">Booked students</router-link>
          </div>
        </div>
      </div>
    </div>
  </div>`,
};

const blankSlot = () => ({ exam_date: "", start_time: "", end_time: "", capacity: 1, meeting_link: "", notes: "" });

function addMinutes(time, minutes) {
  if (!time) return "";
  const [h, m] = time.split(":").map(Number);
  const total = Math.min(h * 60 + m + minutes, 23 * 60 + 59);
  return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

export const ExaminerExamSlots = {
  props: ["id"],
  data: () => ({
    data: null, error: null, editing: null, form: blankSlot(), errors: {}, formError: null, saving: false,
    split: false, slotMinutes: 30,
  }),
  created() {
    this.load();
  },
  computed: {
    exam() {
      return this.data?.examination;
    },
    canPlan() {
      return this.exam && !this.exam.slot_creation_block_reason;
    },
    pieceCount() {
      const toMin = (t) => (t ? Number(t.slice(0, 2)) * 60 + Number(t.slice(3, 5)) : 0);
      const span = toMin(this.form.end_time) - toMin(this.form.start_time);
      return this.slotMinutes > 0 && span > 0 ? Math.floor(span / this.slotMinutes) : 0;
    },
    today() {
      const d = new Date();
      return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    },
  },
  methods: {
    async load() {
      try {
        this.data = await api.get(`/examiner/examinations/${this.id}`);
      } catch (err) {
        this.error = err.message;
      }
    },
    open(slot = null) {
      this.editing = slot ? slot.id : "new";
      this.form = slot
        ? { exam_date: slot.exam_date, start_time: slot.start_time, end_time: slot.end_time, capacity: slot.capacity,
            meeting_link: slot.meeting_link || "", notes: slot.notes || "" }
        : blankSlot();
      this.errors = {};
      this.formError = null;
      this.split = false;
      this.slotMinutes = this.exam.duration_minutes;
    },
    fillEnd() {
      if (this.form.start_time && !this.form.end_time && !this.split) {
        this.form.end_time = addMinutes(this.form.start_time, this.exam.duration_minutes);
      }
    },
    async save() {
      if (this.form.end_time && this.form.start_time && this.form.end_time <= this.form.start_time) {
        this.errors = { end_time: "End time must be after the start time." };
        return;
      }
      this.saving = true;
      try {
        let data;
        if (this.editing !== "new") data = await api.put(`/examiner/slots/${this.editing}`, this.form);
        else if (this.split) data = await api.post(`/examiner/examinations/${this.id}/slots/bulk`, { ...this.form, slot_minutes: this.slotMinutes });
        else data = await api.post(`/examiner/examinations/${this.id}/slots`, this.form);
        notify(data.message);
        this.editing = null;
        this.load();
      } catch (err) {
        this.errors = err.errors;
        this.formError = err.message;
      } finally {
        this.saving = false;
      }
    },
    async remove(slot) {
      if (!confirm("Remove this slot?")) return;
      try {
        notify((await api.del(`/examiner/slots/${slot.id}`)).message);
        this.load();
      } catch (err) {
        notify(err.message, "danger");
      }
    },
    async complete(slot) {
      try {
        notify((await api.post(`/examiner/slots/${slot.id}/complete`)).message);
        this.load();
      } catch (err) {
        notify(err.message, "danger");
      }
    },
    async completeExam() {
      if (!confirm("Mark this examination as completed? All your slots for it will be closed.")) return;
      try {
        notify((await api.post(`/examiner/examinations/${this.id}/complete`)).message);
        this.load();
      } catch (err) {
        notify(err.message, "danger");
      }
    },
  },
  template: `
  <div>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="!data && !error"></loading-block>
    <template v-if="exam">
      <page-header :title="exam.name" :subtitle="exam.course.code + ' · ' + exam.exam_type_label + ' · ' + exam.duration_minutes + ' minutes per student'" back="/examiner/examinations">
        <router-link :to="'/examiner/examinations/' + exam.id + '/students'" class="btn btn-sm btn-outline-primary">Booked students</router-link>
        <button class="btn btn-sm btn-primary" :disabled="!canPlan" @click="open()">Create slot</button>
        <button v-if="exam.my_slots && !exam.my_completed" class="btn btn-sm btn-outline-dark" @click="completeExam">Mark examination as completed</button>
      </page-header>
      <div v-if="exam.my_completed" class="alert alert-dark py-2">You have completed this examination.</div>
      <div v-if="exam.slot_creation_block_reason" class="alert alert-secondary py-2">{{ exam.slot_creation_block_reason }}
        <span v-if="exam.status !== 'slot_creation'">Existing slots can no longer be edited by you; contact the Admin for changes.</span></div>
      <div v-else class="alert alert-success py-2">Slot creation is open until {{ $f.fmtDateTime(exam.slot_creation_end) }} {{ $f.TZ }}.</div>

      <empty-state v-if="!data.slots.length" text="You have not created any slots for this examination."></empty-state>
      <div v-else class="table-responsive bg-surface border rounded mb-3">
        <table class="table align-middle mb-0">
          <thead class="emp-thead"><tr><th>Date &amp; time</th><th>Seats</th><th class="d-none d-md-table-cell">Meeting link</th><th>Status</th><th class="text-end">Actions</th></tr></thead>
          <tbody><tr v-for="s in data.slots" :key="s.id">
            <td class="text-nowrap">{{ $f.fmtSlot(s) }}</td>
            <td>{{ s.booked }} / {{ s.capacity }}</td>
            <td class="d-none d-md-table-cell small text-truncate" style="max-width: 220px"><a v-if="s.meeting_link" :href="s.meeting_link" target="_blank" rel="noopener">{{ s.meeting_link }}</a><span v-else>—</span></td>
            <td><status-badge :status="s.status"></status-badge></td>
            <td class="text-end text-nowrap">
              <template v-if="canPlan && (s.status === 'available' || s.status === 'full')">
                <button class="btn btn-sm btn-outline-primary" @click="open(s)">Edit</button>
                <button class="btn btn-sm btn-outline-danger ms-1" :disabled="s.booked > 0" @click="remove(s)">Remove</button>
              </template>
              <button v-if="s.started && (s.status === 'available' || s.status === 'full')" class="btn btn-sm btn-outline-dark ms-1" @click="complete(s)">Mark completed</button>
            </td>
          </tr></tbody>
        </table>
      </div>

      <div class="card"><div class="card-header bg-surface fw-semibold">Rubric ({{ exam.rubric_total }}%)</div>
        <ul class="list-group list-group-flush">
          <li v-for="c in data.criteria" :key="c.id" class="list-group-item d-flex justify-content-between">
            <span>{{ c.criterion_name }} <span class="small text-secondary">{{ c.description }}</span></span><span class="small">{{ c.maximum_marks }} marks · {{ c.weightage }}%</span>
          </li>
          <li v-if="!data.criteria.length" class="list-group-item text-secondary">The Admin has not defined the rubric yet.</li>
        </ul>
      </div>
    </template>

    <modal-dialog :show="editing !== null" :title="editing === 'new' ? 'Create slot' : 'Edit slot'" @close="editing = null">
      <error-alert :error="formError"></error-alert>
      <form id="slot-form" @submit.prevent="save">
        <div class="row g-2">
          <div class="col-sm-4"><form-field v-model="form.exam_date" label="Date" name="exam_date" type="date" :errors="errors" required :attrs="{ min: today }"></form-field></div>
          <div class="col-6 col-sm-4"><form-field v-model="form.start_time" label="Start time" name="start_time" type="time" :errors="errors" required :attrs="{ onBlur: fillEnd }"></form-field></div>
          <div class="col-6 col-sm-4"><form-field v-model="form.end_time" label="End time" name="end_time" type="time" :errors="errors" required :attrs="{ min: form.start_time || undefined }"></form-field></div>
        </div>
        <div v-if="editing === 'new'" class="border rounded p-2 mb-3 bg-body-tertiary">
          <div class="form-check form-switch">
            <input id="split" class="form-check-input" type="checkbox" v-model="split">
            <label class="form-check-label" for="split">Split this time range into several slots</label>
          </div>
          <div v-if="split" class="d-flex align-items-center gap-2 mt-2">
            <label for="slot-minutes" class="small">Each slot</label>
            <input id="slot-minutes" type="number" class="form-control form-control-sm" style="width: 90px" v-model.number="slotMinutes"
                   :min="exam?.duration_minutes" max="1440" step="1" required>
            <span class="small">minutes · {{ pieceCount }} slot(s){{ pieceCount > 48 ? ' (max 48)' : '' }}</span>
          </div>
          <div v-if="split" class="form-text">Leftover time shorter than one slot is skipped. If any slot clashes, none are created.</div>
        </div>
        <form-field v-model="form.capacity" label="Maximum student capacity" name="capacity" type="number" :errors="errors" required :attrs="{ min: 1, max: 500, step: 1 }"></form-field>
        <form-field v-model="form.meeting_link" label="Meeting link (optional)" name="meeting_link" type="url" :errors="errors" placeholder="https://meet.google.com/…" :attrs="{ maxlength: 500 }"></form-field>
        <form-field v-model="form.notes" label="Notes (optional)" name="notes" type="textarea" :rows="2" :errors="errors" :attrs="{ maxlength: 1000 }"></form-field>
        <div class="form-text">Times are in {{ $f.TZ }}. A slot must be at least {{ exam?.duration_minutes }} minutes and must not overlap your other slots.</div>
      </form>
      <template #footer>
        <button class="btn btn-secondary" @click="editing = null">Cancel</button>
        <button class="btn btn-primary" form="slot-form" :disabled="saving">{{ saving ? 'Saving…' : (split ? 'Create slots' : 'Save slot') }}</button>
      </template>
    </modal-dialog>
  </div>`,
};

export const ExaminerStudents = {
  props: ["id"],
  data: () => ({ data: null, error: null, filter: "" }),
  watch: {
    id: { immediate: true, handler() { this.load(); } },
  },
  computed: {
    rows() {
      const rows = this.data?.bookings || [];
      if (!this.filter) return rows;
      const q = this.filter.toLowerCase();
      return rows.filter((b) => `${b.student.name} ${b.student.email} ${b.exam.name}`.toLowerCase().includes(q));
    },
  },
  methods: {
    async load() {
      try {
        this.data = await api.get(this.id ? `/examiner/examinations/${this.id}/students` : "/examiner/students");
      } catch (err) {
        this.error = err.message;
      }
    },
  },
  template: `
  <div>
    <page-header :title="data?.examination ? 'Booked students · ' + data.examination.name : 'Booked students'"
                 subtitle="Students who booked your slots. Evaluate them once their slot has started."
                 :back="id ? '/examiner/examinations/' + id : null"></page-header>
    <error-alert :error="error"></error-alert>
    <div v-if="data && data.rubric_ready === false" class="alert alert-warning py-2">The rubric is not complete (must total 100%), so evaluation cannot start yet.</div>
    <input v-if="data" v-model="filter" type="search" class="form-control mb-3" style="max-width: 360px" placeholder="Filter by student or examination">
    <loading-block v-if="!data && !error"></loading-block>
    <empty-state v-else-if="data && !rows.length" text="No students booked yet."></empty-state>
    <div v-else-if="data" class="table-responsive bg-surface border rounded">
      <table class="table align-middle mb-0">
        <thead class="emp-thead"><tr><th>Student</th><th v-if="!id">Examination</th><th>Slot</th><th>Evaluation</th><th class="text-end"></th></tr></thead>
        <tbody><tr v-for="b in rows" :key="b.id">
          <td>{{ b.student.name }}<div class="small text-secondary">{{ b.student.email }}</div></td>
          <td v-if="!id">{{ b.exam.name }}<div class="small text-secondary">{{ b.exam.course_code }}</div></td>
          <td class="small text-nowrap">{{ $f.fmtSlot(b.slot) }}</td>
          <td><status-badge :status="b.evaluation_status"></status-badge></td>
          <td class="text-end">
            <router-link v-if="b.can_evaluate" :to="'/examiner/evaluate/' + b.id" class="btn btn-sm btn-primary">{{ b.evaluation_status === 'draft' ? 'Continue' : 'Evaluate' }}</router-link>
            <router-link v-else-if="b.evaluation_status !== 'not_started'" :to="'/examiner/evaluate/' + b.id" class="btn btn-sm btn-outline-secondary">View</router-link>
            <span v-else class="small text-secondary">{{ b.slot.started ? '' : 'Slot not started' }}</span>
          </td>
        </tr></tbody>
      </table>
    </div>
  </div>`,
};

export const ExaminerEvaluate = {
  props: ["id"],
  data: () => ({ data: null, error: null, scores: {}, remarks: "", errors: {}, formError: null, saving: false }),
  created() {
    this.load();
  },
  computed: {
    locked() {
      return Boolean(this.data?.block_reason);
    },
    total() {
      // Same formula as the server: marks / max * weightage% * exam max.
      if (!this.data) return 0;
      const max = this.data.examination.maximum_marks;
      return this.data.criteria.reduce((sum, c) => {
        const v = Number(this.scores[c.id]);
        return this.scores[c.id] === "" || this.scores[c.id] === undefined || Number.isNaN(v) ? sum : sum + (v / c.maximum_marks) * (c.weightage / 100) * max;
      }, 0);
    },
    complete() {
      return this.data?.criteria.every((c) => this.scores[c.id] !== "" && this.scores[c.id] !== undefined);
    },
  },
  methods: {
    async load() {
      try {
        this.data = await api.get(`/examiner/bookings/${this.id}/evaluation`);
        const saved = Object.fromEntries((this.data.evaluation?.scores || []).map((s) => [s.criterion_id, s.marks_awarded]));
        this.scores = Object.fromEntries(this.data.criteria.map((c) => [c.id, saved[c.id] ?? ""]));
        this.remarks = this.data.evaluation?.remarks || "";
      } catch (err) {
        this.error = err.message;
      }
    },
    async markAbsent() {
      if (!confirm("Mark this student absent? Every criterion gets 0 and the evaluation is locked.")) return;
      this.saving = true;
      try {
        const data = await api.post(`/examiner/bookings/${this.id}/absent`, { remarks: this.remarks });
        notify(data.message);
        this.$router.push(`/examiner/examinations/${this.data.examination.id}/students`);
      } catch (err) {
        this.formError = err.message;
      } finally {
        this.saving = false;
      }
    },
    async save(submit) {
      if (submit && !confirm("Submit this evaluation? It cannot be edited afterwards.")) return;
      this.saving = true;
      this.errors = {};
      this.formError = null;
      try {
        const scores = Object.fromEntries(Object.entries(this.scores).map(([k, v]) => [k, v === "" ? null : Number(v)]));
        const data = await api.put(`/examiner/bookings/${this.id}/evaluation`, { scores, remarks: this.remarks, submit });
        notify(data.message);
        if (submit) this.$router.push(`/examiner/examinations/${this.data.examination.id}/students`);
        else this.load();
      } catch (err) {
        this.errors = err.errors;
        this.formError = err.message;
      } finally {
        this.saving = false;
      }
    },
  },
  template: `
  <div>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="!data && !error"></loading-block>
    <template v-if="data">
      <page-header :title="'Evaluate · ' + data.booking.student.name" :subtitle="data.examination.name + ' · ' + $f.fmtSlot(data.booking.slot)"
                   :back="'/examiner/examinations/' + data.examination.id + '/students'"></page-header>
      <div v-if="data.block_reason" class="alert alert-info">{{ data.block_reason }}</div>
      <error-alert :error="formError"></error-alert>
      <div class="row g-3">
        <div class="col-lg-8">
          <div class="card"><div class="card-body">
            <form @submit.prevent="save(true)">
              <div v-for="c in data.criteria" :key="c.id" class="row g-2 align-items-center border-bottom py-2">
                <div class="col-sm-7">
                  <label class="fw-semibold" :for="'score-' + c.id">{{ c.criterion_name }}</label>
                  <div class="small text-secondary">{{ c.description || '' }} Weightage {{ c.weightage }}%</div>
                </div>
                <div class="col-sm-5">
                  <div class="input-group">
                    <input :id="'score-' + c.id" type="number" class="form-control" :class="{ 'is-invalid': errors['score_' + c.id] }"
                           v-model="scores[c.id]" min="0" :max="c.maximum_marks" step="any" :disabled="locked">
                    <span class="input-group-text">/ {{ c.maximum_marks }}</span>
                  </div>
                  <div v-if="errors['score_' + c.id]" class="invalid-feedback d-block">{{ errors['score_' + c.id] }}</div>
                </div>
              </div>
              <div class="mt-3">
                <label class="form-label" for="remarks">Remarks / feedback for the student</label>
                <textarea id="remarks" class="form-control" rows="4" maxlength="2000" v-model="remarks" :disabled="locked"></textarea>
              </div>
              <div v-if="!locked" class="d-flex flex-wrap gap-2 mt-3">
                <button type="button" class="btn btn-outline-primary" :disabled="saving" @click="save(false)">Save draft</button>
                <button type="submit" class="btn btn-primary" :disabled="saving || !complete">Submit evaluation</button>
                <button type="button" class="btn btn-outline-danger ms-sm-auto" :disabled="saving" @click="markAbsent">Mark absent</button>
              </div>
            </form>
          </div></div>
        </div>
        <div class="col-lg-4">
          <div class="card sticky-lg-top" style="top: 80px"><div class="card-body text-center">
            <div class="small text-secondary text-uppercase">Weighted total</div>
            <div class="display-6 fw-bold text-primary">{{ $f.fmtMarks(Math.round(total * 100) / 100) }}</div>
            <div class="text-secondary">out of {{ data.examination.maximum_marks }}</div>
            <div class="mt-2"><status-badge :status="data.evaluation?.status || 'not_started'"></status-badge>
              <span v-if="data.evaluation?.is_absent" class="badge bg-danger-subtle text-danger-emphasis border border-danger-subtle ms-1">Absent</span></div>
            <div v-if="data.evaluation?.evaluated_at" class="small text-secondary mt-1">Submitted {{ $f.fmtDateTime(data.evaluation.evaluated_at) }}</div>
          </div></div>
        </div>
      </div>
    </template>
  </div>`,
};
