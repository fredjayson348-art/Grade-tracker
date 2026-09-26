/* Core runtime: theme, API client, toasts, modals, small DOM helpers.
   Every string from the API is inserted with textContent, never innerHTML. */

export const GT = {
  csrf: document.querySelector('meta[name="csrf-token"]')?.content || "",

  /* ---------------------------------------------------------------- dom */

  el(tag, props = {}, children = []) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = value;
      else if (key === "html") throw new Error("refusing to set innerHTML");
      else if (key === "dataset") Object.assign(node.dataset, value);
      else if (key === "style" && typeof value === "object") Object.assign(node.style, value);
      else if (key.startsWith("on") && typeof value === "function") {
        node.addEventListener(key.slice(2).toLowerCase(), value);
      } else if (key === "value") node.value = value;
      else if (value === true) node.setAttribute(key, "");
      else node.setAttribute(key, value);
    }
    for (const child of [].concat(children)) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  },

  clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
    return node;
  },

  /* ---------------------------------------------------------- formatting */

  fmt: {
    pct(value, places = 1) {
      if (value === null || value === undefined || Number.isNaN(value)) return "--";
      return `${Number(value).toFixed(places)}%`;
    },
    num(value, places = 2) {
      if (value === null || value === undefined || Number.isNaN(value)) return "--";
      return Number(value).toFixed(places);
    },
    score(value) {
      if (value === null || value === undefined) return "--";
      return Number.isInteger(Number(value)) ? String(value) : String(Number(Number(value).toFixed(2)));
    },
    gpa(value) {
      return value === null || value === undefined ? "--" : Number(value).toFixed(2);
    },
    date(value) {
      if (!value) return "No date";
      const parsed = new Date(`${String(value).slice(0, 10)}T00:00:00`);
      if (Number.isNaN(parsed.getTime())) return String(value);
      return parsed.toLocaleDateString(undefined, { month: "short", day: "numeric" });
    },
    due(value) {
      if (!value) return { text: "No date", kind: "none" };
      const today = new Date();
      today.setHours(0, 0, 0, 0);
      const target = new Date(`${String(value).slice(0, 10)}T00:00:00`);
      if (Number.isNaN(target.getTime())) return { text: String(value), kind: "none" };
      const days = Math.round((target - today) / 86400000);
      if (days < 0) return { text: `${Math.abs(days)}d overdue`, kind: "overdue" };
      if (days === 0) return { text: "Due today", kind: "soon" };
      if (days === 1) return { text: "Due tomorrow", kind: "soon" };
      if (days <= 7) return { text: `Due in ${days}d`, kind: "soon" };
      return { text: target.toLocaleDateString(undefined, { month: "short", day: "numeric" }), kind: "none" };
    },
  },

  tone(percent) {
    if (percent === null || percent === undefined) return "ungraded";
    if (percent >= 90) return "excellent";
    if (percent >= 80) return "good";
    if (percent >= 70) return "fair";
    if (percent >= 60) return "weak";
    return "poor";
  },

  /* ----------------------------------------------------------------- api */

  async api(method, url, body) {
    const options = { method, headers: { Accept: "application/json" }, credentials: "same-origin" };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
      options.headers["X-CSRF-Token"] = GT.csrf;
    }

    let response;
    try {
      response = await fetch(url, options);
    } catch (error) {
      throw new Error("Network problem -- check your connection and retry.");
    }

    const isJson = (response.headers.get("content-type") || "").includes("application/json");
    const data = isJson ? await response.json().catch(() => ({})) : {};

    if (response.status === 401) {
      window.location.href = `/login?next=${encodeURIComponent(window.location.pathname)}`;
      throw new Error("Please sign in again.");
    }
    if (response.status === 429) throw new Error(data.error || "Too many attempts -- slow down.");
    if (!response.ok) throw new Error(data.error || `Request failed (${response.status}).`);
    return data;
  },

  get(url) {
    return GT.api("GET", url);
  },
  post(url, body) {
    return GT.api("POST", url, body ?? {});
  },
  patch(url, body) {
    return GT.api("PATCH", url, body ?? {});
  },
  del(url, body) {
    return GT.api("DELETE", url, body ?? {});
  },

  /* -------------------------------------------------------------- toasts */

  toast(message, kind = "info", timeout = 4200) {
    const host = document.getElementById("toasts");
    if (!host) return;
    const node = GT.el("div", { class: `toast toast--${kind}`, role: kind === "error" ? "alert" : "status" }, [
      GT.el("span", { text: message, style: { flex: "1" } }),
      GT.el("button", { type: "button", "aria-label": "Dismiss", text: "✕", onclick: () => node.remove() }),
    ]);
    host.append(node);
    if (timeout) setTimeout(() => node.remove(), timeout);
  },

  /* -------------------------------------------------------------- modals */

  modal({ title, body, actions = [], wide = false, onClose }) {
    const dialog = GT.el("dialog", { class: wide ? "modal--wide" : "" });
    const close = () => {
      dialog.close();
      dialog.remove();
      onClose?.();
    };
    // A plain container, not a nested <form>: the page builds its own field
    // group and this keeps the markup valid HTML.
    const shell = GT.el("div", { class: "modal" }, [
      GT.el("div", { class: "modal__head" }, [
        GT.el("h2", { text: title }),
        GT.el("button", { type: "button", class: "btn btn--ghost btn--icon", text: "✕", "aria-label": "Close", onclick: close }),
      ]),
      GT.el("div", { class: "stack" }, [].concat(body)),
      GT.el("div", { class: "modal__foot" }, [
        GT.el("button", { type: "button", class: "btn", text: "Cancel", onclick: close }),
        ...actions,
      ]),
    ]);
    dialog.append(shell);
    dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      close();
    });
    // Enter in a text field activates the primary action, as a form would.
    dialog.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" || !actions.length) return;
      if (!event.target.matches("input:not([type=checkbox]), select, textarea")) return;
      event.preventDefault();
      actions[actions.length - 1].click();
    });
    document.body.append(dialog);
    dialog.showModal();
    shell.querySelector("input, select, textarea")?.focus();
    return { dialog, close, form: shell };
  },

  confirm({ title = "Are you sure?", message, confirmLabel = "Confirm", danger = false }) {
    return new Promise((resolve) => {
      let settled = false;
      const finish = (value) => {
        if (settled) return;
        settled = true;
        handle.close();
        resolve(value);
      };
      const handle = GT.modal({
        title,
        body: GT.el("p", { class: "soft", text: message }),
        onClose: () => finish(false),
        actions: [
          GT.el("button", {
            type: "button",
            class: `btn ${danger ? "btn--danger" : "btn--primary"}`,
            text: confirmLabel,
            onclick: () => finish(true),
          }),
        ],
      });
    });
  },

  /* ------------------------------------------------------------ graphics */

  /** Progress bar; when a range is given it shows the best/worst bracket. */
  bar(percent, range) {
    const fill = GT.el("div", {
      class: `bar__fill bar__fill--${GT.tone(percent)}`,
      style: { width: `${Math.max(0, Math.min(100, percent ?? 0))}%` },
    });
    const bar = GT.el("div", { class: "bar", role: "presentation" }, [fill]);
    if (range && range.worst !== null && range.best !== null && range.worst !== range.best) {
      const left = Math.max(0, Math.min(100, range.worst));
      const width = Math.max(0, Math.min(100, range.best) - left);
      bar.prepend(
        GT.el("div", {
          class: "bar__range",
          style: { left: `${left}%`, width: `${width}%` },
          title: `Possible range: ${GT.fmt.pct(range.worst)} to ${GT.fmt.pct(range.best)}`,
        })
      );
    }
    return bar;
  },

  /** Inline SVG sparkline for a grade trend. */
  sparkline(points, { width = 260, height = 56 } = {}) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("width", "100%");
    svg.setAttribute("height", String(height));
    svg.setAttribute("role", "img");
    svg.setAttribute("preserveAspectRatio", "none");
    if (!points || points.length === 0) {
      svg.setAttribute("aria-label", "No trend data yet");
      return svg;
    }

    const values = points.map((point) => point.percent);
    const low = Math.min(...values, 60);
    const high = Math.max(...values, 100);
    const span = Math.max(1, high - low);
    const stepX = points.length > 1 ? width / (points.length - 1) : width;
    const coords = points.map((point, index) => [
      points.length > 1 ? index * stepX : width / 2,
      height - ((point.percent - low) / span) * (height - 8) - 4,
    ]);

    const line = coords.map(([x, y], index) => `${index === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
    const area = `${line} L${width},${height} L0,${height} Z`;

    const gradientId = `spark-${Math.random().toString(36).slice(2, 8)}`;
    const defs = document.createElementNS("http://www.w3.org/2000/svg", "defs");
    const gradient = document.createElementNS("http://www.w3.org/2000/svg", "linearGradient");
    gradient.setAttribute("id", gradientId);
    gradient.setAttribute("x1", "0");
    gradient.setAttribute("x2", "0");
    gradient.setAttribute("y1", "0");
    gradient.setAttribute("y2", "1");
    for (const [offset, color] of [["0%", "var(--accent)"], ["100%", "transparent"]]) {
      const stop = document.createElementNS("http://www.w3.org/2000/svg", "stop");
      stop.setAttribute("offset", offset);
      stop.setAttribute("stop-color", color);
      stop.setAttribute("stop-opacity", offset === "0%" ? "0.35" : "0");
      gradient.append(stop);
    }
    defs.append(gradient);
    svg.append(defs);

    const areaNode = document.createElementNS("http://www.w3.org/2000/svg", "path");
    areaNode.setAttribute("d", area);
    areaNode.setAttribute("fill", `url(#${gradientId})`);
    svg.append(areaNode);

    const lineNode = document.createElementNS("http://www.w3.org/2000/svg", "path");
    lineNode.setAttribute("d", line);
    lineNode.setAttribute("fill", "none");
    lineNode.setAttribute("stroke", "var(--accent)");
    lineNode.setAttribute("stroke-width", "2");
    lineNode.setAttribute("stroke-linejoin", "round");
    lineNode.setAttribute("stroke-linecap", "round");
    svg.append(lineNode);

    const last = coords[coords.length - 1];
    const dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    dot.setAttribute("cx", String(last[0]));
    dot.setAttribute("cy", String(last[1]));
    dot.setAttribute("r", "3.5");
    dot.setAttribute("fill", "var(--accent)");
    svg.append(dot);

    svg.setAttribute(
      "aria-label",
      `Grade trend across ${points.length} graded item(s), ending at ${GT.fmt.pct(points[points.length - 1].percent)}`
    );
    return svg;
  },

  /** Donut used behind headline numbers. */
  ring(percent, size = 74) {
    const stroke = 7;
    const radius = (size - stroke) / 2;
    const circumference = 2 * Math.PI * radius;
    const clamped = Math.max(0, Math.min(100, percent ?? 0));
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${size} ${size}`);
    svg.setAttribute("width", String(size));
    svg.setAttribute("height", String(size));
    svg.setAttribute("aria-hidden", "true");
    for (const [dash, color] of [
      [circumference, "var(--border)"],
      [(clamped / 100) * circumference, `var(--tone-${GT.tone(percent)})`],
    ]) {
      const circle = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      circle.setAttribute("cx", String(size / 2));
      circle.setAttribute("cy", String(size / 2));
      circle.setAttribute("r", String(radius));
      circle.setAttribute("fill", "none");
      circle.setAttribute("stroke", color);
      circle.setAttribute("stroke-width", String(stroke));
      circle.setAttribute("stroke-linecap", "round");
      circle.setAttribute("stroke-dasharray", `${dash} ${circumference}`);
      if (color !== "var(--border)") {
        circle.setAttribute("transform", `rotate(-90 ${size / 2} ${size / 2})`);
      }
      svg.append(circle);
    }
    return svg;
  },

  /* -------------------------------------------------------------- fields */

  field(label, input, hint) {
    return GT.el("div", { class: "field" }, [
      GT.el("label", { text: label, for: input.id || undefined }),
      input,
      hint ? GT.el("span", { class: "hint", text: hint }) : null,
    ]);
  },

  input(name, props = {}) {
    return GT.el("input", { type: "text", name, id: `f-${name}`, ...props });
  },

  number(name, props = {}) {
    return GT.el("input", { type: "number", name, id: `f-${name}`, step: "any", ...props });
  },

  select(name, options, props = {}) {
    const node = GT.el("select", { name, id: `f-${name}`, ...props });
    for (const option of options) {
      const value = typeof option === "string" ? option : option.value;
      const label = typeof option === "string" ? option : option.label;
      const element = GT.el("option", { value, text: label });
      if (props.selected !== undefined && String(props.selected) === String(value)) element.selected = true;
      node.append(element);
    }
    if (props.selected !== undefined) node.value = String(props.selected);
    return node;
  },

  /** Read a form or any field container into a plain object, dropping blanks. */
  values(container) {
    const data = {};
    for (const element of container.querySelectorAll("input[name], select[name], textarea[name]")) {
      if (element.type === "checkbox") data[element.name] = element.checked;
      else if (element.type === "number") data[element.name] = element.value === "" ? null : Number(element.value);
      else data[element.name] = element.value === "" ? null : element.value;
    }
    return data;
  },

  async submit(button, work) {
    const original = button ? button.textContent : null;
    if (button) button.setAttribute("aria-busy", "true");
    try {
      return await work();
    } finally {
      if (button) {
        button.removeAttribute("aria-busy");
        button.textContent = original;
      }
    }
  },
};

/* ------------------------------------------------------------------ theme */

export function initTheme() {
  const meta = document.querySelector('meta[name="theme-color"]');
  const apply = (value) => {
    const resolved =
      value === "system" || !value
        ? window.matchMedia("(prefers-color-scheme: light)").matches
          ? "light"
          : "dark"
        : value;
    document.documentElement.dataset.theme = resolved;
    localStorage.setItem("gt-theme", value || "system");
    if (meta) meta.content = resolved === "light" ? "#f4f6fc" : "#0b1020";
  };

  const toggle = document.getElementById("theme-toggle");
  if (toggle) {
    toggle.addEventListener("click", () => {
      const current = document.documentElement.dataset.theme;
      const next = current === "light" ? "dark" : "light";
      apply(next);
      toggle.textContent = next === "light" ? "☾" : "☀";
    });
  }

  window.matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => {
    if (localStorage.getItem("gt-theme") === "system") apply("system");
  });
}

/* ------------------------------------------------------------------- auth */

export function initAuth() {
  const form = document.getElementById("auth-form");
  if (!form) return;
  const button = form.querySelector("button[type=submit]");
  const message = document.getElementById("auth-message");

  const say = (text, kind) => {
    if (!message) return;
    message.textContent = text;
    message.className = `form-message is-${kind}`;
  };

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = GT.values(form);
    if (!data.username || !data.password) {
      say("Enter your username and password.", "error");
      return;
    }
    await GT.submit(button, async () => {
      try {
        const result = await GT.post(form.dataset.endpoint, data);
        say(result.message || "Done.", "success");
        window.setTimeout(() => {
          window.location.href = form.dataset.next || "/dashboard";
        }, 450);
      } catch (error) {
        say(error.message, "error");
      }
    });
  });
}

export function initLogout() {
  const button = document.getElementById("logout");
  if (!button) return;
  button.addEventListener("click", async () => {
    try {
      await GT.post("/api/logout");
    } finally {
      window.location.href = "/login";
    }
  });
}

initTheme();
