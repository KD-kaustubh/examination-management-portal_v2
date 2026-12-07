// Entry point: creates the Vue app, wires the router, formatters and session expiry.
import { setUnauthorizedHandler } from "./api.js";
import { registerComponents } from "./components.js";
import { formatters } from "./format.js";
import { router } from "./router.js";
import { auth, notify } from "./store.js";

const App = {
  data: () => ({ auth }),
  methods: {
    skipToMain() {
      document.getElementById("main")?.focus();
    },
  },
  template: `
  <a href="#main" class="skip-link visually-hidden-focusable" @click.prevent="skipToMain">Skip to main content</a>
  <app-navbar v-if="auth.loggedIn"></app-navbar>
  <main id="main" tabindex="-1" :class="auth.loggedIn ? 'container-xl py-4 px-3 px-lg-4' : ''">
    <router-view :key="$route.fullPath"></router-view>
  </main>
  <toast-host></toast-host>`,
};

const app = Vue.createApp(App);
app.config.globalProperties.$f = formatters;
registerComponents(app);
app.use(router);

setUnauthorizedHandler((message) => {
  auth.clear();
  notify(message || "Please log in again.", "warning");
  router.push({ path: "/login", query: { next: router.currentRoute.value.fullPath } });
});

app.mount("#app");

// "Add to desktop / home screen": a small service worker makes the portal installable.
if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });
}
