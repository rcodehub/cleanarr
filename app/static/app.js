const $ = (id) => document.getElementById(id);

/** h("p", {class: "x", onclick: f}, "text", node): text is always added as text, never as HTML. */
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...children.flat().filter((c) => c != null && c !== false));
  return el;
}

const button = (text, onclick, variant, extra = {}) =>
  h("ui-button", {}, h("button", { type: "button", "data-variant": variant, onclick, ...extra }, text));

function select(label, value, options, onchange) {
  return h("ui-select", { "default-value": value, onvaluechange: (e) => onchange(e.detail.value) },
    h("ui-select-trigger", {}, h("button", { type: "button", "aria-label": label }, h("ui-select-value"))),
    h("ui-select-content", {}, options.map(([v, text]) => h("ui-select-item", { value: v }, text))));
}

const checkbox = (label, checked, onchange, extra = {}) =>
  h("ui-checkbox", { "aria-label": label, "default-checked": checked, oncheckedchange: onchange, ...extra },
    h("ui-checkbox-indicator", { "aria-hidden": "true" }));

function size(bytes) {
  if (!bytes) return "0 GB";
  const units = ["bytes", "KB", "MB", "GB", "TB"];
  const i = Math.min(units.length - 1, Math.floor(Math.log2(bytes) / 10));
  return `${(bytes / 1024 ** i).toFixed(i > 2 ? 1 : 0)} ${units[i]}`;
}
const count = (n, word, many = `${word}s`) => `${n.toLocaleString()} ${n === 1 ? word : many}`;
const when = (t) => new Date(t * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
function minutes(ms) {
  if (!ms) return "?";
  const s = Math.round(ms / 1000);
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.round(s / 60)}m` : `${Math.floor(s / 3600)}h ${Math.round((s % 3600) / 60)}m`;
}

async function api(path, data) {
  let r;
  try {
    r = await fetch(path, data === undefined ? {} : {
      method: "POST", body: JSON.stringify(data), headers: { "Content-Type": "application/json", "X-DupeJanitor": "1" },
    });
  } catch {
    throw new Error("DupeJanitor isn't answering. Is the container running?");
  }
  const json = await r.json().catch(() => ({}));
  if (json.login) location.href = "/login";
  if (!r.ok) throw new Error(json.error || `Error ${r.status}`);
  return json;
}

// ---------------------------------------------------------------- notices
const notices = new Map();
function notice(id, text, kind = "", list = []) {
  notices.get(id)?.remove();
  notices.delete(id);
  if (!text) return;
  const box = h("div", { class: `notice ${kind}` }, text, list.length > 0 && h("ul", {}, list.map((x) => h("li", {}, x))));
  notices.set(id, box);
  $("notices").append(box);
}
const attempt = (action) => async (...args) => {
  try {
    notice("action");
    await action(...args);
  } catch (e) {
    notice("action", e.message, "bad");
    scrollTo({ top: 0 });
  }
};

// ---------------------------------------------------------------- the two lists
const PAGE = 40;
const TEXT = {
  duplicates: { none: "No duplicates found", start: "Find movies and episodes that Plex has more than one version of. Nothing is deleted until you choose files and confirm.", button: "Scan for duplicates" },
  samples: { none: "No samples found", start: "Find very short files, such as the sample clips that come with some downloads. Every movie and episode is checked, so this takes longer on a big library.", button: "Scan for samples" },
};

class List {
  constructor(kind) {
    this.kind = kind;
    this.root = $(kind);
    this.items = null;
    this.picked = new Map(); // item key -> Set of version ids
    this.view = { search: "", library: "all", show: "all", sort: "name" };
    this.shown = PAGE;
    this.body = h("div");
    this.bar = h("div", { class: "bar", hidden: true }, h("div"));
  }

  async load() {
    const data = await api(`/api/items?kind=${this.kind}`);
    Object.assign(this, { items: data.items, at: data.at });
    notice(`problems-${this.kind}`, data.problems.length ? "The scan finished, with problems:" : "", "", data.problems);
    const valid = new Map((data.items || []).map((i) => [i.key, new Set(i.versions.map((v) => v.id))]));
    for (const [key, ids] of this.picked) {
      const left = [...ids].filter((id) => valid.get(key)?.has(id));
      if (left.length) this.picked.set(key, new Set(left));
      else this.picked.delete(key);
    }
    this.render();
  }

  scan = attempt(async () => {
    notice("done");
    await api("/api/scan", { kind: this.kind });
    poll();
  });

  render() {
    if (!this.items) {
      this.root.replaceChildren(h("div", { class: "empty" }, h("p", {}, TEXT[this.kind].start), button(TEXT[this.kind].button, this.scan, "solid")));
      return;
    }
    const libraries = [...new Set(this.items.map((i) => i.library))].sort();
    const change = (key) => (value) => {
      this.view[key] = value;
      this.shown = PAGE;
      this.renderBody();
    };
    if (this.toolbarFor === libraries.join("\n")) return this.renderBody(); // an open menu or typed text stays as it is
    this.toolbarFor = libraries.join("\n");
    if (!libraries.includes(this.view.library)) this.view.library = "all";
    this.root.replaceChildren(
      h("div", { class: "toolbar" },
        button("Scan again", this.scan),
        h("ui-input", {}, h("input", { type: "search", placeholder: "Search titles and files", "aria-label": "Search titles and files", value: this.view.search, oninput: (e) => change("search")(e.target.value) })),
        select("Library", this.view.library, [["all", "All libraries"], ...libraries.map((l) => [l, l])], change("library")),
        select("Show", this.view.show, [["all", "Everything"], ["ready", "Ready to delete"], ["check", "Needs a look"], ["ignored", "Ignored"]], change("show")),
        select("Sort", this.view.sort, [["name", "By name"], ["space", "Most space first"]], change("sort")),
        h("ui-button", {}, h("button", { type: "button", onclick: () => { location.href = `/api/export.csv?kind=${this.kind}`; } }, "Export"))),
      this.body, this.bar);
    this.renderBody();
  }

  visible() {
    const { search, library, show, sort } = this.view;
    const words = search.toLowerCase().split(/\s+/).filter(Boolean);
    const found = this.items.filter((i) => {
      if (show === "ignored" ? !i.ignored : i.ignored) return false;
      if (show === "ready" && !i.suggest.length) return false;
      if (show === "check" && !i.notes.length) return false;
      if (library !== "all" && i.library !== library) return false;
      if (!words.length) return true;
      const text = [i.show, i.episode, i.title, i.year, ...i.versions.flatMap((v) => v.files)].join(" ").toLowerCase();
      return words.every((w) => text.includes(w));
    });
    return sort === "space" ? found.sort((a, b) => b.reclaim - a.reclaim) : found;
  }

  renderBody() {
    const found = this.visible();
    const ready = found.filter((i) => i.suggest.length && !i.ignored);
    const check = found.filter((i) => i.notes.length);
    const frees = ready.reduce((n, i) => n + i.reclaim, 0);
    const facts = [count(found.length, "title"), ready.length && `${ready.length.toLocaleString()} ready (${size(frees)})`,
      check.length && `${count(check.length, "needs", "need")} a look`, `scanned ${when(this.at)}`].filter(Boolean);
    const more = found.length - this.shown;
    this.body.replaceChildren(
      h("div", { class: "summary" }, h("span", { class: "muted" }, facts.join(" · ")),
        ready.length > 0 && button(`Select ${ready.length.toLocaleString()} suggested`, () => {
          ready.forEach((i) => this.picked.set(i.key, new Set(i.suggest)));
          this.renderBody();
        })),
      ...(found.length ? found.slice(0, this.shown).map((i) => this.card(i))
        : [h("div", { class: "empty" }, h("p", {}, this.items.length ? "Nothing matches these filters." : TEXT[this.kind].none + "."))]),
      ...(more > 0 ? [h("div", { class: "row" }, button(`Show ${Math.min(more, PAGE)} more of ${more.toLocaleString()}`, () => {
        this.shown += PAGE;
        this.renderBody();
      }))] : []));
    this.renderBar();
  }

  card(i) {
    const name = i.type === "episode" ? `${i.show} ${i.episode}` : `${i.title}${i.year ? ` (${i.year})` : ""}${i.edition ? `, ${i.edition}` : ""}`;
    const say = h("p", { class: "note", role: "status", hidden: true });
    const card = h("article", { class: `item${i.ignored ? " ignored" : ""}` },
      h("div", { class: "item-head" },
        i.thumb ? h("img", { class: "poster", src: `/api/thumb/${i.key}`, alt: "", loading: "lazy", onerror: (e) => e.target.removeAttribute("src") }) : h("div", { class: "poster" }),
        h("div", { class: "grow" }, h("h3", {}, name),
          h("div", { class: "muted small" }, [i.type === "episode" && i.title, i.library].filter(Boolean).join(" · "), " · ",
            h("a", { href: i.url, target: "_blank", rel: "noopener" }, "Open in Plex"))),
        i.reclaim > 0 && h("span", { class: "free muted" }, `${size(i.reclaim)} extra`),
        button(i.ignored ? "Stop ignoring" : "Ignore", attempt(async () => {
          await api("/api/ignore", { key: i.key, ignored: !i.ignored });
          i.ignored = !i.ignored;
          this.picked.delete(i.key);
          this.renderBody();
        }), null, { "aria-label": `${i.ignored ? "Stop ignoring" : "Ignore"} ${name}` })),
      i.notes.map((n) => h("p", { class: "note" }, n.text)), say,
      i.versions.map((v) => this.version(i, v, name, say)));
    return card;
  }

  version(i, v, name, say) {
    const audio = [v.audio_codec?.toUpperCase(), { 1: "mono", 2: "stereo", 6: "5.1", 7: "6.1", 8: "7.1" }[v.audio_channels]].filter(Boolean).join(" ");
    const quality = [v.resolution, v.hdr, v.video_codec?.toUpperCase()].filter(Boolean).join(" · ") || "Not analyzed yet";
    const box = i.ignored ? h("span") : checkbox(`Delete ${quality} version of ${name}`, this.picked.get(i.key)?.has(v.id), (e) => {
      const ids = this.picked.get(i.key) || new Set();
      const on = e.detail.value ?? e.detail.checked;
      if (on && this.kind === "duplicates" && ids.size + 1 >= i.versions.length) {
        e.preventDefault();
        say.textContent = "One version has to stay. Clear another one first.";
        say.hidden = false;
        return;
      }
      say.hidden = true;
      if (on) ids.add(v.id);
      else ids.delete(v.id);
      if (ids.size) this.picked.set(i.key, ids);
      else this.picked.delete(i.key);
      this.renderBar();
    });
    const tag = v.available === false ? h("span", { class: "tag off" }, "Missing") : v.id === i.keep ? h("span", { class: "tag" }, i.notes.length ? "Best" : "Keep") : h("span", { class: "tagless" });
    return h("label", { class: "version" }, box, tag,
      h("span", { class: "quality" }, quality),
      h("span", {}, audio, h("span", { class: "muted small" }, v.audio_langs.length ? ` ${v.audio_langs.join(", ")}` : "",
        v.sub_langs.length ? ` · subs: ${v.sub_langs.join(", ")}` : "")),
      h("span", { class: "num" }, size(v.size), v.bitrate && h("span", { class: "muted small" }, ` ${(v.bitrate / 1000).toFixed(1)} Mbps`)),
      h("span", { class: "num muted" }, minutes(v.duration)),
      v.files.map((f) => h("span", { class: "path" }, f)));
  }

  chosen() {
    const out = [];
    for (const i of this.items || []) for (const v of i.versions) if (this.picked.get(i.key)?.has(v.id)) out.push([i, v]);
    return out;
  }

  renderBar() {
    const chosen = this.chosen();
    this.bar.hidden = !chosen.length;
    this.bar.firstChild.replaceChildren(
      h("strong", { class: "grow" }, `${count(chosen.length, "version")} selected · ${size(chosen.reduce((n, [, v]) => n + (v.size || 0), 0))}`),
      button("Clear", () => { this.picked.clear(); this.renderBody(); }),
      button(status.dry_run ? "Try delete…" : "Delete…", () => this.confirm(), "destructive", { disabled: status.job.running }));
  }

  confirm() {
    const chosen = this.chosen();
    const files = chosen.flatMap(([, v]) => v.files);
    const risky = new Set(chosen.filter(([i]) => i.notes.length).map(([i]) => i.key)).size;
    $("confirm-title").textContent = `Delete ${count(files.length, "file")}?`;
    $("confirm-text").textContent = (status.dry_run
      ? "Dry run is on, so this only writes to the log and nothing is really deleted."
      : "Plex deletes these files from your disk. This can't be undone here.")
      + (risky ? ` ${count(risky, "title")} ${risky === 1 ? "has" : "have"} a warning you should read first.` : "");
    $("confirm-files").replaceChildren(...files.map((f) => h("li", {}, f)));
    $("confirm-yes").textContent = status.dry_run ? "Run without deleting" : `Delete ${count(files.length, "file")}`;
    confirmed = attempt(async () => {
      notice("done");
      await api("/api/delete", { kind: this.kind, items: [...this.picked].map(([key, ids]) => ({ key, ids: [...ids] })) });
      this.picked.clear();
      this.renderBody();
      scrollTo({ top: 0 }); // the progress and the result are up there
      poll();
    });
    $("confirm").api.open();
  }
}
let confirmed = null;
document.querySelector('#confirm ui-alert-dialog-close[value="confirm"] button').addEventListener("click", () => confirmed?.());

// ---------------------------------------------------------------- history
async function loadHistory() {
  const { items } = await api("/api/history");
  $("history").replaceChildren(items.length
    ? h("div", { class: "table" }, h("table", {},
      h("thead", {}, h("tr", {}, ["When", "Title", "File", "Size", "Result"].map((x) => h("th", { scope: "col" }, x)))),
      h("tbody", {}, items.map((x) => h("tr", {}, h("td", { class: "nowrap" }, when(x.time)), h("td", {}, x.title),
        h("td", { class: "path" }, x.files.join("\n")), h("td", { class: "nowrap" }, size(x.size)),
        h("td", {}, { deleted: "Deleted", "dry run": "Dry run", failed: "Failed" }[x.result], x.error && h("div", { class: "muted small" }, x.error)))))))
    : h("div", { class: "empty" }, h("p", {}, "Nothing has been deleted yet. Every deletion is listed here.")));
}

// ---------------------------------------------------------------- settings
const RULES = [["resolution", "Highest resolution"], ["hdr", "Dolby Vision or HDR"], ["codec", "Newest video format (AV1, HEVC)"],
  ["bitrate", "Highest bitrate"], ["channels", "Most audio channels"], ["largest", "Largest file"], ["smallest", "Smallest file"]];

async function loadSettings() {
  const { settings } = await api("/api/settings");
  const libraries = server?.libraries || [];
  const chosen = new Set(libraries.filter((l) => !settings.libraries.length || settings.libraries.some((n) => n.toLowerCase() === l.name.toLowerCase())).map((l) => l.name));
  const order = [0, 1, 2, 3].map((n) => settings.keep_order[n] || "none");
  const said = h("p", { role: "status", class: "muted" });
  const folders = h("textarea", { rows: 3, "aria-label": "Folders to leave alone", placeholder: "/media/movies-4k" });
  folders.value = settings.skip_folders.join("\n");
  const sample = h("ui-number-input", { "default-value": settings.sample_minutes, min: 1, max: 30 },
    h("ui-number-input-group", {}, h("ui-number-input-control", {}, h("input", { "aria-label": "Sample length in minutes", size: 4 }))));
  const save = async () => {
    try {
      await api("/api/settings", {
        // every library ticked is stored as "all", so libraries added later are included
        ...(libraries.length ? { libraries: chosen.size === libraries.length ? [] : [...chosen] } : {}),
        keep_order: order.filter((r) => r !== "none"), skip_folders: folders.value.split("\n"), sample_minutes: sample.value,
      });
      said.textContent = "Saved. Changes to libraries apply to the next scan.";
      await Promise.all([lists.duplicates.load(), lists.samples.load(), loadServer()]);
    } catch (e) {
      said.textContent = `Not saved: ${e.message}`;
    }
  };
  $("settings").replaceChildren(h("div", { class: "settings" },
    h("section", {}, h("h2", {}, "Libraries to scan"),
      libraries.length ? libraries.map((l) => h("label", {}, checkbox(l.name, chosen.has(l.name), (e) => {
        if (e.detail.value ?? e.detail.checked) chosen.add(l.name);
        else if (chosen.size === 1) { e.preventDefault(); said.textContent = "At least one library has to be scanned."; }
        else chosen.delete(l.name);
      }), l.name, h("span", { class: "muted small" }, l.type === "show" ? "TV" : "Movies"))) : h("p", { class: "muted" }, "Connect to Plex to see its libraries.")),
    h("section", {}, h("h2", {}, "Which version to keep"),
      h("p", { class: "muted" }, "The first rule decides. The next ones only break ties."),
      order.map((value, n) => h("div", { class: "rule" }, h("span", {}, ["First", "Second", "Third", "Fourth"][n]),
        select(`${["First", "Second", "Third", "Fourth"][n]} rule`, value, n ? [["none", "Nothing"], ...RULES] : RULES, (v) => { order[n] = v; })))),
    h("section", {}, h("h2", {}, "Folders to leave alone"),
      h("p", { class: "muted" }, "Versions in these folders are never listed or deleted. Use the paths as Plex shows them, one per line."),
      h("ui-textarea", {}, folders)),
    h("section", {}, h("h2", {}, "Samples"), h("p", { class: "muted" }, "Files shorter than this many minutes count as samples."), sample),
    h("section", {}, button("Save settings", save, "solid"), said)));
}

// ---------------------------------------------------------------- server, status and jobs
let server = null;
let status = { job: { running: false, id: 0 }, dry_run: false };
let seen = null; // id of the last finished job already shown

async function loadServer() {
  server = await api("/api/plex");
  notice("plex", server.ok ? "" : server.error, "bad");
  notice("missing", server.missing?.length ? `Plex has no movie or TV library called ${server.missing.map((n) => `“${n}”`).join(", ")}. Choose the libraries in Settings.` : "");
  notice("deletion", server.ok && !server.delete_allowed ? "Plex doesn't allow deleting files. To delete from here, turn on Settings > Library > “Allow media deletion” in Plex." : "");
  $("server").hidden = !server.ok;
  if (server.ok) Object.assign($("server"), { textContent: server.name, href: server.url });
}

let timer;
async function poll() {
  clearTimeout(timer);
  let next = 15000;
  try {
    status = await api("/api/status");
    notice("offline");
    const job = status.job;
    const saved = Object.values(status.saved).reduce((a, b) => a + b, 0);
    $("saved").textContent = saved ? `${size(saved)} freed so far` : "";
    $("signout").hidden = !status.auth;
    $("build").textContent = `Build ${status.build.number}`;
    notice("dry", status.dry_run ? "Dry run is on: you can try everything, but nothing is really deleted. Set DRY_RUN to 0 on the container to delete for real." : "", "good");
    $("job").hidden = !job.running;
    if (job.running) {
      next = 1000;
      seen ??= 0;
      const scan = job.type === "scan";
      $("job-title").textContent = job.text;
      $("job-text").textContent = scan ? `${count(job.done, "title")} found` : `${job.done} of ${job.total}`;
      if (scan) $("job-bar").removeAttribute("value");
      else $("job-bar").setAttribute("value", job.total ? Math.round((job.done / job.total) * 100) : 0);
    } else if (job.id && seen !== job.id) {
      const first = seen === null; // the page was just opened: an old result is no news
      seen = job.id;
      if (!first) await finished(job);
    }
    seen ??= job.id;
    Object.values(lists).forEach((l) => l.items && l.renderBar());
  } catch (e) {
    notice("offline", e.message, "bad");
    next = 5000;
  }
  clearTimeout(timer);
  timer = setTimeout(poll, next);
}

async function finished(job) {
  if (job.error) notice("done", job.error, "bad");
  else if (job.type === "delete") {
    const text = `${job.dry_run ? "Dry run: would have deleted" : "Deleted"} ${count(job.deleted, "version")}, ${size(job.freed)}.${job.stopped ? " Stopped before the end." : ""}`;
    notice("done", job.errors.length ? `${text} ${count(job.errors.length, "problem")}:` : text, job.errors.length ? "" : "good", job.errors);
  } else if (job.stopped) notice("done", "The scan was stopped. The previous results are still shown.");
  await Promise.all([lists.duplicates.load(), lists.samples.load(), loadHistory()]);
}

$("job-stop").addEventListener("click", attempt(() => api("/api/stop", {})));
$("signout").addEventListener("click", attempt(async () => { await api("/api/logout", {}); location.href = "/login"; }));

const lists = { duplicates: new List("duplicates"), samples: new List("samples") };
await Promise.allSettled([poll(), lists.duplicates.load(), lists.samples.load(), loadHistory(), loadServer()]);
await loadSettings().catch((e) => notice("action", e.message, "bad"));
