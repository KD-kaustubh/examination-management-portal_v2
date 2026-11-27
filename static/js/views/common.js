// Login, student registration, profile and not-found pages.
import { api } from "../api.js";
import { auth, homeFor, notify } from "../store.js";

// Login and registration: the form is a hall ticket on a ruled answer sheet.
const AuthShell = {
  props: { title: String, subtitle: String, wide: Boolean },
  template: `
  <div class="answer-sheet">
    <div class="container py-3 py-md-5">
      <div class="d-flex justify-content-end mb-2 mb-md-4"><theme-toggle></theme-toggle></div>
      <div class="row justify-content-center">
        <div class="col-12" :class="wide ? 'col-lg-10 col-xl-9' : 'col-md-10 col-lg-8 col-xl-7'">
          <div class="ticket">
            <div class="ticket-main p-4 p-md-5">
              <h1 class="auth-title mb-2">Examination Management Portal</h1>
              <p class="text-secondary mb-4">Book your viva, practical or demo slot, and see your marks once they are published.</p>
              <h2 class="h5 mb-1">{{ title }}</h2>
              <p class="text-secondary small mb-3" v-if="subtitle">{{ subtitle }}</p>
              <slot></slot>
            </div>
            <div class="ticket-stub">
              <div class="stamp stamp-in">EMP<small>Exam office</small></div>
              <p class="small text-secondary mb-0" style="max-width: 8.5rem">One login for the Admin, examiners and students.</p>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>`,
};

export const LoginView = {
  components: { AuthShell },
  data: () => ({ form: { email: "", password: "" }, errors: {}, error: null, busy: false }),
  methods: {
    async submit() {
      this.busy = true;
      this.error = null;
      this.errors = {};
      try {
        const data = await api.post("/auth/login", this.form);
        auth.set(data.access_token, data.user);
        notify(`Welcome, ${data.user.name}.`);
        const next = this.$route.query.next;
        this.$router.push(typeof next === "string" && next.startsWith("/") ? next : homeFor(data.user.role));
      } catch (err) {
        this.error = err.message;
        this.errors = err.errors;
      } finally {
        this.busy = false;
      }
    },
  },
  template: `
  <auth-shell title="Log in" subtitle="Admin, examiners and students all log in here.">
    <error-alert :error="error"></error-alert>
    <form @submit.prevent="submit">
      <form-field v-model="form.email" label="Email" name="email" type="email" :errors="errors" required
                  :attrs="{ autocomplete: 'email', maxlength: 255 }"></form-field>
      <form-field v-model="form.password" label="Password" name="password" type="password" :errors="errors" required
                  :attrs="{ autocomplete: 'current-password' }"></form-field>
      <button class="btn btn-primary w-100" :disabled="busy">{{ busy ? 'Logging in…' : 'Log in' }}</button>
    </form>
    <p class="small text-center mt-3 mb-0">New student? <router-link to="/register">Create an account</router-link></p>
    <p class="small text-center text-secondary mb-0">Examiner accounts are created by the Admin.</p>
  </auth-shell>`,
};

export const RegisterView = {
  components: { AuthShell },
  data: () => ({
    form: { name: "", email: "", phone: "", department: "", password: "", confirm_password: "" },
    errors: {},
    error: null,
    busy: false,
  }),
  methods: {
    async submit() {
      this.errors = {};
      this.error = null;
      if (this.form.password !== this.form.confirm_password) {
        this.errors = { confirm_password: "Passwords must match." };
        return;
      }
      this.busy = true;
      try {
        const data = await api.post("/auth/register", this.form);
        notify(data.message);
        this.$router.push("/login");
      } catch (err) {
        this.error = err.message;
        this.errors = err.errors;
      } finally {
        this.busy = false;
      }
    },
  },
  template: `
  <auth-shell title="Student registration" subtitle="Create your account to book examination slots." wide>
    <error-alert :error="error"></error-alert>
    <form @submit.prevent="submit">
      <form-field v-model="form.name" label="Full name" name="name" :errors="errors" required :attrs="{ maxlength: 120 }"></form-field>
      <form-field v-model="form.email" label="Email" name="email" type="email" :errors="errors" required
                  :attrs="{ maxlength: 255, autocomplete: 'email' }"></form-field>
      <div class="row g-2">
        <div class="col-sm-6">
          <form-field v-model="form.phone" label="Phone" name="phone" type="tel" :errors="errors"
                      :attrs="{ pattern: $f.PHONE_PATTERN, title: '10-digit phone number' }"></form-field>
        </div>
        <div class="col-sm-6">
          <form-field v-model="form.department" label="Programme / Department" name="department" :errors="errors"
                      :attrs="{ maxlength: 120 }"></form-field>
        </div>
      </div>
      <form-field v-model="form.password" label="Password" name="password" type="password" :errors="errors" required
                  help="8 to 128 characters." :attrs="{ minlength: 8, maxlength: 128, autocomplete: 'new-password' }"></form-field>
      <form-field v-model="form.confirm_password" label="Confirm password" name="confirm_password" type="password"
                  :errors="errors" required :toggle="false" :attrs="{ minlength: 8, maxlength: 128, autocomplete: 'new-password' }"></form-field>
      <button class="btn btn-primary w-100" :disabled="busy">{{ busy ? 'Creating account…' : 'Register' }}</button>
    </form>
    <p class="small text-center mt-3 mb-0">Already registered? <router-link to="/login">Log in</router-link></p>
  </auth-shell>`,
};

export const ProfileView = {
  data: () => ({
    form: { name: "", phone: "", department: "", current_password: "", new_password: "", confirm_new_password: "" },
    user: null,
    errors: {},
    error: null,
    busy: false,
  }),
  async created() {
    try {
      const { user } = await api.get("/auth/me");
      this.user = user;
      Object.assign(this.form, { name: user.name, phone: user.phone || "", department: user.department || "" });
    } catch (err) {
      this.error = err.message;
    }
  },
  methods: {
    async submit() {
      this.errors = {};
      this.error = null;
      if (this.form.new_password !== this.form.confirm_new_password) {
        this.errors = { confirm_new_password: "Passwords must match." };
        return;
      }
      this.busy = true;
      try {
        const data = await api.put("/auth/me", this.form);
        // A password change ends every session, so the server hands back a new token.
        if (data.access_token) auth.set(data.access_token, data.user);
        else auth.updateUser(data.user);
        this.user = data.user;
        this.form.current_password = "";
        this.form.new_password = "";
        this.form.confirm_new_password = "";
        notify(data.message);
      } catch (err) {
        this.error = err.message;
        this.errors = err.errors;
      } finally {
        this.busy = false;
      }
    },
  },
  template: `
  <div class="row justify-content-center">
    <div class="col-lg-7">
      <page-header title="My profile" :subtitle="user ? user.email + ' · ' + $f.titleCase(user.role) : ''"></page-header>
      <error-alert :error="error"></error-alert>
      <div class="card"><div class="card-body">
        <form @submit.prevent="submit">
          <form-field v-model="form.name" label="Full name" name="name" :errors="errors" required :attrs="{ maxlength: 120 }"></form-field>
          <div class="row g-2">
            <div class="col-sm-6">
              <form-field v-model="form.phone" label="Phone" name="phone" type="tel" :errors="errors"
                          :attrs="{ pattern: $f.PHONE_PATTERN, title: '10-digit phone number' }"></form-field>
            </div>
            <div class="col-sm-6">
              <form-field v-model="form.department" label="Department" name="department" :errors="errors" :attrs="{ maxlength: 120 }"></form-field>
            </div>
          </div>
          <h2 class="h6 mt-2">Change password <span class="text-secondary fw-normal small">(optional)</span></h2>
          <div class="row g-2">
            <div class="col-sm-4">
              <form-field v-model="form.current_password" label="Current password" name="current_password" type="password"
                          :errors="errors" :required="Boolean(form.new_password)" :attrs="{ autocomplete: 'current-password' }"></form-field>
            </div>
            <div class="col-sm-4">
              <form-field v-model="form.new_password" label="New password" name="new_password" type="password" :errors="errors"
                          :attrs="{ minlength: 8, maxlength: 128, autocomplete: 'new-password' }"></form-field>
            </div>
            <div class="col-sm-4">
              <form-field v-model="form.confirm_new_password" label="Confirm new password" name="confirm_new_password" type="password"
                          :errors="errors" :required="Boolean(form.new_password)" :toggle="false"
                          :attrs="{ minlength: 8, maxlength: 128, autocomplete: 'new-password' }"></form-field>
            </div>
          </div>
          <button class="btn btn-primary" :disabled="busy">{{ busy ? 'Saving…' : 'Save profile' }}</button>
        </form>
      </div></div>
    </div>
  </div>`,
};

export const NotFoundView = {
  template: `
  <div class="text-center py-5">
    <h1 class="display-6">Page not found</h1>
    <p class="text-secondary">The page you are looking for does not exist.</p>
    <router-link to="/" class="btn btn-primary">Go home</router-link>
  </div>`,
};
