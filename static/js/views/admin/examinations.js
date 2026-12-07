// Admin: examinations list, create/edit form, and the examination workspace
// (timeline status, rubric, examiner assignment, slots and results).
import { api, qs } from "../../api.js";
import { EXAM_STATUSES, EXAM_TYPES, liveSearch } from "../../format.js";
import { notify } from "../../store.js";

const WINDOW_FIELDS = ["slot_creation_start", "slot_creation_end", "booking_start", "booking_end"];

function blankExam() {
  return {
    course_id: "", name: "", exam_type: "viva", duration_minutes: 30, maximum_marks: 100, instructions: "",
    slot_creation_start: "", slot_creation_end: "", booking_start: "", booking_end: "",
  };
}

export const AdminExaminations = {
  mixins: [liveSearch("exams", (vm) => vm.filters.q, (e) => [e.name, e.course.code, e.course.name, e.exam_type_label, e.status_label])],
  data: () => ({
    exams: [], courses: [], loading: true, error: null,
    filters: { q: "", status: "", exam_type: "", course_id: "" },
    EXAM_STATUSES, EXAM_TYPES,
  }),
  async created() {
    Object.assign(this.filters, this.$route.query);
    try {
      this.courses = (await api.get("/admin/courses")).courses;
    } catch {
      this.courses = [];
    }
    this.load();
  },
  methods: {
    async load() {
      this.loading = true;
      try {
        this.exams = (await api.get(`/admin/examinations${qs(this.filters)}`)).examinations;
        this.error = null;
        this.$router.replace({ query: Object.fromEntries(Object.entries(this.filters).filter(([, v]) => v)) });
      } catch (err) {
        this.error = err.message;
      } finally {
        this.loading = false;
      }
    },
  },
  template: `
  <div>
    <page-header title="Examinations" subtitle="Create examinations, configure timelines and rubrics, and publish results.">
      <router-link to="/admin/examinations/new" class="btn btn-primary btn-sm">New examination</router-link>
    </page-header>
    <form class="row g-2 mb-3" @submit.prevent="load">
      <div class="col-12 col-md-4"><input v-model="filters.q" type="search" class="form-control" aria-label="Search name or course" placeholder="Search name or course"></div>
      <div class="col-6 col-md-2">
        <select aria-label="Course" v-model="filters.course_id" class="form-select" @change="load"><option value="">All courses</option>
          <option v-for="c in courses" :key="c.id" :value="String(c.id)">{{ c.code }}</option></select>
      </div>
      <div class="col-6 col-md-2">
        <select aria-label="Examination type" v-model="filters.exam_type" class="form-select" @change="load"><option value="">All types</option>
          <option v-for="t in EXAM_TYPES" :key="t.value" :value="t.value">{{ t.label }}</option></select>
      </div>
      <div class="col-6 col-md-2">
        <select aria-label="Status" v-model="filters.status" class="form-select" @change="load"><option value="">All statuses</option>
          <option v-for="s in EXAM_STATUSES" :key="s.value" :value="s.value">{{ s.label }}</option></select>
      </div>
      <div class="col-6 col-md-2"><button class="btn btn-outline-primary w-100">Search</button></div>
    </form>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="loading"></loading-block>
    <empty-state v-else-if="!shown.length" text="No examinations match."></empty-state>
    <div v-else class="table-responsive bg-surface border rounded">
      <table class="table table-hover align-middle mb-0">
        <thead class="emp-thead"><tr>
          <th>Examination</th><th>Type</th><th class="d-none d-lg-table-cell">Slot creation</th>
          <th class="d-none d-lg-table-cell">Booking</th><th>Rubric</th><th>Slots</th><th>Status</th></tr></thead>
        <tbody>
          <tr v-for="e in shown" :key="e.id" class="cursor-pointer" @click="$router.push('/admin/examinations/' + e.id)">
            <td><router-link :to="'/admin/examinations/' + e.id" class="fw-semibold">{{ e.name }}</router-link>
              <div class="small text-secondary">{{ e.course.code }}, {{ e.duration_minutes }} min, {{ e.maximum_marks }} marks</div></td>
            <td>{{ e.exam_type_label }}</td>
            <td class="d-none d-lg-table-cell small">{{ $f.fmtDateTime(e.slot_creation_start) }}<br>→ {{ $f.fmtDateTime(e.slot_creation_end) }}</td>
            <td class="d-none d-lg-table-cell small">{{ $f.fmtDateTime(e.booking_start) }}<br>→ {{ $f.fmtDateTime(e.booking_end) }}</td>
            <td><span :class="e.rubric_ready ? 'text-success' : 'text-warning-emphasis'">{{ e.rubric_total }}%</span></td>
            <td>{{ e.slot_count }}</td>
            <td><status-badge :status="e.status" :label="e.status_label"></status-badge>
              <div v-if="e.results_published" class="small text-success">Results published</div></td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>`,
};

// Create/edit form, used on its own page (new) and inside the workspace (edit).
export const ExamForm = {
  props: { exam: Object },
  emits: ["saved"],
  data() {
    return { form: blankExam(), courses: [], errors: {}, error: null, saving: false, EXAM_TYPES };
  },
  async created() {
    if (this.exam) this.fill(this.exam);
    try {
      this.courses = (await api.get("/admin/courses")).courses;
    } catch (err) {
      this.error = err.message;
    }
  },
  watch: {
    exam(value) {
      if (value) this.fill(value);
    },
  },
  computed: {
    courseOptions() {
      return this.courses
        .filter((c) => c.status === "active" || c.id === this.form.course_id)
        .map((c) => ({ value: c.id, label: `${c.code} – ${c.name}${c.status !== "active" ? " (archived)" : ""}` }));
    },
  },
  methods: {
    fill(exam) {
      this.form = {
        course_id: exam.course.id, name: exam.name, exam_type: exam.exam_type, duration_minutes: exam.duration_minutes,
        maximum_marks: exam.maximum_marks, instructions: exam.instructions || "",
      };
      WINDOW_FIELDS.forEach((f) => { this.form[f] = exam[f] || ""; });
    },
    validate() {
      // Mirrors the server rules so mistakes show before submitting.
      const f = this.form;
      const errors = {};
      [["slot_creation_start", "slot_creation_end", "Slot creation"], ["booking_start", "booking_end", "Booking"]].forEach(([s, e, label]) => {
        if (Boolean(f[s]) !== Boolean(f[e])) errors[e] = `${label} window needs both an opening and a closing time.`;
        else if (f[s] && f[e] <= f[s]) errors[e] = `${label} must close after it opens.`;
      });
      if (!errors.booking_start && f.booking_start && f.slot_creation_end && f.booking_start < f.slot_creation_end) {
        errors.booking_start = "Booking cannot open before slot creation closes.";
      }
      this.errors = errors;
      return !Object.keys(errors).length;
    },
    async save() {
      if (!this.validate()) return;
      this.saving = true;
      this.error = null;
      try {
        const data = this.exam
          ? await api.put(`/admin/examinations/${this.exam.id}`, this.form)
          : await api.post("/admin/examinations", this.form);
        notify(data.message);
        this.$emit("saved", data.examination);
      } catch (err) {
        this.error = err.message;
        this.errors = err.errors;
      } finally {
        this.saving = false;
      }
    },
  },
  template: `
  <form @submit.prevent="save">
    <error-alert :error="error"></error-alert>
    <div class="row g-2">
      <div class="col-md-6"><form-field v-model="form.course_id" label="Course" name="course_id" type="select" :options="courseOptions"
                    placeholder="Choose a course" :errors="errors" required></form-field></div>
      <div class="col-md-6"><form-field v-model="form.name" label="Examination name" name="name" :errors="errors" required :attrs="{ maxlength: 200 }"></form-field></div>
      <div class="col-md-4"><form-field v-model="form.exam_type" label="Examination type" name="exam_type" type="select" :options="EXAM_TYPES" :errors="errors" required></form-field></div>
      <div class="col-6 col-md-4"><form-field v-model="form.duration_minutes" label="Duration (minutes)" name="duration_minutes" type="number" :errors="errors" required :attrs="{ min: 1, max: 1440, step: 1 }"></form-field></div>
      <div class="col-6 col-md-4"><form-field v-model="form.maximum_marks" label="Maximum marks" name="maximum_marks" type="number" :errors="errors" required :attrs="{ min: 0.01, max: 10000, step: 'any' }"></form-field></div>
    </div>
    <h2 class="h6 mt-2">Timeline <span class="small text-secondary fw-normal">({{ $f.TZ }})</span></h2>
    <div class="row g-2">
      <div class="col-sm-6 col-lg-3"><form-field v-model="form.slot_creation_start" label="Slot creation opens" name="slot_creation_start" type="datetime-local" :errors="errors"></form-field></div>
      <div class="col-sm-6 col-lg-3"><form-field v-model="form.slot_creation_end" label="Slot creation closes" name="slot_creation_end" type="datetime-local" :errors="errors" :attrs="{ min: form.slot_creation_start || undefined }"></form-field></div>
      <div class="col-sm-6 col-lg-3"><form-field v-model="form.booking_start" label="Booking opens" name="booking_start" type="datetime-local" :errors="errors" :attrs="{ min: form.slot_creation_end || undefined }"></form-field></div>
      <div class="col-sm-6 col-lg-3"><form-field v-model="form.booking_end" label="Booking closes (deadline)" name="booking_end" type="datetime-local" :errors="errors" :attrs="{ min: form.booking_start || undefined }"></form-field></div>
    </div>
    <form-field v-model="form.instructions" label="Instructions for students" name="instructions" type="textarea" :errors="errors"
                help="Shown to students and included in the daily reminder email." :attrs="{ maxlength: 4000 }"></form-field>
    <div v-if="errors.status" class="alert alert-warning py-2">{{ errors.status }}</div>
    <button class="btn btn-primary" :disabled="saving">{{ saving ? 'Saving…' : (exam ? 'Save changes' : 'Create examination') }}</button>
  </form>`,
};

export const AdminExamNew = {
  components: { ExamForm },
  template: `
  <div>
    <page-header title="New examination" subtitle="It starts as a draft; open slot creation from its page when ready." back="/admin/examinations"></page-header>
    <div class="card"><div class="card-body">
      <exam-form @saved="exam => $router.push('/admin/examinations/' + exam.id)"></exam-form>
    </div></div>
  </div>`,
};

const STAGES = [
  { status: "draft", label: "Draft" },
  { status: "slot_creation", label: "Slot creation" },
  { status: "booking_open", label: "Booking open" },
  { status: "closed", label: "Closed" },
  { status: "completed", label: "Completed" },
];

const blankCriterion = () => ({ criterion_name: "", maximum_marks: 10, weightage: "", description: "" });

export const AdminExamDetail = {
  components: { ExamForm },
  props: ["id"],
  data: () => ({
    tab: "overview", data: null, error: null, STAGES,
    criterionEditing: null, criterion: blankCriterion(), criterionErrors: {}, criterionError: null,
    assignId: "", busy: false,
  }),
  created() {
    if (this.$route.query.tab) this.tab = this.$route.query.tab;
    this.load();
  },
  computed: {
    exam() {
      return this.data?.examination;
    },
    stageIndex() {
      return STAGES.findIndex((s) => s.status === this.exam?.status);
    },
    remainingWeightage() {
      return Math.round((100 - (this.exam?.rubric_total || 0)) * 100) / 100;
    },
  },
  methods: {
    async load() {
      try {
        this.data = await api.get(`/admin/examinations/${this.id}`);
        this.error = null;
      } catch (err) {
        this.error = err.message;
      }
    },
    setTab(tab) {
      this.tab = tab;
      this.$router.replace({ query: { tab } });
    },
    async setStatus(status) {
      this.busy = true;
      try {
        notify((await api.patch(`/admin/examinations/${this.id}/status`, { status })).message);
        this.load();
      } catch (err) {
        notify(err.message, "danger");
      } finally {
        this.busy = false;
      }
    },
    async removeExam() {
      if (!confirm(`Delete ${this.exam.name}? Its rubric and examiner assignments are deleted too.`)) return;
      try {
        notify((await api.del(`/admin/examinations/${this.id}`)).message);
        this.$router.push("/admin/examinations");
      } catch (err) {
        notify(err.message, "danger");
      }
    },
    editCriterion(c = null) {
      this.criterionEditing = c ? c.id : "new";
      this.criterion = c ? { ...c, description: c.description || "" } : { ...blankCriterion(), weightage: this.remainingWeightage || "" };
      this.criterionErrors = {};
      this.criterionError = null;
    },
    async saveCriterion() {
      try {
        const data = this.criterionEditing === "new"
          ? await api.post(`/admin/examinations/${this.id}/rubric`, this.criterion)
          : await api.put(`/admin/rubric/${this.criterionEditing}`, this.criterion);
        notify(data.message);
        this.criterionEditing = null;
        this.load();
      } catch (err) {
        this.criterionErrors = err.errors;
        this.criterionError = err.message;
      }
    },
    async deleteCriterion(c) {
      if (!confirm(`Delete criterion ${c.criterion_name}?`)) return;
      try {
        notify((await api.del(`/admin/rubric/${c.id}`)).message);
        this.load();
      } catch (err) {
        notify(err.message, "danger");
      }
    },
    async assign() {
      if (!this.assignId) return;
      try {
        notify((await api.post(`/admin/examinations/${this.id}/examiners`, { examiner_id: Number(this.assignId) })).message);
        this.assignId = "";
        this.load();
      } catch (err) {
        notify(err.message, "danger");
      }
    },
    async unassign(examiner) {
      if (!confirm(`Unassign ${examiner.name}?`)) return;
      try {
        notify((await api.del(`/admin/examinations/${this.id}/examiners/${examiner.id}`)).message);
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
      <page-header :title="exam.name" :subtitle="exam.course.code + ' – ' + exam.course.name + ', ' + exam.exam_type_label" back="/admin/examinations">
        <router-link :to="{ path: '/admin/slots', query: { exam_id: exam.id } }" class="btn btn-sm btn-outline-primary">View slots</router-link>
        <router-link :to="{ path: '/admin/bookings', query: { exam_id: exam.id } }" class="btn btn-sm btn-outline-primary">View bookings</router-link>
        <router-link :to="'/admin/examinations/' + exam.id + '/results'" class="btn btn-sm btn-primary">Results</router-link>
      </page-header>

      <ul class="nav nav-tabs mb-3">
        <li class="nav-item" v-for="t in [['overview','Timeline & status'],['edit','Details'],['rubric','Rubric (' + exam.rubric_total + '%)'],['examiners','Examiners (' + data.examiners.length + ')']]" :key="t[0]">
          <button class="nav-link" :class="{ active: tab === t[0] }" @click="setTab(t[0])">{{ t[1] }}</button>
        </li>
      </ul>

      <div v-if="tab === 'overview'">
        <div class="card mb-3"><div class="card-body">
          <div class="stage-track mb-3">
            <div v-for="(s, i) in STAGES" :key="s.status" class="stage" :class="{ done: i < stageIndex, current: i === stageIndex }">
              <span class="stage-dot">{{ i + 1 }}</span><span class="stage-label">{{ s.label }}</span>
            </div>
          </div>
          <div class="row g-3 small">
            <div class="col-md-6">
              <div class="fw-semibold">Slot creation window <status-badge :status="exam.slot_window"></status-badge></div>
              {{ $f.fmtDateTime(exam.slot_creation_start) }} → {{ $f.fmtDateTime(exam.slot_creation_end) }} {{ $f.TZ }}
            </div>
            <div class="col-md-6">
              <div class="fw-semibold">Booking window <status-badge :status="exam.booking_window"></status-badge></div>
              {{ $f.fmtDateTime(exam.booking_start) }} → {{ $f.fmtDateTime(exam.booking_end) }} {{ $f.TZ }}
            </div>
          </div>
          <hr>
          <div v-if="exam.results_published" class="alert alert-success mb-0">Results are published. This examination is complete.</div>
          <div v-else class="d-flex flex-wrap gap-2">
            <button v-if="exam.status !== 'slot_creation'" class="btn btn-outline-primary" :disabled="busy" @click="setStatus('slot_creation')">
              {{ exam.status === 'draft' ? 'Open slot creation' : 'Reopen slot creation' }}</button>
            <button v-if="exam.status === 'slot_creation'" class="btn btn-outline-secondary" :disabled="busy" @click="setStatus('draft')">Close slot creation (back to draft)</button>
            <button v-if="exam.status !== 'booking_open'" class="btn btn-success" :disabled="busy" @click="setStatus('booking_open')">Open student booking</button>
            <button v-if="exam.status === 'booking_open'" class="btn btn-warning" :disabled="busy" @click="setStatus('closed')">Close booking</button>
            <button v-if="exam.status === 'closed'" class="btn btn-outline-primary" :disabled="busy" @click="setStatus('completed')">Mark completed</button>
            <button v-if="!exam.slot_count" class="btn btn-outline-danger ms-auto" @click="removeExam">Delete examination</button>
          </div>
          <p class="small text-secondary mt-3 mb-0">Examiners can create slots only while the status is <em>Slot creation</em> and the slot window is open.
            Students can book and cancel only while the status is <em>Booking open</em> and before the booking deadline.</p>
        </div></div>
        <div class="row g-3">
          <div class="col-6 col-md-3"><stat-card label="Examiners" :value="exam.examiner_count"></stat-card></div>
          <div class="col-6 col-md-3"><stat-card label="Slots" :value="exam.slot_count"></stat-card></div>
          <div class="col-6 col-md-3"><stat-card label="Rubric" :value="exam.rubric_total + '%'"></stat-card></div>
          <div class="col-6 col-md-3"><stat-card label="Max marks" :value="exam.maximum_marks"></stat-card></div>
        </div>
        <div v-if="exam.instructions" class="card mt-3"><div class="card-body"><div class="fw-semibold mb-1">Instructions</div><div class="pre-line">{{ exam.instructions }}</div></div></div>
      </div>

      <div v-if="tab === 'edit'" class="card"><div class="card-body">
        <div v-if="exam.results_published" class="alert alert-info">Results are published, so the examination can no longer be edited.</div>
        <exam-form v-else :exam="exam" @saved="load"></exam-form>
      </div></div>

      <div v-if="tab === 'rubric'">
        <div class="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-2">
          <div class="flex-grow-1" style="max-width: 420px">
            <div class="small mb-1">Total weightage: <strong>{{ exam.rubric_total }}%</strong> of 100%
              <span v-if="exam.rubric_ready" class="text-success">(ready for evaluation)</span></div>
            <div class="progress" role="progressbar" :aria-valuenow="exam.rubric_total" aria-valuemin="0" aria-valuemax="100">
              <div class="progress-bar" :class="exam.rubric_ready ? 'bg-success' : 'bg-warning'" :style="{ width: Math.min(exam.rubric_total, 100) + '%' }"></div>
            </div>
          </div>
          <button class="btn btn-primary btn-sm" :disabled="data.rubric_locked || remainingWeightage <= 0" @click="editCriterion()">Add criterion</button>
        </div>
        <div v-if="data.rubric_locked" class="alert alert-info py-2">The rubric is locked because evaluations have started.</div>
        <div v-else-if="remainingWeightage <= 0" class="small text-secondary mb-2">Weightage is at 100%. Lower an existing criterion's weightage to add another.</div>
        <empty-state v-if="!data.criteria.length" text="No criteria yet. Weightages must total exactly 100% before examiners can evaluate."></empty-state>
        <div v-else class="table-responsive bg-surface border rounded">
          <table class="table align-middle mb-0">
            <thead class="emp-thead"><tr><th>Criterion</th><th>Max marks</th><th>Weightage</th><th class="text-end">Actions</th></tr></thead>
            <tbody>
              <tr v-for="c in data.criteria" :key="c.id">
                <td><div class="fw-semibold">{{ c.criterion_name }}</div><div class="small text-secondary">{{ c.description }}</div></td>
                <td>{{ c.maximum_marks }}</td><td>{{ c.weightage }}%</td>
                <td class="text-end text-nowrap">
                  <button class="btn btn-sm btn-outline-primary" :disabled="data.rubric_locked" @click="editCriterion(c)">Edit</button>
                  <button class="btn btn-sm btn-outline-danger ms-1" :disabled="data.rubric_locked" @click="deleteCriterion(c)">Delete</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div v-if="tab === 'examiners'">
        <form class="row g-2 mb-3" @submit.prevent="assign">
          <div class="col-sm-8 col-lg-5">
            <select aria-label="Examiner to assign" v-model="assignId" class="form-select" required>
              <option value="" disabled>Choose an examiner to assign</option>
              <option v-for="e in data.available_examiners" :key="e.id" :value="e.id">{{ e.name }} ({{ e.department || e.email }})</option>
            </select>
          </div>
          <div class="col-auto"><button class="btn btn-primary" :disabled="!assignId">Assign</button></div>
          <div class="col-auto"><router-link to="/admin/examiners" class="btn btn-link">Add a new examiner</router-link></div>
        </form>
        <empty-state v-if="!data.examiners.length" text="No examiners assigned yet."></empty-state>
        <div v-else class="list-group">
          <div v-for="e in data.examiners" :key="e.id" class="list-group-item d-flex justify-content-between align-items-center">
            <div><router-link :to="'/admin/examiners/' + e.id" class="fw-semibold">{{ e.name }}</router-link>
              <div class="small text-secondary">{{ e.email }}, {{ e.department || '—' }}, {{ e.slot_count }} slot(s)</div></div>
            <button class="btn btn-sm btn-outline-danger" :disabled="e.slot_count > 0" :title="e.slot_count ? 'Has slots for this examination' : ''" @click="unassign(e)">Unassign</button>
          </div>
        </div>
      </div>
    </template>

    <modal-dialog :show="criterionEditing !== null" :title="criterionEditing === 'new' ? 'Add criterion' : 'Edit criterion'" @close="criterionEditing = null">
      <error-alert :error="criterionError"></error-alert>
      <form id="criterion-form" @submit.prevent="saveCriterion">
        <form-field v-model="criterion.criterion_name" label="Criterion name" name="criterion_name" :errors="criterionErrors" required :attrs="{ maxlength: 200 }"></form-field>
        <div class="row g-2">
          <div class="col-6"><form-field v-model="criterion.maximum_marks" label="Maximum marks" name="maximum_marks" type="number" :errors="criterionErrors" required :attrs="{ min: 0.01, step: 'any' }"></form-field></div>
          <div class="col-6"><form-field v-model="criterion.weightage" label="Weightage (%)" name="weightage" type="number" :errors="criterionErrors" required :attrs="{ min: 0.01, max: 100, step: 'any' }"></form-field></div>
        </div>
        <form-field v-model="criterion.description" label="Description" name="description" type="textarea" :errors="criterionErrors" :attrs="{ maxlength: 2000 }"></form-field>
      </form>
      <template #footer>
        <button class="btn btn-secondary" @click="criterionEditing = null">Cancel</button>
        <button class="btn btn-primary" form="criterion-form">Save criterion</button>
      </template>
    </modal-dialog>
  </div>`,
};
