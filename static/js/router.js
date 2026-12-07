// Routes and role guards.
import { AdminDashboard, AdminSearch } from "./views/admin/dashboard.js";
import { AdminCourses } from "./views/admin/courses.js";
import { AdminExamDetail, AdminExaminations, AdminExamNew } from "./views/admin/examinations.js";
import { AdminExaminerDetail, AdminExaminers, AdminStudentDetail, AdminStudents } from "./views/admin/people.js";
import { AdminActivity, AdminBookings, AdminExamResults, AdminSlots } from "./views/admin/operations.js";
import { LoginView, NotFoundView, ProfileView, RegisterView } from "./views/common.js";
import { ExaminerDashboard, ExaminerEvaluate, ExaminerExams, ExaminerExamSlots, ExaminerStudents } from "./views/examiner.js";
import {
  StudentBookings, StudentDashboard, StudentExams, StudentExamSlots, StudentResultDetail, StudentResults,
  StudentScorecard,
} from "./views/student.js";
import { auth, homeFor } from "./store.js";

const { createRouter, createWebHashHistory } = VueRouter;

const role = (name) => ({ role: name });

const routes = [
  { path: "/", redirect: () => homeFor(auth.user?.role) },
  { path: "/login", component: LoginView, meta: { public: true, title: "Log in" } },
  { path: "/register", component: RegisterView, meta: { public: true, title: "Register" } },
  { path: "/profile", component: ProfileView, meta: { title: "My profile" } },

  { path: "/admin", component: AdminDashboard, meta: { ...role("admin"), title: "Dashboard" } },
  { path: "/admin/search", component: AdminSearch, meta: { ...role("admin"), title: "Search" } },
  { path: "/admin/courses", component: AdminCourses, meta: { ...role("admin"), title: "Courses" } },
  { path: "/admin/examinations", component: AdminExaminations, meta: { ...role("admin"), title: "Examinations" } },
  { path: "/admin/examinations/new", component: AdminExamNew, meta: { ...role("admin"), title: "New examination" } },
  { path: "/admin/examinations/:id", component: AdminExamDetail, props: true, meta: { ...role("admin"), title: "Examination" } },
  { path: "/admin/examinations/:id/results", component: AdminExamResults, props: true, meta: { ...role("admin"), title: "Results" } },
  { path: "/admin/examiners", component: AdminExaminers, meta: { ...role("admin"), title: "Examiners" } },
  { path: "/admin/examiners/:id", component: AdminExaminerDetail, props: true, meta: { ...role("admin"), title: "Examiner" } },
  { path: "/admin/students", component: AdminStudents, meta: { ...role("admin"), title: "Students" } },
  { path: "/admin/students/:id", component: AdminStudentDetail, props: true, meta: { ...role("admin"), title: "Student" } },
  { path: "/admin/slots", component: AdminSlots, meta: { ...role("admin"), title: "Slots" } },
  { path: "/admin/bookings", component: AdminBookings, meta: { ...role("admin"), title: "Bookings" } },
  { path: "/admin/activity", component: AdminActivity, meta: { ...role("admin"), title: "Activity log" } },

  { path: "/examiner", component: ExaminerDashboard, meta: { ...role("examiner"), title: "Dashboard" } },
  { path: "/examiner/examinations", component: ExaminerExams, meta: { ...role("examiner"), title: "My examinations" } },
  { path: "/examiner/examinations/:id", component: ExaminerExamSlots, props: true, meta: { ...role("examiner"), title: "Slots" } },
  { path: "/examiner/examinations/:id/students", component: ExaminerStudents, props: true, meta: { ...role("examiner"), title: "Booked students" } },
  { path: "/examiner/students", component: ExaminerStudents, meta: { ...role("examiner"), title: "Booked students" } },
  { path: "/examiner/evaluate/:id", component: ExaminerEvaluate, props: true, meta: { ...role("examiner"), title: "Evaluate" } },

  { path: "/student", component: StudentDashboard, meta: { ...role("student"), title: "Dashboard" } },
  { path: "/student/examinations", component: StudentExams, meta: { ...role("student"), title: "Examinations" } },
  { path: "/student/examinations/:id", component: StudentExamSlots, props: true, meta: { ...role("student"), title: "Book a slot" } },
  { path: "/student/bookings", component: StudentBookings, meta: { ...role("student"), title: "My bookings" } },
  { path: "/student/results", component: StudentResults, meta: { ...role("student"), title: "Results" } },
  { path: "/student/results/:id", component: StudentResultDetail, props: true, meta: { ...role("student"), title: "Result" } },
  { path: "/student/results/:id/scorecard", component: StudentScorecard, props: true, meta: { ...role("student"), title: "Scorecard" } },

  { path: "/:pathMatch(.*)*", component: NotFoundView, meta: { public: true, title: "Not found" } },
];

export const router = createRouter({
  history: createWebHashHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 }),
});

router.beforeEach((to) => {
  if (to.meta.public) {
    // Logged-in users have no reason to see the login/register pages.
    if (auth.loggedIn && (to.path === "/login" || to.path === "/register")) return homeFor(auth.user.role);
    return true;
  }
  if (!auth.loggedIn) return { path: "/login", query: to.fullPath !== "/" ? { next: to.fullPath } : {} };
  if (to.meta.role && to.meta.role !== auth.user.role) return homeFor(auth.user.role);
  return true;
});

router.afterEach((to, from) => {
  document.title = to.meta.title ? `${to.meta.title} – EMP` : "Examination Management Portal";
  // A new page in a single-page app: move focus to it, as a full page load would (not on the first load).
  if (from.matched.length) setTimeout(() => document.getElementById("main")?.focus({ preventScroll: true }), 0);
  // Collapse the mobile menu after navigating.
  const nav = document.getElementById("mainNav");
  if (nav?.classList.contains("show") && window.bootstrap) window.bootstrap.Collapse.getOrCreateInstance(nav).hide();
});
