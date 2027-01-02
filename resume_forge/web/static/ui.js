// Small helpers: the theme without a reload, copying a command or message, counting skills and following progress.
// Every page also works without this script; the copy button then stays hidden.
"use strict";
const root = document.documentElement;

const themes = document.querySelector(".themes");       // not on the last page, after Quit
themes?.addEventListener("submit", async event => {
  const picked = event.submitter;
  if (!picked) return;
  event.preventDefault();
  const form = new FormData(themes, picked);
  root.classList.add("changing-theme");         // only the colors themselves move, all in step
  root.dataset.theme = picked.value;
  document.querySelector('meta[name="color-scheme"]').content = picked.value === "system" ? "light dark" : picked.value;
  for (const b of themes.querySelectorAll("button")) b.setAttribute("aria-pressed", String(b === picked));
  setTimeout(() => root.classList.remove("changing-theme"), 300);
  try {                                         // the server keeps the choice, in a cookie
    await fetch(themes.action, {method: "POST", body: form, redirect: "manual"});
  } catch { /* the server was stopped: the choice holds until the page is closed */ }
});

// The header's small menu closes with Escape, and with a click elsewhere, and when the focus moves out of it.
const more = document.querySelector(".more");
if (more) {
  addEventListener("keydown", event => {
    if (event.key !== "Escape" || !more.open || document.querySelector("dialog[open]")) return;
    if (more.contains(document.activeElement)) more.querySelector("summary").focus();
    more.open = false;
  });
  addEventListener("pointerdown", event => { if (!more.contains(event.target)) more.open = false; });
  more.addEventListener("focusout", event => { if (event.relatedTarget && !more.contains(event.relatedTarget)) more.open = false; });
}

for (const box of document.querySelectorAll(".command, .copying")) {
  const code = box.querySelector("[data-copy], code, .copy-text, .copy-block"), button = box.querySelector(".copy"), said = box.querySelector("[role=status]");
  if (!button) continue;                        // a message too long to send
  let timer;
  button.hidden = false;
  button.addEventListener("click", async () => {
    clearTimeout(timer);
    try {
      await navigator.clipboard.writeText(code.value ?? code.textContent);
      button.classList.add("done");
      said.textContent = "Copied";
    } catch {                                   // not allowed: select it, so Ctrl+C works
      const shut = code.closest("details");
      if (shut) shut.open = true;
      if (code.select) code.select(); else getSelection().selectAllChildren(code);
      said.textContent = "Selected. Press Ctrl+C to copy.";
    }
    timer = setTimeout(() => { button.classList.remove("done"); said.textContent = ""; }, 1800);
  });
}

// An answer for an application form: its characters or words, counted as you type like answers.py does.
for (const part of document.querySelectorAll("[data-counted]")) {
  const [unit, most, answer, count] = ["unit", "most", "answer", "count"].map(x => part.querySelector(`[data-${x}]`));
  const show = () => {
    const name = unit.value || "characters", limit = unit.value && /^[\d,]+$/.test(most.value.trim()) ? Number(most.value.replaceAll(",", "")) : 0;
    const used = name === "words" ? answer.value.split(/\s+/).filter(Boolean).length : answer.value.length, over = limit ? Math.max(0, used - limit) : 0;
    count.textContent = `${used}${limit ? ` / ${limit}` : ""} ${name}` + (over ? `, cut ${over} ${over === 1 ? name.slice(0, -1) : name}` : "");
    count.className = `count${over ? " fail" : limit && used * 10 >= limit * 9 ? " warn" : ""}`;
  };
  part.addEventListener("input", show);
  part.addEventListener("change", show);
  addEventListener("pageshow", show);               // Back may bring other text into the boxes
}

const calm = matchMedia("(prefers-reduced-motion: reduce)");

// A pressed button shows a turning ring (style.css) and, if it takes a moment, what it is doing.
const waits = new Map();
const busy = (button, on) => {
  if (!button) return;
  const held = waits.get(button);
  clearTimeout(held?.timer);
  if (held?.words) { button.replaceChildren(...held.words); button.style.minWidth = ""; }
  waits.delete(button);
  if (!on) return button.removeAttribute("aria-busy");
  button.setAttribute("aria-busy", "true");
  if (!button.dataset.doing) return;
  const mine = {};
  mine.timer = setTimeout(() => {
    mine.words = [...button.childNodes];
    button.style.minWidth = `${button.offsetWidth}px`;
    button.replaceChildren(button.dataset.doing);
  }, 180);
  waits.set(button, mine);
};

// A form that starts work is sent once, however often its button is pressed.
const once = form => {
  form.addEventListener("submit", event => {
    if (form.dataset.sent) return event.preventDefault();
    form.dataset.sent = "yes";
    busy(event.submitter, true);
  });
  addEventListener("pageshow", () => {
    delete form.dataset.sent;
    form.querySelectorAll("button[aria-busy]").forEach(b => busy(b, false));
  });
};
document.querySelectorAll("form[data-once]").forEach(once);

// Bring your own cover letter: the request below the boxes follows them. The server writes the same text when it is copied.
for (const form of document.querySelectorAll("form.request")) {
  const line = name => form.elements[name].value.split(/\s+/).filter(Boolean).join(" ");
  const tick = form.elements.find_one, box = form.elements.why_company;
  const show = () => {
    box.readOnly = tick.checked;                            // greyed out: what was typed stays for when the tick is taken out
    const now = {why_company: tick.checked ? tick.dataset.text : line("why_company"), why_role: line("why_role"),
      recipient: [line("to_name"), line("to_title")].filter(Boolean).join(", "),
      questions: form.elements.with_questions?.checked ? form.elements.with_questions.dataset.text : ""};
    for (const part of form.querySelectorAll("[data-box]")) part.textContent = now[part.dataset.box];
  };
  form.addEventListener("input", show);
  addEventListener("pageshow", show);                       // Back may bring other text into the boxes
}

// Copy for AI chat: the server makes and saves the text, and it is copied in the same step.
for (const button of document.querySelectorAll("button[data-copies]")) {
  const form = button.form, done = document.getElementById("copied");
  button.addEventListener("click", async event => {
    if (!navigator.clipboard) return;                       // its page has the text, and a way to copy it
    event.preventDefault();
    if (button.hasAttribute("aria-busy")) return;
    busy(button, true);
    try {
      const r = await fetch(button.getAttribute("formaction") || form.getAttribute("action"), {method: "POST", body: new FormData(form, button)});
      const text = new DOMParser().parseFromString(await r.text(), "text/html").querySelector(".copy-block");
      if (!r.ok) return form.requestSubmit(button);         // the server's page says what is wrong
      form.dispatchEvent(new Event("copied"));              // saved as well
      if (!text) return location.assign(r.url);
      try { await navigator.clipboard.writeText(text.textContent); } catch { return location.assign(r.url); }
      if (!done.querySelector("a[data-own]")) done.querySelector("a").href = r.url;
      done.hidden = false;
      done.querySelector("a").focus();
    } catch { form.requestSubmit(button); } finally { busy(button, false); }
  });
}

// Two PDFs on one page: one is shown at a time. Without this script they stand one below the other.
const which = document.querySelector(".which");
if (which) {
  const show = file => {
    for (const x of document.querySelectorAll("[data-file]")) x.hidden = x.dataset.file !== file;
    for (const x of which.children) x.setAttribute("aria-pressed", x.dataset.shows === file);
  };
  which.addEventListener("click", event => { const button = event.target.closest("button"); if (button) show(button.dataset.shows); });
  which.hidden = false;
  show(which.firstElementChild.dataset.shows);
}

// A question that has a page of its own is shown as a dialog here.
for (const link of document.querySelectorAll("a[data-dialog]")) {
  link.addEventListener("click", async event => {
    if (event.ctrlKey || event.shiftKey || event.metaKey) return;
    event.preventDefault();
    try {
      const r = await fetch(link.href);
      const ask = new DOMParser().parseFromString(await r.text(), "text/html").getElementById("ask");
      if (!r.ok || !ask) throw new Error();
      const dialog = document.createElement("dialog");
      dialog.setAttribute("aria-labelledby", "ask-title");
      dialog.append(document.adoptNode(ask));
      dialog.querySelectorAll("form[data-once]").forEach(once);
      dialog.querySelector("[data-close]").addEventListener("click", e => { e.preventDefault(); dialog.close(); });
      dialog.addEventListener("close", () => { dialog.remove(); link.focus(); });
      document.querySelector(".content").append(dialog);
      dialog.showModal();
      if (dialog.scrollHeight > dialog.clientHeight) {      // too tall for the window: start at its title, not at the buttons
        const title = dialog.querySelector("#ask-title");
        title.tabIndex = -1;
        title.focus({preventScroll: true});
        dialog.scrollTop = 0;
      }
    } catch { location.assign(link.href); }
  });
}

// The bar that stays at the bottom: nothing is brought into view under it.
const bar = document.querySelector(".total");
if (bar) new ResizeObserver(() => root.style.setProperty("--bar", `${bar.offsetHeight}px`)).observe(bar);

// Tab brings a whole box into view. By itself the browser stops at the line with the cursor.
let tabbed = false;
addEventListener("keydown", event => { tabbed = event.key === "Tab"; }, true);
addEventListener("pointerdown", () => { tabbed = false; }, true);
addEventListener("focusin", event => { if (tabbed) event.target.scrollIntoView({block: "nearest"}); });

// The question before a skill without proof is added. Without this script it stands on the page.
const first = document.getElementById("ask-first");
if (first) {
  const leave = () => history.replaceState(null, "", location.pathname + "#missing");
  first.removeAttribute("open");
  first.showModal();
  first.addEventListener("close", leave);
  first.querySelector("[data-close]").addEventListener("click", event => { event.preventDefault(); first.close(); });
}

// Skills: the server counts the lines after each change, one request at a time.
const skills = document.querySelector("form[data-count]");
if (skills) {
  const total = document.getElementById("total");
  let counting = false, again = false;
  const count = async () => {
    if (counting) { again = true; return; }
    counting = true;
    do {
      again = false;
      try {
        const r = await fetch(skills.dataset.count, {method: "POST", body: new FormData(skills)});
        if (r.ok) total.textContent = (await r.json()).summary;
      } catch { total.textContent = "resume-forge is not answering. Is it still running?"; }
    } while (again);
    counting = false;
  };
  skills.addEventListener("change", count);
}

// The scene leans toward the mouse, a little.
const room = document.querySelector(".room");
if (room) addEventListener("pointermove", event => {
  if (calm.matches || event.pointerType !== "mouse") return;
  room.style.setProperty("--ry", `${(event.clientX / innerWidth - .5) * 18}deg`);
  room.style.setProperty("--rx", `${10 - (event.clientY / innerHeight - .5) * 12}deg`);
});

// History: the resume beside the list is the one of the row that is pointed at, or reached with the keyboard.
const shown = document.querySelector(".beside-list"), kept = new Map();
let asked = 0;
const show = async row => {
  const id = row.dataset.sheet, turn = ++asked;
  if (id === shown.dataset.shown || !shown.offsetWidth) return;
  await new Promise(done => setTimeout(done, 120));          // not for a pointer that only passes by
  if (turn !== asked) return;
  try {
    if (!kept.has(id)) {
      const answer = await fetch(`/runs/${id}/beside`);
      if (!answer.ok) return;
      kept.set(id, await answer.text());
    }
    const next = new DOMParser().parseFromString(kept.get(id), "text/html").body, picture = next.querySelector("img");
    picture.loading = "eager";
    await picture.decode().catch(() => {});
    if (turn !== asked) return;
    const old = shown.querySelector(".object:not(.leaving)");
    shown.dataset.shown = id;
    shown.replaceChildren(...next.childNodes);
    if (!calm.matches) {
      old.classList.add("leaving");
      old.setAttribute("aria-hidden", "true");
      shown.querySelector(".stage").append(old);
      old.addEventListener("animationend", event => event.target === old && old.remove());
    }
    document.querySelector(".runs .on")?.classList.remove("on");
    row.classList.add("on");
  } catch { /* the one that is shown stays */ }
};
if (shown) {
  document.querySelector(`[data-sheet="${shown.dataset.shown}"]`)?.classList.add("on");
  for (const kind of ["pointerover", "focusin"]) document.querySelector(".runs").addEventListener(kind, event => {
    const row = event.target.closest("tr");
    if (row?.dataset.sheet) show(row); else asked++;
  });
}

// Narrow windows: the menu is one line to swipe, and starts at the current page.
const links = document.querySelector(".links"), current = links?.querySelector("[aria-current]");
if (current && links.scrollWidth > links.clientWidth) links.scrollLeft = current.offsetLeft - links.offsetLeft - (links.clientWidth - current.offsetWidth) / 2;

// Scores count up once, to the exact text the server sent.
if (!calm.matches && !document.hidden) for (const box of document.querySelectorAll(".figure:not(.word)")) {
  const node = box.firstChild, text = node.data, end = parseFloat(text);
  if (!(end > 0)) continue;
  const places = (text.trim().split(".")[1] || "").length, start = performance.now(), last = () => { node.data = text; };
  const step = time => {
    const part = Math.min(1, Math.max(0, time - start) / 700);
    if (part === 1) return last();
    node.data = `${(end * (1 - (1 - part) ** 3)).toFixed(places)} `;
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
  setTimeout(last, 1000);                                   // a tab in the background draws no frames
}

// Progress: ask how far the work is, and move on when it ends.
const work = document.querySelector("[data-status]");
if (work) {
  const rows = [...work.querySelectorAll(".stages > li")], log = work.querySelector(".log");
  const scene = work.querySelector(".scene"), now = work.querySelector(".now");
  const said = work.querySelector("[role=status]"), seconds = document.getElementById("seconds");
  const look = async () => {
    try {
      const r = await fetch(work.dataset.status);
      if (!r.ok) return location.reload();      // restarted: the page says so
      const s = await r.json();
      if (s.state === "ready") return location.replace(s.next);
      if (s.state === "failed" || s.state === "asking") return location.reload();
      seconds.textContent = s.seconds;
      s.stages.forEach((x, i) => {
        if (rows[i].className === x.status) return;
        rows[i].className = x.status;
        rows[i].querySelector(".state").textContent = x.status[0].toUpperCase() + x.status.slice(1);
        rows[i].querySelector("small").textContent = x.note;
        if (x.status !== "working") return;
        said.textContent = x.label;
        scene.className = `scene ${x.look}`;
        now.querySelector("small")?.replaceChildren(`Step ${i + 1} of ${rows.length}`);
      });
      const text = s.messages.join("\n");
      if (log.textContent !== text) {
        const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 8;
        log.textContent = text;
        if (atEnd) log.scrollTop = log.scrollHeight;
      }
    } catch { said.textContent = "resume-forge is not answering. Is it still running?"; }
    setTimeout(look, 700);
  };
  look();
}

// The master editor. Rows move and go here at once; new rows and notes come from the server.
const editor = document.getElementById("editor");
if (editor) {
  const text = () => new URLSearchParams(new FormData(editor)).toString();
  const state = document.getElementById("unsaved"), removed = document.getElementById("removed");
  const start = editor.dataset.dirty ? null : text();       // null: what the server sent is unsaved already
  let leaving = false, gone = null, timer, asked = 0;
  const dirty = () => text() !== start;
  const forget = () => { gone = null; removed.hidden = true; };
  const show = () => { const now = dirty() ? "Unsaved changes" : "No unsaved changes"; if (state.textContent !== now) state.textContent = now; };
  const count = () => {
    for (const e of editor.querySelectorAll(".entry")) {
      const n = e.querySelectorAll(".notes li").length;
      e.querySelector("[data-count]").textContent = n ? `${n} note${n === 1 ? "" : "s"}` : "";
    }
  };
  const check = async () => {
    clearTimeout(timer);
    const mine = ++asked;
    try {
      const r = await fetch("/master/edit/notes", {method: "POST", body: new URLSearchParams(new FormData(editor))});
      if (!r.ok || mine !== asked) return;
      const {notes} = await r.json();
      for (const list of editor.querySelectorAll("[data-notes]")) {
        const said = notes[list.dataset.notes] || [];
        if (said.join("\n") === [...list.children].map(x => x.textContent).join("\n")) continue;
        list.replaceChildren(...said.map(x => Object.assign(document.createElement("li"), {textContent: x})));
      }
      count();
      const box = document.activeElement, said = document.getElementById(box?.getAttribute("aria-describedby"));
      const under = said?.children.length ? said.getBoundingClientRect().bottom - bar.getBoundingClientRect().top + 8 : 0;
      if (under > 0 && box.getBoundingClientRect().top > under) scrollBy({top: under, behavior: "instant"});    // a new note is not left under the bar
    } catch { state.textContent = "resume-forge is not answering. Keep this page open and start it again."; }
  };
  const changed = () => { show(); clearTimeout(timer); timer = setTimeout(check, 500); };
  const add = async button => {
    const body = new URLSearchParams(new FormData(editor, button));
    const r = await fetch(editor.action, {method: "POST", body});
    if (!r.ok) return;
    const page = new DOMParser().parseFromString(await r.text(), "text/html"), where = button.value.slice(4);
    const list = editor.querySelector(`[data-list="${where}"]`), rows = [...page.querySelector(`[data-list="${where}"]`).children];
    const i = rows.findIndex(x => !list.querySelector(`:scope > [data-row="${x.dataset.row}"]`));
    if (i < 0) return;
    forget();                                               // its id may be the one just given out
    const row = document.adoptNode(rows[i]);
    list.insertBefore(row, list.children[i] || null);
    ready(row);
    row.querySelector("details")?.setAttribute("open", "");
    row.querySelector("input, textarea").focus();
    changed();
  };
  const ready = part => { for (const x of part.querySelectorAll(".drag")) x.hidden = false; };
  editor.addEventListener("submit", async event => {
    const button = event.submitter, [step, path] = (button?.value || "check").split(":");
    if (step === "preview") return;                         // in its own tab
    if (step === "review") {                                // Back then finds the edits, not the saved master
      if (leaving) return;
      event.preventDefault();
      clearTimeout(timer);
      busy(button, true);
      try {
        const r = await fetch(editor.action, {method: "POST", body: new URLSearchParams(new FormData(editor, button))});
        if (r.ok && r.redirected) {
          leaving = true;
          history.replaceState(null, "", r.url.replace(/\/review$/, ""));
          return location.assign(r.url);
        }
        leaving = true;
        return editor.requestSubmit(button);                // a box needs something: the server's page says which
      } catch { state.textContent = "resume-forge is not answering. Keep this page open and start it again."; }
      return busy(button, false);
    }
    event.preventDefault();
    if (step === "check") return check();
    if (step === "add") return add(button).catch(() => { state.textContent = "resume-forge is not answering. Keep this page open and start it again."; });
    const row = editor.querySelector(`[data-row="${path}"]`);
    if (step === "remove") {
      gone = {row, list: row.parentNode, next: row.nextElementSibling};
      const near = row.nextElementSibling || row.previousElementSibling;
      row.remove();
      removed.hidden = false;
      (near?.querySelector(`:scope > .tools [value="${step}:${near.dataset.row}"]`) || document.getElementById("undo")).focus();
    } else {
      if (step === "up") row.previousElementSibling?.before(row); else row.nextElementSibling?.after(row);
      button.focus();
      row.scrollIntoView({block: "nearest"});
    }
    changed();
  });
  document.getElementById("undo").addEventListener("click", () => {
    if (!gone) return;
    gone.list.insertBefore(gone.row, gone.next?.parentNode === gone.list ? gone.next : null);
    gone.row.querySelector("input, textarea").focus();
    forget();
    changed();
  });
  editor.addEventListener("input", event => {
    const name = event.target.name || "", box = event.target.closest(".entry")?.querySelector("[data-name]");
    if (box && /^(experience\.\w+\.title|projects\.\w+\.name)$/.test(name)) box.textContent = event.target.value.split(" | ")[0];
    changed();
  });

  let held = null;                                          // the row being dragged, within its own list
  editor.addEventListener("dragstart", event => {
    if (!event.target.closest?.(".drag")) return;
    held = event.target.closest("[data-row]");
    held.classList.add("held");
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", "");
  });
  editor.addEventListener("dragover", event => {
    if (!held) return;
    const row = [...held.parentNode.children].find(x => x.contains(event.target));
    if (!row) return;
    event.preventDefault();
    if (row === held) return;
    const box = row.getBoundingClientRect();
    if (event.clientY < box.top + box.height / 2) row.before(held); else row.after(held);
  });
  editor.addEventListener("drop", event => { if (held) event.preventDefault(); });
  editor.addEventListener("dragend", () => { held?.classList.remove("held"); if (held) changed(); held = null; });

  addEventListener("beforeunload", event => { if (!leaving && dirty()) event.preventDefault(); });
  addEventListener("pageshow", event => { if (event.persisted) leaving = false; });
  ready(editor);
  count();
}

// Text that was typed and not saved: leaving the page asks first. This covers every form that sends text. The master editor and its
// Save step have their own rules, and the Tracker saves by itself. data-dirty: the page came with text that is not saved.
const typed = [];
for (const form of document.querySelectorAll("form[method=post]:not(#editor, .themes, [data-unsaved])")) {
  if (form.closest(".tracker")) continue;
  const boxes = [...form.elements].filter(x => x.matches("input:not([type=hidden], [type=file]), select, textarea"));
  if (!boxes.some(x => x.matches("textarea, input:not([type=checkbox], [type=radio])"))) continue;
  const sentTo = document.body.dataset.refused;             // the server sent this form's text back instead of saving it
  const back = sentTo && [form, ...form.querySelectorAll("[formaction]")].some(x => (x.getAttribute("formaction") || x.getAttribute("action")) === sentTo);
  const flat = x => x.replace(/\r\n?/g, "\n");
  const first = x => {
    if (x.type === "checkbox" || x.type === "radio") return x.defaultChecked;
    if (x.matches("select")) return Math.max(0, [...x.options].findIndex(o => o.defaultSelected));
    return flat(x.defaultValue);
  };
  const now = x => x.type === "checkbox" || x.type === "radio" ? x.checked : x.matches("select") ? x.selectedIndex : flat(x.value);
  const text = () => JSON.stringify(boxes.map(now));
  const mine = {form, sent: null, saved: form.dataset.dirty || back && boxes.some(x => x.matches("textarea, input") && x.value.trim()) ? null : JSON.stringify(boxes.map(first))};
  mine.dirty = () => text() !== mine.saved;
  mine.send = () => { mine.sent = text(); };
  for (const x of form.elements) if (x.matches("[data-copies]")) x.addEventListener("click", mine.send);
  form.addEventListener("copied", () => { mine.saved = mine.sent; });
  typed.push(mine);
}
if (typed.length) {
  let going = null;                                         // the form on its way to the server
  // A download leaves the page where it is. The server still names the file.
  for (const x of document.querySelectorAll('a[href*="/files/"], a[href*="/download/"], a[href$=".zip"], a[href$=".xlsx"]')) if (!/\/files\/\d+$/.test(x.pathname)) x.download = "";
  addEventListener("submit", event => {
    if (event.defaultPrevented) return;
    going = event.target;
    typed.find(x => x.form === going)?.send();
  });
  addEventListener("beforeunload", event => {
    if (!typed.some(x => x.form !== going && x.dirty())) return;
    event.preventDefault();
    const stopped = going;
    setTimeout(() => {                                      // Stay was picked: what was pressed can be pressed again
      going = null;
      if (!stopped) return;
      delete stopped.dataset.sent;
      stopped.querySelectorAll("button[aria-busy]").forEach(b => busy(b, false));
    });
  });
  addEventListener("pageshow", event => {
    if (event.persisted && going) for (const x of typed) if (x.form === going) x.saved = x.sent;
    going = null;
  });
}

// The Save step holds edits too: only Save and Back to editing leave it without a question.
if (document.querySelector("[data-unsaved]")) {
  let fine = false;
  for (const x of document.querySelectorAll("a.keep")) x.addEventListener("click", () => { fine = true; });
  document.querySelector("[data-unsaved]").addEventListener("submit", () => { fine = true; });
  addEventListener("beforeunload", event => { if (!fine) event.preventDefault(); });
  addEventListener("pageshow", event => { if (event.persisted) fine = false; });
}

// The Tracker: a follow-up date or a note saves itself, a moment after typing and when the box is left. Only the changed box is sent.
for (const row of document.querySelectorAll(".tracker tbody tr")) {
  for (const box of row.querySelectorAll("[name=follow_up], [name=notes]")) {
    const sign = box.closest("td").querySelector(".sign"), said = document.getElementById("tracker-said");
    let saved = box.value, timer, last = Promise.resolve();
    const save = () => {
      clearTimeout(timer);
      const value = box.value;
      if (value === saved || box.validity.badInput) return;
      const before = saved, body = new FormData();
      saved = value;
      body.set(box.name, value);
      sign.className = "sign";
      sign.textContent = "Saving";
      last = last.then(async () => {
        try {
          const r = await fetch(box.form.getAttribute("action"), {method: "POST", body, headers: {accept: "application/json"}, keepalive: value.length < 15000});
          const now = await r.json();
          if (!r.ok) throw new Error(now.error);
          row.classList.toggle("due", now.due);
          row.querySelector("[data-due]").hidden = !now.due;
          document.getElementById("count").textContent = now.count;
          said.textContent = now.message;
          said.hidden = !now.message;
          if (box.value === value) sign.textContent = "Saved";
        } catch (e) {
          if (saved === value) saved = before;              // so that leaving the box tries again
          sign.classList.add("error");
          sign.textContent = `Not saved. ${e instanceof TypeError ? "Is resume-forge still running?" : e.message}`;
        }
      });
    };
    box.addEventListener("input", () => {
      clearTimeout(timer);
      sign.textContent = "";
      if (!(box.type === "date" && box.value && box.value < "2000")) timer = setTimeout(save, 900);     // a year being typed
    });
    box.addEventListener("change", () => { if (box.type !== "date" || document.activeElement !== box) save(); });
    box.addEventListener("blur", save);
    addEventListener("pagehide", save);
  }
}
