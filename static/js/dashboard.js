/* Dashboard: summary stats, course cards, upcoming work and term breakdown. */

import { GT } from "./app.js";

const bootstrapNode = document.getElementById("bootstrap");
let state = JSON.parse(bootstrapNode.textContent || "{}");
let scales = [];

const host = (id) => document.getElementById(id);

/* ------------------------------------------------------------------ load */

async function refresh(message) {
  state = await GT.get("/api/overview");
  render();
  if (message) GT.toast(message, "success");
}

async function loadScales() {
  try {
    scales = (await GT.get("/api/scales")).scales || [];
  } catch {
    scales = [];
  }
}

/* ---------------------------------------------------------------- render */

function stat({ label, value, hint, tone, ring }) {
  const card = GT.el("div", { class: "stat" });
  if (ring !== undefined) card.append(GT.el("div", { class: "stat__ring" }, [GT.ring(ring)]));
  card.append(
    GT.el("span", { class: "stat__label", text: label }),
    GT.el("span", { class: `stat__value ${tone ? `tone-${tone}` : ""}`, text: value })
  );
  if (hint) card.append(GT.el("span", { class: "stat__hint", text: hint }));
  return card;
}

function renderStats() {
  const { gpa, average: avg, attempted_credits: credits, graded_courses: graded, ungraded_courses: ungraded,
          target_gpa: target, target_gap: gap } = state;
  const gpaTone = gpa === null ? "ungraded" : gpa >= target - 0.05 && target ? "excellent" : gpa >= 3.5 ? "good" : gpa >= 2.5 ? "fair" : "poor";

  const stats = [
    stat({
      label: "Cumulative GPA",
      value: GT.fmt.gpa(gpa),
      ring: gpa === null ? 0 : (gpa / 4) * 100,
      tone: gpaTone,
      hint: target
        ? gap === null
          ? "No target set"
          : gap > 0
            ? `${GT.fmt.gpa(gap)} below your ${GT.fmt.gpa(target)} target`
            : `Target of ${GT.fmt.gpa(target)} cleared`
        : `${graded} course${graded === 1 ? "" : "s"} graded`,
    }),
    stat({
      label: "Average score",
      value: GT.fmt.pct(avg),
      tone: GT.tone(avg),
      hint: ungraded ? `${ungraded} course${ungraded === 1 ? "" : "s"} not graded yet` : "Across all graded courses",
    }),
    stat({
      label: "Credits attempted",
      value: GT.fmt.num(credits, 0),
      hint: "Counts toward GPA",
    }),
    stat({
      label: "Courses",
      value: String(state.courses.length),
      hint: `${state.courses.filter((c) => c.grade.percent === null).length} awaiting grades`,
    }),
  ];

  GT.clear(host("stats")).append(...stats);
  GT.clear(host("headline")).append(
    document.createTextNode(
      state.courses.length
        ? `${graded} graded · ${ungraded} still to finish · ${GT.fmt.num(credits, 0)} credits`
        : "Add a course to start tracking weighted grades and GPA."
    )
  );
}

function courseCard(course) {
  const grade = course.grade;
  const pending = grade.pending_count;
  const meta = [course.code, course.term || "No term", `${GT.fmt.num(course.credits, 0)} cr`].filter(Boolean);

  const card = GT.el("a", {
    class: "course-card",
    href: `/courses/${course.id}`,
    style: { "--course-color": `var(--c-${course.color || "indigo"})` },
  });

  card.append(
    GT.el("div", { class: "course-card__top" }, [
      GT.el("span", { class: "course-card__name", text: course.name }),
      GT.el("span", { class: `badge badge--${grade.tone}`, text: grade.letter || "Ungraded" }),
    ]),
    GT.el("div", { class: "course-card__meta", text: meta.join(" · ") }),
    GT.el("div", { class: "course-card__grade" }, [
      GT.el("span", { class: `course-card__pct tone-${grade.tone}`, text: GT.fmt.pct(grade.percent) }),
      GT.el("span", { class: "spacer" }),
      GT.el("span", { class: "item__meta", text: `${grade.graded_count}/${grade.total_count} graded` }),
    ]),
    GT.bar(grade.percent, { worst: grade.worst, best: grade.best })
  );

  const hints = [];
  if (pending) hints.push(`${pending} not graded`);
  if (grade.percent !== null && grade.worst !== null && grade.worst !== grade.percent) {
    hints.push(`range ${GT.fmt.pct(grade.worst, 0)}-${GT.fmt.pct(grade.best, 0)}`);
  }
  if (grade.lowest !== null && grade.graded_count > 1) {
    hints.push(`low ${GT.fmt.pct(grade.lowest, 0)}`);
  }
  if (hints.length) card.append(GT.el("span", { class: "item__meta", text: hints.join(" · ") }));
  return card;
}

function renderCourses() {
  const target = host("courses");
  GT.clear(target);

  if (!state.courses.length) {
    target.append(
      GT.el("div", { class: "empty", style: { gridColumn: "1 / -1" } }, [
        GT.el("div", { class: "empty__art", text: "📚", "aria-hidden": "true" }),
        GT.el("h3", { text: "No courses yet" }),
        GT.el("p", { text: "Add your first course, or load a sample semester to see how everything works." }),
        GT.el("div", { class: "row row--tight" }, [
          GT.el("button", { class: "btn btn--primary", type: "button", text: "+ Add course", onclick: openCourseDialog }),
          GT.el("button", { class: "btn", type: "button", text: "Load sample data", onclick: loadDemo }),
        ]),
      ])
    );
    host("course-count").textContent = "Nothing loaded yet.";
    return;
  }

  for (const course of state.courses) target.append(courseCard(course));
  host("course-count").textContent = `${state.courses.length} course${state.courses.length === 1 ? "" : "s"} tracked`;
}

function renderUpcoming() {
  const target = host("upcoming");
  GT.clear(target);
  const items = state.upcoming || [];
  host("upcoming-count").textContent = String(items.length);

  if (!items.length) {
    target.append(GT.el("p", { class: "muted", text: "Nothing outstanding -- every graded item has a score." }));
    return;
  }

  for (const item of items) {
    const due = GT.fmt.due(item.due_date);
    const row = GT.el("a", {
      class: `calendar__item${due.kind === "overdue" ? " is-overdue" : due.kind === "soon" ? " is-soon" : ""}`,
      href: `/courses/${item.course_id}`,
    });
    row.append(
      GT.el("span", { class: `dot dot--${item.course_color || "indigo"}`, "aria-hidden": "true" }),
      GT.el("span", { style: { flex: "1", minWidth: "0" } }, [
        GT.el("span", { class: "item__title", text: item.title }),
        GT.el("span", { class: "item__meta", text: ` ${item.course_name} · ${item.category}` }),
      ]),
      GT.el("span", { class: "calendar__date", text: due.text })
    );
    target.append(row);
  }
}

function renderTerms() {
  const target = host("terms");
  GT.clear(target);

  const badge = host("target-badge");
  if (state.target_gpa) {
    const gap = state.target_gap;
    badge.textContent = gap === null ? `Target ${GT.fmt.gpa(state.target_gpa)}` : gap > 0 ? `${GT.fmt.gpa(gap)} to go` : "Target met";
    badge.className = `badge ${gap === null ? "" : gap > 0 ? "badge--fair" : "badge--excellent"}`;
  } else {
    badge.textContent = "No target";
    badge.className = "badge";
  }

  if (!state.terms.length) {
    target.append(GT.el("p", { class: "muted", text: "Add a term to a course to see term-by-term GPA." }));
    return;
  }

  const table = GT.el("table", {}, [
    GT.el("thead", {}, [
      GT.el("tr", {}, [
        GT.el("th", { text: "Term" }),
        GT.el("th", { class: "num", text: "GPA" }),
        GT.el("th", { class: "num", text: "Cr" }),
      ]),
    ]),
  ]);
  const body = GT.el("tbody");
  for (const term of state.terms) {
    body.append(
      GT.el("tr", {}, [
        GT.el("td", {}, [
          GT.el("span", { class: "item__title", text: term.term }),
          GT.el("span", { class: "item__meta", text: ` · ${term.courses} course${term.courses === 1 ? "" : "s"}` }),
        ]),
        GT.el("td", { class: `num ${term.gpa === null ? "muted" : `tone-${term.gpa >= 3.5 ? "excellent" : term.gpa >= 2.5 ? "fair" : "poor"}`}`,
                     text: GT.fmt.gpa(term.gpa) }),
        GT.el("td", { class: "num muted", text: GT.fmt.num(term.credits, 0) }),
      ])
    );
  }
  table.append(body);
  target.append(GT.el("div", { class: "table-wrap" }, [table]));
}

/* --------------------------------------------------------------- actions */

function termOptions() {
  const season = new Date().getMonth();
  const label = season <= 4 ? "Spring" : season <= 7 ? "Summer" : "Fall";
  const suggestions = [`${label} ${new Date().getFullYear()}`];
  const existing = (state.terms || []).map((term) => term.term);
  for (const term of existing) if (!suggestions.includes(term)) suggestions.push(term);
  return suggestions;
}

function openCourseDialog() {
  const fields = GT.el("div", { class: "stack" });
  fields.append(
    GT.el("div", { class: "form-grid" }, [
      GT.field("Course name", GT.input("name", { required: true, placeholder: "Data Structures", maxlength: 80 })),
      GT.field("Code", GT.input("code", { placeholder: "CS 201", maxlength: 20 })),
    ]),
    GT.el("div", { class: "form-grid" }, [
      GT.field("Term", GT.input("term", { placeholder: termOptions()[0], maxlength: 40, list: "term-suggestions" })),
      GT.field("Credits", GT.number("credits", { min: 0, max: 30, step: 0.5, value: 3 })),
    ]),
    GT.field(
      "Grade scale",
      GT.select("scale_id", [{ value: "", label: "Use my default scale" }].concat(
        scales.map((scale) => ({ value: String(scale.id), label: scale.name }))
      )),
      "Controls how percentages become letters and grade points."
    ),
    GT.el("datalist", { id: "term-suggestions" }, termOptions().map((term) => GT.el("option", { value: term })))
  );

  const submit = GT.el("button", { type: "submit", class: "btn btn--primary", text: "Add course" });
  const handle = GT.modal({
    title: "Add a course",
    body: fields,
    actions: [submit],
  });

  submit.addEventListener("click", () =>
    GT.submit(submit, async () => {
      const values = GT.values(fields);
      if (!values.name) throw new Error("Course name is required.");
      const result = await GT.post("/api/courses", values);
      handle.close();
      await refresh(result.message);
    }).catch((error) => GT.toast(error.message, "error"))
  );
}

async function loadDemo() {
  const ok = await GT.confirm({
    title: "Load sample data?",
    message: "This replaces every course and assignment in your account with a sample semester.",
    confirmLabel: "Load sample data",
    danger: true,
  });
  if (!ok) return;
  try {
    const result = await GT.post("/api/demo");
    state = result.overview;
    render();
    GT.toast(result.message, "success");
  } catch (error) {
    GT.toast(error.message, "error");
  }
}

/* ------------------------------------------------------------------ boot */

function render() {
  renderStats();
  renderCourses();
  renderUpcoming();
  renderTerms();
}

host("add-course").addEventListener("click", async () => {
  await loadScales();
  openCourseDialog();
});
host("demo-button").addEventListener("click", loadDemo);

render();
loadScales();
