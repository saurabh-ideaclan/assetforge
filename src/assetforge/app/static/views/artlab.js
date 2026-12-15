// The Fablewood Art Lab gallery: the same benchmark scene in every style, side by side; every iteration kept; the
// reviewer's located defects and targeted fix; the owner's verdict, rating and comment (the only way anything is
// approved); a new iteration from a fix; export of everything as JSON. Live on the `lab` and `tasks` topics.
import { api, h, toast } from "/static/lib.js";
import { confirmAction } from "/static/live.js";

const LIVE = ["queued", "running"];
const VERDICT = { approve: "Approve", refine: "Needs refinement", reject: "Reject" };
const RUBRIC_LABEL = { readability: "Readability", personality_originality: "Personality", character_consistency: "Character",
  sequence_continuity: "Continuity", emotional_expression: "Emotion", visual_storytelling: "Storytelling",
  craftsmanship: "Craft", animation_feasibility: "Animation" };

export async function artlab(root, { params }) {
  const d = await api("/api/lab");
  if (!d.registered) {
    root.append(h("div.page-head", h("div", h("h1", "Art lab"))),
      h("div.card", h("p", "No art lab is registered for this library."),
        h("p.help", "Run: assetforge lab init <the Fablewood art_lab folder>")));
    return { topics: ["lab"] };
  }
  const pairs = d.showcase || {};
  const SHOW = { id: "showcase", name: "Showcase", brief: "Each style in the story it is made for: "
    + Object.entries(pairs).map(([st, s]) => `${st} → ${s} (${d.scenes.find((x) => x.id === s)?.name || s})`).join(" · ") };
  const scene = params?.get?.("scene") || localStorage.getItem("af.lab.scene") || (Object.keys(pairs).length ? "showcase" : d.scenes[0].id);
  const sc = scene === "showcase" && Object.keys(pairs).length ? SHOW : (d.scenes.find((s) => s.id === scene) || d.scenes[0]);
  const show = sc === SHOW;
  const live = (d.tasks || []).find((t) => LIVE.includes(t.state));
  const lastFail = (d.tasks || []).find((t) => t.state === "failed");

  const start = async (body, confirmText) => {
    if (confirmText && !(await confirmAction(confirmText))) return;
    try { const out = await api("/api/lab/run", { method: "POST", body }); toast(out.queued ? "Queued" : "Started"); }
    catch (err) { toast(err.message, { kind: "bad" }); }
  };
  const sceneOf = (style) => (show ? pairs[style.id] : sc.id);
  const hasWorlds = Object.keys(d.worlds || {}).length > 0;
  const WORLDS = { id: "worlds", name: "Story worlds" };
  const tabs = h("div.lab-scenes", [...(hasWorlds ? [WORLDS] : []), ...(Object.keys(pairs).length ? [SHOW] : []), ...d.scenes].map((s) =>
    h("a.lab-scene" + (s.id === scene || (s === sc && scene !== "worlds") ? ".on" : ""), {
      href: `#/artlab?scene=${s.id}`, onclick: () => localStorage.setItem("af.lab.scene", s.id) },
      s === WORLDS ? "◆ Story worlds" : s === SHOW ? "★ Showcase" : `${s.id} · ${s.name}`)));
  if (scene === "worlds" && hasWorlds) return worldsView(root, d, live, lastFail, start, tabs);

  root.append(...[
    h("div.page-head",
      h("div", h("h1", "Art lab"),
        h("div.sub", `Spec v${d.version} · ${d.items.length} picture(s) · about $${d.spent_usd} spent. Nothing here is approved until you approve it.`)),
      h("div.actions",
        h("button.btn", { type: "button", onclick: () => exportJson(d) }, "Export decisions (JSON)"),
        show ? h("button.btn.primary", { type: "button", disabled: !!live, onclick: () => start({ showcase: true }, {
          title: "Paint each style in its own scene?", confirm: "Paint them",
          lines: [`${Object.keys(pairs).length} new pictures (one per style, each in its own scene), about $0.05 each.`,
            "Each is then reviewed by a vision model (subscription, no image cost).", "Earlier iterations are kept."] }) },
          "Paint each style in its own scene") :
        h("button.btn.primary", { type: "button", disabled: !!live, onclick: () => start({ scene: sc.id }, {
          title: `Paint scene ${sc.id} in every style?`, confirm: "Paint them",
          lines: [`${d.styles.length} new pictures (one per style), about $0.05 each, through your image provider.`,
            "Each is then reviewed by a vision model (subscription, no image cost).", "Earlier iterations are kept."] }) },
          `Paint scene ${sc.id} in every style`))),
    live ? h("div.card.lab-banner", h("span.spinner"), ` ${live.title} · ${live.step || "working"}…`) : null,
    !live && lastFail && lastFail.ended_at > (d.items.at(-1)?.created || 0)
      ? h("div.card.lab-banner.bad", `Stopped: ${lastFail.title} — ${lastFail.error?.message || "failed"}`) : null,
    tabs,
    h("p.lab-brief", h("b", show ? "Showcase: " : `Scene ${sc.id}: `), sc.brief),
    h("div.lab-grid", d.styles.map((st) => column(d, st, d.items.filter((i) => i.style === st.id && i.scene === sceneOf(st)).reverse(),
      d.scenes.find((x) => x.id === sceneOf(st)) || sc, start, !!live, show))),
  ].filter(Boolean));  // append() would print "null"
  return { topics: ["lab", "tasks"] };
}

function column(d, st, its, sc, start, busy, show) {
  return h("section.lab-col", { dataset: { liveKey: st.id } },
    h("div.lab-col-head", h("b", st.id), h("span", st.name)),
    show ? h("div.help", h("b", `Scene ${sc.id} · ${sc.name}: `), sc.brief) : null,
    h("div.help", st.test),
    st.study?.length ? h("div.lab-study", h("div.help", "The look we're aiming for: study frames, never sent to the image model"),
      h("div.lab-study-row", st.study.map((src) => h("img", { src: `/lab-media/${src}`, alt: "study frame", loading: "lazy",
        onclick: () => full({ id: "study frame", image: src }) })))) : null,
    st.references?.length ? h("div.help", `Matched to your approved picture(s): ${st.references.join(", ")}`) : null,
    its.length ? its.map((it, k) => card(it, k === 0, start, busy))
      : h("div.lab-empty", h("div", "Not painted yet"),
        h("button.btn.small", { type: "button", disabled: busy, onclick: () => start({ scene: sc.id, styles: [st.id] }, {
          title: `Paint scene ${sc.id} in ${st.id}?`, confirm: "Paint it", lines: ["One picture, about $0.05."] }) }, "Paint this style")));
}

function card(it, latest, start, busy) {
  const r = it.review, dec = it.decision || {};
  const comment = h("textarea", { rows: 2, placeholder: "Your notes for this picture" });
  comment.value = dec.comment || "";
  const verdict = async (body) => {
    try { await api("/api/lab/verdict", { method: "POST", body: { item: it.id, ...body } }); toast("Saved"); }
    catch (err) { toast(err.message, { kind: "bad" }); }
  };
  const img = it.image ? h("img.lab-img", { src: `/lab-media/${it.image}`, alt: it.id, loading: "lazy", onclick: () => full(it) }) : h("div.lab-img.lab-noimg", it.state);
  return h("article.card.lab-card" + (latest ? ".latest" : ".older") + (dec.verdict ? `.v-${dec.verdict}` : ""),
    h("div.lab-card-head", h("b", `Iteration ${it.iteration}`),
      r ? h("span.lab-score", { title: "Reviewer's weighted rubric score" }, `${r.total}/100`) : h("span.help", "not reviewed"),
      dec.verdict ? h("span", { class: `badge v-${dec.verdict}` }, VERDICT[dec.verdict]) : null),
    img,
    it.fix ? h("div.help", h("b", "Asked to change: "), it.fix) : null,
    it.references?.length ? h("div.help", `Painted with ${it.references.length} approved reference picture(s)`) : null,
    r ? h("details.lab-review", { open: latest },
      h("summary", `Review · ${r.defects.length} defect(s) · style ${r.style_fidelity}`),
      h("div.lab-scores", Object.entries(r.scores).map(([k, v]) => h("span", `${RUBRIC_LABEL[k] || k} ${v}`))),
      r.defects.length ? h("ul.lab-defects", r.defects.map((x) => h("li", h("b", x.check), ` · ${x.where}: ${x.problem}`))) : null,
      r.strengths ? h("p.help", h("b", "Works: "), r.strengths) : null,
      h("p", h("b", "Fix: "), r.fix.change), h("p.help", h("b", "Keep: "), r.fix.keep),
      h("p.help", `Reviewed by ${r.provider} ${r.model || ""}`)) : null,
    h("div.lab-verdict",
      Object.entries(VERDICT).map(([v, label]) => h("button.btn.small" + (dec.verdict === v ? ".primary" : ""), { type: "button",
        onclick: () => verdict({ verdict: dec.verdict === v ? "" : v }) }, label)),
      h("span.lab-stars", [1, 2, 3, 4, 5].map((n) => h("button.star" + ((dec.rating || 0) >= n ? ".on" : ""), { type: "button",
        "aria-label": `${n} of 5`, onclick: () => verdict({ rating: dec.rating === n ? 0 : n }) }, "★")))),
    h("div.lab-comment", comment, h("button.btn.small", { type: "button", onclick: () => verdict({ comment: comment.value }) }, "Save note")),
    h("div.actions",
      r && latest && it.scene !== "W" ? h("button.btn.small", { type: "button", disabled: busy, onclick: () => start(
        { scene: it.scene, styles: [it.style], fix: `${r.fix.change} Keep unchanged: ${r.fix.keep}` }, {
          title: `New iteration of ${it.style} with this fix?`, confirm: "Paint it",
          lines: ["One picture, about $0.05.", `Change: ${r.fix.change}`, `Keep: ${r.fix.keep}`] }) }, "New iteration with this fix") : null,
      h("button.btn.small", { type: "button", disabled: busy || !it.image, onclick: async () => {
        try { await api("/api/lab/review", { method: "POST", body: { item: it.id } }); toast("Reviewing"); } catch (err) { toast(err.message, { kind: "bad" }); } } }, "Review again")),
    h("details.lab-prompt", h("summary", `Prompt · ${it.provider || "?"} ${it.model || ""} · $${it.cost_usd ?? "?"} · spec v${it.spec_version}`),
      h("pre", it.prompt)));
}

function full(it) {
  const close = () => { shade.remove(); removeEventListener("keydown", esc); };
  const esc = (e) => { if (e.key === "Escape") close(); };
  const shade = h("div.lab-full", { role: "dialog", "aria-label": it.id, onclick: close },
    h("img", { src: `/lab-media/${it.image}`, alt: it.id }), h("div.lab-full-cap", `${it.id} · click or Esc to close`));
  document.body.append(shade); addEventListener("keydown", esc);
}

function exportJson(d) {
  const blob = new Blob([JSON.stringify({ exported: new Date().toISOString(), spec_version: d.version,
    items: d.items.map(({ prompt, ...rest }) => ({ ...rest, prompt })) }, null, 2)], { type: "application/json" });
  const a = h("a", { href: URL.createObjectURL(blob), download: `fablewood-art-lab-v${d.version}.json` });
  document.body.append(a); a.click(); a.remove();
}

// ---------------------------------------------------------------------- story worlds (phase 4)

function worldsView(root, d, live, lastFail, start, tabs) {
  const latest = (style, part) => d.items.filter((i) => i.scene === "W" && i.style === style && i.part === part)
    .sort((a, b) => b.iteration - a.iteration)[0];
  const lockStyle = async (style) => {
    if (!(await confirmAction({ title: `Lock ${style}?`, confirm: "Lock it", lines: [
      "Writes a versioned style lock from the pictures you approved (recipe, exclusions, references, model and settings).",
      "Only possible once you've approved every sheet and frame of this style's world."] }))) return;
    try { const out = await api("/api/lab/lock", { method: "POST", body: { style } }); toast(`Locked: ${out.path.split("/").pop()}`); }
    catch (err) { toast(err.message, { kind: "bad" }); }
  };
  root.append(...[
    h("div.page-head", h("div", h("h1", "Art lab · Story worlds"),
      h("div.sub", "Each style in its own four-frame story: character and place sheets first, then frame 1 on the place, frames 2–4 edited from frame 1."))),
    live ? h("div.card.lab-banner", h("span.spinner"), ` ${live.title} · ${live.step || "working"}…`) : null,
    !live && lastFail ? h("div.card.lab-banner.bad", `Last stop: ${lastFail.title} — ${lastFail.error?.message || "failed"}`) : null,
    tabs,
    d.locks?.length ? h("p.help", `Locked styles: ${d.locks.join(", ")}`) : null,
    ...Object.entries(d.worlds).map(([style, w]) => {
      const st = d.styles.find((s) => s.id === style) || { name: style };
      const sheets = [...w.characters, "env"].map((p) => latest(style, p)).filter(Boolean);
      const frames = w.frames.map((_, k) => latest(style, `f${k + 1}`));
      const sheetsDone = sheets.length === w.characters.length + 1;
      return h("section.card.lab-world", { dataset: { liveKey: `w-${style}` } },
        h("div.lab-world-head", h("div", h("b", `${style} · ${st.name}: “${w.title}”`), h("div.help", w.essence)),
          h("div.actions",
            h("button.btn.small", { type: "button", disabled: !!live, onclick: () => start({ world: style, step: "sheets" }, {
              title: `Paint ${style}'s sheets?`, confirm: "Paint them",
              lines: [`${w.characters.length} character sheet(s) and one environment plate, about $0.05 each.`, "Earlier versions are kept."] }) },
              sheets.length ? "Repaint sheets" : "Paint sheets"),
            h("button.btn.small", { type: "button", disabled: !!live || !sheetsDone, title: sheetsDone ? "" : "Paint the sheets first",
              onclick: () => start({ world: style, step: "frames" }, { title: `Paint ${style}'s four frames?`, confirm: "Paint them",
                lines: ["Frame 1 on the environment plate, frames 2–4 edited from frame 1, about $0.06 each."] }) },
              frames.some(Boolean) ? "Repaint frames" : "Paint frames"),
            h("button.btn.small.primary", { type: "button", onclick: () => lockStyle(style) }, "Lock this style"))),
        sheets.length ? h("div", h("div.lab-world-label", "Sheets"), h("div.lab-world-sheets", sheets.map((it) => card(it, true, start, !!live)))) : null,
        h("div.lab-world-label", "Story frames"),
        h("div.lab-world-frames", frames.map((it, k) => it ? card(it, true, start, !!live)
          : h("div.lab-empty", h("div", `Frame ${k + 1}`), h("div.help", w.frames[k])))),
        ...(() => {  // the lock's final test: one unrelated scene painted from the lock alone
          const tests = d.items.filter((i) => i.scene === "W" && i.style === style && String(i.part).startsWith("locktest"));
          return tests.length ? [h("div.lab-world-label", "Lock test (an unrelated scene, from the lock alone)"),
            h("div.lab-world-sheets", tests.map((it) => card(it, true, start, !!live)))] : [];
        })());
    }),
  ].filter(Boolean));
  return { topics: ["lab", "tasks"] };
}
