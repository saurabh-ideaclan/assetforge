// Home: the picture book in progress first (its one next action), the other books, visual novels second, game assets
// quiet; approvals, activity and money on the side. The full studio numbers stay on #/overview.
import { api, h, fmt, tz } from "/static/lib.js";

const STEP_OF = { concept: "idea", cast: "characters", plan: "plan", pages: "words", briefs: "pictures", art: "pictures",
  taps: "taps", spots: "taps", assembled: "read" };
const NEXT_TEXT = { concept: "Write the idea", cast: "Make the characters", plan: "Plan the pages", pages: "Write the words",
  briefs: "Write illustration notes", art: "Paint the pictures", taps: "Add story taps", spots: "Place tap spots", assembled: "Put the reader together" };

export async function home(root) {
  const [books, stories, ov] = await Promise.all([
    api("/api/books").catch(() => ({ books: [] })),
    api("/api/stories").catch(() => ({ stories: [] })),
    api("/api/overview?tz=" + encodeURIComponent(tz)).catch(() => null)]);
  const list = books.books || [];
  const current = list.find((b) => b.progress.next) || list[0];
  root.append(h("div.home",
    h("div.home-main",
      h("div.page-head", h("h1", "Home"), h("a.btn", { href: "#/book" }, "All picture books")),
      current ? hero(current) : h("div.card.empty", "No picture books yet. ", h("a", { href: "#/book" }, "Start one")),
      list.length > 1 ? [h("div.home-sec", h("h2", "Picture books"), h("a.help", { href: "#/book" }, `See all ${list.length} ›`)),
        h("div.home-shelf", list.filter((b) => b !== current).slice(0, 6).map(shelfCard))] : null,
      h("div.home-sec", h("h2", "Visual novels"), h("a.help", { href: "#/story" }, "All visual novels ›")),
      (stories.stories || []).slice(0, 2).map(novelRow),
      (stories.stories || []).length ? null : h("p.help", "No visual novels yet."),
      h("p.help.home-quiet", h("a", { href: "#/games" }, "Game assets ›"), " Project art profiles, one-off images and sounds, and the library.")),
    ov ? side(ov) : null));
  return { topics: ["books", "tasks", "library", "jobs"] };
}

function hero(b) {
  const next = b.progress.next;
  const step = next ? STEP_OF[next] : "read";
  const done = b.progress.stages.filter((s) => s.done).length;
  return h("div.card.home-hero",
    h("div.home-hero-text",
      h("div.row", h("span.help", "Continue your picture book"), h("span", { class: `badge ${next ? "" : "approved"}` }, next ? `${done} of ${b.progress.stages.length} steps done` : "Ready to read")),
      h("h2", b.title),
      h("div.help", `${b.style} · ages ${b.age.replace("-", "–")} · ${b.written_pages || b.pages} pages${b.imported ? " · imported" : b.new_art ? " · imported words, new art" : ""}`),
      h("div.actions",
        h("a.btn.primary", { href: `#/book/${b.id}/${step}` }, next ? `Next: ${NEXT_TEXT[next] || next}` : "Open the book"),
        h("a.btn", { href: `#/book/${b.id}/narration` }, "Narration"),
        h("a.btn", { href: `#/book/${b.id}/read` }, "▶ Read it"))),
    b.cover ? h("img.home-hero-art", { src: b.cover, alt: "" }) : null);
}

function shelfCard(b) {
  const done = b.progress.stages.filter((s) => s.done).length;
  const total = b.progress.stages.length;
  return h("a.card.home-book", { href: `#/book/${b.id}`, dataset: { liveKey: b.id } },
    b.cover ? h("img", { src: b.cover, alt: "", loading: "lazy" }) : h("div.pb-noart", "No art yet"),
    h("b", b.title),
    h("div.help", `${b.style} · ages ${b.age.replace("-", "–")} · ${b.written_pages || b.pages} pages`),
    h("div.pb-bar", h("i", { style: `width:${Math.round((done / total) * 100)}%` })),
    h("div.help", b.progress.next ? `Next: ${NEXT_TEXT[b.progress.next] || b.progress.next}` : "Ready to read"));
}

function novelRow(s) {
  return h("div.card.home-novel",
    s.cover ? h("img", { src: s.cover, alt: "" }) : null,
    h("div", h("div.row", h("b", s.title), s.playable ? h("span.badge.approved", "Ready to play") : null),
      h("div.help.clamp2", s.logline),
      h("div.actions", h("a.btn.small", { href: `#/story/${s.id}` }, "Open"),
        s.playable ? h("a.btn.small", { href: `#/story/${s.id}/play` }, "▶ Play") : null)));
}

function side(d) {
  const candidates = d.by_status.candidate || 0;
  const failed = d.jobs.by_status.failed || 0;
  const month = d.budget.monthly;
  return h("aside.home-side",
    h("div.card", h("div.row", h("b", "Approvals"), h("a.help", { href: "#/assets?status=candidate" }, "Open ›")),
      h("p", candidates ? `${fmt.int(candidates)} library items to review` : "Nothing waiting"),
      h("p.help", "Book words, pictures and voice are approved inside each book.")),
    h("div.card", h("div.row", h("b", "Activity"), h("a.help", { href: "#/jobs" }, "Open ›")),
      h("p", `${d.jobs.pending.running} running · ${d.jobs.pending.queued} queued`),
      failed ? h("p.help", `${failed} failed overall`) : null),
    h("div.card", h("div.row", h("b", "Money"), h("a.help", { href: "#/usage" }, "Open ›")),
      h("p.home-money", fmt.money(month.spent_usd)),
      h("p.help", month.limit_usd ? `this month, of ${fmt.money(month.limit_usd)}` : "this month · no monthly budget set"),
      h("p.help", `${fmt.money(d.spend.totals.cost_usd)} in the last 30 days`)),
    h("a.help", { href: "#/overview" }, "Studio numbers ›"));
}

/** Game assets: quiet for now. Everything a game needs, in one place. */
export async function games(root) {
  const tile = (href, title, note) => h("a.card.home-tool", { href }, h("b", title), h("div.help", note));
  root.append(h("div.page-head", h("div", h("h1", "Game assets"), h("div.sub", "Images, sounds and music for games, not tied to a story."))),
    h("div.home-tools",
      tile("#/art", "Project art profiles", "Each game's style rules, used by every tool."),
      tile("#/generate", "Generate image", "One-off images, set to a project's style."),
      tile("#/generate?tab=sound", "Sound effects", "One-off sounds."),
      tile("#/audio", "Music & ambience", "Loops and beds."),
      tile("#/assets", "Library", "Everything made, ready to reuse.")));
  return {};
}

/** Voice & narration on its own: the locked cast. Each book picks its voice in its Narration step. */
export async function voices(root) {
  const d = await api("/api/voices");
  const locked = new Set(d.cast.map((v) => v.voice));
  const samples = new Set(d.samples || []);
  const clip = (name) => samples.has(name) ? h("audio.home-clip", { controls: true, preload: "none", src: `/api/voices/sample/${name}`, "aria-label": `${name} sample` }) : null;
  root.append(h("div.page-head", h("div", h("h1", "Voice & narration"),
    h("div.sub", `Google ${d.model}. Books only use locked voices; each book picks one in its Narration step.`))));
  root.append(d.cast.length
    ? h("div.home-tools", d.cast.map((v) => h("div.card.home-tool",
      h("div.row", h("b", v.voice), h("span.badge", v.role), h("span.help", v.descriptor)),
      h("div.help", v.fits.join(", ")), v.base_style ? h("div.help", `Delivery: ${v.base_style}`) : null, clip(v.voice))))
    : h("div.card", h("p", "No voice cast is locked yet."), h("p.help", "Run `assetforge tts cast --file voice_locks.yaml` once.")));
  if (d.cast_file) root.append(h("p.help", `Locked in ${d.cast_file}`));
  if (d.cast.length && !samples.size) root.append(h("p.help", "No audition clips yet: add `samples: <folder>` to the cast file to hear each voice here."));
  root.append(h("details.card", h("summary", h("b", `All ${Object.keys(d.voices).length} voices`), h("span.help", " · the same page in every voice, to compare")),
    h("div.home-allvoices", Object.entries(d.voices).map(([name, kind]) =>
      h("div", { class: `home-voice ${locked.has(name) ? "on" : ""}` }, h("div.row", h("b", name), h("span.help", kind), locked.has(name) ? h("span.badge.approved", "locked") : null), clip(name))))));
  root.append(h("p.help", "To hear a voice read one of your own books, open the book's Narration step and use Audition."));
  return {};
}
