/* Settings: profile, password, grade scales, backup/restore, danger zone. */

import { GT } from "./app.js";

const host = (id) => document.getElementById(id);
let scales = [];

/* ---------------------------------------------------------------- scales */

function scaleCard(scale) {
  const bands = GT.el(
    "div",
    { class: "stack stack--sm" },
    scale.rules.map((rule) =>
      GT.el("div", { class: "row row--tight" }, [
        GT.el("span", { class: "badge", text: rule.letter }),
        GT.el("span", { class: "item__meta", text: `${rule.min}% and up` }),
        GT.el("span", { class: "spacer" }),
        GT.el("span", { class: "mono soft", text: `${rule.points} pts` }),
      ])
    )
  );

  const actions = GT.el("div", { class: "row row--tight" }, [
    scale.is_default
      ? GT.el("span", { class: "badge badge--excellent", text: "Default" })
      : GT.el("button", {
          class: "btn btn--sm",
          type: "button",
          text: "Make default",
          onclick: (event) => guard(event.currentTarget, () => GT.patch(`/api/scales/${scale.id}`, { make_default: true }), "Default scale updated."),
        }),
    scale.key === "custom"
      ? GT.el("button", {
          class: "btn btn--sm",
          type: "button",
          text: "Edit",
          onclick: () => openScaleDialog(scale),
        })
      : null,
    scale.key === "custom" && !scale.is_default
      ? GT.el("button", {
          class: "btn btn--sm btn--danger",
          type: "button",
          text: "Delete",
          onclick: async (event) => {
            const button = event.currentTarget;
            const ok = await GT.confirm({
              title: "Delete scale?",
              message: `"${scale.name}" will be removed. Courses still using it fall back to your default.`,
              confirmLabel: "Delete",
              danger: true,
            });
            if (ok) await guard(button, () => GT.del(`/api/scales/${scale.id}`));
          },
        })
      : null,
  ]);

  return GT.el("div", { class: "stack stack--sm" }, [
    GT.el("div", { class: "row row--tight" }, [
      GT.el("h3", { text: scale.name }),
      GT.el("span", { class: "spacer" }),
      GT.el("span", { class: "item__meta", text: `${scale.course_count} course${scale.course_count === 1 ? "" : "s"}` }),
    ]),
    scale.description ? GT.el("p", { class: "hint", text: scale.description }) : null,
    bands,
    actions,
  ]);
}

function openScaleDialog(existing) {
  const rules = (existing?.rules || [
    { letter: "A", min: 90, points: 4 },
    { letter: "B", min: 80, points: 3 },
    { letter: "C", min: 70, points: 2 },
    { letter: "D", min: 60, points: 1 },
    { letter: "F", min: 0, points: 0 },
  ]).map((rule) => ({ ...rule }));

  const list = GT.el("div", { class: "stack stack--sm" });
  const draw = () => {
    GT.clear(list);
    rules.forEach((rule, index) => {
      list.append(
        GT.el("div", { class: "rule-row" }, [
          GT.input(`letter-${index}`, { value: rule.letter, maxlength: 4, "aria-label": "Letter" }),
          GT.number(`min-${index}`, { value: rule.min, min: 0, max: 100, step: 0.5, "aria-label": "Minimum percent" }),
          GT.number(`points-${index}`, { value: rule.points, min: 0, max: 10, step: 0.1, "aria-label": "Grade points" }),
          GT.el("button", {
            type: "button",
            class: "btn btn--ghost btn--icon",
            text: "✕",
            "aria-label": `Remove ${rule.letter}`,
            disabled: rules.length <= 2,
            onclick: () => {
              rules.splice(index, 1);
              draw();
            },
          }),
        ])
      );
    });
  };
  draw();

  const fields = GT.el("div", { class: "stack" }, [
    GT.field("Name", GT.input("name", { required: true, maxlength: 60, value: existing?.name || "" })),
    GT.field("Description", GT.input("description", { maxlength: 160, value: existing?.description || "" })),
    GT.el("div", { class: "field" }, [
      GT.el("span", { class: "label", text: "Bands (letter, minimum %, points)" }),
      list,
      GT.el("button", {
        type: "button",
        class: "btn btn--sm",
        text: "+ Add band",
        onclick: () => {
          rules.push({ letter: "", min: 0, points: 0 });
          draw();
        },
      }),
    ]),
    GT.el("label", { class: "checkbox" }, [
      GT.el("input", { type: "checkbox", name: "make_default" }),
      GT.el("span", { text: "Use as my default for new courses" }),
    ]),
  ]);

  const submit = GT.el("button", { type: "submit", class: "btn btn--primary", text: existing ? "Save scale" : "Create scale" });
  const handle = GT.modal({ title: existing ? "Edit scale" : "New grade scale", body: fields, actions: [submit], wide: true });

  submit.addEventListener("click", () =>
    GT.submit(submit, async () => {
      const values = GT.values(fields);
      const collected = rules.map((rule, index) => ({
        letter: fields.querySelector(`#f-letter-${index}`)?.value?.trim() || rule.letter,
        min: Number(fields.querySelector(`#f-min-${index}`)?.value ?? rule.min),
        points: Number(fields.querySelector(`#f-points-${index}`)?.value ?? rule.points),
      }));
      if (!values.name) throw new Error("Give the scale a name.");
      if (collected.some((rule) => !rule.letter)) throw new Error("Every band needs a letter.");

      const payload = { name: values.name, description: values.description, rules: collected, make_default: values.make_default };
      const result = existing ? await GT.patch(`/api/scales/${existing.id}`, payload) : await GT.post("/api/scales", payload);
      handle.close();
      await refreshScales(result.message);
    }).catch((error) => GT.toast(error.message, "error"))
  );
}

async function refreshScales(message) {
  const result = await GT.get("/api/scales");
  scales = result.scales || [];
  GT.clear(host("scales")).append(...scales.map(scaleCard));
  if (message) GT.toast(message, "success");
}

async function guard(button, work, successMessage) {
  await GT.submit(button, async () => {
    try {
      const result = await work();
      if (result?.message) GT.toast(result.message, "success");
      else if (successMessage) GT.toast(successMessage, "success");
      await refreshScales();
    } catch (error) {
      GT.toast(error.message, "error");
    }
  });
}

/* ------------------------------------------------------------------ boot */

function wireForm(id, endpoint, { reset = false, reload = false } = {}) {
  const form = host(id);
  if (!form) return;
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector("button[type=submit]");
    await GT.submit(button, async () => {
      try {
        const result = await GT.post(endpoint, GT.values(form));
        GT.toast(result.message, "success");
        if (reset) form.reset();
        if (reload && result.user) {
          host("display_name").value = result.user.display_name || "";
          host("target_gpa").value = result.user.target_gpa ?? "";
          host("theme").value = result.user.theme || "system";
        }
      } catch (error) {
        GT.toast(error.message, "error");
      }
    });
  });
}

function init() {
  wireForm("profile-form", "/api/settings", { reload: true });
  wireForm("password-form", "/api/password", { reset: true });

  host("theme").addEventListener("change", (event) => {
    localStorage.setItem("gt-theme", event.target.value);
    document.documentElement.dataset.theme =
      event.target.value === "system"
        ? window.matchMedia("(prefers-color-scheme: light)").matches
          ? "light"
          : "dark"
        : event.target.value;
  });

  host("new-scale").addEventListener("click", () => openScaleDialog());

  host("import-file").addEventListener("change", async (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    try {
      const payload = JSON.parse(await file.text());
      const ok = await GT.confirm({
        title: "Restore backup?",
        message: `This replaces your courses and assignments with the contents of ${file.name}.`,
        confirmLabel: "Restore",
        danger: true,
      });
      if (!ok) {
        event.target.value = "";
        return;
      }
      const result = await GT.post("/api/import", payload);
      GT.toast(result.message, "success");
      await refreshScales();
    } catch (error) {
      GT.toast(`Could not restore: ${error.message}`, "error");
    } finally {
      event.target.value = "";
    }
  });

  host("load-demo").addEventListener("click", async () => {
    const ok = await GT.confirm({
      title: "Replace with sample data?",
      message: "Every course and assignment in this account will be replaced by a sample semester.",
      confirmLabel: "Load sample data",
      danger: true,
    });
    if (!ok) return;
    try {
      const result = await GT.post("/api/demo");
      GT.toast(result.message, "success");
      await refreshScales();
    } catch (error) {
      GT.toast(error.message, "error");
    }
  });

  host("wipe").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const ok = await GT.confirm({
      title: "Delete all courses?",
      message: "Every course and assignment will be permanently deleted. Download a backup first if you need one.",
      confirmLabel: "Delete everything",
      danger: true,
    });
    if (!ok) return;
    await GT.submit(button, async () => {
      try {
        const result = await GT.del("/api/data");
        GT.toast(result.message, "success");
      } catch (error) {
        GT.toast(error.message, "error");
      }
    });
  });

  refreshScales().catch((error) => {
    GT.clear(host("scales")).append(GT.el("p", { class: "muted", text: error.message }));
  });
}

init();
