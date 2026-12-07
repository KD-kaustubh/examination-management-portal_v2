// Admin: examiners (created only by the Admin) and students.
import { api, qs } from "../../api.js";
import { liveSearch } from "../../format.js";
import { notify } from "../../store.js";

const blankExaminer = () => ({ name: "", email: "", phone: "", department: "", designation: "", password: "", confirm_password: "" });

async function toggleActive(kind, person, reload) {
  const active = !person.is_active;
  if (!active && !confirm(`Deactivate ${person.name}? They will not be able to log in.`)) return;
  try {
    notify((await api.patch(`/admin/${kind}/${person.id}/active`, { active })).message);
    reload();
  } catch (err) {
    notify(err.message, "danger");
  }
}

export const AdminExaminers = {
  mixins: [liveSearch("examiners", (vm) => vm.q, (e) => [e.name, e.email, e.department, e.designation, e.proctor_id, e.phone])],
  data: () => ({
    examiners: [], loading: true, error: null, q: "", active: "",
    editing: null, form: blankExaminer(), errors: {}, formError: null, saving: false,
  }),
  created() {
    this.load();
  },
  methods: {
    async load() {
      this.loading = true;
      try {
        this.examiners = (await api.get(`/admin/examiners${qs({ q: this.q, active: this.active })}`)).examiners;
        this.error = null;
      } catch (err) {
        this.error = err.message;
      } finally {
        this.loading = false;
      }
    },
    open(examiner = null) {
      this.editing = examiner ? examiner.id : "new";
      this.form = examiner
        ? { ...blankExaminer(), ...Object.fromEntries(Object.keys(blankExaminer()).map((k) => [k, examiner[k] || ""])), password: "", confirm_password: "" }
        : blankExaminer();
      this.errors = {};
      this.formError = null;
    },
    async save() {
      if (this.form.password !== this.form.confirm_password) {
        this.errors = { confirm_password: "Passwords must match." };
        return;
      }
      this.saving = true;
      try {
        const data = this.editing === "new"
          ? await api.post("/admin/examiners", this.form)
          : await api.put(`/admin/examiners/${this.editing}`, this.form);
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
    toggle(examiner) {
      toggleActive("examiners", examiner, this.load);
    },
  },
  template: `
  <div>
    <page-header title="Examiners" subtitle="Examiners can log in only after the Admin adds them here.">
      <button class="btn btn-primary btn-sm" @click="open()">Add examiner</button>
    </page-header>
    <form class="row g-2 mb-3" @submit.prevent="load">
      <div class="col-sm-6 col-lg-4"><input v-model="q" type="search" class="form-control" aria-label="Search name, email, department" placeholder="Search name, email, department"></div>
      <div class="col-sm-4 col-lg-3"><select aria-label="Account status" v-model="active" class="form-select" @change="load">
        <option value="">All</option><option value="true">Active</option><option value="false">Deactivated</option></select></div>
      <div class="col-auto"><button class="btn btn-outline-primary">Search</button></div>
    </form>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="loading"></loading-block>
    <empty-state v-else-if="!shown.length" text="No examiners found."></empty-state>
    <div v-else class="table-responsive bg-surface border rounded">
      <table class="table table-hover align-middle mb-0">
        <thead class="emp-thead"><tr><th>Examiner</th><th class="d-none d-md-table-cell">Department</th><th>Exams</th><th>Slots</th><th>Booked</th><th>Status</th><th class="text-end">Actions</th></tr></thead>
        <tbody>
          <tr v-for="e in shown" :key="e.id">
            <td><router-link :to="'/admin/examiners/' + e.id" class="fw-semibold">{{ e.name }}</router-link>
              <span class="badge bg-body-tertiary text-body border ms-1">{{ e.proctor_id }}</span><div class="small text-secondary">{{ e.email }}</div></td>
            <td class="d-none d-md-table-cell">{{ e.department || '—' }}<div class="small text-secondary">{{ e.designation }}</div></td>
            <td>{{ e.assigned_exams }}</td><td>{{ e.slot_count }}</td><td>{{ e.active_bookings }}</td>
            <td><status-badge :status="e.is_active ? 'active' : 'inactive'" :label="e.is_active ? 'Active' : 'Deactivated'"></status-badge></td>
            <td class="text-end text-nowrap">
              <button class="btn btn-sm btn-outline-primary" @click="open(e)">Edit</button>
              <button class="btn btn-sm ms-1" :class="e.is_active ? 'btn-outline-danger' : 'btn-outline-success'" @click="toggle(e)">{{ e.is_active ? 'Deactivate' : 'Activate' }}</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <modal-dialog :show="editing !== null" :title="editing === 'new' ? 'Add examiner' : 'Edit examiner'" @close="editing = null">
      <error-alert :error="formError"></error-alert>
      <form id="examiner-form" @submit.prevent="save">
        <form-field v-model="form.name" label="Full name" name="name" :errors="errors" required :attrs="{ maxlength: 120 }"></form-field>
        <form-field v-model="form.email" label="Email (login)" name="email" type="email" :errors="errors" required :attrs="{ maxlength: 255 }"></form-field>
        <div class="row g-2">
          <div class="col-sm-6"><form-field v-model="form.department" label="Department" name="department" :errors="errors" :attrs="{ maxlength: 120 }"></form-field></div>
          <div class="col-sm-6"><form-field v-model="form.designation" label="Designation" name="designation" :errors="errors" :attrs="{ maxlength: 120 }"></form-field></div>
        </div>
        <form-field v-model="form.phone" label="Phone" name="phone" type="tel" :errors="errors" :attrs="{ pattern: $f.PHONE_PATTERN, title: '10-digit phone number' }"></form-field>
        <form-field v-model="form.password" :label="editing === 'new' ? 'Initial password' : 'Reset password'" name="password" type="password"
                    :errors="errors" :required="editing === 'new'" :help="editing === 'new' ? 'Share it with the examiner; they can change it in their profile.' : 'Leave empty to keep the current password.'"
                    :attrs="{ minlength: 8, maxlength: 128, autocomplete: 'new-password' }"></form-field>
        <form-field v-if="editing === 'new' || form.password" v-model="form.confirm_password" label="Confirm password" name="confirm_password"
                    type="password" :errors="errors" required :toggle="false" :attrs="{ minlength: 8, maxlength: 128, autocomplete: 'new-password' }"></form-field>
      </form>
      <template #footer>
        <button class="btn btn-secondary" @click="editing = null">Cancel</button>
        <button class="btn btn-primary" form="examiner-form" :disabled="saving">{{ saving ? 'Saving…' : 'Save examiner' }}</button>
      </template>
    </modal-dialog>
  </div>`,
};

export const AdminExaminerDetail = {
  props: ["id"],
  data: () => ({ data: null, error: null }),
  created() {
    this.load();
  },
  methods: {
    async load() {
      try {
        this.data = await api.get(`/admin/examiners/${this.id}`);
      } catch (err) {
        this.error = err.message;
      }
    },
    toggle() {
      toggleActive("examiners", this.data.examiner, this.load);
    },
  },
  template: `
  <div>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="!data && !error"></loading-block>
    <template v-if="data">
      <page-header :title="data.examiner.name" :subtitle="'Proctor ' + data.examiner.proctor_id + ', ' + data.examiner.email + ', ' + (data.examiner.department || 'No department')" back="/admin/examiners">
        <button class="btn btn-sm" :class="data.examiner.is_active ? 'btn-outline-danger' : 'btn-outline-success'" @click="toggle">{{ data.examiner.is_active ? 'Deactivate' : 'Activate' }}</button>
      </page-header>
      <div class="row g-3 mb-3">
        <div class="col-6 col-md-3"><stat-card label="Assigned exams" :value="data.examiner.assigned_exams"></stat-card></div>
        <div class="col-6 col-md-3"><stat-card label="Slots" :value="data.examiner.slot_count"></stat-card></div>
        <div class="col-6 col-md-3"><stat-card label="Active bookings" :value="data.examiner.active_bookings"></stat-card></div>
        <div class="col-6 col-md-3"><stat-card label="Phone" :value="data.examiner.phone || '—'"></stat-card></div>
      </div>
      <h2 class="h5">Assigned examinations</h2>
      <div class="list-group mb-3">
        <router-link v-for="e in data.examinations" :key="e.id" :to="'/admin/examinations/' + e.id" class="list-group-item list-group-item-action d-flex justify-content-between">
          <span>{{ e.name }} <span class="text-secondary small">{{ e.course.code }}</span></span><status-badge :status="e.status" :label="e.status_label"></status-badge>
        </router-link>
        <div v-if="!data.examinations.length" class="list-group-item text-secondary">Not assigned to any examination.</div>
      </div>
      <h2 class="h5">Slots</h2>
      <empty-state v-if="!data.slots.length" text="No slots created."></empty-state>
      <div v-else class="table-responsive bg-surface border rounded">
        <table class="table table-sm align-middle mb-0">
          <thead class="emp-thead"><tr><th>Examination</th><th>Date &amp; time</th><th>Seats</th><th>Status</th></tr></thead>
          <tbody><tr v-for="s in data.slots" :key="s.id">
            <td>{{ s.exam_name }} <span class="small text-secondary">{{ s.course_code }}</span></td><td>{{ $f.fmtSlot(s) }}</td>
            <td>{{ s.booked }} / {{ s.capacity }}</td><td><status-badge :status="s.status"></status-badge></td>
          </tr></tbody>
        </table>
      </div>
    </template>
  </div>`,
};

export const AdminStudents = {
  mixins: [liveSearch("students", (vm) => vm.q, (s) => [s.name, s.email, s.department, s.phone])],
  data: () => ({
    students: [], loading: true, error: null, q: "", active: "",
    importing: false, importFile: null, importError: null, importRows: [], importBusy: false,
  }),
  created() {
    this.load();
  },
  methods: {
    openImport() {
      Object.assign(this, { importing: true, importFile: null, importError: null, importRows: [] });
    },
    async runImport() {
      if (!this.importFile) {
        this.importError = "Choose a CSV file.";
        return;
      }
      this.importBusy = true;
      try {
        const data = await api.post("/admin/students/import", { csv: await this.importFile.text() });
        notify(data.message);
        this.importing = false;
        this.load();
      } catch (err) {
        this.importError = err.message;
        this.importRows = err.data?.rows || [];
      } finally {
        this.importBusy = false;
      }
    },
    async load() {
      this.loading = true;
      try {
        this.students = (await api.get(`/admin/students${qs({ q: this.q, active: this.active })}`)).students;
        this.error = null;
      } catch (err) {
        this.error = err.message;
      } finally {
        this.loading = false;
      }
    },
    toggle(student) {
      toggleActive("students", student, this.load);
    },
  },
  template: `
  <div>
    <page-header title="Students" subtitle="Students register themselves or are imported from CSV; you can view and deactivate accounts.">
      <button class="btn btn-primary" @click="openImport">Import CSV</button>
    </page-header>
    <modal-dialog :show="importing" title="Import students from CSV" size="lg" @close="importing = false">
      <p class="small mb-2">Columns: <code>name</code>, <code>email</code> (required), <code>phone</code>, <code>department</code>.
        Each student is emailed a temporary password. If any row has a problem, nothing is imported.</p>
      <pre class="small bg-body-tertiary border rounded p-2 mb-3">name,email,phone,department
Asha Rao,asha@example.com,9876500001,BS Data Science</pre>
      <input type="file" accept=".csv,text/csv" class="form-control" aria-label="CSV file" @change="importFile = $event.target.files[0] || null">
      <div v-if="importError" class="alert alert-danger mt-3 mb-0 py-2">{{ importError }}</div>
      <div v-if="importRows.length" class="table-responsive mt-2">
        <table class="table table-sm mb-0"><thead><tr><th>Row</th><th>Problem</th></tr></thead>
          <tbody><tr v-for="r in importRows" :key="r.row"><td>{{ r.row }}</td>
            <td><div v-for="(msg, field) in r.errors" :key="field"><span class="fw-semibold">{{ field }}:</span> {{ msg }}</div></td></tr></tbody>
        </table>
      </div>
      <template #footer>
        <button class="btn btn-outline-secondary" @click="importing = false">Close</button>
        <button class="btn btn-primary" :disabled="importBusy" @click="runImport">{{ importBusy ? 'Importing…' : 'Import' }}</button>
      </template>
    </modal-dialog>
    <form class="row g-2 mb-3" @submit.prevent="load">
      <div class="col-sm-6 col-lg-4"><input v-model="q" type="search" class="form-control" aria-label="Search name, email, phone" placeholder="Search name, email, phone"></div>
      <div class="col-sm-4 col-lg-3"><select aria-label="Account status" v-model="active" class="form-select" @change="load">
        <option value="">All</option><option value="true">Active</option><option value="false">Deactivated</option></select></div>
      <div class="col-auto"><button class="btn btn-outline-primary">Search</button></div>
    </form>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="loading"></loading-block>
    <empty-state v-else-if="!shown.length" text="No students found."></empty-state>
    <div v-else class="table-responsive bg-surface border rounded">
      <table class="table table-hover align-middle mb-0">
        <thead class="emp-thead"><tr><th>S.No</th><th>Student</th><th class="d-none d-md-table-cell">Programme</th><th>Bookings</th><th class="d-none d-md-table-cell">Registered</th><th>Status</th><th class="text-end">Actions</th></tr></thead>
        <tbody>
          <tr v-for="(s, i) in shown" :key="s.id">
            <td class="text-secondary">{{ i + 1 }}</td>
            <td><router-link :to="'/admin/students/' + s.id" class="fw-semibold">{{ s.name }}</router-link><div class="small text-secondary">{{ s.email }}</div></td>
            <td class="d-none d-md-table-cell">{{ s.department || '—' }}</td>
            <td>{{ s.bookings }}</td>
            <td class="d-none d-md-table-cell small">{{ $f.fmtDateTime(s.created_at) }}</td>
            <td><status-badge :status="s.is_active ? 'active' : 'inactive'" :label="s.is_active ? 'Active' : 'Deactivated'"></status-badge></td>
            <td class="text-end"><button class="btn btn-sm" :class="s.is_active ? 'btn-outline-danger' : 'btn-outline-success'" @click="toggle(s)">{{ s.is_active ? 'Deactivate' : 'Activate' }}</button></td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>`,
};

export const AdminStudentDetail = {
  props: ["id"],
  data: () => ({ data: null, error: null }),
  async created() {
    try {
      this.data = await api.get(`/admin/students/${this.id}`);
    } catch (err) {
      this.error = err.message;
    }
  },
  template: `
  <div>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="!data && !error"></loading-block>
    <template v-if="data">
      <page-header :title="data.student.name" :subtitle="'Student ID ' + data.student.id + ', ' + data.student.email" back="/admin/students"></page-header>
      <h2 class="h5">Examination history</h2>
      <empty-state v-if="!data.bookings.length" text="No bookings yet."></empty-state>
      <div v-else class="table-responsive bg-surface border rounded">
        <table class="table align-middle mb-0">
          <thead class="emp-thead"><tr><th>S.No</th><th>Examination</th><th>Slot</th><th>Examiner</th><th>Marks</th><th>Status</th></tr></thead>
          <tbody><tr v-for="(b, i) in data.bookings" :key="b.id">
            <td class="text-secondary">{{ i + 1 }}</td>
            <td>{{ b.exam.name }}<div class="small text-secondary">{{ b.exam.course_code }}</div></td>
            <td class="small">{{ $f.fmtSlot(b.slot) }}</td><td>{{ b.slot.examiner.name }}</td>
            <td>{{ b.evaluation && b.evaluation.total_marks !== null ? $f.fmtMarks(b.evaluation.total_marks) + ' / ' + b.exam.maximum_marks : '—' }}
              <div class="small text-secondary">{{ $f.titleCase(b.evaluation_status) }}</div></td>
            <td><status-badge :status="b.status"></status-badge></td>
          </tr></tbody>
        </table>
      </div>
    </template>
  </div>`,
};
