/* Course view: assignment table with inline grade entry, category breakdown,
   "what do I need" targets, the what-if calculator and the trend sparkline. */

import { GT } from "./app.js";

let course = null;
let scales = [];
let target = 90;

const host = (id) => document.getElementById(id);

function tone(percent) {
  return GT.tone(percent);
}

/* ------------------------------------------------------------------ load */

async function load({ silent = false } = {}) {
  course = (await GT.get(`/api/courses/${window.courseId}/detail`)).course;
  render();
  if (!silent) document.title = `${course.name} · Grade Tracker`;
}

/** Central place to apply a mutation result and repaint. */
async function applyCourse(result, message) {
  if (result?.course) {
    course = result.course;
    render();
  } else {
    await load({ silent: true });
  }
  if (message) GT.toast(message, "success");
}

async function guard(button, work, successMessage) {
  await GT.submit(button, async () => {
    try {
      const result = await work();
      await applyCourse(result, successMessage);
    } catch (error) {
      GT.toast(error.message, "error");
    }
  });
}

/* ---------------------------------------------------------------- render */

function render() {
  const grade = course.grade;
  host("course-name").textContent = course.name;
  host("course-term").textContent = course.term || course.code || "Course";
  host("course-sub").textContent = [course.code, `${GT.fmt.num(course.credits, 0)} credits`, grade.mode === "weighted" ? "weighted rollup" : "category rollup"]
    .filter(Boolean)
    .join(" · ");

  renderStats(grade);
  renderAssignments();
  renderCategories(grade);
  renderTrend();
  document.getElementById("category-suggestions")?.replaceChildren(
    ...grade.categories.map((category) => GT.el("option", { value: category.name }))
  );
  host("rollup-note").textContent = grade.mode === "weighted"
    ? "Weighted rollup: every assignment carries an explicit weight, so each score counts in proportion to it."
    : "Category rollup: assignments are averaged inside each category, and each category shares the course equally.";

  loadTargets();
}

function renderStats(grade) {
  const range = grade.percent === null
    ? "No scores entered yet"
    : grade.worst === grade.best
      ? "All work is graded"
      : `Range now ${GT.fmt.pct(grade.worst, 0)} – ${GT.fmt.pct(grade.best, 0)}`;

  const stats = [
    {
      label: "Current grade",
      value: GT.fmt.pct(grade.percent),
      tone: tone(grade.percent),
      ring: grade.percent,
      hint: grade.letter ? `${grade.letter} · ${GT.fmt.num(grade.points)} grade points` : "Ungraded",
    },
    {
      label: "Assignments",
      value: `${grade.graded_count}/${grade.total_count}`,
      hint: grade.pending_count ? `${grade.pending_count} not graded` : "All graded",
    },
    {
      label: "Lowest / highest",
      value: grade.lowest === null ? "--" : `${GT.fmt.pct(grade.lowest, 0)} / ${GT.fmt.pct(grade.highest, 0)}`,
      hint: range,
    },
    {
      label: "Categories",
      value: String(grade.categories.length),
      hint: grade.excluded_count ? `${grade.excluded_count} excluded from the grade` : "Weighted into the total",
    },
  ];

  GT.clear(host("stats")).append(
    ...stats.map((item) => {
      const card = GT.el("div", { class: "stat" });
      if (item.ring !== undefined) card.append(GT.el("div", { class: "stat__ring" }, [GT.ring(item.ring)]));
      card.append(
        GT.el("span", { class: "stat__label", text: item.label }),
        GT.el("span", { class: `stat__value ${item.tone ? `tone-${item.tone}` : ""}`, text: item.value }),
        GT.el("span", { class: "stat__hint", text: item.hint })
      );
      return card;
    })
  );
}

function scoreCell(assignment) {
  const input = GT.el("input", {
    type: "number",
    class: "score-input",
    min: "0",
    step: "any",
    max: String(assignment.max_score),
    value: assignment.score === null ? "" : String(assignment.score),
    "aria-label": `Score for ${assignment.title}`,
  });
  const commit = async () => {
    const raw = input.value.trim();
    const value = raw === "" ? null : Number(raw);
    if (value !== null && (Number.isNaN(value) || value < 0 || value > assignment.max_score)) {
      GT.toast(`Enter a score between 0 and ${GT.fmt.num(assignment.max_score, 0)} for "${assignment.title}".`, "error");
      input.value = assignment.score === null ? "" : String(assignment.score);
      return;
    }
    if (value === assignment.score) return;
    await guard(null, () => GT.patch(`/api/assignments/${assignment.id}`, { score: value }));
  };
  input.addEventListener("change", commit);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      commit();
    }
  });
  return GT.el("td", { class: "num" }, [input]);
}

function renderAssignments() {
  const body = host("assignment-rows");
  GT.clear(body);

  if (!course.assignments.length) {
    body.append(
      GT.el("tr", {}, [
        GT.el("td", { colspan: "6" }, [
          GT.el("div", { class: "empty" }, [
            GT.el("div", { class: "empty__art", text: "✍️", "aria-hidden": "true" }),
            GT.el("p", { text: "No assignments yet. Add one, or use Quick add for a list of scores." }),
          ]),
        ]),
      ])
    );
    return;
  }

  for (const assignment of course.assignments) {
    const row = GT.el("tr", { class: assignment.excluded ? "is-excluded" : "" });

    const title = GT.el("span", { class: "item__title", text: assignment.title });
    const meta = [
      assignment.due_date ? `due ${GT.fmt.date(assignment.due_date)}` : null,
      assignment.is_graded ? `${GT.fmt.score(assignment.score)}/${GT.fmt.num(assignment.max_score, 0)}` : "not graded",
    ].filter(Boolean);
    row.append(
      GT.el("td", {}, [title, GT.el("div", { class: "item__meta", text: meta.join(" · ") })]),
      GT.el("td", {}, [GT.el("span", { class: "chip", text: assignment.category })]),
      GT.el("td", { class: "num muted", text: assignment.weight === null ? "equal" : String(assignment.weight) }),
      scoreCell(assignment),
      GT.el("td", { class: `num ${tone(assignment.percent)}`, text: GT.fmt.pct(assignment.percent, 0) }),
      GT.el("td", { class: "num nowrap" }, [
        GT.el("button", {
          class: "btn btn--ghost btn--icon",
          type: "button",
          title: assignment.excluded ? "Include in grade" : "Exclude from grade",
          "aria-label": assignment.excluded ? `Include ${assignment.title} in the grade` : `Exclude ${assignment.title} from the grade`,
          text: assignment.excluded ? "◌" : "●",
          onclick: (event) => guard(event.currentTarget, () =>
            GT.patch(`/api/assignments/${assignment.id}`, { excluded: !assignment.excluded })),
        }),
        GT.el("button", {
          class: "btn btn--ghost btn--icon",
          type: "button",
          title: "Edit",
          "aria-label": `Edit ${assignment.title}`,
          text: "✎",
          onclick: () => openAssignmentDialog(assignment),
        }),
        GT.el("button", {
          class: "btn btn--ghost btn--icon",
          type: "button",
          title: "Delete",
          "aria-label": `Delete ${assignment.title}`,
          text: "🗑",
          onclick: async (event) => {
            const button = event.currentTarget;
            const ok = await GT.confirm({
              title: "Delete assignment?",
              message: `"${assignment.title}" will be removed from ${course.name}.`,
              confirmLabel: "Delete",
              danger: true,
            });
            if (ok) await guard(button, () => GT.del(`/api/assignments/${assignment.id}`));
          },
        }),
      ])
    );
    body.append(row);
  }
}

function renderCategories(grade) {
  const target = host("categories");
  GT.clear(target);

  for (const category of grade.categories) {
    const block = GT.el("div", { class: "stack stack--sm" });
    block.append(
      GT.el("div", { class: "row row--tight" }, [
        GT.el("span", { class: "item__title", text: category.name }),
        GT.el("span", { class: "spacer" }),
        GT.el("span", { class: "item__meta", text: `weight ${GT.fmt.num(category.weight, 0)}%` }),
        GT.el("span", { class: `badge badge--${tone(category.percent)}`, text: GT.fmt.pct(category.percent, 0) }),
      ]),
      GT.bar(category.percent),
      GT.el("span", {
        class: "item__meta",
        text: `${category.graded_count} graded${category.pending_count ? `, ${category.pending_count} pending` : ""}`,
      })
    );
    target.append(block);
  }
}

function renderTrend() {
  const trend = course.trend || [];
  const target = host("trend");
  GT.clear(target);
  if (trend.length < 2) {
    target.append(GT.el("p", { class: "muted", text: "Add a couple of graded assignments to see your trajectory." }));
    host("trend-note").textContent = trend.length ? "1 point so far" : "";
    return;
  }
  target.append(GT.sparkline(trend));
  const first = trend[0].percent;
  const last = trend[trend.length - 1].percent;
  const delta = Math.round((last - first) * 10) / 10;
  host("trend-note").textContent = `${trend.length} points · ${delta >= 0 ? "+" : ""}${GT.fmt.pct(delta, 1)} overall`;
}

/* --------------------------------------------------------------- targets */

let targetRequest = 0;

async function loadTargets() {
  const panel = host("target-panel");
  const requestId = ++targetRequest;
  GT.clear(panel).append(GT.el("p", { class: "muted", text: "Calculating…" }));

  try {
    const result = await GT.get(`/api/courses/${course.id}/required?target=${target}`);
    if (requestId !== targetRequest) return; // a newer request won
    GT.clear(panel);

    const picker = GT.el("div", { class: "field" }, [
      GT.el("label", { text: "Target grade", for: "target-select" }),
      GT.select("target", ["90", "80", "70", "60", "100"], {
        id: "target-select",
        selected: String(target),
        onchange: (event) => {
          target = Number(event.target.value);
          loadTargets();
        },
      }),
    ]);
    panel.append(picker);

    const kindClass = { needed: "badge--fair", secured: "badge--excellent", impossible: "badge--poor", unavailable: "" };
    panel.append(
      GT.el("div", { class: "stack stack--sm" }, [
        GT.el("div", { class: "row row--tight" }, [
          GT.el("span", { class: `badge ${kindClass[result.status] || ""}`,
                          text: result.status === "needed" ? `Need ${GT.fmt.pct(result.required_percent, 1)}`
                            : result.status === "secured" ? "Locked in"
                            : result.status === "impossible" ? "Out of reach"
                            : "Final" }),
          GT.el("span", { class: "soft", text: `Target ${GT.fmt.pct(result.target_percent, 0)}` }),
        ]),
        GT.el("p", { class: "soft", text: result.message }),
        result.pending?.length
          ? GT.el("div", { class: "stack stack--sm" }, result.pending.map((item) =>
              GT.el("div", { class: "row row--tight" }, [
                GT.el("span", { class: "chip", text: item.category }),
                GT.el("span", { class: "item__title", text: item.title }),
                GT.el("span", { class: "spacer" }),
                GT.el("span", { class: "item__meta", text: item.due_date ? `due ${GT.fmt.date(item.due_date)}` : "no date" }),
              ])
            ))
          : null,
      ])
    );
  } catch (error) {
    if (requestId !== targetRequest) return;
    GT.clear(panel).append(GT.el("p", { class: "muted", text: error.message }));
  }
}

/* -------------------------------------------------------------- dialogs */

function openAssignmentDialog(assignment) {
  const editing = Boolean(assignment?.id);
  const fields = GT.el("div", { class: "stack" });

  fields.append(
    GT.field("Title", GT.input("title", { required: true, maxlength: 80, value: assignment?.title || "" })),
    GT.el("div", { class: "form-grid" }, [
      GT.field("Category", GT.input("category", {
        value: assignment?.category === "General" ? "" : assignment?.category || "",
        placeholder: "Homework, Exams…",
        maxlength: 40,
        list: "category-suggestions",
      })),
      GT.field("Due date", GT.el("input", { type: "date", name: "due_date", id: "f-due_date", value: assignment?.due_date || "" })),
    ]),
    GT.el("div", { class: "form-grid" }, [
      GT.field("Score", GT.number("score", { min: 0, step: "any", value: assignment?.score ?? "" })),
      GT.field("Out of", GT.number("max_score", { min: 0.01, step: "any", value: assignment?.max_score ?? 100 })),
    ]),
    GT.field("Weight", GT.number("weight", {
      min: 0,
      step: "any",
      value: assignment?.weight ?? "",
      placeholder: "Blank = averaged with the category",
    }), "Give every assignment a weight to switch this course to a weighted rollup."),
    editing
      ? GT.el("label", { class: "checkbox" }, [
          GT.el("input", { type: "checkbox", name: "excluded", checked: Boolean(assignment.excluded) }),
          GT.el("span", { text: "Exclude from the course grade" }),
        ])
      : null
  );

  const submit = GT.el("button", { type: "submit", class: "btn btn--primary", text: editing ? "Save changes" : "Add assignment" });
  const handle = GT.modal({
    title: editing ? "Edit assignment" : "New assignment",
    body: fields,
    actions: [submit],
  });

  submit.addEventListener("click", () =>
    GT.submit(submit, async () => {
      const values = GT.values(fields);
      if (!values.title) throw new Error("Give the assignment a title.");
      if (values.score !== null && values.max_score && values.score > values.max_score) {
        throw new Error("Score cannot be higher than the maximum.");
      }
      const result = editing
        ? await GT.patch(`/api/assignments/${assignment.id}`, values)
        : await GT.post(`/api/courses/${course.id}/assignments`, values);
      handle.close();
      await applyCourse(result, result.message);
    }).catch((error) => GT.toast(error.message, "error"))
  );
}

function openBulkDialog() {
  const fields = GT.el("div", { class: "stack" });
  fields.append(
    GT.field("Title base", GT.input("title_base", { value: "Homework", maxlength: 60 })),
    GT.field("Category", GT.input("category", { value: "Homework", maxlength: 40, list: "category-suggestions" })),
    GT.el("div", { class: "form-grid" }, [
      GT.field("Out of", GT.number("max_score", { min: 0.01, step: "any", value: 100 })),
      GT.field("Course", GT.select("course_id", [{ value: String(course.id), label: course.name }])),
    ]),
    GT.field("Scores", GT.el("textarea", {
      name: "scores",
      id: "f-scores",
      rows: "4",
      placeholder: "88, 92, 95, 90",
    }), "Separate with commas or new lines -- each becomes its own assignment."),
    GT.el("div", { class: "row" }, [
      ...[75, 80, 85, 90, 95, 100].map((value) =>
        GT.el("button", {
          type: "button",
          class: "btn btn--sm",
          text: String(value),
          onclick: () => {
            const scores = fields.querySelector("#f-scores");
            scores.value = scores.value ? `${scores.value}, ${value}` : String(value);
          },
        })
      ),
    ])
  );

  const submit = GT.el("button", { type: "submit", class: "btn btn--primary", text: "Add them" });
  const handle = GT.modal({ title: "Quick add scores", body: fields, actions: [submit], wide: true });

  submit.addEventListener("click", () =>
    GT.submit(submit, async () => {
      const values = GT.values(fields);
      if (!values.scores) throw new Error("Enter at least one score.");
      const result = await GT.post("/api/assignments/bulk", values);
      handle.close();
      await applyCourse(result, result.message);
    }).catch((error) => GT.toast(error.message, "error"))
  );
}

function openCourseDialog() {
  const fields = GT.el("div", { class: "stack" });
  fields.append(
    GT.field("Course name", GT.input("name", { required: true, maxlength: 80, value: course.name })),
    GT.el("div", { class: "form-grid" }, [
      GT.field("Code", GT.input("code", { maxlength: 20, value: course.code })),
      GT.field("Term", GT.input("term", { maxlength: 40, value: course.term, list: "term-suggestions" })),
    ]),
    GT.el("div", { class: "form-grid" }, [
      GT.field("Credits", GT.number("credits", { min: 0, max: 30, step: 0.5, value: course.credits })),
      GT.field("Grade scale", GT.select("scale_id",
        [{ value: "", label: "Use my default scale" }].concat(scales.map((scale) => ({ value: String(scale.id), label: scale.name }))),
        { selected: course.scale_id ?? "" })),
    ]),
    GT.el("label", { class: "checkbox" }, [
      GT.el("input", { type: "checkbox", name: "archived", checked: course.archived }),
      GT.el("span", { text: "Archived (hide from the dashboard, keep the history)" }),
    ])
  );

  const submit = GT.el("button", { type: "submit", class: "btn btn--primary", text: "Save course" });
  const handle = GT.modal({ title: "Edit course", body: fields, actions: [submit] });

  submit.addEventListener("click", () =>
    GT.submit(submit, async () => {
      const result = await GT.patch(`/api/courses/${course.id}`, GT.values(fields));
      handle.close();
      await applyCourse(result, result.message);
    }).catch((error) => GT.toast(error.message, "error"))
  );
}

/* --------------------------------------------------------------- what-if */

async function runWhatIf(event) {
  event.preventDefault();
  const payload = {
    score: Number(document.getElementById("wi-score").value || 0),
    max_score: Number(document.getElementById("wi-max").value || 100),
    weight: document.getElementById("wi-weight").value === "" ? null : Number(document.getElementById("wi-weight").value),
    category: document.getElementById("wi-category").value || "General",
    title: "Hypothetical",
  };
  const box = host("whatif-result");
  try {
    const result = await GT.post(`/api/courses/${course.id}/whatif`, payload);
    const delta = result.delta;
    GT.clear(box).append(
      GT.el("div", { class: "stack stack--sm" }, [
        GT.el("div", { class: "row row--tight" }, [
          GT.el("span", { class: "soft", text: "Now" }),
          GT.el("span", { class: "badge", text: `${GT.fmt.pct(result.before.percent)} ${result.before.letter || ""}` }),
          GT.el("span", { text: "→", "aria-hidden": "true" }),
          GT.el("span", { class: "soft", text: "After" }),
          GT.el("span", { class: `badge badge--${GT.tone(result.after.percent)}`,
                          text: `${GT.fmt.pct(result.after.percent)} ${result.after.letter || ""}` }),
          GT.el("span", { class: "spacer" }),
          GT.el("span", { class: `mono ${delta > 0 ? "tone-excellent" : delta < 0 ? "tone-poor" : "muted"}`,
                          text: delta === null ? "" : `${delta >= 0 ? "+" : ""}${GT.fmt.pct(delta, 2)}` }),
        ]),
        GT.bar(result.after.percent, { worst: result.after.worst, best: result.after.best }),
      ])
    );
  } catch (error) {
    GT.clear(box).append(GT.el("p", { class: "muted", text: error.message }));
  }
}

/* ------------------------------------------------------------------ boot */

export function initCourse(courseId) {
  window.courseId = courseId;
  host("add-assignment").addEventListener("click", () => openAssignmentDialog());
  host("bulk-add").addEventListener("click", openBulkDialog);
  host("edit-course").addEventListener("click", openCourseDialog);
  host("whatif-form").addEventListener("submit", runWhatIf);

  GT.get("/api/scales")
    .then((result) => {
      scales = result.scales || [];
    })
    .catch(() => {});

  load().catch((error) => {
    host("course-name").textContent = "Course unavailable";
    host("course-sub").textContent = error.message;
  });

  // Keyboard: press "a" to add an assignment, "e" to edit the course.
  document.addEventListener("keydown", (event) => {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    const tag = document.activeElement?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if (event.key === "a") openAssignmentDialog();
    if (event.key === "e") openCourseDialog();
  });
}
