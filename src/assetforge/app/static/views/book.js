// Picture books (Fablewood): a hub of books, and one page per book where a person watches every stage, runs it,
// and corrects any of it. Stages: concept → cast → page plan → words → illustration briefs → assembled (+ check).
// Live: the page redraws on the `books` and `tasks` topics; anything typed is kept (live.js). No innerHTML with data.
import { api, h, fmt, toast, errorBox, segmented } from "/static/lib.js";
import { confirmAction } from "/static/live.js";

const STAGE_RUN = { concept: "concept", cast: "cast", plan: "plan", pages: "write", briefs: "brief", art: "art", taps: "taps", spots: "spots", assembled: "assemble" };
const WRITING = ["concept", "cast", "plan", "pages", "briefs"];
// Preview sizes (CSS points, landscape-first like the app): the reader lays itself out for each, as on a device.
const DEVICES = [["ipad", "iPad", 1180, 820], ["iphone", "iPhone", 852, 393], ["iphone-tall", "iPhone upright", 393, 852], ["fill", "Fill the window", 0, 0]];
const STAGE_HELP = {
  concept: "The spine: what the book is about, who it follows, how it turns and lands.",
  cast: "Who is in it, each with a fixed look so every page draws them the same.",
  plan: "Page by page: what happens, what the child should notice, and the story-bound interaction.",
  pages: "The words of every page, held to the plan.",
  briefs: "For each page, what the illustrator must paint (Fablewood's generation contract).",
  art: "A reference sheet per character, then each page painted from its brief (paid image calls).",
  spots: "Where each tap target sits on the art: AI suggests, a person drags them into place.",
  assembled: "The finished book, ready for the reader.",
};
const AGES = [["4-5", "4–5"], ["5-6", "5–6"], ["6-8", "6–8"]];
const PURPOSES = ["opening", "setup", "try", "turn", "climax", "ending", "quiet"];
const CORNERS = [["tl", "Top left"], ["tr", "Top right"], ["bl", "Bottom left"], ["br", "Bottom right"], ["b", "Bottom"]];
const LIVE = ["queued", "running"];
const put = (root, ...parts) => root.append(...parts.filter((p) => p !== null && p !== undefined && p !== false));  // append() would print "null"
const ago = (t) => fmt.when(typeof t === "number" ? new Date(t * 1000).toISOString() : t);

export async function book(root, { rest }) {
  if (rest[0]) return bookPage(root, rest[0]);
  return hub(root);
}

// ---------------------------------------------------------------------- hub

async function hub(root) {
  const data = await api("/api/books");
  const pilot = data.styles.filter((s) => s.enabled).map((s) => `${s.id} ${s.name}`).join(", ");
  put(root,
    h("div.page-head", h("div", h("h1", "Picture books"),
      h("div.sub", "Fablewood books, written stage by stage. Watch each stage, correct anything, then run the next."))),
    newBookCard(pilot),
    data.books.length
      ? h("div.pb-grid", data.books.map(bookCard))
      : h("div.empty", "No picture books yet. Start one above, or import one with `assetforge book import`."),
    data.unreadable.length ? h("p.help", `${data.unreadable.length} book folder(s) could not be read: ${data.unreadable.map((u) => u.id).join(", ")}`) : null,
  );
  return { topics: ["books", "tasks"] };
}

function newBookCard(pilot) {
  const title = h("input", { type: "text", placeholder: "The Puddle That Wanted a Friend", required: true });
  const idea = h("textarea", { rows: 3, placeholder: "On a rainy morning a girl finds a lonely puddle and finds ways to cheer it up." });
  const age = segmented(AGES, "4-5", () => {});
  const pages = h("input", { type: "number", min: 4, max: 24, value: 12 });
  const words = h("input", { type: "number", min: 5, max: 120, value: 40 });
  const make = h("button.btn.primary", { type: "submit" }, "Create book");
  const form = h("form.form", {
    onsubmit: async (e) => {
      e.preventDefault();
      make.disabled = true;
      try {
        const out = await api("/api/books", { method: "POST", body: { title: title.value.trim(), idea: idea.value.trim(),
          age: age.value, pages: Number(pages.value), words_per_page: Number(words.value) } });
        location.hash = `#/book/${out.id}`;
      } catch (err) { toast(err.message, { kind: "bad" }); make.disabled = false; }
    },
  },
    h("label.wide", h("span.lbl", "Title"), title),
    h("label.wide", h("span.lbl", "Idea"), idea),
    h("label", h("span.lbl", "Ages"), age),
    h("label", h("span.lbl", "Pages"), pages),
    h("label", h("span.lbl", "Words per page (limit)"), words),
    h("label", h("span.lbl", "Style"), h("div.pb-locked", pilot || "FW-01")),
    h("div.actions.wide", make, h("span.help", "Nothing is written until you run the first stage.")));
  return h("details.card.pb-new", h("summary", h("b", "+ New picture book")), form);
}

function bookCard(b) {
  const done = b.progress.stages.filter((s) => s.done).length;
  const total = b.progress.stages.length;
  return h("a.card.pb-card", { href: `#/book/${b.id}`, dataset: { liveKey: b.id } },
    b.cover ? h("img.pb-cover", { src: b.cover, alt: "", loading: "lazy" }) : h("div.pb-cover.pb-noart", "No art yet"),
    h("div.pb-card-body",
      h("div.pb-title", b.title),
      h("div.pb-meta", h("span.badge", b.style), ` ages ${b.age.replace("-", "–")} · ${b.written_pages || b.pages} pages`, b.imported ? " · imported" : b.new_art ? " · imported words, new art" : ""),
      h("div.pb-bar", h("i", { style: `width:${Math.round((done / total) * 100)}%` })),
      h("div.pb-next", b.progress.next ? `Next: ${labelOf(b.progress, b.progress.next)}` : "All stages done"),
      b.lint ? h("div.pb-lint", lintText(b.lint)) : null));
}

const labelOf = (progress, stage) => progress.stages.find((s) => s.stage === stage)?.label || stage;
const lintText = (l) => (l.errors ? `${l.errors} to fix` : "No problems") + (l.warnings ? ` · ${l.warnings} to look at` : "");

// ---------------------------------------------------------------------- one book

async function bookPage(root, bid) {
  const d = await api(`/api/books/${bid}`);
  window.afCrumb?.(d.title);
  const live = (d.tasks || []).find((t) => LIVE.includes(t.state));
  const last = (d.tasks || [])[0];

  const run = async (stage, { fresh = false, confirmText = null, extra = {} } = {}) => {
    if (stage === "art" && !confirmText) confirmText = artConfirm(d);
    if (confirmText && !(await confirmAction({ title: confirmText.title, lines: confirmText.lines, confirm: confirmText.confirm || "Run it" }))) return;
    try {
      const out = await api(`/api/books/${bid}/run`, { method: "POST", body: { stage, fresh, ...extra } });
      toast(out.queued ? `Queued behind: ${out.waiting_for}` : "Started");
    } catch (err) { toast(err.message, { kind: "bad" }); }
  };
  const save = async (part, data, laterDone) => {
    if (laterDone.length && !(await confirmAction({
      title: "Save this change?",
      lines: ["Your edit becomes the version every later stage builds on.",
        `These stages were built from the old version and will be set aside (kept as a backup): ${laterDone.join(", ")}.`,
        "Run them again afterwards."],
      confirm: "Save and set aside" }))) return false;
    try {
      const out = await api(`/api/books/${bid}/save`, { method: "POST", body: { part, data } });
      toast(out.changed ? (out.set_aside.length ? `Saved. Set aside: ${out.set_aside.join(", ")}` : "Saved") : "No changes");
      return true;
    } catch (err) { toast(err.message, { kind: "bad" }); return false; }
  };
  const ctx = { d, bid, run, save, busy: !!live };

  const nextStage = d.progress.next;
  put(root,
    h("div.page-head",
      h("div", h("h1", d.title),
        h("div.sub", `${d.style} · ages ${d.age.replace("-", "–")} · ${d.config.pages} pages · ${d.config.words_per_page} words a page max`
          + (d.imported ? " · imported" : d.new_art ? " · imported words, new art" : ""))),
      h("div.actions",
        WRITING.includes(nextStage) && !d.imported ? h("button.btn", { type: "button", disabled: ctx.busy, onclick: () => run("make") }, "Run every writing stage") : null,
        nextStage ? h("button.btn.primary", { type: "button", disabled: ctx.busy, onclick: () => run(STAGE_RUN[nextStage]) },
          `Run next: ${labelOf(d.progress, nextStage)}`) : h("span.badge.approved", "All stages done"))),
    taskBanner(live, last, run),
    stepper(d),
    d.idea || d.config.idea ? h("p.pb-idea", h("b", "Idea: "), d.config.idea) : null,
    previewCard(ctx),
    checkCard(ctx),
    stageCard(ctx, "concept", conceptForm),
    stageCard(ctx, "cast", castForm),
    stageCard(ctx, "plan", planForm),
    stageCard(ctx, "pages", pagesForm),
    tasksCard(d.tasks || []),
  );
  return { topics: ["books", "tasks"] };
}

function taskBanner(live, last, run) {
  if (live) {
    const step = (live.steps || []).find((s) => s.state === "running")?.label || live.message || "";
    return h("div.card.pb-banner.running", h("span.pb-spin"), h("div", h("b", live.title),
      h("div.help", `${live.state === "queued" ? "Waiting for its turn" : "Working"}${step ? ` · ${step}` : ""} · started ${ago(live.started_at || live.created_at)}`)));
  }
  if (last && ["failed", "waiting", "interrupted"].includes(last.state)) {
    const stage = last.kind.replace(/^book\./, "");
    return h("div.card.pb-banner.failed", h("div",
      h("b", last.state === "waiting" ? "Waiting for you: " : "Stopped: ", last.title),
      h("div.help", last.error?.message || last.message || "")),
      h("button.btn", { type: "button", onclick: () => run(stage) }, "Try again"));
  }
  return null;
}

function stepper(d) {
  return h("ol.pb-steps", d.progress.stages.map((s, i) => h("li", { class: s.done ? "done" : s.stage === d.progress.next ? "next" : "" },
    h("span.pb-dot", s.done ? "✓" : String(i + 1)), h("span", s.label))));
}

// A stage section: what it holds, its state, a Redo button, and the editor.
function stageCard(ctx, part, render) {
  const { d } = ctx;
  if (d.imported && part !== "pages") return null;
  const stageKey = part;
  const st = d.progress.stages.find((s) => s.stage === stageKey);
  const done = !!st?.done;
  const value = d[part];
  const later = laterDone(d, part);
  const redo = done && !d.imported ? h("button.btn.small", { type: "button", disabled: ctx.busy,
    onclick: () => ctx.run(STAGE_RUN[part], { fresh: true, confirmText: {
      title: `Write the ${st.label.toLowerCase()} again?`,
      lines: ["The writer starts this stage afresh (a new model call).",
        later.length ? `If the result differs, these later stages are set aside: ${later.join(", ")}.` : null].filter(Boolean),
      confirm: "Write it again" } }) }, "Redo") : null;
  const body = value ? render(ctx, value, later) : h("p.help", done ? "" : `Not written yet. ${STAGE_HELP[part]}`);
  return h("details.card.pb-stage", { open: part === "pages" ? !!value : done && !laterAllDone(d, part), dataset: { liveKey: `stage-${part}` } },
    h("summary", h("b", st?.label || part), h("span.badge", { class: done ? "approved" : "" }, done ? "done" : "to do"),
      h("span.help", STAGE_HELP[part]), redo),
    body);
}

function laterDone(d, part) {
  const order = d.progress.stages.map((s) => s.stage);
  const i = order.indexOf(part);
  return d.progress.stages.slice(i + 1).filter((s) => s.done && s.stage !== "briefs").map((s) => s.label);
}
function laterAllDone(d, part) {
  const order = d.progress.stages.map((s) => s.stage);
  return d.progress.stages.slice(order.indexOf(part) + 1).some((s) => s.done);
}

const ta = (value, rows = 2) => h("textarea", { rows, value: value || "" });
const inp = (value) => h("input", { type: "text", value: value || "" });
const sel = (options, value) => h("select", options.map(([v, l]) => h("option", { value: v, selected: v === value }, l)));
const saveRow = (onclick, note) => h("div.actions", h("button.btn.primary", { type: "button", onclick }, "Save changes"), note ? h("span.help", note) : null);

function conceptForm(ctx, c, later) {
  const keys = [["title", "Title", 1], ["logline", "Logline", 2], ["heart", "Heart (what the child takes away)", 2], ["hero", "Hero", 2],
    ["problem", "Problem", 2], ["turn", "Turn (the hero's own action)", 2], ["ending", "Ending", 2], ["setting", "Setting", 2],
    ["refrain", "Refrain", 1], ["tone", "Tone", 1]];
  const fields = Object.fromEntries(keys.map(([k, , rows]) => [k, ta(c[k], rows)]));
  return h("div.form", keys.map(([k, label]) => h("label.wide", h("span.lbl", label), fields[k])),
    h("div.wide", saveRow(() => ctx.save("concept", Object.fromEntries(keys.map(([k]) => [k, fields[k].value.trim()])), later))));
}

function castForm(ctx, cast, later) {
  const rows = cast.characters.map((ch) => {
    const f = { name: inp(ch.name), kind: inp(ch.kind), role: sel(["hero", "friend", "family", "helper", "other"].map((r) => [r, r]), ch.role),
      personality: ta(ch.personality), look: ta(ch.look, 3), wants: inp(ch.wants) };
    const el = h("div.pb-char", h("div.pb-char-id", ch.id),
      h("div.form", h("label", h("span.lbl", "Name"), f.name), h("label", h("span.lbl", "Kind"), f.kind), h("label", h("span.lbl", "Role"), f.role),
        h("label.wide", h("span.lbl", "Look (fixed on every page)"), f.look), h("label.wide", h("span.lbl", "Personality"), f.personality),
        h("label.wide", h("span.lbl", "Wants"), f.wants)));
    return { el, read: () => ({ id: ch.id, name: f.name.value.trim(), kind: f.kind.value.trim(), role: f.role.value,
      personality: f.personality.value.trim(), look: f.look.value.trim(), wants: f.wants.value.trim() }) };
  });
  return h("div", rows.map((r) => r.el), saveRow(() => ctx.save("cast", { characters: rows.map((r) => r.read()) }, later)));
}

function interactionText(i) {
  if (!i || i.kind === "none") return "No interaction (a quiet page)";
  const targets = (i.targets || []).map((t) => (t.count > 1 ? `${t.count} × ${t.label}` : t.label)).join(", ");
  return `${i.kind}: ${targets}${i.action ? ` — ${i.action}` : ""}${i.line ? ` · pops up “${i.line}”` : ""}${i.teach ? " · shown once" : ""}`;
}

function planForm(ctx, plan, later) {
  const rows = plan.pages.map((p) => {
    const f = { beat: ta(p.beat), purpose: sel(PURPOSES.map((x) => [x, x]), p.purpose), notice: ta(p.child_notices),
      action: inp(p.interaction?.action), line: inp(p.interaction?.line) };
    const has = p.interaction && p.interaction.kind !== "none";
    const el = h("div.pb-row", h("div.pb-n", String(p.n)),
      h("div.form", h("label.wide", h("span.lbl", "What happens"), f.beat), h("label", h("span.lbl", "Purpose"), f.purpose),
        h("label.wide", h("span.lbl", "The child should notice"), f.notice),
        h("div.wide.pb-inter", interactionText(p.interaction)),
        has ? h("label", h("span.lbl", "What the child does"), f.action) : null,
        has ? h("label", h("span.lbl", "Pop-up word"), f.line) : null));
    return { el, read: () => ({ ...p, beat: f.beat.value.trim(), purpose: f.purpose.value, child_notices: f.notice.value.trim(),
      interaction: has ? { ...p.interaction, action: f.action.value.trim(), line: f.line.value.trim() } : p.interaction }) };
  });
  return h("div", rows.map((r) => r.el), saveRow(() => ctx.save("plan", { pages: rows.map((r) => r.read()) }, later)));
}

function pagesForm(ctx, draft) {
  const { d, bid } = ctx;
  const issuesBy = {};
  for (const i of d.check?.issues || []) (issuesBy[i.where] ||= []).push(i);
  const rows = draft.pages.map((p) => {
    const text = ta(p.text.join("\n"), Math.max(2, p.text.length + 1));
    const inter = p.interactions.map((i) => ({ i, action: inp(i.action), line: inp(i.line) }));
    const ill = p.illustration;
    const b = ill ? { beat: ta(ill.story_beat), notice: ta(ill.child_should_notice), action: ta(ill.action_and_expression, 3),
      setting: ta(ill.setting), targets: ta(ill.target_objects), composition: ta(ill.composition, 3),
      zone: sel(CORNERS, ill.text_safe_zone) } : null;
    const issues = issuesBy[`page ${p.n}`] || [];
    const el = h("div.pb-page", { dataset: { liveKey: `page-${p.n}` } },
      h("div.pb-page-art", p.image ? h("img", { src: `/book-media/${bid}/${p.image}`, alt: `Page ${p.n}`, loading: "lazy" })
        : h("div.pb-noart", ill ? "Brief ready · art comes next" : "No art yet"),
        ill && !d.imported && p.image ? h("button.btn.small", { type: "button", disabled: ctx.busy,
          onclick: () => ctx.run("art", { extra: { pages: [p.n], redo: true }, confirmText: { title: `Paint page ${p.n} again?`,
            lines: ["One new painting from the brief as it is now (a paid image call).", "The old painting stays in the library."], confirm: "Paint again" } }) },
          "Paint again") : null),
      h("div.pb-page-body",
        h("div.pb-page-head", h("b", `Page ${p.n}`), p.beat ? h("span.help", p.beat) : null),
        issues.map((i) => h("div", { class: `pb-issue ${i.level}` }, i.message)),
        h("label", h("span.lbl", "Words (one line per row)"), text),
        inter.map(({ i, action, line }) => h("div.pb-inter-edit", h("div.pb-inter", interactionText(i)),
          h("div.form", h("label", h("span.lbl", "What the child does"), action), h("label", h("span.lbl", "Pop-up word"), line)))),
        b ? h("details.pb-brief", h("summary", "Illustration brief"),
          h("div.form",
            h("label.wide", h("span.lbl", "Story beat"), b.beat), h("label.wide", h("span.lbl", "The child should notice"), b.notice),
            h("label.wide", h("span.lbl", "Action and expression"), b.action), h("label.wide", h("span.lbl", "Setting"), b.setting),
            h("label.wide", h("span.lbl", "Target objects (exact count, position)"), b.targets),
            h("label.wide", h("span.lbl", "Composition"), b.composition), h("label", h("span.lbl", "Text sits at"), b.zone),
            h("div.wide.help", `Characters: ${(ill.characters || []).join(", ") || "none"} · interaction: ${ill.interaction}`))) : null));
    return { el, read: () => ({ ...p,
      text: text.value.split("\n").map((s) => s.trim()).filter(Boolean),
      interactions: inter.map(({ i, action, line }) => ({ ...i, action: action.value.trim(), line: line.value.trim() })),
      illustration: ill ? { ...ill, story_beat: b.beat.value.trim(), child_should_notice: b.notice.value.trim(),
        action_and_expression: b.action.value.trim(), setting: b.setting.value.trim(), target_objects: b.targets.value.trim(),
        composition: b.composition.value.trim(), text_safe_zone: b.zone.value } : ill,
      layout: ill ? { ...p.layout, card: b.zone.value } : p.layout }) };
  });
  const later = d.progress.stages.find((s) => s.stage === "assembled")?.done ? ["Assembled"] : [];
  return h("div", rows.map((r) => r.el),
    saveRow(() => ctx.save("pages", { pages: rows.map((r) => r.read()) }, later), "Saving re-runs the check."));
}

function checkCard(ctx) {
  const c = ctx.d.check;
  const head = h("div.row", h("b", "Check"),
    c ? h("span", { class: `badge ${c.errors ? "failed" : "approved"}` }, lintText(c)) : h("span.help", "Not checked yet"),
    ctx.d.pages ? h("button.btn.small", { type: "button", disabled: ctx.busy, onclick: () => ctx.run("check") }, "Check now") : null);
  const list = c && c.issues.length
    ? h("ul.pb-issues", c.issues.map((i) => h("li", { class: i.level }, h("b", i.where), ` ${i.message}`)))
    : c ? h("p.help", "Words, interactions and names follow the Fablewood rules.") : null;
  return h("div.card.pb-check", head, list);
}

function tasksCard(items) {
  if (!items.length) return null;
  return h("details.card.pb-stage", h("summary", h("b", "Activity"), h("span.help", "Every stage run on this book, newest first")),
    h("ul.pb-tasks", items.map((t) => {
      const calls = t.result?._calls || [];
      const who = calls.map((c) => `${c.task}: ${c.provider} ${c.model}${c.reused ? " (reused)" : ""}`).join(" · ");
      return h("li", h("span", { class: `badge ${t.state}` }, t.state), h("b", ` ${t.title}`),
        h("div.help", [t.error?.message, who].filter(Boolean).join(" — ")));
    })));
}

// ---------------------------------------------------------------------- preview: read it as a child would

function artConfirm(d) {
  const n = d.pages?.pages?.filter((p) => !p.image).length || 0;
  const c = d.cast?.characters?.length || 0;
  return { title: "Paint the pages?", confirm: "Paint them",
    lines: [`${c} character sheet(s) first, then ${n} page painting(s) from their briefs, in ${d.style}.`,
      "These are paid image calls through your usual image provider and budget (roughly a few cents each).",
      "Paintings already made are reused. Every picture still needs a person's approval before a book ships."] };
}

function previewCard(ctx) {
  const { d, bid } = ctx;
  if (!d.pages?.pages?.length) return null;
  const painted = d.pages.pages.filter((p) => p.image).length;
  const targets = d.pages.pages.flatMap((p) => p.interactions.flatMap((i) => i.targets));
  const placed = targets.filter((t) => t.box).length;
  return h("div.card.pb-preview",
    h("div.pb-stage-head", h("b", "Read it"), h("span.help",
      `${painted} of ${d.pages.pages.length} pages painted · ${placed} of ${targets.length} tap spots placed. `
      + "Opens the child's reader as it will look on the device.")),
    h("div.actions",
      h("button.btn.primary", { type: "button", onclick: () => openPreview(bid, false) }, "▶ Read it"),
      targets.length ? h("button.btn", { type: "button", disabled: !painted, title: painted ? "" : "Paint the pages first",
        onclick: () => openPreview(bid, true) }, "Place tap spots") : null));
}

function openPreview(bid, edit) {
  let device = localStorage.getItem("af.pb.device") || "ipad";
  const frame = h("iframe.pb-frame", { "aria-label": edit ? "Tap-spot editor" : "Book preview",
    src: `/static/reader.html?book=${encodeURIComponent(bid)}${edit ? "&edit=1" : ""}` });
  const stage = h("div.pb-view", frame);
  const fit = () => {
    const dev = DEVICES.find((x) => x[0] === device) || DEVICES[0];
    const W = stage.clientWidth - 48, H = stage.clientHeight - 48;
    if (!dev[2]) { Object.assign(frame.style, { width: `${W}px`, height: `${H}px`, transform: "translate(-50%,-50%)" }); return; }
    const k = Math.min(1, W / dev[2], H / dev[3]);
    Object.assign(frame.style, { width: `${dev[2]}px`, height: `${dev[3]}px`, transform: `translate(-50%,-50%) scale(${k})` });
  };
  const pick = segmented(DEVICES.map((x) => [x[0], x[1]]), device, (v) => { device = v; localStorage.setItem("af.pb.device", v); fit(); });
  const close = () => { removeEventListener("resize", fit); removeEventListener("keydown", esc); shade.remove(); };
  const esc = (e) => { if (e.key === "Escape") close(); };
  const shade = h("div.pb-overlay", { role: "dialog", "aria-label": edit ? "Place tap spots" : "Read the book" },
    h("div.pb-overlay-bar", h("b", edit ? "Place tap spots" : "Read it"), pick,
      h("span.help", edit ? "AI suggests, you drag. Save when they sit right." : "Tap, swipe and turn pages as a child would."),
      h("button.btn", { type: "button", onclick: close }, "Close")),
    stage);
  document.body.append(shade);
  addEventListener("resize", fit); addEventListener("keydown", esc);
  requestAnimationFrame(fit);
}
