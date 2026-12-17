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
  if (rest[0]) return bookPage(root, rest[0], rest[1]);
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

const WORDS = { concept: "Idea", cast: "Characters", plan: "Page plan", pages: "Words", briefs: "Illustration notes", art: "Pictures",
  taps: "Story taps", spots: "Tap spots", assembled: "Reader put together" };
const labelOf = (progress, stage) => WORDS[stage] || progress.stages.find((s) => s.stage === stage)?.label || stage;
const lintText = (l) => (l.errors ? `${l.errors} to fix` : "No problems") + (l.warnings ? ` · ${l.warnings} to look at` : "");

// ---------------------------------------------------------------------- one book

// The workspace: steps down the left, one step open at a time (#/book/<id>/<step>), the book's own header on top.
const STEPS = [["idea", "Idea & outline", ["concept"]], ["characters", "Characters", ["cast"]], ["plan", "Page plan", ["plan"]],
  ["words", "Words", ["pages"]], ["pictures", "Pictures", ["briefs", "art"]], ["taps", "Tap spots", ["taps", "spots"]],
  ["narration", "Narration", []], ["read", "Read it", ["assembled"]], ["check", "Final check", []]];
const pagePick = {};  // book id → the page shown in Words, Pictures and Tap spots (kept across steps and live redraws)

function stepState(d, nar, [key, , stages]) {
  const have = d.progress.stages.filter((s) => stages.includes(s.stage));
  if (key === "narration") {
    if (!nar?.script) return "";
    return nar.counts.approved && nar.counts.approved === nar.pages.length ? "done" : "";
  }
  if (key === "check") {  // ticked only when everything in it is: words checked, pictures, voice, reader
    const pages = d.pages?.pages || [];
    const voiced = nar?.script && nar.counts.approved === nar.pages.length;
    return d.check && !d.check.errors && pages.length && pages.every((p) => p.image) && voiced && !d.progress.next ? "done" : "";
  }
  if (stages.length && !have.length) return "skipped";
  if (have.some((s) => s.stage === d.progress.next)) return "next";
  return have.length && have.every((s) => s.done) ? "done" : "";
}

async function bookPage(root, bid, stepKey) {
  const [d, nar] = await Promise.all([api(`/api/books/${bid}`), api(`/api/books/${bid}/narration`).catch(() => null)]);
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
  const states = Object.fromEntries(STEPS.map((st) => [st[0], stepState(d, nar, st)]));
  const valid = [...STEPS.map((st) => st[0]), "activity"];
  const step = valid.includes(stepKey) ? stepKey
    : STEPS.find((st) => states[st[0]] === "next")?.[0] || (nar?.script && states.narration !== "done" ? "narration" : "read");

  const nav = h("nav.pb-stepnav", { "aria-label": "Book steps" }, h("ol", STEPS.map(([key, label]) => {
    const state = states[key];
    return h("li", h("a", { href: `#/book/${bid}/${key}`, class: [key === step ? "on" : "", state].join(" "), "aria-current": key === step ? "step" : null,
      title: state === "skipped" ? "Skipped: this book's words were imported" : null },
    h("span.pb-dot", state === "done" ? "✓" : state === "skipped" ? "–" : state === "next" ? "●" : "○"), label));
  })));

  put(root,
    h("p.pb-back", h("a", { href: "#/book" }, "‹ All picture books")),
    h("div.page-head.pb-head",
      h("div.pb-head-title", d.cover ? h("img.pb-head-cover", { src: d.cover, alt: "" }) : null,
        h("div", h("h1", d.title),
          h("div.sub", `${d.style} · ages ${d.age.replace("-", "–")} · ${d.config.pages} pages · ${d.config.words_per_page} words a page max`
            + (d.imported ? " · imported" : d.new_art ? " · imported words, new art" : "")))),
      h("div.actions",
        h("a.btn", { href: `#/book/${bid}/activity`, class: step === "activity" ? "on" : "" }, "◷ Activity"),
        h("a.btn", { href: "#/usage", title: "Money: what every call cost" }, "$ Money"),
        h("button.btn", { type: "button", onclick: () => openPreview(bid, false) }, "▶ Read it"))),
    h("div.pb-statusbar",
      nextStage ? h("span.badge", `Next: ${labelOf(d.progress, nextStage)}`) : h("span.badge.approved", "All stages done"),
      nar?.script ? h("span.help", `${nar.counts.approved || 0} of ${nar.pages.length} voice takes approved`) : null,
      h("span.pb-statusbar-acts",
        WRITING.includes(nextStage) && !d.imported ? h("button.btn.small", { type: "button", disabled: ctx.busy, onclick: () => run("make") }, "Run every writing stage") : null,
        nextStage ? h("button.btn.small.primary", { type: "button", disabled: ctx.busy, onclick: () => run(STAGE_RUN[nextStage]) },
          `Run next: ${labelOf(d.progress, nextStage)}`) : null)),
    taskBanner(live, last, run),
    h("div.pb-work", nav, h("div.pb-step", { dataset: { liveKey: `step-${step}` } }, stepBody(ctx, nar, step, states))),
  );
  return { topics: ["books", "tasks"] };
}

function stepBody(ctx, nar, step, states) {
  const { d } = ctx;
  if (states[step] === "skipped") {
    return h("div.card", h("b", STEPS.find((s) => s[0] === step)[1]), h("p.help", "Skipped: this book's words were imported, so there is nothing to write here."),
      d.config.source ? h("p.help", `Source: ${d.config.source.title} · ${d.config.source.license} · ${d.config.source.attribution}`) : null,
      d.config.source?.url ? h("p.help", h("a", { href: d.config.source.url, target: "_blank", rel: "noopener" }, "The original book")) : null);
  }
  const runStage = (stages) => {  // the first unfinished stage of this step, as a button
    const st = d.progress.stages.find((s) => stages.includes(s.stage) && !s.done);
    return st ? h("div.actions", h("button.btn.primary", { type: "button", disabled: ctx.busy, onclick: () => ctx.run(STAGE_RUN[st.stage]) }, `Run: ${WORDS[st.stage] || st.label}`)) : null;
  };
  switch (step) {
    case "idea": return [d.config.idea ? h("p.pb-idea", h("b", "Idea: "), d.config.idea) : null, stageCard(ctx, "concept", conceptForm, true)];
    case "characters": return stageCard(ctx, "cast", castForm, true);
    case "plan": return stageCard(ctx, "plan", planForm, true);
    case "words": return d.pages ? [checkCard(ctx), pagesForm(ctx, d.pages, "words")] : [h("p.help", `Not written yet. ${STAGE_HELP.pages}`), runStage(["pages"])];
    case "pictures": return [h("p.help", `${STAGE_HELP.briefs} ${STAGE_HELP.art}`), runStage(["briefs", "art"]), d.pages ? pagesForm(ctx, d.pages, "pictures") : null];
    case "taps": {
      const painted = d.pages?.pages?.some((p) => p.image);
      return [h("p.help", STAGE_HELP.spots), h("div.actions", runStage(["taps"]),
        h("button.btn", { type: "button", disabled: !painted, title: painted ? "" : "Paint the pages first", onclick: () => openPreview(ctx.bid, true) }, "Place tap spots on the pictures")),
      d.pages ? pagesForm(ctx, d.pages, "taps") : null];
    }
    case "narration": return [nar?.cast?.length ? auditionCard(ctx, nar) : null, narrationCard(ctx, nar)];
    case "read": return previewCard(ctx) || h("p.help", "Write the words first; the reader opens once there are pages.");
    case "check": return [checkCard(ctx), finalCard(ctx, nar)];
    case "activity": return tasksCard(d.tasks || []) || h("p.help", "Nothing has run on this book yet.");
  }
  return null;
}

function finalCard(ctx, nar) {
  const pages = ctx.d.pages?.pages || [];
  const painted = pages.filter((p) => p.image).length;
  const assembled = ctx.d.progress.stages.find((s) => s.stage === "assembled")?.done;
  const row = (ok, text) => h("li", { class: ok ? "ok" : "" }, h("span.pb-dot", ok ? "✓" : "○"), text);
  return h("div.card.pb-final", h("b", "Before this book ships"),
    h("ul.pb-final-list",
      row(ctx.d.check && !ctx.d.check.errors, "Words pass the check"),
      row(pages.length && painted === pages.length, `Pictures painted: ${painted} of ${pages.length}`),
      row(nar?.script && nar.counts.approved === nar.pages.length, `Voice takes approved: ${nar?.counts?.approved || 0} of ${nar?.pages?.length || pages.length}`),
      row(assembled, "Reader put together")),
    h("p.help", "A person still signs off every book for child safety, suitability and originality before it ships. Nothing here publishes it."));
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

// A stage section: what it holds, its state, a Redo button, and the editor.
function stageCard(ctx, part, render, forceOpen = false) {
  const { d } = ctx;
  if (d.imported && part !== "pages") return null;
  const stageKey = part;
  const st = d.progress.stages.find((s) => s.stage === stageKey);
  const done = !!st?.done;
  const value = d[part];
  const later = laterDone(d, part);
  const redo = done && !d.imported ? h("button.btn.small", { type: "button", disabled: ctx.busy,
    onclick: () => ctx.run(STAGE_RUN[part], { fresh: true, confirmText: {
      title: `Write the ${(WORDS[part] || st.label).toLowerCase()} again?`,
      lines: ["The writer starts this stage afresh (a new model call).",
        later.length ? `If the result differs, these later stages are set aside: ${later.join(", ")}.` : null].filter(Boolean),
      confirm: "Write it again" } }) }, "Redo") : null;
  const body = value ? render(ctx, value, later) : h("p.help", done ? "" : `Not written yet. ${STAGE_HELP[part]}`);
  return h("details.card.pb-stage", { open: forceOpen || (part === "pages" ? !!value : done && !laterAllDone(d, part)), dataset: { liveKey: `stage-${part}` } },
    h("summary", h("b", WORDS[part] || st?.label || part), h("span.badge", { class: done ? "approved" : "" }, done ? "done" : "to do"),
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

function pagesForm(ctx, draft, mode = "words") {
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
    const art = h("div.pb-page-art", p.image ? h("img", { src: `/book-media/${bid}/${p.image}`, alt: `Page ${p.n}`, loading: "lazy" })
      : h("div.pb-noart", ill ? "Notes ready · the picture comes next" : "No picture yet"),
      mode === "pictures" && ill && !d.imported && p.image ? h("button.btn.small", { type: "button", disabled: ctx.busy,
        onclick: () => ctx.run("art", { extra: { pages: [p.n], redo: true }, confirmText: { title: `Paint page ${p.n} again?`,
          lines: ["One new painting from the notes as they are now (a paid image call).", "The old painting stays in the library."], confirm: "Paint again" } }) },
        "Paint again") : null);
    const taps = inter.map(({ i, action, line }) => h("div.pb-inter-edit", h("div.pb-inter", interactionText(i)),
      h("div.form", h("label", h("span.lbl", "What the child does"), action), h("label", h("span.lbl", "Word shown"), line))));
    const notes = b ? h("details.pb-brief", { open: mode === "pictures" }, h("summary", "Illustration notes"),
      h("div.form",
        h("label.wide", h("span.lbl", "Story beat"), b.beat), h("label.wide", h("span.lbl", "The child should notice"), b.notice),
        h("label.wide", h("span.lbl", "Action and expression"), b.action), h("label.wide", h("span.lbl", "Setting"), b.setting),
        h("label.wide", h("span.lbl", "Target objects (exact count, position)"), b.targets),
        h("label.wide", h("span.lbl", "Composition"), b.composition), h("label", h("span.lbl", "Text sits at"), b.zone),
        h("div.wide.help", `Characters: ${(ill.characters || []).join(", ") || "none"} · interaction: ${ill.interaction}`))) : null;
    const words = p.text.length ? h("div.pb-voice-text", p.text.join(" ")) : null;
    const el = h("div.pb-page", { dataset: { liveKey: `page-${p.n}`, page: p.n } }, art,
      h("div.pb-page-body",
        h("div.pb-page-head", h("b", `Page ${p.n}`), p.beat ? h("span.help", p.beat) : null),
        issues.map((i) => h("div", { class: `pb-issue ${i.level}` }, i.message)),
        mode === "words" ? [h("label", h("span.lbl", `Words (one line per row, ${d.config.words_per_page} words max)`), text), taps] : null,
        mode === "pictures" ? [words, notes || h("p.help", "No illustration notes yet.")] : null,
        mode === "taps" ? [words, taps.length ? taps : h("p.help", "No story tap on this page (a quiet page).")] : null));
    return { el, read: () => ({ ...p,
      text: text.value.split("\n").map((s) => s.trim()).filter(Boolean),
      interactions: inter.map(({ i, action, line }) => ({ ...i, action: action.value.trim(), line: line.value.trim() })),
      illustration: ill ? { ...ill, story_beat: b.beat.value.trim(), child_should_notice: b.notice.value.trim(),
        action_and_expression: b.action.value.trim(), setting: b.setting.value.trim(), target_objects: b.targets.value.trim(),
        composition: b.composition.value.trim(), text_safe_zone: b.zone.value } : ill,
      layout: ill ? { ...p.layout, card: b.zone.value } : p.layout }) };
  });
  const later = d.progress.stages.find((s) => s.stage === "assembled")?.done ? ["Assembled"] : [];
  // one page at a time; every page's fields still exist, so Save keeps the whole book
  const show = (n) => {
    pagePick[bid] = n;
    rows.forEach((r) => { r.el.hidden = Number(r.el.dataset.page) !== n; });
    picker.querySelectorAll("button").forEach((x) => { x.classList.toggle("on", Number(x.dataset.n) === n); x.setAttribute("aria-pressed", String(Number(x.dataset.n) === n)); });
  };
  const flagged = new Set(Object.keys(issuesBy).map((w) => Number(w.replace("page ", ""))));
  const picker = h("div.pb-pagepick", { role: "group", "aria-label": "Page" }, h("span.lbl", "Page"),
    draft.pages.map((p) => h("button", { type: "button", dataset: { n: p.n }, class: flagged.has(p.n) ? "flag" : "",
      title: flagged.has(p.n) ? "This page has something to look at" : null, onclick: () => show(p.n) }, String(p.n))),
    h("span.help", "Your edits on every page are kept until you save."));
  const out = h("div", picker, rows.map((r) => r.el),
    saveRow(() => ctx.save("pages", { pages: rows.map((r) => r.read()) }, later), "Saving re-runs the check."));
  show(draft.pages.some((p) => p.n === pagePick[bid]) ? pagePick[bid] : draft.pages[0]?.n);
  return out;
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

// ---------------------------------------------------------------------- narration (book/narration.py, tts/)
// One voice from the locked cast per book, a style per line, vocal tags only where the text calls for them.
const pageName = (n) => (n === 0 ? "Title (cover)" : `Page ${n}`);  // narration page 0 is the title
// Takes come from a Gemini batch (half price); a person listens and approves each page; the reader plays approved takes.

const NSTATE = { "no script": ["", "No script"], draft: ["", "Not made"], queued: ["queued", "Queued"], in_batch: ["running", "In a batch"],
  ready: ["review", "Ready to hear"], approved: ["approved", "Approved"], failed: ["failed", "Needs you"] };
const FREE_TAGS = ["giggle", "laugh", "chuckle", "gasp", "sigh", "yawn", "whispers", "cheer", "phew", "short pause", "long pause", "breath", "sneeze", "snicker"];
const CARE_TAGS = ["cry", "sob", "whimper", "groan", "growl", "shout", "snort", "pant", "cough", "grunt"];
const money = (v) => (v < 0.01 ? `$${v.toFixed(4)}` : `$${v.toFixed(2)}`);

function narrationCard(ctx, nar) {
  const { bid, run, busy } = ctx;
  if (!nar) return null;
  const sc = nar.script;
  const head = h("div.pb-stage-head", h("b", "Narration"), h("span.help",
    "A voice from your locked cast reads every page. Takes come back from a Google batch at half price; you listen and approve each page."));
  if (!nar.cast.length) {
    return h("div.card.pb-voice", head, h("p.help", "No voice cast is locked yet. Run `assetforge tts cast --file voice_lab/voice_locks.yaml` once."));
  }
  if (!sc) {
    return h("div.card.pb-voice", head,
      h("div.actions", h("button.btn.primary", { type: "button", disabled: busy, onclick: () => run("narrate") }, "Draft the narration script"),
        h("span.help", "The writer picks the voice that fits this book and a delivery note per line. Free: it uses your signed-in model.")));
  }
  const post = async (what, body) => {
    try { await api(`/api/books/${bid}/narration/${what}`, { method: "POST", body }); return true; }
    catch (err) { toast(err.message, { kind: "bad" }); return false; }
  };
  const voice = h("select", { onchange: async (e) => { if (await post("voice", { voice: e.target.value })) toast(`Voice: ${e.target.value}. New takes will use it; approved takes stay.`); } },
    nar.cast.map((v) => h("option", { value: v.voice, selected: v.voice === sc.voice }, `${v.voice} · ${v.descriptor}${v.fits.length ? " · " + v.fits.slice(0, 3).join(", ") : ""}`)));
  const est = nar.estimate;
  const errors = nar.issues.filter((i) => i.level === "error");
  const make = (pages = null, now = false) => async () => {
    const cost = now ? est.now_usd : est.batch_usd;
    const n = pages ? pages.length : est.pages;
    if (!(await confirmAction({ title: now ? `Make page ${pages.join(", ")} now?` : `Make ${n} page take(s)?`, confirm: now ? "Make it now" : "Send the batch",
      lines: [now ? "A one-off call: back in seconds, at twice the batch price." : `One Google batch, about ${money(cost)}. Usually minutes, at most 24 hours; the app keeps watching and saves each take as it lands.`,
        `Voice ${sc.voice}, ${sc.model}. Pages that already have this take are not paid for again.`,
        "Paid through your Gemini key and budget. Nothing reaches the reader until you approve it."] }))) return;
    run("speak", { extra: { pages: pages || [], now } });
  };
  const counts = nar.counts;
  const summary = ["approved", "ready", "in_batch", "queued", "failed", "draft"].filter((k) => counts[k]).map((k) => `${counts[k]} ${NSTATE[k][1].toLowerCase()}`).join(" · ");
  return h("details.card.pb-voice", { open: true, dataset: { liveKey: "narration" } },
    h("summary", h("b", "Narration"), h("span.help", ` ${sc.voice} · ${summary}`)),
    h("p.help", "A voice from your locked cast reads every page. Takes come back from a Google batch at half price; you listen and approve each page."),
    h("div.pb-voice-bar",
      h("label", h("span.lbl", "Voice"), voice),
      h("div.pb-voice-why", sc.reason ? `Why: ${sc.reason}` : "", h("div.help", `Delivery: ${sc.base_style}`)),
      h("div.actions",
        h("button.btn", { type: "button", disabled: busy, onclick: () => run("narrate", { confirmText: { title: "Draft the script again?", confirm: "Draft again",
          lines: ["The writer redoes the voice pick and every line's delivery note.", "Pages you edited by hand are kept."] } }) }, "Redraft"),
        h("button.btn", { type: "button", onclick: async () => { if (await post("sync", {})) toast("Checked for finished takes"); } }, "Check for takes"),
        est.pages ? h("button.btn.primary", { type: "button", disabled: busy || errors.length > 0, onclick: make() },
          `Make narration: ${est.pages} page${est.pages > 1 ? "s" : ""} · about ${money(est.batch_usd)}`) : h("span.badge.approved", "Every page has its take"))),
    errors.length ? h("ul.pb-issues", errors.map((i) => h("li.error", h("b", i.where), ` ${i.message}`))) : null,
    h("ol.pb-voice-pages", nar.pages.map((p) => voicePage(ctx, nar, p, post, make))),
    nar.batches.length ? h("details.pb-voice-batches", h("summary", `Batches (${nar.batches.length})`),
      h("ul", nar.batches.map((b) => h("li", h("span", { class: `badge ${b.phase === "done" ? "approved" : b.phase === "failed" ? "failed" : "running"}` }, b.phase),
        ` ${b.job_id} · ${b.tier} · ${b.keys.length} page(s) · `, b.cost_usd != null ? money(b.cost_usd) : `about ${money(b.estimate_usd || 0)}`,
        b.error ? h("span.help", ` ${b.error.message || ""}`) : null, ` · ${ago(b.created_at)}`)))) : null);
}

function voicePage(ctx, nar, p, post, make) {
  const [cls, label] = NSTATE[p.state] || ["", p.state];
  const src = (rel) => `/book-media/${ctx.bid}/${rel}`;
  const player = p.audio ? h("audio", { controls: true, preload: "none", src: src(p.audio) })
    : p.approved ? h("div", h("span.help", `Approved take (${p.approved_voice}):`), h("audio", { controls: true, preload: "none", src: src(p.approved) })) : null;
  const approve = p.state === "ready" ? h("button.btn.small.primary", { type: "button", onclick: async () => { if (await post("approve", { page: p.n })) toast(`${pageName(p.n)} approved`); } }, "✓ Approve")
    : p.state === "approved" ? h("button.btn.small", { type: "button", onclick: () => post("approve", { page: p.n, approved: false }) }, "Withdraw") : null;
  const redo = ["draft", "failed", "queued"].includes(p.state) ? h("button.btn.small", { type: "button", disabled: ctx.busy, onclick: make([p.n], true) }, "Make now") : null;
  return h("li.pb-voice-page", { dataset: { liveKey: `voice-${p.n}` } },
    h("div.pb-voice-row",
      h("b", pageName(p.n)), h("span", { class: `badge ${cls}` }, label), p.seconds ? h("span.help", `${p.seconds.toFixed(1)} s`) : null,
      p.edited ? h("span.help", "edited by hand") : null, h("span.pb-voice-acts", approve, redo)),
    h("div.pb-voice-text", p.text.join(" ")),
    p.error ? h("div.help.bad", `${p.error.message || p.error}${p.attempts ? ` (attempt ${p.attempts})` : ""}`) : null,
    player,
    scriptEditor(ctx, nar, p, post));
}

function scriptEditor(ctx, nar, p, post) {
  const rows = p.lines.map((line) => {
    const text = h("input", { type: "text", value: line.text });
    const style = h("input", { type: "text", value: line.style, placeholder: "How to say it: warm, hushed, Little Bee: small and worried…" });
    const careTag = () => CARE_TAGS.some((t) => text.value.includes(`<${t}>`));
    const care = h("label.pb-care", h("input", { type: "checkbox", checked: line.care_ok }), " approved");
    care.hidden = !careTag();
    text.addEventListener("input", () => { care.hidden = !careTag(); });
    const tag = h("select.pb-tag", { onchange: (e) => {
      const t = e.target.value; e.target.value = "";
      if (!t) return;
      const at = text.selectionStart ?? text.value.length;
      text.value = `${text.value.slice(0, at).trimEnd()} <${t}> ${text.value.slice(at).trimStart()}`.trim();
      text.dispatchEvent(new Event("input"));
    } }, h("option", { value: "" }, "+ tag"), FREE_TAGS.map((t) => h("option", { value: t }, t)),
      h("optgroup", { label: "With care (needs your tick)" }, CARE_TAGS.map((t) => h("option", { value: t }, t))));
    return { el: h("div.pb-line", h("div.pb-line-text", text, tag), style, care), get: () => ({ text: text.value.trim(), style: style.value.trim(), care_ok: care.querySelector("input").checked }) };
  });
  const save = h("button.btn.small.primary", { type: "button", onclick: async () => {
    const script = structuredClone(nar.script);
    script.pages = script.pages.map((pg) => (pg.n === p.n ? { n: pg.n, lines: rows.map((r) => r.get()) } : pg));
    if (await post("save", { script })) toast(`${pageName(p.n)} script saved. Make it again to hear the change.`);
  } }, "Save this page");
  return h("details.pb-voice-edit", h("summary", "Script"),
    h("p.help", "The words must stay exactly as printed. Add a tag only where the text itself names the sound (at most 2 a page)."),
    rows.map((r) => r.el), h("div.actions", save));
}

// ---------------------------------------------------------------------- audition: one page in every locked voice

const auditionPage = {};  // book id → the page being auditioned

function auditionCard(ctx, nar) {
  const { bid } = ctx;
  const body = h("div", h("p.help", h("span.spinner"), " Loading…"));
  const pages = nar.pages.map((p) => p.n);
  let page = pages.includes(auditionPage[bid]) ? auditionPage[bid] : pages.find((n) => n > 0) ?? 1;  // a story page, not the title
  const pick = h("select", { "aria-label": "Page to audition", onchange: (e) => { page = auditionPage[bid] = Number(e.target.value); load(); } },
    pages.map((n) => h("option", { value: n, selected: n === page }, pageName(n))));
  const current = nar.script?.voice;

  async function load() {
    let d;
    try { d = await api(`/api/books/${bid}/narration/auditions?page=${page}`); }
    catch (err) { body.replaceChildren(errorBox(err)); return; }
    const missing = d.takes.filter((t) => t.state === "none" || t.state === "failed");
    const ticks = Object.fromEntries(missing.map((t) => [t.voice, h("input", { type: "checkbox", checked: t.voice !== current, "aria-label": `Audition ${t.voice}` })]));
    const updateLabel = () => {
      const n = Object.values(ticks).filter((x) => x.checked).length;
      sendBtn.textContent = `Audition ${n} voice${n === 1 ? "" : "s"} · about ${money(d.each_usd * n)}`;
      sendBtn.disabled = !n;
    };
    const send = async () => {
      const voices = missing.map((t) => t.voice).filter((v) => ticks[v].checked);
      if (!voices.length) return toast("Tick at least one voice");
      const total = d.each_usd * voices.length;
      if (!(await confirmAction({ title: `Hear page ${page} in ${voices.length} voice${voices.length > 1 ? "s" : ""}?`, confirm: `Send · about ${money(total)}`,
        lines: [`One Google batch, about ${money(total)} in all (${money(d.each_usd)} a voice). Usually minutes; the takes appear here when they land.`,
          "Paid through your Gemini key and budget. Auditions never reach the reader."] }))) return;
      try { const out = await api(`/api/books/${bid}/narration/audition`, { method: "POST", body: { page, voices } }); toast(`Sent ${out.sent} audition take(s)`); load(); }
      catch (err) { toast(err.message, { kind: "bad" }); }
    };
    const use = async (voice) => {
      try { await api(`/api/books/${bid}/narration/voice`, { method: "POST", body: { voice } }); toast(`${voice} is this book's voice now. Make narration to hear every page in it.`); }
      catch (err) { toast(err.message, { kind: "bad" }); }
    };
    const sendBtn = h("button.btn.primary", { type: "button", onclick: () => send() });
    const LABEL = { ready: ["approved", "Ready"], queued: ["queued", "Queued"], in_batch: ["running", "In a batch"], failed: ["failed", "Failed"], none: ["", "Not made"] };
    body.replaceChildren(
      h("div.pb-aud-grid", d.takes.map((t) => h("div", { class: `pb-aud ${t.voice === current ? "on" : ""}` },
        h("div.row", h("b", t.voice), h("span", { class: `badge ${LABEL[t.state][0]}` }, LABEL[t.state][1]),
          t.voice === current ? h("span.help", "this book's voice") : null,
          ticks[t.voice] ? h("label.pb-aud-tick", ticks[t.voice], " include") : null),
        t.audio ? h("audio", { controls: true, preload: "none", src: `/book-media/${bid}/${t.audio}`, "aria-label": `${t.voice} reading page ${page}` }) : null,
        t.error ? h("div.help.bad", t.error.message || String(t.error)) : null,
        t.audio && t.voice !== current ? h("button.btn.small", { type: "button", onclick: () => use(t.voice) }, "Use this voice") : null))),
      missing.length ? h("div.actions", sendBtn, h("span.help", "Untick any you don't need.")) : h("p.help", "Every locked voice has read this page."));
    Object.values(ticks).forEach((x) => x.addEventListener("change", updateLabel));
    updateLabel();
  }
  load();
  return h("details.card.pb-voice", { open: !nar.counts?.approved, dataset: { liveKey: "audition" } },
    h("summary", h("b", "Audition"), h("span.help", " Hear one page in each locked voice, then pick the one this book should use.")),
    h("div.row", h("span.lbl", "Page"), pick), body);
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
