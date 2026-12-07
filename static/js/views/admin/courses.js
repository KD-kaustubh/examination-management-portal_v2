// Admin: course catalogue.
import { api, qs } from "../../api.js";
import { liveSearch } from "../../format.js";
import { notify } from "../../store.js";

const blank = () => ({ code: "", name: "", description: "", status: "active" });

export const AdminCourses = {
  mixins: [liveSearch("courses", (vm) => vm.q, (c) => [c.code, c.name, c.description, c.status])],
  data: () => ({
    courses: [], loading: true, error: null, q: "", status: "",
    editing: null, form: blank(), errors: {}, formError: null, saving: false,
  }),
  created() {
    this.load();
  },
  methods: {
    async load() {
      this.loading = true;
      try {
        this.courses = (await api.get(`/admin/courses${qs({ q: this.q, status: this.status })}`)).courses;
        this.error = null;
      } catch (err) {
        this.error = err.message;
      } finally {
        this.loading = false;
      }
    },
    open(course = null) {
      this.editing = course ? course.id : "new";
      this.form = course ? { code: course.code, name: course.name, description: course.description || "", status: course.status } : blank();
      this.errors = {};
      this.formError = null;
    },
    async save() {
      this.saving = true;
      try {
        const data = this.editing === "new"
          ? await api.post("/admin/courses", this.form)
          : await api.put(`/admin/courses/${this.editing}`, this.form);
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
    async toggleArchive(course) {
      const status = course.status === "active" ? "archived" : "active";
      try {
        const data = await api.put(`/admin/courses/${course.id}`, { ...course, status });
        notify(data.message);
        this.load();
      } catch (err) {
        notify(err.message, "danger");
      }
    },
    async remove(course) {
      if (!confirm(`Delete course ${course.code}? This cannot be undone.`)) return;
      try {
        notify((await api.del(`/admin/courses/${course.id}`)).message);
        this.load();
      } catch (err) {
        notify(err.message, "danger");
      }
    },
  },
  template: `
  <div>
    <page-header title="Courses" subtitle="Courses under which examinations are conducted.">
      <button class="btn btn-primary btn-sm" @click="open()">Add course</button>
    </page-header>
    <form class="row g-2 mb-3" @submit.prevent="load">
      <div class="col-sm-6 col-lg-4"><input v-model="q" type="search" class="form-control" aria-label="Search code or name" placeholder="Search code or name"></div>
      <div class="col-sm-4 col-lg-3">
        <select aria-label="Status" v-model="status" class="form-select" @change="load">
          <option value="">All statuses</option><option value="active">Active</option><option value="archived">Archived</option>
        </select>
      </div>
      <div class="col-auto"><button class="btn btn-outline-primary">Search</button></div>
    </form>
    <error-alert :error="error"></error-alert>
    <loading-block v-if="loading"></loading-block>
    <empty-state v-else-if="!shown.length" text="No courses yet. Add your first course."></empty-state>
    <div v-else class="table-responsive bg-surface border rounded">
      <table class="table table-hover align-middle mb-0">
        <thead class="emp-thead"><tr><th>Code</th><th>Name</th><th class="d-none d-md-table-cell">Description</th><th>Exams</th><th>Status</th><th class="text-end">Actions</th></tr></thead>
        <tbody>
          <tr v-for="c in shown" :key="c.id">
            <td class="fw-semibold">{{ c.code }}</td>
            <td>{{ c.name }}</td>
            <td class="d-none d-md-table-cell small text-secondary text-truncate" style="max-width: 280px">{{ c.description || '—' }}</td>
            <td><router-link :to="{ path: '/admin/examinations', query: { course_id: c.id } }">{{ c.exam_count }}</router-link></td>
            <td><status-badge :status="c.status"></status-badge></td>
            <td class="text-end text-nowrap">
              <button class="btn btn-sm btn-outline-primary" @click="open(c)">Edit</button>
              <button class="btn btn-sm btn-outline-secondary ms-1" @click="toggleArchive(c)">{{ c.status === 'active' ? 'Archive' : 'Restore' }}</button>
              <button class="btn btn-sm btn-outline-danger ms-1" :disabled="c.exam_count > 0" @click="remove(c)"
                      :title="c.exam_count ? 'Courses with examinations can only be archived' : 'Delete'">Delete</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <modal-dialog :show="editing !== null" :title="editing === 'new' ? 'Add course' : 'Edit course'" @close="editing = null">
      <error-alert :error="formError"></error-alert>
      <form id="course-form" @submit.prevent="save">
        <form-field v-model="form.code" label="Course code" name="code" :errors="errors" required
                    help="Letters, digits, - or _ (stored in upper case)." :attrs="{ maxlength: 20, pattern: '[A-Za-z0-9_\\\\-]+' }"></form-field>
        <form-field v-model="form.name" label="Course name" name="name" :errors="errors" required :attrs="{ maxlength: 200 }"></form-field>
        <form-field v-model="form.description" label="Description" name="description" type="textarea" :errors="errors" :attrs="{ maxlength: 2000 }"></form-field>
        <form-field v-model="form.status" label="Status" name="status" type="select" :errors="errors"
                    :options="[{ value: 'active', label: 'Active' }, { value: 'archived', label: 'Archived' }]"></form-field>
      </form>
      <template #footer>
        <button class="btn btn-secondary" @click="editing = null">Cancel</button>
        <button class="btn btn-primary" form="course-form" :disabled="saving">{{ saving ? 'Saving…' : 'Save course' }}</button>
      </template>
    </modal-dialog>
  </div>`,
};
