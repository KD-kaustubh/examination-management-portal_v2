// Shared reactive state: the logged-in user and toast notifications.
const { reactive } = Vue;

const TOKEN_KEY = "emp.token";
const USER_KEY = "emp.user";

function readStorage(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStorage(key, value) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    // Private mode or blocked storage: the session simply ends on reload.
  }
}

function parseUser(raw) {
  try {
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export const auth = reactive({
  token: readStorage(TOKEN_KEY),
  user: parseUser(readStorage(USER_KEY)),

  get loggedIn() {
    return Boolean(this.token && this.user);
  },

  set(token, user) {
    this.token = token;
    this.user = user;
    writeStorage(TOKEN_KEY, token);
    writeStorage(USER_KEY, JSON.stringify(user));
  },

  updateUser(user) {
    this.user = user;
    writeStorage(USER_KEY, JSON.stringify(user));
  },

  clear() {
    this.token = null;
    this.user = null;
    writeStorage(TOKEN_KEY, null);
    writeStorage(USER_KEY, null);
  },
});

// Light or dark, as set on <html> by the script in index.html; remembered per viewer.
export const theme = reactive({
  name: document.documentElement.getAttribute("data-bs-theme") === "dark" ? "dark" : "light",
  toggle() {
    this.name = this.name === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-bs-theme", this.name);
    writeStorage("emp.theme", this.name);
  },
});

export const homeFor = (role) => ({ admin: "/admin", examiner: "/examiner", student: "/student" }[role] || "/login");

export const toasts = reactive({ items: [], next: 1 });

export function notify(message, type = "success", timeout = 4500) {
  const id = toasts.next++;
  toasts.items.push({ id, message, type });
  setTimeout(() => dismiss(id), timeout);
}

export function dismiss(id) {
  const index = toasts.items.findIndex((t) => t.id === id);
  if (index >= 0) toasts.items.splice(index, 1);
}
