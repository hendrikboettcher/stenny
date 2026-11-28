<script lang="ts">
  // The library window: courses and talks on the left, their recordings in the middle, one recording on the right.
  import { onMount, tick, untrack } from "svelte";
  import { cubicIn, cubicInOut, cubicOut } from "svelte/easing";
  import { fade, slide } from "svelte/transition";
  import { invoke } from "@tauri-apps/api/core";
  import { listen } from "@tauri-apps/api/event";
  import { getCurrentWebview } from "@tauri-apps/api/webview";
  import Figure from "$lib/Figure.svelte";
  import Dialog from "$lib/Dialog.svelte";
  import Settings from "$lib/Settings.svelte";
  import SetupChecklist from "$lib/SetupChecklist.svelte";
  import FinalPass from "$lib/FinalPass.svelte";
  import DatePicker from "$lib/DatePicker.svelte";
  import { keepInside } from "$lib/place";
  import { renderMarkdown } from "$lib/markdown";
  import { holdPage, showPage } from "$lib/fade";
  import {
    library, lecture, makeCopy, makePdf, finishNow, openTranscript, reveal, shareFiles, lecturerAgreed,
    renameLecture, deleteLecture, renameCourse, addCourse, removeCourse, deleteCourse, copyText,
    recordingStatus, startRecording, recordingCommand,
    pickRecordings, addRecording, setReady, transcribeReady, removeReady, menuState,
    type Entry, type Library, type LiveStatus,
  } from "$lib/engine";
  import { t, tn, locale, languageName, trashName, revealLabel, type Key } from "$lib/i18n.svelte";
  import { onUndo, step } from "$lib/undo.svelte";
  import * as changes from "$lib/changes";

  type Group = { course: string; event: boolean };

  let data = $state<Library | null>(null);
  // The running recording's length counts up every second between two looks at the library (every 5 s),
  // together with the menu bar's timer: both come from the recording's own status (app_server._with_live).
  let loadedAt = $state(Date.now());
  let now = $state(Date.now());
  let failed = $state<string | null>(null);
  let group = $state<Group | null>(null);
  let selectedId = $state<string | null>(null);
  let summary = $state<string | null | undefined>(undefined); // undefined: loading
  let progress = $state<string | null>(null); // the text so far, while there is no transcript yet
  let withSummary = $state(localStorage.getItem("withSummary") !== "false");
  let shareOpen = $state(false);
  let shareButton = $state<HTMLButtonElement | null>(null); // the share menu opens below it
  // Going into and out of Settings: the view coming in dissolves in on top of the one going away, which stays
  // put underneath (so the background never shows through halfway) and no longer takes clicks.
  const SWAP_MS = 240;
  const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  function comeIn(_: Element) {
    return { duration: still() ? 0 : SWAP_MS, easing: cubicInOut, css: (t: number) => `opacity: ${t}; z-index: 1;` };
  }
  function goAway(_: Element) {
    return { duration: still() ? 0 : SWAP_MS, css: () => "z-index: 0; pointer-events: none;" };
  }
  // the activity bar comes and goes with the same fade, opening and closing its height so nothing jumps
  function barMotion(node: Element) {
    const height = (node as HTMLElement).offsetHeight;
    return {
      duration: still() ? 0 : SWAP_MS, easing: cubicInOut,
      css: (t: number) => `opacity: ${t}; height: ${t * height}px; overflow: hidden;`,
    };
  }
  // The Record button folds away as the bar opens, in the same time and step, so the list under both stays put
  // (button and margin are as tall as the bar and its margin); a recording new in the library unfolds into the list
  // the same way. Rows the library already had come without motion (`fresh` false: another course clicked, say).
  function fold(node: Element, fresh = true) {
    const s = slide(node, { duration: fresh && !still() ? SWAP_MS : 0, easing: cubicInOut });
    return { ...s, css: (t: number, u: number) => `${s.css?.(t, u) ?? ""} opacity: ${t}; min-height: 0;` };
  }
  // what comes into the bar once the recording runs (its buttons) fades in, instead of popping up
  const appear = (node: Element) => fade(node, { duration: still() ? 0 : SWAP_MS, easing: cubicInOut });
  // and when the bar turns to something else (the calendar's lecture → Starting…, Delete's question and back,
  // Moved to the Trash, the final transcript): the old line blurs away as the new one comes into focus in the same
  // place, a little after it, like the system's own text changes; never two sharp texts on top of each other
  const blurred = (t: number) => `opacity: ${t}; filter: blur(${((1 - t) * 6).toFixed(2)}px);`;
  const faceIn = (_: Element) =>
    ({ duration: still() ? 0 : 260, delay: still() ? 0 : 70, easing: cubicOut,
       css: (t: number) => `${blurred(t)} transform: scale(${(1.015 - 0.015 * t).toFixed(4)});` });
  const faceOut = (_: Element) =>
    ({ duration: still() ? 0 : 180, easing: cubicIn,
       css: (t: number) => `${blurred(t)} transform: scale(${(0.985 + 0.015 * t).toFixed(4)}); pointer-events: none;` });
  // Settings open when the window reloads (⌘R): it comes back on the same section. Settings saves it while it's
  // open, closing it forgets it, and sessionStorage ends with the app, so a new start opens the library.
  const OPEN_SETTINGS = "openSettings";
  const reopen = (() => { try { return sessionStorage.getItem(OPEN_SETTINGS); } catch { return null; } })();
  let settingsOpen = $state(reopen !== null); // the footer's Settings…: the window shows Settings instead (lib/Settings.svelte)
  let settingsSection = $state<string>(reopen ?? "general"); // where Settings opens (unknown: General)
  let linkCopied = $state(false); // the footer's Share Stenny: "Link copied" for a moment
  // a newer Stenny, found by the app's quiet check (src-tauri/src/updater.rs, `watch`): the footer offers it
  let updateVersion = $state<string | null>(null);
  let copiedTimer: ReturnType<typeof setTimeout> | undefined;
  let busy = $state<string | null>(null);   // "share" | "finish"
  let notice = $state<{ text: string; path?: string; error?: boolean } | null>(null);

  // renaming, deleting, the course list: a right-click (or ⋯) menu, then a dialog
  type Menu = { x: number; y: number; group?: Group; entry?: Entry };
  type Ask =
    | { kind: "add" } | { kind: "rename-group"; group: Group } | { kind: "remove-course"; group: Group }
    | { kind: "delete-group"; group: Group }
    | { kind: "rename-lecture"; entry: Entry } | { kind: "delete-lecture"; entry: Entry }
    | { kind: "talk" } | { kind: "talk-file" } | { kind: "remove-ready"; entry: Entry };
  let menu = $state<Menu | null>(null);
  let ask = $state<Ask | null>(null);
  let askBusy = $state(false);
  let askError = $state<string | null>(null);
  let field = $state("");
  let alias = $state("");
  let language = $state("en");
  const LANGUAGES = ["en", "de", "fr", "mixed", "auto"];
  // Record a talk or event: a sheet in this window (never a window of its own), from Talks & events' record button or
  // the menu bar's item ("record-talk"); the language last picked is picked again
  const TALK_LANGUAGES = ["mixed", "en", "de", "fr"];
  const rememberedTalkLanguage = (() => { try { return localStorage.getItem("talkLanguage"); } catch { return null; } })();
  let talkLanguage = $state(TALK_LANGUAGES.includes(rememberedTalkLanguage ?? "") ? rememberedTalkLanguage! : "mixed");
  function recordTalk() {
    if (canRecord) open({ kind: "talk" });
  }

  const id = (e: Entry) => `${e.kind}/${e.course}/${e.folder}`;
  const same = (a: Group | null, b: Group | null) => !!a && !!b && a.course === b.course && a.event === b.event;
  const isDraft = (e: Entry) => e.status !== "final";
  const isBusy = (e: Entry) => e.status === "live" || e.status === "finalizing"; // can't be renamed or deleted now
  // Something left for the student to do: a recording or transcript from a file, waiting for its click (also when
  // its last try failed). Its row says "Ready" in blue, like the orange labels of what Stenny does by itself
  // (waiting, finishing); its course in the sidebar gets a blue dot.
  const needsYou = (e: Entry) => e.status === "ready";
  const groupKey = (g: Group) => `${g.event ? "event" : "lecture"}/${g.course}`;
  let todoGroups = $derived(new Set((data?.entries ?? []).filter(needsYou).map((e) => groupKey(groupOf(e)))));
  // The courses in the config (in its order), then talks. Past courses (removed ones, and courses that only have
  // recordings) live in Settings ▸ Courses, where they can be brought back or deleted.
  let groups = $derived.by(() => {
    if (!data) return { courses: [] as Group[], talks: [] as Group[] };
    const talks = [...new Set(data.entries.filter((e) => e.kind === "event").map((e) => e.course))];
    return {
      courses: data.courses.filter((c) => !c.hidden).map((c) => ({ course: c.name, event: false })),
      talks: talks.sort().map((course) => ({ course, event: true })),
    };
  });

  let entries = $derived(
    data && group
      ? data.entries.filter((e) => e.course === group!.course && (e.kind === "event") === group!.event).reverse()
      : [],
  );
  let selected = $derived(entries.find((e) => id(e) === selectedId) ?? null);
  // what the detail view depends on: a reload every few seconds gives new objects, but the same key
  let selectedKey = $derived(selected ? `${id(selected)}:${selected.status}` : "");

  const groupOf = (e: Entry): Group => ({ course: e.course, event: e.kind === "event" });
  // shows this recording: its course or talk, and it selected (the window coming back, the activity bar's Show)
  function select(e: Entry) {
    group = groupOf(e);
    selectedId = id(e);
  }
  // what's recording now, else what's having its final transcript made (the newest of them)
  const running = (list: Entry[]) =>
    [...list].reverse().find((e) => e.status === "live") ?? [...list].reverse().find((e) => e.status === "finalizing");

  // `cameBack`: the window has just come back (opened, reloaded with ⌘R, shown again from the Dock or the menu
  // bar). Then a running recording is what it shows, so its text is right there. Otherwise the selection stays
  // (the refresh every few seconds never takes it away while someone is clicking around).
  // `show`: the entry to show once it's read (the menu bar's "recording" event), in the same step, so the list never
  // shows it with the old selection.
  // Several reloads can be under way at once (the window's focus, the timer, the menu bar's event), and the engine
  // answers each in its own thread: only the latest one counts, or an older answer could take a recording that just
  // appeared away again for a moment. What an older one was asked to show, the latest one shows.
  let reloads = 0;
  let knownIds = $state.raw<Set<string> | null>(null); // the library's recordings before its last read (null: nothing read yet)
  let wanted: { cameBack: boolean; show?: (all: Entry[]) => Entry | undefined } = { cameBack: false };
  async function reload({ cameBack = false, show }: { cameBack?: boolean; show?: (all: Entry[]) => Entry | undefined } = {}) {
    const mine = ++reloads;
    wanted = { cameBack: wanted.cameBack || cameBack, show: show ?? wanted.show };
    let next: Library;
    try {
      next = await library();
    } catch (e) {
      // a newer reload may still be waiting, but if nothing has loaded yet the window says why, not "Loading …"
      if (mine === reloads || !data) failed = String(e);
      return;
    }
    if (mine !== reloads) return;
    const asked = wanted;
    wanted = { cameBack: false };
    knownIds = data ? new Set(data.entries.map(id)) : null;
    data = next;
    loadedAt = Date.now(); // the running recording's length counts on from here
    failed = null;
    const all = [...groups.courses, ...groups.talks];
    const now = asked.show?.(next.entries) ?? (asked.cameBack ? running(next.entries) : undefined);
    if (now && all.some((g) => same(g, groupOf(now)))) {
      select(now);
      return;
    }
    if (!group || !all.some((g) => same(g, group))) group = all[0] ?? null;
    if (!selected) selectedId = entries[0] ? id(entries[0]) : null;
  }

  // From the menu bar (src-tauri/src/menubar.rs): the recording's state changed. The library is read again at once;
  // a recording that just started is shown, in its course, without waiting for a click into the window.
  type RecordingEvent = { state: string; course: string; kind: string; transcript: string; started: boolean };
  async function recordingChanged(r: RecordingEvent) {
    if (r.state === "starting") return; // its transcript file isn't there yet
    await reload({ show: r.started && !editing ? (all) => {
      const live = all.filter((e) => e.status === "live");
      return live.find((e) => e.transcript === r.transcript)
        ?? live.find((e) => e.course === r.course && (e.kind === "event") === (r.kind === "event"));
    } : undefined });
  }

  // The selection outlives the window (⌘R, quitting): it opens where it was when nothing records.
  const SELECTION = "selection";
  function lastSelection() {
    try {
      const saved = JSON.parse(localStorage.getItem(SELECTION) ?? "null");
      if (typeof saved?.group?.course === "string") {
        group = { course: saved.group.course, event: !!saved.group.event };
        selectedId = typeof saved.selectedId === "string" ? saved.selectedId : null;
      }
    } catch {}
  }
  $effect(() => {
    const saved = JSON.stringify({ group, selectedId });
    if (!group) return;
    try { localStorage.setItem(SELECTION, saved); } catch {}
  });

  function pick(g: Group) {
    group = g;
    selectedId = entries[0] ? id(entries[0]) : null;
  }

  // ---- What's running: the activity bar across the list and detail, the sidebar's red dot, the Record buttons.
  // The status is the menu bar's (src-tauri/src/menubar.rs, window_status), looked at every second while something
  // runs; starting, pausing and stopping go through the menu bar's own code too.
  let live = $state<LiveStatus>({ state: "idle" });
  let suggestion = $state<{ course: string; range: string } | null>(null);
  let starting = $state<Group | null>(null); // a Record button was clicked: "Starting…" right away, before the engine
  let follow = false;                        // ... and the new recording gets selected once it's in the library
  let barBusy = $state(false);
  let barError = $state<string | null>(null);
  let barErrorTimer: ReturnType<typeof setTimeout> | undefined;

  const FINISHING = ["stopping", "stopped", "finalizing", "done"];
  let liveGroup = $derived<Group | null>(
    live.state !== "idle" && live.course ? { course: live.course, event: live.kind === "event" } : null,
  );
  // the course or talk that records (or starts to): its red dot in the sidebar
  let recordingGroup = $derived(
    liveGroup && ["starting", "recording", "paused"].includes(live.state) ? liveGroup : starting,
  );
  // only one recording at a time: the Record buttons are there while nothing records, starts or stops
  let canRecord = $derived(live.state === "idle" && !starting);

  // Delete (the bin at the end of the bar): the bar itself asks first, the recording going on meanwhile; once the
  // engine has moved it to the Trash, the bar says so for a few seconds and offers to record again
  let asking = $state(false);
  let deleted = $state<Group | null>(null);
  let deletedTimer: ReturnType<typeof setTimeout> | undefined;
  let keepButton = $state<HTMLButtonElement | null>(null);
  // Record Again: the course (or talks) it was in, its Record button pointed out for a moment and focused (Return
  // starts it); the recording itself starts from there, with its usual questions
  let recordButton = $state<HTMLButtonElement | null>(null);
  async function recordAgain(g: Group) {
    deleted = null;
    pick(g);
    await tick();
    const button = recordButton;
    if (!button) return;
    button.focus({ preventScroll: true });
    button.scrollIntoView({ block: "nearest", behavior: still() ? "auto" : "smooth" });
    // played on the button itself, so it starts afresh on every click whatever else the button is animating (its
    // fold coming back after the recording): it glows red twice; with reduced motion it's outlined for a moment
    const rec = getComputedStyle(button).getPropertyValue("--rec").trim() || "red";
    const glow = {
      background: `color-mix(in srgb, ${rec} 8%, ${getComputedStyle(button).getPropertyValue("--surface").trim() || "transparent"})`,
      boxShadow: `inset 0 0 0 1.5px ${rec}, 0 0 0 4px color-mix(in srgb, ${rec} 18%, transparent)`,
    };
    for (const a of button.getAnimations()) if (a.id === "point-out") a.cancel();
    // Windows' contrast themes draw no shadows and their own colours: there it's an outline in the highlight colour
    if (matchMedia("(forced-colors: active)").matches) {
      const ring = { outline: "2px solid Highlight", outlineOffset: "2px" };
      button.animate([ring, ring], { duration: 1800 }).id = "point-out";
      return;
    }
    const shown = still()
      ? button.animate([glow, glow], { duration: 1800 })
      : button.animate([{}, glow, {}], { duration: 900, iterations: 2, easing: "ease-in-out" });
    shown.id = "point-out";
  }
  const BIN = "M2.8 4.2h10.4 M6.3 4.2V2.6h3.4v1.6 M4.2 4.2l.7 9.2h6.2l.7-9.2 M6.8 6.6v4.6 M9.2 6.6v4.6";
  $effect(() => { if (asking) keepButton?.focus(); }); // Return or Space keeps it

  type Bar =
    | { kind: "starting" | "cancelling" | "deleted"; group: Group }
    | { kind: "recording" | "paused" | "finishing"; group: Group; folder?: string; number?: number }
    | { kind: "suggestion"; course: string; range: string };
  let bar = $derived.by<Bar | null>(() => {
    const s = live.state;
    if (liveGroup && (s === "recording" || s === "paused")) return { kind: s, group: liveGroup, folder: live.folder, number: live.number };
    if (deleted && s === "idle" && !starting) return { kind: "deleted", group: deleted };
    if (liveGroup && s === "starting") return { kind: "starting", group: liveGroup };
    if (starting) return { kind: "starting", group: starting };
    if (liveGroup && s === "cancelling") return { kind: "cancelling", group: liveGroup };
    if (liveGroup && FINISHING.includes(s)) return { kind: "finishing", group: liveGroup, folder: live.folder, number: live.number };
    // a final pass from the queue (Finish Now, the night's run): the library says so
    const making = data?.entries.find((e) => e.status === "finalizing");
    if (making) return { kind: "finishing", group: groupOf(making), folder: making.folder, number: making.number };
    // the calendar's lecture on now, while nothing runs (with the menu bar only)
    if (suggestion && groups.courses.some((g) => g.course === suggestion!.course)) return { kind: "suggestion", ...suggestion };
    return null;
  });
  // what the bar is about: a new one cross-fades (starting → recording → paused stays one, its parts move by themselves)
  let barFace = $derived(
    barError ? "error"
    : asking && (bar?.kind === "recording" || bar?.kind === "paused") ? "ask"
    : bar && ["starting", "recording", "paused"].includes(bar.kind) ? "run"
    : bar?.kind ?? "none",
  );
  // a recording by its course or talk and folder, in a library list (for reload's `show`, too)
  const inLibrary = (g: Group, folder?: string) => (all: Entry[]) =>
    folder ? all.find((e) => same(groupOf(e), g) && e.folder === folder) : undefined;
  const barEntry = (g: Group, folder?: string) => inLibrary(g, folder)(data?.entries ?? []);
  // "Data Engineering · Lecture 2" (its own title if it has one), a talk by its name
  function barName(g: Group, folder?: string, n?: number) {
    const e = barEntry(g, folder);
    const which = e && !g.event ? rowTitle(e) : n ? t("lib.lectureN", { n }) : null;
    return [g.course, which].filter(Boolean).join(" · ");
  }
  // while it starts: the name it will have, so the line doesn't change once it records ("Calculus · Lecture 5")
  function startingName(g: Group) {
    if (g.event) return g.course;
    const numbers = (data?.entries ?? []).filter((e) => e.kind === "lecture" && e.course === g.course).map((e) => e.number);
    return [g.course, t("lib.lectureN", { n: Math.max(0, ...numbers) + 1 })].join(" · ");
  }
  // the menu bar's clock: lecture time without the pauses
  const lectureSeconds = (s: LiveStatus) => Math.max(0, Math.floor((s.elapsed_s ?? 0) - (s.paused_s ?? 0)));
  function clock(s: LiveStatus) {
    const total = lectureSeconds(s);
    return `${Math.floor(total / 3600)}:${String(Math.floor(total / 60) % 60).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
  }
  function liveText(s: LiveStatus): { text: string; warn?: boolean } {
    if (s.input_lost) return { text: t("menu.status.noAudio"), warn: true };
    if (s.warning) return { text: s.warning, warn: true };
    return { text: s.transcribing ? t("activity.liveOn") : s.draft ? t("activity.livePaused") : t("activity.recordOnly") };
  }

  // the next lecture's number, for "Record Lecture 6"
  let nextNumber = $derived(Math.max(0, ...entries.filter((e) => e.kind === "lecture").map((e) => e.number)) + 1);

  async function pollLive() {
    try {
      const a = await recordingStatus();
      live = a.status?.state ? a.status : { state: "idle" };
      suggestion = a.suggestion;
    } catch {
      // the engine is restarting: the next look will tell
    }
  }

  // A new recording, a stopped one, a final transcript done: the library is read again so its row shows at once
  let seenLive = "idle";
  $effect(() => {
    const key = `${live.state}/${live.course ?? ""}/${live.folder ?? ""}`;
    if (key === seenLive) return;
    seenLive = key;
    untrack(() => {
      // started here: the new recording is selected as soon as the library has it (in the app the menu bar's
      // "recording" event does that too, see recordingChanged; a browser during development only has this)
      const find = follow && liveGroup ? inLibrary(liveGroup, live.folder) : undefined;
      reload({ show: find && ((all) => { const e = find(all); if (e) follow = false; return e; }) });
    });
  });

  // "Show": that course and its recording, wherever the window is
  async function showRecording(g: Group, folder?: string) {
    const e = barEntry(g, folder);
    if (e) return select(e);
    if (folder) await reload({ show: inLibrary(g, folder) }); // just started: read the library, select it in one step
    if (!barEntry(g, folder)) pick(g);  // still not there: the course, its newest recording
  }

  function showBarError(e: unknown) {
    barError = String(e);
    clearTimeout(barErrorTimer);
    barErrorTimer = setTimeout(() => (barError = null), 6000);
  }

  // Record Lecture n: exactly as the menu's Start Lecture ▸ course (the lecturer's consent, the microphone, the language)
  async function record(g: Group) {
    if (!canRecord) return;
    starting = g;
    barError = null;
    try {
      const status = await startRecording(g.course, g.event);
      if (status) {
        live = status;
        follow = true;
      }
    } catch (e) {
      showBarError(e);
    } finally {
      starting = null;
    }
  }

  // ---- Recordings from a file (src/stenny/ready.py): the file button next to Record, or files dropped on a course
  // in the sidebar or on the list and lecture. Each file becomes a lecture at its date, "ready to transcribe";
  // nothing is transcribed before its card's Transcribe. What can't be added is said in the activity bar.
  async function addFiles(g: Group, paths: string[], language?: string) {
    if (!paths.length) return;
    barError = null;
    let last: Entry | null = null;
    const errors: string[] = [];
    const known = new Set((data?.entries ?? []).map((e) => e.ready?.id).filter(Boolean));
    const fresh: Entry[] = []; // for Undo: only what is new (the same file again is the entry it already was)
    for (const path of paths) {
      try {
        last = await addRecording(g.course, g.event, path, language);
        if (last.ready && !known.has(last.ready.id)) { fresh.push(last); known.add(last.ready.id); }
      } catch (e) {
        errors.push(String(e));
      }
    }
    changes.addedFiles(g.course, g.event, fresh);
    if (errors.length) showBarError(errors.join(" · "));
    const added = last?.ready?.id;
    if (added) await reload({ show: (all) => all.find((e) => e.ready?.id === added) });
  }

  const fileLabel = (g: Group) => (g.event ? t("lib.addFile.talk") : t("lib.addFile"));
  // a course: the system's file dialog; a talk: its title and language first, as for recording one
  async function addFromFile() {
    if (!group) return;
    if (group.event) return open({ kind: "talk-file" });
    const g = group;
    let paths: string[] = [];
    try {
      paths = await pickRecordings();
    } catch (e) {
      showBarError(e);
    }
    await addFiles(g, paths);
  }

  // Dragging files over the window: the course under the pointer lights up (a course or talk in the sidebar, or the
  // list and lecture for the course shown), and dropping adds them there. Tauri hands over the files' paths
  // (getCurrentWebview().onDragDropEvent), on macOS and Windows alike; the page itself never sees them.
  type Drop = { group: Group; where: "sidebar" | "content" };
  let drop = $state<Drop | null>(null);
  function dropAt(x: number, y: number): Drop | null {
    if (settingsOpen || ask) return null;
    const el = document.elementFromPoint(x, y)?.closest<HTMLElement>("[data-drop]");
    if (!el) return null;
    if (el.dataset.drop === "content") return group ? { group, where: "content" } : null;
    return { group: { course: el.dataset.course ?? "", event: el.dataset.event === "1" }, where: "sidebar" };
  }

  // the ready card: its date and language can be changed until it's being transcribed
  const READY_LANGUAGES = ["en", "de", "fr", "mixed", "auto"];
  let langOpen = $state(false);
  let dateOpen = $state(false); // Stenny's own calendar (lib/DatePicker.svelte), not the system's
  let dateButton = $state<HTMLButtonElement | null>(null);
  const languageIn = (code: string | null) =>
    !code ? "" : READY_LANGUAGES.includes(code) ? t(`ready.in.${code}` as Key)
      : t("ready.in.other", { language: languageName(code) ?? code });
  const longDate = (e: Entry) => {
    const d = new Date(`${e.date}T12:00:00`);
    if (isNaN(+d)) return e.date;
    const thisYear = d.getFullYear() === new Date().getFullYear();
    return d.toLocaleDateString(locale(), { weekday: "long", day: "numeric", month: "short", year: thisYear ? undefined : "numeric" });
  };
  function readyHint(e: Entry): { text: string; error?: boolean } | null {
    if (e.ready?.error) return { text: e.ready.error, error: true };
    if (e.status === "finalizing") return null;
    if (e.waiting === "recording") return { text: t("ready.wait.recording") };
    if (e.waiting === "power") return { text: t("ready.wait.power") };
    if (e.waiting === "night") return { text: t("ready.wait.night", { time: e.ready?.night_start ?? "" }) };
    if (e.waiting === "memory") return { text: t("ready.wait.memory") };
    return e.status === "queued" ? { text: t("ready.wait.queue") } : null;
  }
  function toggleDate(ev: MouseEvent) {
    ev.stopPropagation(); // the window's click closes it again otherwise
    langOpen = false;
    dateOpen = !dateOpen;
  }
  function closeDate() {
    dateOpen = false;
    dateButton?.focus(); // back where it was opened from, for the keyboard
  }
  async function changeReady(e: Entry, change: { date?: string; language?: string }) {
    notice = null;
    try {
      const next = await setReady(e, change);
      changes.changedReady(e, change);
      await reload({ show: (all) => all.find((x) => x.ready?.id === next.ready?.id) });
    } catch (err) {
      notice = { text: String(err), error: true };
    }
  }
  // a transcript (#138): where it comes from, what comes along, and how an added one says so
  type TranscriptInfo = NonNullable<NonNullable<Entry["ready"]>["transcript"]>;
  const sourceLabel = (x: TranscriptInfo) =>
    x.by === "Stenny" ? t(x.summary ? "ready.from.stennySummary" : "ready.from.stenny")
      : x.by ? t("ready.from.app", { app: x.by }) : t("ready.from.other");
  function transcriptHint(x: TranscriptInfo): { text: string; error?: boolean } {
    const kept = x.by === "Stenny" ? t(x.summary ? "ready.keepsSummary" : "ready.keeps") : t("ready.asIs");
    return { text: x.timestamps ? kept : `${kept} ${t("ready.noTimestamps")}` };
  }
  const importedNote = (x: NonNullable<Entry["imported"]>) => {
    const file = x.from ?? "";
    const note = x.by === "Stenny" ? t("imported.stenny", { file }) : x.by ? t("imported.app", { file, app: x.by })
      : t("imported.other", { file });
    return x.timestamps ? note : `${note} ${t("ready.noTimestamps")}`;
  };
  // Add: a lecture like any other at once (its folder comes back), shown where it is
  async function addTranscript(e: Entry) {
    busy = "transcribe";
    notice = null;
    try {
      const done = await transcribeReady(e);
      const g = groupOf(e);
      await reload({ show: (all) => all.find((x) => same(groupOf(x), g) && x.folder === done.folder && !x.ready) });
    } catch (err) {
      notice = { text: String(err), error: true };
    } finally {
      busy = null;
    }
  }

  async function transcribe(e: Entry, now = false) {
    busy = "transcribe";
    notice = null;
    try {
      await transcribeReady(e, now);
      await reload();
    } catch (err) {
      notice = { text: String(err), error: true };
    } finally {
      busy = null;
    }
  }

  // Pause/Resume and Stop, as the menu's items (Stop makes the final transcript)
  async function control(cmd: "toggle" | "stop") {
    barBusy = true;
    try {
      live = await recordingCommand(cmd);
    } catch (e) {
      showBarError(e);
    } finally {
      barBusy = false;
    }
  }

  // the question goes away when the recording stops some other way (the menu's Stop or Cancel Recording…)
  $effect(() => { if (live.state !== "recording" && live.state !== "paused") asking = false; });

  // Delete: no transcript, the audio and the text so far to the Trash (the engine's cancel, as the menu's
  // Cancel Recording…)
  async function deleteRecording(g: Group) {
    asking = false;
    barBusy = true;
    try {
      live = await recordingCommand("cancel");
      deleted = g;
      clearTimeout(deletedTimer);
      deletedTimer = setTimeout(() => (deleted = null), 8000);
    } catch (e) {
      showBarError(e);
    } finally {
      barBusy = false;
    }
  }

  // The summary of the selected recording, or its text so far while it has no transcript yet (looked at again
  // every 10 s, as it grows during a recording); reloaded when the selection or its status changes. A draft that
  // only moves on (live → waiting → being made) keeps its text on screen meanwhile instead of blinking "Loading…".
  // Otherwise "Loading…" shows only if it takes a moment: usually the text is there at once, and a word flashing up
  // in between reads as a flicker.
  let shownDraft = ""; // id() of the draft whose text is on screen
  let slow = $state(false);
  $effect(() => {
    const key = selectedKey;
    const entry = untrack(() => selected);
    const stillDraft = !!entry && isDraft(entry) && id(entry) === shownDraft;
    shownDraft = entry && isDraft(entry) ? id(entry) : "";
    if (!stillDraft) untrack(() => { summary = undefined; progress = null; notice = null; shareOpen = false; slow = false; });
    if (!key || !entry) return;
    if (entry.ready) { untrack(() => { summary = null; progress = null; }); return; } // nothing transcribed yet
    let current = true;
    const load = () => lecture(entry)
      .then((r) => { if (current) { summary = r.summary; progress = r.progress; } })
      .catch(() => { if (current) summary = null; });
    load();
    const wait = setTimeout(() => { if (current) slow = true; }, 400);
    const timer = isDraft(entry) ? setInterval(load, 10000) : undefined;
    return () => { current = false; clearTimeout(wait); clearInterval(timer); };
  });

  $effect(() => localStorage.setItem("withSummary", String(withSummary)));

  // While a draft waits or finishes, look again now and then, so "final" shows up by itself.
  $effect(() => {
    if (!data?.entries.some((e) => e.status === "queued" || e.status === "finalizing" || e.status === "live")) return;
    const timer = setInterval(() => reload(), 5000);
    return () => clearInterval(timer);
  });

  $effect(() => {
    if (!data?.entries.some((e) => e.live?.counting)) return;
    const timer = setInterval(() => (now = Date.now()), 1000);
    return () => clearInterval(timer);
  });

  // ⌘, (Ctrl+, on Windows) opens Settings, like in every app: the app menu's Settings… sends "open-settings"
  // (src-tauri/src/lib.rs); the key itself is caught here too, for Windows and a browser during development.
  const onWindows = typeof navigator !== "undefined" && /Windows/.test(navigator.userAgent);
  const settingsKey = onWindows ? "Ctrl+," : "⌘,";
  function settingsShortcut(e: KeyboardEvent) {
    if (e.key === "," && (onWindows ? e.ctrlKey : e.metaKey) && !e.altKey && !e.shiftKey) {
      e.preventDefault();
      openSettings();
    }
  }

  function openSettings(section: typeof settingsSection = "general") {
    settingsSection = section;
    settingsOpen = true;
  }

  // The app menu at the top of the screen (macOS, src-tauri/src/app_menu.rs): File ▸ Add…, Open Transcript, Show in
  // Finder, Share…, Edit ▸ Rename and Recording ▸ Record Lecture n act on what is shown here, so they work when it
  // allows them; not while Settings or a sheet covers it.
  let covered = $derived(settingsOpen || !!ask);
  const finalTranscript = (e: Entry | null) => !!e && !isDraft(e) && !!e.transcript;
  $effect(() => {
    menuState({
      record: !covered && group && !group.event && canRecord ? nextNumber : null,
      addFile: !covered && !!group,
      transcript: !covered && finalTranscript(selected),
      rename: !covered && !!selected && !isBusy(selected) && !selected.ready,
    });
  });

  function menuAction(id: string) {
    if (covered) return;
    const e = selected;
    if (id === "record" && group && !group.event) record(group);
    else if (id === "add-file") addFromFile();
    else if (id === "rename" && e) startRename(e);
    else if (finalTranscript(e)) {
      if (id === "open-transcript") openTranscript(e!.transcript!);
      else if (id === "reveal") reveal(e!.transcript!);
      else if (id === "share") shareOpen = true;
    }
  }

  // fades in once the library is read (or couldn't be), not with "Loading…" first (lib/fade.ts)
  holdPage();
  onMount(() => {
    lastSelection();
    reload({ cameBack: true }).finally(showPage);
    // what's running: every second while something does (the clock), every three seconds otherwise
    let closed = false;
    let liveTimer: ReturnType<typeof setTimeout> | undefined;
    const watch = async () => {
      await pollLive();
      if (!closed) liveTimer = setTimeout(watch, live.state !== "idle" || starting ? 1000 : 3000);
    };
    watch();
    const onFocus = () => reload();
    window.addEventListener("focus", onFocus);
    window.addEventListener("keydown", settingsShortcut);
    const unlisten: (() => void)[] = [onUndo(undoRedo)];
    if ("__TAURI_INTERNALS__" in window) {
      listen("open-settings", () => openSettings()).then((u) => unlisten.push(u));
      // the menu bar's Record a Talk or Event… (src-tauri/src/lib.rs, `show_talk`)
      listen("record-talk", () => recordTalk()).then((u) => unlisten.push(u));
      // the app menu's items for what is shown here (src-tauri/src/app_menu.rs)
      listen<string>("menu", (e) => menuAction(e.payload)).then((u) => unlisten.push(u));
      listen<RecordingEvent>("recording", (e) => recordingChanged(e.payload)).then((u) => unlisten.push(u));
      // shown again from the Dock, Spotlight or the menu bar (src-tauri/src/lib.rs, `present`)
      listen("library-shown", () => reload({ cameBack: true })).then((u) => unlisten.push(u));
      invoke<string | null>("update_available").then((v) => (updateVersion = v)).catch(() => {});
      listen<string | null>("update-available", (e) => (updateVersion = e.payload)).then((u) => unlisten.push(u));
      // files dragged over the window (positions in physical pixels, the page's are logical)
      getCurrentWebview().onDragDropEvent(({ payload: p }) => {
        if (p.type === "leave") return void (drop = null);
        const ratio = window.devicePixelRatio || 1;
        const at = dropAt(p.position.x / ratio, p.position.y / ratio);
        if (p.type === "drop") {
          drop = null;
          if (at) addFiles(at.group, p.paths);
        } else {
          drop = at;
        }
      }).then((u) => unlisten.push(u));
    }
    return () => {
      closed = true;
      clearTimeout(liveTimer);
      window.removeEventListener("focus", onFocus);
      window.removeEventListener("keydown", settingsShortcut);
      unlisten.forEach((u) => u());
    };
  });

  function showMenu(ev: MouseEvent, target: { group?: Group; entry?: Entry }) {
    ev.preventDefault();
    ev.stopPropagation();
    shareOpen = false;
    const r = (ev.currentTarget as HTMLElement).getBoundingClientRect();
    // from a ⋯ button: under it; from a right-click: at the pointer
    const [x, y] = ev.type === "contextmenu" ? [ev.clientX, ev.clientY] : [r.left, r.bottom + 4];
    menu = { x: Math.min(x, window.innerWidth - 230), y: Math.min(y, window.innerHeight - 120), ...target };
  }

  // Renaming in place, like Notes or Notion: click the heading, type, Enter (Escape keeps the old name). A talk's
  // heading is the talk's name; a lecture's is its title, and an empty one (or "Lecture 5") goes back to the number.
  let editing = $state<string | null>(null); // id() of the entry whose heading is being edited
  let titleField = $state("");
  const headingOf = (e: Entry) => (e.kind === "event" ? e.course : rowTitle(e));

  function startRename(e: Entry) {
    if (isBusy(e) || e.ready || editing) return;
    titleField = headingOf(e);
    editing = id(e);
  }

  function focusAll(input: HTMLInputElement) {
    input.focus();
    input.select();
  }

  async function finishRename(e: Entry, keep: boolean) {
    if (editing !== id(e)) return;
    editing = null;
    const next = titleField.trim().normalize("NFC");
    if (!keep || next === headingOf(e)) return;
    try {
      if (e.kind === "event") {
        if (!next) return;
        const { name } = await renameCourse(e.course, true, next);
        group = { course: name, event: true };
        selectedId = id({ ...e, course: name });
        changes.renamedCourse(e.course, name, true, followRename(true));
      } else {
        const back = !next || (e.number > 0 && next === t("lib.lectureN", { n: e.number }));
        if (back && !e.title) return;
        const { title } = await renameLecture(e, back ? "" : next);
        changes.renamedLecture(e, e.title ?? "", title ?? "", title ?? rowTitle({ ...e, title: null }));
      }
      await reload();
    } catch (err) {
      notice = { text: t("lib.renameFailed", { error: String(err) }), error: true };
    }
  }

  // A course or talk renamed by Undo or Redo: what the window shows goes along with it
  const followRename = (event: boolean) => (from: string, to: string) => {
    if (!same(group, { course: from, event })) return;
    group = { course: to, event };
    const kind = event ? "event" : "lecture";
    if (selectedId?.startsWith(`${kind}/${from}/`)) selectedId = `${kind}/${to}/${selectedId.slice(kind.length + from.length + 2)}`;
  };

  // ⌘Z / ⇧⌘Z (Ctrl+Z, Ctrl+Y on Windows): the window's last change undone or done again (lib/undo.svelte.ts). It
  // says so for a moment at the bottom, as what changed may be in another course; not while a sheet asks something.
  let toast = $state<{ text: string; error?: boolean } | null>(null);
  let toastTimer: ReturnType<typeof setTimeout> | undefined;
  function say(text: string, error = false) {
    toast = { text, error };
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (toast = null), error ? 6000 : 2400);
  }
  async function undoRedo(redo: boolean) {
    if (ask || editing) return;
    menu = null;
    const done = await step(redo);
    if (!done) return; // one is still under way
    if (!done.step) return say(t(redo ? "undo.nothingToRedo" : "undo.nothing"));
    if (done.error) say(t(redo ? "undo.redoFailed" : "undo.failed", { error: done.error }), true);
    else say(t(redo ? "undo.redone" : "undo.undone", { name: done.step.name }));
    await reload();
  }

  function open(a: Ask) {
    menu = null;
    askError = null;
    askBusy = false;
    field = a.kind === "rename-group" ? a.group.course : a.kind === "rename-lecture" ? a.entry.title ?? "" : "";
    alias = "";
    language = "en";
    ask = a;
  }

  async function answer() {
    if (!ask) return;
    const a = ask;
    askBusy = true;
    askError = null;
    try {
      if (a.kind === "add") {
        const name = field.trim().normalize("NFC");
        const { back } = await addCourse(field, language, alias);
        changes.addedCourse(name, back, language, alias);
        await reload();
        pick({ course: name, event: false });
      } else if (a.kind === "rename-group") {
        const { name } = await renameCourse(a.group.course, a.group.event, field);
        changes.renamedCourse(a.group.course, name, a.group.event, followRename(a.group.event));
        const wasOpen = same(group, a.group);
        await reload();
        if (wasOpen) group = { course: name, event: a.group.event };
      } else if (a.kind === "remove-course") {
        await removeCourse(a.group.course);
        changes.removedCourse(a.group.course);
        await reload();
      } else if (a.kind === "delete-group") {
        const { undo } = await deleteCourse(a.group.course, a.group.event);
        changes.deletedCourse(a.group.course, a.group.event, undo);
        if (same(group, a.group)) group = null;
        await reload();
      } else if (a.kind === "remove-ready") {
        const at = entries.findIndex((e) => id(e) === id(a.entry));
        const { restore } = await removeReady(a.entry);
        changes.removedReady(a.entry, restore, a.entry.ready?.name ?? lectureName(a.entry));
        await reload();
        const next = entries[Math.min(at, entries.length - 1)];
        selectedId = next ? id(next) : null;
      } else if (a.kind === "talk-file") {
        if (!field.trim()) throw t("talk.needsTitle");
        try { localStorage.setItem("talkLanguage", talkLanguage); } catch {}
        const paths = await pickRecordings();
        if (!paths.length) return; // cancelled: the question stays
        ask = null;
        await addFiles({ course: field.trim(), event: true }, paths, talkLanguage);
        return;
      } else if (a.kind === "talk") {
        if (!field.trim()) throw t("talk.needsTitle");
        try { localStorage.setItem("talkLanguage", talkLanguage); } catch {}
        await invoke("start_talk", { title: field, language: talkLanguage });
        follow = true;
      } else if (a.kind === "rename-lecture") {
        const { title } = await renameLecture(a.entry, field);
        changes.renamedLecture(a.entry, a.entry.title ?? "", title ?? "", title ?? rowTitle({ ...a.entry, title: null }));
        await reload();
      } else if (a.kind === "delete-lecture") {
        const at = entries.findIndex((e) => id(e) === id(a.entry));
        const { undo } = await deleteLecture(a.entry);
        changes.deletedLecture(a.entry, undo.moved, lectureName(a.entry));
        await reload();
        const next = entries[Math.min(at, entries.length - 1)];
        selectedId = next ? id(next) : null;
      }
      ask = null;
    } catch (e) {
      askError = String(e);
    } finally {
      askBusy = false;
    }
  }

  // Share Stenny…: the website, where friends get it
  const STENNY_URL = "https://stenny.eu";
  async function shareStenny() {
    try {
      await copyText(STENNY_URL);
    } catch (e) {
      notice = { text: t("lib.copyFailed", { error: String(e), url: STENNY_URL }), error: true };
      return;
    }
    linkCopied = true;
    clearTimeout(copiedTimer);
    copiedTimer = setTimeout(() => (linkCopied = false), 1800);
  }

  const count = (g: Group) => data?.entries.filter((e) => e.course === g.course && (e.kind === "event") === g.event).length ?? 0;
  const lectureName = (e: Entry) =>
    e.title ? t("lib.quoted", { title: e.title }) : e.kind === "event" ? `${e.course} (${prettyDate(e, false)})`
      : t("lib.lectureOfCourse", { lecture: rowTitle(e), course: e.course });

  const prettyDate = (e: Entry, withWeekday = true) => {
    const d = new Date(`${e.date}T12:00:00`);
    if (isNaN(+d)) return e.date;
    const text = d.toLocaleDateString(locale(), { weekday: withWeekday ? "short" : undefined, day: "numeric", month: "short", year: "numeric" });
    const second = e.folder.length > 10 ? ` ${e.folder.slice(10).trim()}` : "";
    return text + second;
  };
  const rowTitle = (e: Entry) => e.title ?? (e.number > 0 ? t("lib.lectureN", { n: e.number }) : prettyDate(e));
  // always there, renamed or not, so a lecture keeps the same line whatever its title
  const number = (e: Entry) => (e.number > 0 ? t("lib.lectureN", { n: e.number }) : null);
  // "1:42:17" → "1 h 42 min": next to a clock time ("16:09") the two mustn't look alike
  const inWords = (seconds: number) => {
    const s = Math.max(0, Math.floor(seconds));
    const [h, m, sec] = [Math.floor(s / 3600), Math.floor(s / 60) % 60, s % 60];
    if (!h && !m) return `${sec} s`;
    return h ? `${h} h${m ? ` ${m} min` : ""}` : `${m} min`;
  };
  const length = (e: Entry) => {
    // the recording the bar shows counts with the bar's clock, from the same status, so the two never differ
    if (e.live && (live.state === "recording" || live.state === "paused") && live.course === e.course
        && (live.kind === "event") === (e.kind === "event") && live.folder === e.folder) return inWords(lectureSeconds(live));
    if (e.live) return inWords(e.live.length_s + (e.live.counting ? Math.max(0, now - loadedAt) / 1000 : 0));
    const parts = e.duration?.split(":").map(Number);
    if (!parts || parts.some(isNaN)) return e.duration;
    const [h, m, sec] = parts.length === 3 ? parts : [0, ...parts];
    return inWords(h * 3600 + m * 60 + sec);
  };
  const rowDetail = (e: Entry) =>
    e.status === "ready" ? [e.kind === "event" ? null : prettyDate(e), t(e.ready?.transcript ? "ready.row.transcript" : "ready.row")].filter(Boolean).join(" · ")
      : [number(e), e.number > 0 || e.title ? prettyDate(e) : e.start, length(e)].filter(Boolean).join(" · ");
  // a recording from a file: the file and its length (its date and language are in the card's sentence)
  const details = (e: Entry) =>
    e.ready ? [e.ready.name, length(e)].filter(Boolean).join(" · ")
      : [number(e), prettyDate(e) + (e.start ? `, ${e.start}` : ""), length(e), languageName(e.language)].filter(Boolean).join(" · ");
  const statusLabel = (status: string) =>
    t((["live", "queued", "finalizing", "ready"].includes(status) ? `lib.status.${status}` : "lib.status.draft") as Key);

  const FORMATS = [
    { id: "pdf", title: "PDF", help: "lib.format.pdf" },
    { id: "docx", title: "Word", help: "lib.format.docx" },
    { id: "md", title: "Markdown", help: "lib.format.md" },
  ] as const;

  async function share(format: string) {
    if (!selected) return;
    shareOpen = false;
    busy = "share";
    notice = null;
    try {
      if (!(await lecturerAgreed(selected, "share"))) return;
      // a PDF is made from the HTML copy (the engine can't paginate)
      const copy = await makeCopy(selected, format === "pdf" ? "html" : format, withSummary && !!selected.summary);
      const path = format === "pdf" ? await makePdf(copy.path) : copy.path;
      notice = { text: t("lib.made", { file: path.split(/[\\/]/).pop() ?? path }), path };
      // the system's share menu (AirDrop, Messages, Mail … / Windows' Share panel), at the Share button
      await shareFiles([path], shareButton!.getBoundingClientRect());
    } catch (e) {
      notice = { text: String(e), error: true };
    } finally {
      busy = null;
    }
  }

  async function finish() {
    if (!selected) return;
    busy = "finish";
    notice = null;
    try {
      // the engine marks the draft "Finishing" before it answers, so one reload shows it, button gone
      await finishNow(selected);
      await reload();
    } catch (e) {
      notice = { text: String(e), error: true };
    } finally {
      busy = null;
    }
  }
</script>

<svelte:window onclick={() => { shareOpen = false; menu = null; langOpen = false; dateOpen = false; }}
               onkeydown={(e) => { if (e.key === "Escape") { shareOpen = false; menu = null; langOpen = false; dateOpen = false; } }}
               onblur={() => (menu = null)} />

{#if settingsOpen}
  <div class="view" in:comeIn out:goAway>
    <Settings start={settingsSection} onclose={() => {
      settingsOpen = false;
      try { sessionStorage.removeItem(OPEN_SETTINGS); } catch {}
      reload();
    }}
              onrenamed={(old, name) => { if (same(group, { course: old, event: false })) group = { course: name, event: false }; }} />
  </div>
{:else}
<div class="view" in:comeIn out:goAway>
<div class="window">
  <aside class="sidebar">
    <div class="titlebar" data-tauri-drag-region></div>
    <div class="brand" data-tauri-drag-region>
      <Figure height={24} />
      <span>Stenny</span>
    </div>

    <nav>
      {#snippet row(g: Group)}
        {@const dropping = drop?.where === "sidebar" && same(drop.group, g)}
        <div class="group-row" class:active={same(g, group)} class:dropping oncontextmenu={(ev) => showMenu(ev, { group: g })}
             data-drop="group" data-course={g.course} data-event={g.event ? "1" : "0"}>
          <button class="group" onclick={() => pick(g)} title={g.course}>{g.course}{#if same(g, recordingGroup)}<span
              class="rec-dot" class:paused={live.state === "paused"} role="img"
              aria-label={live.state === "paused" ? t("activity.paused") : t("activity.recording")}></span>{/if}</button>
          {#if todoGroups.has(groupKey(g))}<span class="todo" role="img" aria-label={t("lib.todo")} title={t("lib.todo")}></span>{/if}
          <button class="more" aria-label={t("lib.optionsFor", { course: g.course })} title={t("lib.options")}
                  onclick={(ev) => showMenu(ev, { group: g })}>
            <svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="3.5" cy="8" r="1.25" /><circle cx="8" cy="8" r="1.25" /><circle cx="12.5" cy="8" r="1.25" /></svg>
          </button>
          {#if dropping}<p class="drop-hint">{t("drop.here", { course: g.course })}</p>{/if}
        </div>
      {/snippet}
      <div class="kicker with-add">
        <span>{t("lib.courses")}</span>
        <button class="add" aria-label={t("lib.addCourse")} title={t("lib.addCourse")} onclick={() => open({ kind: "add" })}>
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 3.5v9M3.5 8h9" /></svg>
        </button>
      </div>
      {#each groups.courses as g (g.course)}{@render row(g)}{/each}
      {#if data && !groups.courses.length}
        <button class="group quiet-add" onclick={() => open({ kind: "add" })}>{t("lib.addFirstCourse")}</button>
      {/if}
      <!-- talks: always there, with a way to record the first one, as for courses. Not only once there is a talk: the
           first was then recorded only from the menu bar's item, which Windows hides behind the ^ arrow, so after a
           fresh install talks were nowhere. Recording one asks for its title here, in this window. -->
      {#if data}
        <div class="kicker with-add talks">
          <span>{t("common.talksEvents")}</span>
          <span class="adds">
            {#if canRecord}
              <button class="add" aria-label={t("lib.recordTalk")} title={t("lib.recordTalk")} onclick={recordTalk}>
                <svg viewBox="0 0 16 16" aria-hidden="true"><circle class="ring" cx="8" cy="8" r="5.25" /><circle class="core" cx="8" cy="8" r="2.25" /></svg>
              </button>
            {/if}
            <!-- a talk from a file (ready.py): its title and language first, then the file; also while one records.
                 Last, at the right edge, so it stays put when the record button goes (only one recording at a time) -->
            <button class="add file" aria-label={t("lib.addFile.talk")} title={t("lib.addFile.talk")} onclick={() => open({ kind: "talk-file" })}>
              <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 1.8h5.2L12.5 5v9.2H4z M9 1.8V5.2h3.5" /><path d="M8.25 7.7v4.1 M6.2 9.75h4.1" /></svg>
            </button>
          </span>
        </div>
        {#each groups.talks as g (g.course + g.event)}{@render row(g)}{/each}
        {#if !groups.talks.length && canRecord}
          <button class="group quiet-add" onclick={recordTalk}>{t("lib.recordTalk")}</button>
        {/if}
      {/if}
    </nav>
    <!-- "Finish setting up Stenny", until courses, the AI step, the connector and the calendar work (lib/SetupChecklist.svelte) -->
    <SetupChecklist courses={data ? groups.courses.length : null} onaddcourse={() => open({ kind: "add" })}
                    onsettings={openSettings} />
    <footer>
      <button class="with-key" onclick={() => openSettings()}>
        <span>{t("lib.settings")}</span><kbd aria-label={t("lib.settings.shortcut")}>{settingsKey}</kbd>
      </button>
      <button onclick={() => invoke("show_feedback")}>{t("lib.feedback")}</button>
      {#if updateVersion}
        <button class="update" onclick={() => invoke("check_updates")}>{t("lib.updateTo", { version: updateVersion })}</button>
      {:else}
        <button onclick={() => invoke("check_updates")}>{t("lib.updates")}</button>
      {/if}
      <!-- copies stenny.eu, where friends get it; says so for a moment -->
      <button class="share-stenny" class:copied={linkCopied} onclick={shareStenny} title={t("lib.shareStenny.title")}
              aria-label={linkCopied ? t("lib.linkCopied") : t("lib.shareStenny.aria")}>
        <span class="icon" aria-hidden="true">
          <svg class="idle" viewBox="0 0 16 16"><path d="M5.5 6H4.5a1 1 0 0 0-1 1v6.5a1 1 0 0 0 1 1h7a1 1 0 0 0 1-1V7a1 1 0 0 0-1-1h-1M8 1.5v8.5M5.5 4 8 1.5 10.5 4" /></svg>
          <svg class="done" viewBox="0 0 16 16"><path d="M3.5 8.5 6.5 11.5 12.5 4.5" /></svg>
        </span>
        <span class="labels">
          <span class="idle">{t("lib.shareStenny")}</span>
          <span class="done">{t("lib.linkCopied")}</span>
        </span>
      </button>
    </footer>
  </aside>

  <div class="content">
  <!-- the window's title bar over the list and detail -->
  <div class="topbar" data-tauri-drag-region></div>
  <!-- what's running, whichever course is open: only while something runs, gone otherwise -->
  {#if bar || barError}
    <div class="activity {bar?.kind ?? 'error'}" transition:barMotion>
      <div class="activity-row" data-tauri-drag-region>
      {#key barFace}
      <div class="face {bar?.kind ?? 'error'}" in:faceIn out:faceOut data-tauri-drag-region>
        {#if barError}
          <span class="sign warn" aria-hidden="true"></span>
          <span class="what warn selectable" title={barError}>{barError}</span>
        {:else if bar?.kind === "suggestion"}
          {@const s = bar}
          <span class="sign hollow" aria-hidden="true"></span>
          <span class="label">{t("activity.calendar")}</span>
          <span class="what" title="{s.course}, {s.range}">{s.course}, {s.range}</span>
          <span class="buttons">
            <button class="bar-button" onclick={() => record({ course: s.course, event: false })}>{t("activity.record")}</button>
          </span>
        {:else if asking && (bar?.kind === "recording" || bar?.kind === "paused")}
          <!-- Delete, asked in the bar: Keep Recording has the focus; Windows puts the action first, macOS last -->
          {@const g = bar.group}
          {@const keep = t("cancelRec.keep")}
          <svg class="sign bin danger" viewBox="0 0 16 16" aria-hidden="true"><path d={BIN} /></svg>
          <span class="what ask">
            <span class="question">{t("cancelRec.title")}</span>
            <span class="sub">{t("activity.deleteText", { time: clock(live), trash: trashName() })}</span>
          </span>
          <span class="buttons" class:windows={onWindows}>
            <button class="bar-button" bind:this={keepButton} onclick={() => (asking = false)}>{keep}</button>
            <button class="bar-button danger" disabled={barBusy} onclick={() => deleteRecording(g)}>{t("cancelRec.delete")}</button>
          </span>
        {:else if bar?.kind === "deleted"}
          {@const g = bar.group}
          <svg class="sign bin" viewBox="0 0 16 16" aria-hidden="true"><path d={BIN} /></svg>
          <span class="what">{t("activity.deleted", { trash: trashName() })}</span>
          <span class="buttons">
            <button class="bar-button" onclick={() => recordAgain(g)}>{t("activity.recordAgain")}</button>
          </span>
        {:else if bar}
          {@const b = bar}
          {@const name = "folder" in b ? barName(b.group, b.folder, b.number) : b.group.course}
          {#if b.kind === "finishing"}
            <svg class="sign doc" viewBox="0 0 16 16" aria-hidden="true"><path d="M4 1.8h5.2L12.5 5v9.2H4z M9 1.8V5.2h3.5 M6 8h4.5 M6 10.5h4.5" /></svg>
            <span class="what" title="{t('activity.finalizing')} · {name}">{t("activity.finalizing")} · {name}</span>
            <!-- how far it is (#37's progress.json, read with the library), when the engine has said -->
            {@const pass = "folder" in b ? barEntry(b.group, b.folder)?.final_pass : null}
            {#if pass}<span class="progress"><FinalPass {pass} inline /></span>{/if}
          {:else if b.kind === "cancelling"}
            <span class="sign cancelling" aria-hidden="true"></span>
            <span class="label">{t("activity.cancelling")}</span>
            <span class="what" title={name}>{name}</span>
          {:else}
            <!-- Starting…, Recording, Paused: one line from the click on, laid out as it will stay; only the label,
                 the dot's colour and the buttons coming alive change, so nothing moves -->
            {@const running = b.kind === "recording" || b.kind === "paused"}
            {@const shown = running ? name : startingName(b.group)}
            <span class="sign {b.kind}" aria-hidden="true"></span>
            <span class="label stack" aria-live="polite">
              <span class="starting" class:on={b.kind === "starting"}>{t("common.starting")}</span>
              <span class="recording" class:on={b.kind === "recording"}>{t("activity.recording")}</span>
              <span class="paused" class:on={b.kind === "paused"}>{t("activity.paused")}</span>
            </span>
            <span class="time">{clock(running ? live : { state: "starting" })}</span>
            {@const note = running ? liveText(live) : null}
            <span class="what" title={note ? `${shown} · ${note.text}` : shown}>{shown}{#if note}<span class="note" in:appear>{" · "}<span
              class:warn={note.warn}>{note.text}</span></span>{/if}</span>
          {/if}
          {#if b.kind !== "cancelling"}
          {@const running = b.kind === "recording" || b.kind === "paused"}
          <span class="buttons">
            <button class="bar-button" onclick={() => showRecording(b.group, "folder" in b ? b.folder : undefined)}>{t("activity.show")}</button>
            {#if b.kind !== "finishing"}
              {@const toggle = b.kind === "paused" ? t("menu.resume") : t("menu.pause")}
              <!-- there from the start, dimmed until the microphone runs -->
              <button class="bar-icon" disabled={barBusy || !running} aria-label={toggle} title={toggle} onclick={() => control("toggle")}>
                {#if b.kind === "paused"}
                  <svg viewBox="0 0 16 16" aria-hidden="true"><path class="fill" d="M5 3.2v9.6l7.6-4.8z" /></svg>
                {:else}
                  <svg viewBox="0 0 16 16" aria-hidden="true"><path class="fill" d="M4.5 3h2.4v10H4.5zM9.1 3h2.4v10H9.1z" /></svg>
                {/if}
              </button>
              <button class="bar-icon" disabled={barBusy || !running} aria-label={t("menu.stop")} title={t("menu.stop")} onclick={() => control("stop")}>
                <svg viewBox="0 0 16 16" aria-hidden="true"><rect class="fill" x="3.5" y="3.5" width="9" height="9" rx="1.5" /></svg>
              </button>
              <!-- Delete, set apart from Stop so neither is hit for the other -->
              <span class="bar-divider" aria-hidden="true"></span>
              <button class="bar-icon bin" disabled={barBusy || !running} aria-label={t("activity.delete")} title={t("activity.delete")}
                onclick={() => (asking = true)}>
                <svg viewBox="0 0 16 16" aria-hidden="true"><path d={BIN} /></svg>
              </button>
            {/if}
          </span>
          {/if}
        {/if}
      </div>
      {/key}
      </div>
    </div>
  {/if}
  <div class="panes" data-drop="content">
  {#if drop?.where === "content"}
    <div class="drop-overlay" transition:fade={{ duration: still() ? 0 : 120 }}>
      <p>{t("drop.here", { course: drop.group.course })}</p>
      <p class="sub">{t("drop.many")}</p>
    </div>
  {/if}
  <section class="list">
    {#if group}
      <!-- start a recording from here, the same way as from the menu bar; only one at a time. Next to it, a
           recording from a file (ready.py), which stays while one records: only one recording, but files any time -->
      <div class="list-top">
        {#if canRecord}
          <button class="record" bind:this={recordButton} transition:fade={{ duration: still() ? 0 : SWAP_MS }}
                  onclick={() => (group!.event ? recordTalk() : record(group!))}>
            <span class="dot" aria-hidden="true"></span>
            <span class="label">{group.event ? t("lib.recordTalk") : t("lib.recordLecture", { n: nextNumber })}</span>
          </button>
        {/if}
        <button class="add-file" aria-label={fileLabel(group)} title={fileLabel(group)} onclick={addFromFile}>
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 1.8h5.2L12.5 5v9.2H4z M9 1.8V5.2h3.5" /><path d="M8.25 7.7v4.1 M6.2 9.75h4.1" /></svg>
        </button>
      </div>
      <div class="kicker list-head">{tn("lib.recordings", entries.length)}</div>
      {#each entries as e (id(e))}
        <button class="row" class:active={id(e) === selectedId} in:fold={!!knownIds && !knownIds.has(id(e))} onclick={() => (selectedId = id(e))}
                oncontextmenu={(ev) => { selectedId = id(e); showMenu(ev, { entry: e }); }}>
          <span class="row-title">{rowTitle(e)}</span>
          {#if isDraft(e)}<span class="status {e.status}">{statusLabel(e.status)}</span>{/if}
          <span class="row-detail">{rowDetail(e)}</span>
          {#if e.status === "finalizing" && e.final_pass}<FinalPass pass={e.final_pass} compact />{/if}
        </button>
      {:else}
        <p class="empty">{t("lib.noRecordings")}</p>
      {/each}
    {/if}
    <div class="bottombar" aria-hidden="true"></div>
  </section>

  <main class="detail">
    <!-- deleting: an icon right after the other actions, like Mail's; it asks first, and it's the Trash -->
    {#snippet trashButton(e: Entry)}
      <button class="trash" aria-label={t("lib.trashButton", { trash: trashName() })}
              title={t("lib.trashButton", { trash: trashName() })}
              onclick={() => open({ kind: "delete-lecture", entry: e })}>
        <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2.8 4.3h10.4 M6.3 4.3V2.8h3.4v1.5 M4.3 4.3l.6 8.6a1 1 0 0 0 1 .9h4.2a1 1 0 0 0 1-.9l.6-8.6 M6.7 6.8v4.6 M9.3 6.8v4.6" /></svg>
      </button>
    {/snippet}
    {#if selected}
      <article>
        <div class="kicker">{selected.kind === "event" ? t("lib.talk") : selected.course}</div>
        <!-- click the heading to rename (see startRename); the pencil only shows while pointing at it -->
        {#if editing === id(selected)}
          {@const e = selected}
          <!-- the field is as wide as its text: a hidden copy of the text (::after) sizes the grid it shares -->
          <div class="title-wrap" data-value={titleField || (e.kind === "event" ? "" : e.number > 0 ? t("lib.lectureN", { n: e.number }) : prettyDate(e))}>
          <input class="title-input" size="1" bind:value={titleField} use:focusAll
                 aria-label={e.kind === "event" ? t("lib.rename.talkName") : t("lib.rename.lectureTitle")}
                 placeholder={e.kind === "event" ? "" : e.number > 0 ? t("lib.lectureN", { n: e.number }) : prettyDate(e)}
                 onkeydown={(ev) => { if (ev.key === "Enter") finishRename(e, true); if (ev.key === "Escape") { ev.stopPropagation(); finishRename(e, false); } }}
                 onblur={() => finishRename(e, true)} />
          </div>
        {:else if isBusy(selected) || selected.ready}
          <h1 class="selectable">{headingOf(selected)}</h1>
        {:else}
          {@const e = selected}
          <h1><button class="title-button" title={t("lib.rename.click")}
              aria-label={t("lib.rename.aria", { heading: headingOf(e) })} onclick={() => startRename(e)}>{headingOf(e)}<svg
              class="pen" viewBox="0 0 16 16" aria-hidden="true"><path d="M10.6 2.6a1.4 1.4 0 0 1 2 0l.8.8a1.4 1.4 0 0 1 0 2L6 12.8 2.8 13.2l.4-3.2z M9.4 3.8l2.8 2.8" /></svg></button></h1>
        {/if}
        <p class="meta" class:file={!!selected.ready}>{details(selected)}</p>
        {#if selected.imported}<p class="imported">{importedNote(selected.imported)}</p>{/if}

        {#if selected.ready}
          <!-- a recording from a file: "Held on Thursday, 6 Nov in English." (both can be changed), then Transcribe;
               nothing is transcribed before. A transcript (#138): where it comes from, "Held on …" (only the date:
               nothing is transcribed), what comes along, then Add. The bin takes it out of Stenny, never the file. -->
          {@const e = selected}
          {@const text = e.ready?.transcript}
          {@const hint = text && !e.ready?.error ? transcriptHint(text) : readyHint(e)}
          {@const editable = e.status !== "finalizing"}
          <div class="draft ready">
            {#if text}
              <p class="source">
                <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 1.8h5.2L12.5 5v9.2H4z M9 1.8V5.2h3.5 M6 8.3h4.5 M6 10.6h4.5" /></svg>
                {sourceLabel(text)}
              </p>
            {/if}
            <div class="sentence">
              {#if e.status !== "ready"}<span class="status {e.status}">{statusLabel(e.status)}</span>{/if}
              {t("ready.held")}
              {#if text}<span class="pick-wrap"><button class="pick" title={t("ready.changeDate")} aria-expanded={dateOpen}
                  bind:this={dateButton} onclick={toggleDate}>{longDate(e)}</button>{#if dateOpen}<DatePicker value={e.date}
                  onclose={closeDate} onpick={(date) => { closeDate(); changeReady(e, { date }); }} />{/if}</span>{longDate(e).endsWith(".") ? "" : "."}
              {:else if editable}<span class="pick-wrap"><button class="pick" title={t("ready.changeDate")} aria-expanded={dateOpen}
                  bind:this={dateButton} onclick={toggleDate}>{longDate(e)}</button>{#if dateOpen}<DatePicker value={e.date}
                  onclose={closeDate} onpick={(date) => { closeDate(); changeReady(e, { date }); }} />{/if}</span>
                <span class="pick-wrap"><button class="pick" title={t("ready.changeLanguage")}
                  onclick={(ev) => { ev.stopPropagation(); dateOpen = false; langOpen = !langOpen; }}>{languageIn(e.language)}</button>{#if langOpen}<div
                  class="menu" role="menu" use:keepInside>
                  {#each e.kind === "event" ? TALK_LANGUAGES : READY_LANGUAGES as code}
                    <button role="menuitem" class:on={code === e.language}
                            onclick={() => { langOpen = false; if (code !== e.language) changeReady(e, { language: code }); }}>
                      <span>{languageName(code)}</span>
                    </button>
                  {/each}
                </div>{/if}</span>.{:else}<strong>{longDate(e)}</strong> {languageIn(e.language)}.{/if}
            </div>
            {#if hint}<p class="ready-hint" class:error={hint.error}>{hint.text}</p>{/if}
            {#if e.status === "finalizing" && e.final_pass}<FinalPass pass={e.final_pass} />{/if}
            {#if editable}
              <div class="ready-actions">
                {#if text}
                  <button class="pill primary small" onclick={() => addTranscript(e)} disabled={busy === "transcribe"}>
                    {t("ready.add")}
                  </button>
                {:else if e.status === "ready"}
                  <button class="pill primary small" onclick={() => transcribe(e)} disabled={busy === "transcribe"}>
                    {busy === "transcribe" ? t("common.starting") : t("ready.transcribe")}
                  </button>
                {:else}
                  <button class="pill small" onclick={() => transcribe(e, true)} disabled={busy === "transcribe"}>
                    {busy === "transcribe" ? t("common.starting") : t("ready.now")}
                  </button>
                {/if}
                <button class="trash" aria-label={t("ready.remove")} title={t("ready.remove")}
                        onclick={() => open({ kind: "remove-ready", entry: e })}>
                  <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2.8 4.3h10.4 M6.3 4.3V2.8h3.4v1.5 M4.3 4.3l.6 8.6a1 1 0 0 0 1 .9h4.2a1 1 0 0 0 1-.9l.6-8.6 M6.7 6.8v4.6 M9.3 6.8v4.6" /></svg>
                </button>
              </div>
            {/if}
          </div>
        {:else if isDraft(selected)}
          <div class="draft">
            <p>
              <!-- while it records, the bar, its row and the sidebar's dot say so already -->
              {#if selected.status !== "live"}<span class="status {selected.status}">{statusLabel(selected.status)}</span>{/if}
              <!-- a low battery or memory pauses the text so far: said calmly, the recording goes on -->
              {selected.live?.warning || (selected.draft_note ?? t("lib.comesLater"))}
            </p>
            {#if selected.status === "finalizing" && selected.final_pass}<FinalPass pass={selected.final_pass} />{/if}
            {#if selected.status === "queued"}
              <button class="pill small" onclick={finish} disabled={busy === "finish"}>
                {busy === "finish" ? t("common.starting") : t("lib.finishNow")}
              </button>
            {/if}
            {#if !isBusy(selected)}{@render trashButton(selected)}{/if}
          </div>
        {/if}

        {#if !isDraft(selected)}
        <div class="actions">
          <div class="share-wrap">
            <button class="pill primary" disabled={busy === "share"} bind:this={shareButton}
                    onclick={(ev) => { ev.stopPropagation(); shareOpen = !shareOpen; }}>
              {busy === "share" ? t("lib.preparing") : t("lib.share")}
            </button>
            {#if shareOpen}
              <div class="menu" role="menu">
                {#each FORMATS as f}
                  <button role="menuitem" onclick={() => share(f.id)}>
                    <span>{f.title}</span><small>{t(f.help)}</small>
                  </button>
                {/each}
              </div>
            {/if}
          </div>
          <button class="pill" onclick={() => openTranscript(selected!.transcript!)}>{t("lib.openTranscript")}</button>
          <button class="pill" onclick={() => reveal(selected!.transcript!)}>{revealLabel()}</button>
          {@render trashButton(selected)}
        </div>
        {/if}
        {#if selected.summary && !isDraft(selected)}
          <label class="check">
            <input type="checkbox" bind:checked={withSummary} /> {t("lib.summaryOnTop")}
          </label>
        {/if}
        {#if notice}
          <p class="notice" class:error={notice.error}>
            {notice.text}{#if notice.path}. <button class="link" onclick={() => reveal(notice!.path!)}>{revealLabel()}</button>{/if}
          </p>
        {/if}

        <hr />

        {#if selected.ready?.transcript}
          <div class="kicker">{t("ready.beginning")}</div>
          <div class="summary preview selectable">
            {#each selected.ready.transcript.preview as p}
              <p>{#if p.start}<span class="ts">{p.start}</span> {/if}{p.text}</p>
            {/each}
          </div>
        {:else if selected.ready}
          <p class="quiet">{t("ready.later")}</p>
        {:else if summary === undefined}
          <p class="quiet" class:hidden={!slow}>{t("common.loading")}</p>
        {:else if isDraft(selected)}
          {#if progress}
            <div class="kicker">{t("lib.soFar")}</div>
            <div class="summary selectable">{@html renderMarkdown(progress)}</div>
          {:else}
            <!-- live: the text comes as the recording goes on, unless that is switched off or paused (low battery) -->
            <p class="quiet">{t("lib.nothingYet")} {selected.status === "live" && (selected.live?.transcribing ?? true)
              ? t("lib.nothingYet.live") : t("lib.nothingYet.later")}</p>
          {/if}
        {:else if summary}
          <div class="kicker">{t("lib.summary")}</div>
          <div class="summary selectable">{@html renderMarkdown(summary)}</div>
        {:else}
          <p class="quiet">{selected.kind === "event" ? t("lib.noSummary.event") : t("lib.noSummary.lecture")}</p>
        {/if}
      </article>
    {:else if failed}
      <div class="center">
        <p class="big">{t("lib.readFailed")}</p>
        <p class="quiet selectable">{failed}</p>
        <button class="pill" onclick={() => reload()}>{t("lib.tryAgain")}</button>
      </div>
    {:else if data && group}
      <div class="center">
        <p class="big">{t("lib.emptyCourse", { course: group.course })}</p>
        <p class="quiet">{t("lib.emptyCourse.hint", { button: t("lib.recordLecture", { n: nextNumber }) })}</p>
      </div>
    {:else if !data}
      <div class="center"><p class="quiet">{t("common.loading")}</p></div>
    {/if}
    <div class="bottombar" aria-hidden="true"></div>
  </main>
  </div>
  </div>
</div>
</div>
{/if}

{#if menu}
  <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
  <div class="menu floating" role="menu" style="left: {menu.x}px; top: {menu.y}px" onclick={(ev) => ev.stopPropagation()}>
    {#if menu.group}
      {@const g = menu.group}
      <button role="menuitem" onclick={() => open({ kind: "rename-group", group: g })}>
        <span>{t("lib.menu.rename")}</span>
      </button>
      {#if !g.event}
        <button role="menuitem" onclick={() => open({ kind: "remove-course", group: g })}>
          <span>{t("lib.menu.removeCourse")}</span>
        </button>
      {/if}
      <div class="menu-line"></div>
      <button role="menuitem" class="danger" onclick={() => open({ kind: "delete-group", group: g })}>
        <span>{g.event ? t("lib.menu.deleteTalk") : t("lib.menu.deleteCourse")}</span>
      </button>
    {:else if menu.entry}
      {@const e = menu.entry}
      {#if isBusy(e)}
        <p class="menu-note">{e.status === "live" ? t("lib.menu.stillRecording") : t("lib.menu.beingMade")}</p>
      {:else if e.ready}
        <button role="menuitem" class="danger" onclick={() => open({ kind: "remove-ready", entry: e })}>
          <span>{t("ready.remove")}</span>
        </button>
      {:else}
        <button role="menuitem" onclick={() => open({ kind: "rename-lecture", entry: e })}>
          <span>{t("lib.menu.rename")}</span>
        </button>
        <button role="menuitem" class="danger" onclick={() => open({ kind: "delete-lecture", entry: e })}>
          <span>{t("lib.menu.moveToTrash", { trash: trashName() })}</span>
        </button>
      {/if}
    {/if}
  </div>
{/if}

{#if ask}
  {#if ask.kind === "add"}
    <Dialog title={t("add.title")} confirm={t("add.confirm")} busy={askBusy} error={askError} text={t("add.text")}
            oncancel={() => (ask = null)} onconfirm={answer}>
      <label for="course-name">{t("add.name")}</label>
      <input id="course-name" bind:value={field} placeholder={t("add.namePlaceholder")} autocomplete="off" spellcheck="false" />
      <label for="course-language">{t("common.language")}</label>
      <select id="course-language" bind:value={language}>
        {#each LANGUAGES as code}<option value={code}>{languageName(code)}</option>{/each}
      </select>
      <label for="course-alias">{t("add.alias")}</label>
      <input id="course-alias" bind:value={alias} placeholder={t("add.aliasPlaceholder")} autocomplete="off" spellcheck="false" />
    </Dialog>
  {:else if ask.kind === "rename-group"}
    <Dialog title={ask.group.event ? t("renameGroup.title.event") : t("renameGroup.title.course")} confirm={t("common.rename")}
            busy={askBusy} error={askError}
            text={ask.group.event ? t("renameGroup.text.event") : t("renameGroup.text.course")}
            oncancel={() => (ask = null)} onconfirm={answer}>
      <input bind:value={field} aria-label={t("renameGroup.aria")} autocomplete="off" spellcheck="false" />
    </Dialog>
  {:else if ask.kind === "remove-course"}
    {@const n = count(ask.group)}
    <Dialog title={t("remove.title", { course: ask.group.course })} confirm={t("remove.confirm")} busy={askBusy} error={askError}
            text={t(n === 0 ? "remove.text.none" : n === 1 ? "remove.text.one" : "remove.text.other", { n })}
            oncancel={() => (ask = null)} onconfirm={answer} />
  {:else if ask.kind === "delete-group"}
    {@const n = count(ask.group)}
    {@const what = ask.group.event ? "event" : "course"}
    <Dialog title={t("deleteGroup.title", { name: ask.group.course })} confirm={t(`deleteGroup.confirm.${what}`)} danger
            busy={askBusy} error={askError}
            text={t(`deleteGroup.text.${what}.${n === 0 ? "none" : n === 1 ? "one" : "other"}`, { n, trash: trashName() })}
            oncancel={() => (ask = null)} onconfirm={answer} />
  {:else if ask.kind === "rename-lecture"}
    {@const n = ask.entry.number}
    <Dialog title={n > 0 ? t("renameLecture.title.number", { n }) : t("renameLecture.title.other")} confirm={t("common.rename")}
            busy={askBusy} error={askError}
            text={n > 0 ? t("renameLecture.text.number", { n }) : t("renameLecture.text.other")}
            oncancel={() => (ask = null)} onconfirm={answer}>
      <input bind:value={field} aria-label={t("renameLecture.aria")} placeholder={t("renameLecture.placeholder")} autocomplete="off" />
    </Dialog>
  {:else if ask.kind === "remove-ready"}
    <Dialog title={t("removeReady.title")} confirm={t("removeReady.confirm")} danger busy={askBusy} error={askError}
            text={t(ask.entry.ready?.transcript ? "removeReady.text.transcript" : "removeReady.text", { name: lectureName(ask.entry) })}
            oncancel={() => (ask = null)} onconfirm={answer} />
  {:else if ask.kind === "talk" || ask.kind === "talk-file"}
    {@const fromFile = ask.kind === "talk-file"}
    <Dialog title={fromFile ? t("talkFile.title") : t("talk.title")} confirm={fromFile ? t("talkFile.choose") : t("talk.start")}
            busy={askBusy} error={askError} text={t("talk.lead")}
            oncancel={() => (ask = null)} onconfirm={answer}>
      <input bind:value={field} oninput={() => (askError = null)} aria-label={t("talk.placeholder")}
             placeholder={t("talk.placeholder")} autocomplete="off" />
      <div class="talk-language">
        <span class="label">{t("common.language")}</span>
        <div class="segmented" role="radiogroup" aria-label={t("common.language")}>
          {#each TALK_LANGUAGES as code}
            <button type="button" role="radio" aria-checked={talkLanguage === code} class:on={talkLanguage === code}
                    onclick={() => (talkLanguage = code)}>{languageName(code)}</button>
          {/each}
        </div>
      </div>
      <p class="talk-hint">
        {talkLanguage === "mixed" ? t("talk.mixed") : t("talk.whole", { language: languageName(talkLanguage) ?? talkLanguage })}
      </p>
    </Dialog>
  {:else if ask.kind === "delete-lecture"}
    <Dialog title={t("deleteLecture.title", { name: lectureName(ask.entry), trash: trashName() })}
            confirm={t("deleteLecture.confirm", { trash: trashName() })} danger busy={askBusy} error={askError}
            text={t(ask.entry.kind === "lecture" ? "deleteLecture.text.lecture" : "deleteLecture.text.event", { trash: trashName() })}
            oncancel={() => (ask = null)} onconfirm={answer} />
  {/if}
{/if}

{#if toast}
  <div class="toast" class:error={toast.error} role="status" transition:fade={{ duration: still() ? 0 : 160 }}>{toast.text}</div>
{/if}

<style>
  /* The library: the sidebar and the list on the canvas, the open lecture on a white card beside them, like the
     docs on stenny.eu. Library and Settings fill the window; both are there for a moment while one dissolves into
     the other. */
  .view { position: fixed; inset: 0; background: var(--canvas); }
  .window { display: grid; grid-template-columns: 224px minmax(0, 1fr); height: 100vh; }
  .titlebar { height: var(--titlebar); flex: none; }
  /* the list and detail under one title bar, the activity bar between them and it */
  .content { display: flex; flex-direction: column; min-width: 0; min-height: 0; }
  .topbar { height: var(--titlebar); flex: none; }
  .panes { display: grid; grid-template-columns: 284px minmax(0, 1fr); flex: 1; min-height: 0; padding: 0 12px 12px 0; }
  /* the scrolling columns keep a solid band at the bottom, so text never runs into a rounded corner */
  .bottombar { position: sticky; bottom: 0; height: 16px; flex: none; background: var(--canvas); z-index: 5; }
  .list > .bottombar { margin: 0 -12px; }
  .detail > .bottombar { background: var(--surface); }

  /* Sidebar: like the docs' page list, the open course in soft blue */
  .sidebar { display: flex; flex-direction: column; min-height: 0; }
  .brand { display: flex; align-items: center; gap: 9px; padding: 4px 22px 22px; color: var(--ink); }
  .brand span { font-size: 22px; font-weight: 500; letter-spacing: -.04em; color: var(--ink); }
  nav { overflow-y: auto; padding: 0 12px 20px; flex: 1; scrollbar-width: thin; }
  footer { padding: 10px 12px 14px; border-top: 1px solid var(--hairline); margin: 0 12px; display: flex; flex-direction: column; }
  footer button { border: 0; background: none; text-align: left; padding: 5px 10px; margin: 0 -12px; color: var(--muted); border-radius: 8px; }
  footer button:hover { color: var(--ink); background: var(--sunken); }
  footer .update { color: var(--accent); font-weight: 500; }
  footer .update:hover { color: var(--accent-hover); }
  /* Settings… with its shortcut on the right, like in a menu */
  footer .with-key { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
  footer kbd { font: 500 11px/1 var(--mono); color: var(--ink-2); background: var(--sunken); border-radius: 5px; padding: 3px 6px; }
  footer button:hover kbd { background: var(--surface); }
  /* Share Stenny: the share symbol and label turn into a check and "Link copied", crossfading in place */
  footer .share-stenny { display: flex; align-items: center; gap: 6px; }
  .share-stenny .icon, .share-stenny .labels { display: grid; }
  .share-stenny .icon > *, .share-stenny .labels > * { grid-area: 1 / 1; transition: opacity 0.22s ease, transform 0.22s ease; }
  .share-stenny svg { width: 14px; height: 14px; fill: none; stroke: currentColor; stroke-width: 1.4; stroke-linecap: round; stroke-linejoin: round; }
  .share-stenny .done { opacity: 0; transform: translateY(4px); }
  .share-stenny.copied { color: var(--good); }
  .share-stenny.copied .idle { opacity: 0; transform: translateY(-4px); }
  .share-stenny.copied .done { opacity: 1; transform: none; }
  @media (prefers-reduced-motion: reduce) {
    .share-stenny .icon > *, .share-stenny .labels > * { transition: none; transform: none; }
  }
  .kicker { font-size: 11.5px; letter-spacing: .06em; text-transform: uppercase; color: var(--muted); font-weight: 500; }
  nav .kicker { padding: 18px 10px 6px; }
  nav .kicker:first-of-type { padding-top: 0; }
  .group {
    display: block; width: 100%; text-align: left; border: 0; background: none; padding: 6px 10px; border-radius: 8px;
    font-size: 14px; line-height: 1.3; color: var(--ink-2); text-wrap: pretty; hyphens: auto; overflow-wrap: break-word;
  }
  .group-row { position: relative; border-radius: 8px; margin-bottom: 1px; }
  .group-row:hover { background: var(--sunken); }
  .group-row:hover .group { color: var(--ink); }
  .group-row.active { background: var(--accent-soft); }
  .group-row.active .group { color: var(--accent); font-weight: 500; }
  .group-row .group { padding-right: 28px; }
  .more, .add {
    position: absolute; right: 4px; top: 50%; transform: translateY(-50%); border: 0; background: none;
    color: var(--muted); width: 22px; height: 22px; border-radius: 6px; padding: 0;
    display: grid; place-items: center;  /* drawn icons, so they sit in the middle (text glyphs sit on the baseline) */
  }
  .more svg, .add svg { width: 14px; height: 14px; display: block; }
  .more svg { fill: currentColor; }
  .add svg { fill: none; stroke: currentColor; stroke-width: 1.6; stroke-linecap: round; }
  .more { opacity: 0; }
  .group-row:hover .more, .more:focus-visible { opacity: 1; }
  .group-row.active .more { color: var(--accent); }
  .more:hover, .add:hover { color: var(--ink); background: color-mix(in srgb, var(--ink) 8%, transparent); }
  /* "Courses" and its +: the + centred on the label's line, its right edge where the rows' ⋯ sits */
  nav .kicker.with-add { display: flex; align-items: center; justify-content: space-between; padding-bottom: 7px; }
  /* no negative margin above: the list scrolls, and its edge would cut the top of the hover box off */
  .add { position: static; transform: none; width: 20px; height: 20px; margin: 0 -6px 0 0; flex: none; }
  .quiet-add { color: var(--muted); }
  .quiet-add:hover { color: var(--accent); }
  /* Talks & events' record button: a ring with a dot, where the courses have their + */
  .talks .add svg .ring { stroke-width: 1.3; }
  .talks .adds { display: flex; align-items: center; gap: 8px; }
  .talks .add.file svg { stroke-width: 1.2; stroke-linejoin: round; }
  .talks .add.file svg circle { fill: currentColor; stroke: none; }
  .talks .add svg .core { fill: currentColor; stroke: none; }
  /* the course that records: a small red dot after its name, blinking (hollow and orange while paused) */
  .rec-dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; background: var(--rec); margin-left: 7px; vertical-align: 1px; animation: blink 1.4s ease-in-out infinite; }
  .rec-dot.paused { background: none; box-shadow: inset 0 0 0 1.5px var(--warn); animation: none; }

  /* The activity bar: what's running, across the list and detail, on a white strip of its own. One line; long
     names end in "…", the time and the buttons always stay. Besides the recording dot's blink, only a start moves:
     amber turns red and the buttons fade in. */
  .activity { flex: none; display: flex; flex-direction: column; }  /* a flex box keeps the strip's margin in its height */
  .activity-row {
    display: grid; height: 46px; margin: 0 12px 12px 12px; padding: 0 8px 0 16px;
    white-space: nowrap; background: var(--surface); border-radius: 14px; box-shadow: var(--shadow-sm);
  }
  /* what the bar says, one line; the one going away fades out in the same cell while the new one fades in */
  .face { grid-area: 1 / 1; display: flex; align-items: center; gap: 10px; min-width: 0; }
  .activity .sign {
    width: 8px; height: 8px; border-radius: 50%; flex: none; background: var(--rec);
    transition: background-color .24s ease, box-shadow .24s ease;  /* Starting… (amber) turns into Recording (red) */
  }
  .activity .sign.recording { animation: blink 1.4s ease-in-out infinite; }
  .activity .sign.paused, .activity .sign.hollow { background: none; box-shadow: inset 0 0 0 1.5px var(--warn); }
  .activity .sign.hollow { box-shadow: inset 0 0 0 1.5px var(--accent); }
  .activity .sign.starting, .activity .sign.warn { background: var(--warn); }
  .activity .sign.cancelling { background: var(--muted); }
  .activity svg.sign { width: 16px; height: 16px; border-radius: 0; background: none; fill: none; stroke: var(--ink-2); stroke-width: 1.2; stroke-linejoin: round; }
  .activity .label { flex: none; font-size: 11px; font-weight: 600; letter-spacing: .06em; text-transform: uppercase; color: var(--rec); }
  /* Starting… → Recording → Paused: all three in one cell (as wide as the widest), the one that's on in focus */
  .label.stack { display: grid; }
  .label.stack > span {
    grid-area: 1 / 1; opacity: 0; filter: blur(4px);
    transition: opacity .32s cubic-bezier(.2, 0, 0, 1), filter .32s cubic-bezier(.2, 0, 0, 1);
  }
  .label.stack > span.on { opacity: 1; filter: none; }
  .label.stack > .starting, .label.stack > .paused { color: var(--warn); }
  .face.paused .label:not(.stack), .face.starting .label:not(.stack) { color: var(--warn); }
  .face.suggestion .label { color: var(--accent); }
  .face.cancelling .label { color: var(--muted); }
  .activity .time { flex: none; font: 500 13px var(--mono); font-variant-numeric: tabular-nums; background: var(--sunken); border-radius: 999px; padding: 3px 9px; }
  .activity .what { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; color: var(--ink-2); }
  .activity .warn { color: var(--warn); }
  .activity .progress { flex: none; }
  .activity .buttons { flex: none; display: flex; align-items: center; gap: 6px; margin-left: auto; }
  .bar-button {
    border: 0; background: var(--surface); box-shadow: inset 0 0 0 1px var(--hairline); border-radius: 8px;
    min-height: 30px; padding: 0 12px; font-size: 12.5px; font-weight: 500;
  }
  .bar-icon {
    width: 30px; height: 30px; padding: 0; border-radius: 8px; border: 0; background: var(--surface);
    box-shadow: inset 0 0 0 1px var(--hairline); display: grid; place-items: center; color: var(--ink-2);
  }
  .bar-icon svg { width: 12px; height: 12px; display: block; }
  .bar-icon .fill { fill: currentColor; }
  .bar-button:hover, .bar-icon:hover:not(:disabled) { background: var(--sunken); color: var(--ink); }
  .bar-icon:disabled { opacity: 0.55; }
  .bar-icon, .bar-button { transition: opacity .3s ease, background .15s ease, color .15s ease; }
  /* Delete: a bin apart from the others, red only under the pointer; asked in the bar with a red Delete Recording */
  .bar-divider { width: 1px; height: 20px; margin: 0 4px; background: var(--hairline); }
  .bar-icon.bin svg, .activity svg.bin { fill: none; stroke: currentColor; stroke-width: 1.3; stroke-linecap: round; stroke-linejoin: round; }
  .bar-icon.bin svg { width: 14px; height: 14px; }
  .bar-icon.bin:hover:not(:disabled) { color: var(--rec); box-shadow: inset 0 0 0 1px var(--rec); background: var(--surface); }
  .activity svg.bin { stroke: var(--muted); }
  .activity svg.bin.danger { stroke: var(--rec); }
  .activity .ask { display: flex; flex-direction: column; line-height: 1.25; }
  .activity .ask .question { font-weight: 600; color: var(--ink); overflow: hidden; text-overflow: ellipsis; }
  .activity .ask .sub { font-size: 12px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; }
  .activity .buttons.windows { flex-direction: row-reverse; }
  .bar-button.danger { background: var(--rec); color: #fff; box-shadow: none; }
  .bar-button.danger:hover:not(:disabled) { background: var(--rec); filter: brightness(0.92); color: #fff; }
  @media (prefers-reduced-motion: reduce) {
    .activity .sign.recording, .rec-dot { animation: none; }
    .activity .sign, .label.stack > span, .bar-icon, .bar-button { transition: none; }
  }

  /* Record Lecture n, at the top of a course's list, and the round file button next to it (it stays, right-aligned,
     while Record is gone during a recording) */
  .list-top { display: flex; justify-content: flex-end; gap: 8px; margin: 0 0 18px; }
  .record {
    display: flex; align-items: center; gap: 10px; flex: 1; min-width: 0; padding: 0 14px; min-height: 40px;
    text-align: left; border: 0; background: var(--surface); border-radius: var(--r-row); font-weight: 500;
    box-shadow: inset 0 0 0 1px var(--hairline); transition: background .15s ease;
  }
  .record .label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .record:hover, .add-file:hover { background: var(--sunken); }
  .record .dot { width: 9px; height: 9px; border-radius: 50%; background: var(--rec); flex: none; }
  .add-file {
    width: 40px; height: 40px; flex: none; padding: 0; border: 0; border-radius: 50%; background: var(--surface);
    box-shadow: inset 0 0 0 1px var(--hairline); color: var(--ink-2); display: grid; place-items: center;
    transition: background .15s ease;
  }
  .add-file svg { width: 17px; height: 17px; fill: none; stroke: currentColor; stroke-width: 1.25; stroke-linejoin: round; stroke-linecap: round; }
  .add-file svg circle { fill: currentColor; stroke: none; }

  /* Dropping files: the list and lecture for the course shown, or a course in the sidebar, in soft blue with a
     dashed edge and where they'll go */
  .panes { position: relative; }
  .drop-overlay {
    position: absolute; inset: 0 12px 12px 0; z-index: 20; pointer-events: none; display: flex; flex-direction: column;
    align-items: center; justify-content: center; gap: 6px; text-align: center; padding: 24px;
    border-radius: var(--r-card); border: 1.5px dashed var(--accent);
    background: color-mix(in srgb, var(--accent-soft) 88%, transparent); color: var(--accent);
  }
  .drop-overlay p { margin: 0; font-size: 17px; font-weight: 600; letter-spacing: -.02em; }
  .drop-overlay .sub { font-size: 13px; font-weight: 400; letter-spacing: 0; color: var(--ink-2); }
  .group-row.dropping { background: var(--accent-soft); box-shadow: inset 0 0 0 1.5px var(--accent); }
  .group-row.dropping .group { color: var(--accent); }
  .drop-hint { margin: 0; padding: 0 10px 6px; font-size: 12px; color: var(--accent); }

  /* List */
  .list { overflow-y: auto; padding: 0 12px; scrollbar-width: thin; }  /* the bottom band is its end space */
  .list-head { padding: 0 12px 8px; }
  .row {
    display: grid; grid-template-columns: 1fr auto; align-items: baseline; gap: 3px 8px; width: 100%; text-align: left;
    border: 0; background: none; padding: 10px 12px; border-radius: var(--r-row); margin-bottom: 2px;
    transition: background .15s ease;
  }
  .row:hover { background: var(--sunken); }
  .row.active { background: var(--surface); box-shadow: var(--shadow-sm); }
  .row-title { font-size: 15px; font-weight: 500; letter-spacing: -.01em; }
  .row-detail { grid-column: 1 / -1; color: var(--muted); font-size: 12px; font-variant-numeric: tabular-nums; }
  .empty { color: var(--muted); padding: 0 12px; font-size: 14px; }
  .todo { width: 8px; height: 8px; border-radius: 50%; background: var(--accent); flex: none; }
  /* a course with something left to do (needsYou): a dot where the ⋯ sits; pointing at the course shows the ⋯ */
  .group-row .todo { position: absolute; right: 11.5px; top: 50%; width: 7px; height: 7px; transform: translateY(-50%); pointer-events: none; transition: opacity .15s ease; }
  .group-row:hover .todo, .group-row:focus-within .todo { opacity: 0; }

  .status { font-size: 11px; font-weight: 600; letter-spacing: .05em; text-transform: uppercase; color: var(--warn); white-space: nowrap; }
  .status::before { content: ""; display: inline-block; width: 6px; height: 6px; border-radius: 50%; background: currentColor; margin-right: 5px; vertical-align: 1px; }
  .status.live { color: var(--rec); }
  .status.ready { color: var(--accent); }  /* waiting for the student (needsYou), not for Stenny */
  .status.live::before { animation: blink 1.4s ease-in-out infinite; }
  @media (prefers-reduced-motion: reduce) { .status.live::before { animation: none; } }

  /* Detail: the open lecture on a white card */
  /* above the list's bottom band, so its shadow falls on the list evenly */
  .detail { position: relative; z-index: 6; overflow-y: auto; min-width: 0; background: var(--surface); border-radius: var(--r-card); box-shadow: var(--shadow); }
  /* the page fills the card, whatever the window's width; a word or link too long for a narrow window breaks
     rather than pushing the page sideways */
  article { padding: 30px 44px 48px; overflow-wrap: break-word; }
  h1 { font-size: 32px; line-height: 1.1; font-weight: 600; letter-spacing: -.035em; margin: 8px 0 8px; }
  .meta { color: var(--muted); margin: 0; font-variant-numeric: tabular-nums; }
  .meta.file { font: 12.5px var(--mono); overflow-wrap: anywhere; }

  /* a recording from a file, ready to transcribe: its date and language as soft links in the sentence */
  .draft .sentence { font-size: 14.5px; line-height: 1.6; }
  .pick-wrap { position: relative; display: inline-block; }
  .pick {
    font: inherit; color: var(--accent); font-weight: 500; border: 0; background: none; padding: 0 1px; margin: 0;
    border-radius: 5px; text-decoration: underline dashed color-mix(in srgb, var(--accent) 50%, transparent);
    text-underline-offset: 3px;
  }
  .pick:hover { background: var(--accent-soft); }
  .pick-wrap .menu { min-width: 180px; }
  .pick-wrap .menu button.on { color: var(--accent); font-weight: 500; }
  .ready-hint { margin-top: 4px !important; font-size: 13px !important; color: var(--muted); }
  .ready-hint.error { color: var(--rec); }
  .ready-actions { display: flex; align-items: center; gap: 4px; margin-top: 12px; }
  .ready-actions .pill, .ready-actions .trash { margin: 0; }
  /* a transcript's card: where it comes from, above the sentence */
  .draft .source { display: flex; align-items: center; gap: 6px; margin: 0 0 6px; font-size: 12.5px; color: var(--muted); }
  .draft .source svg { width: 14px; height: 14px; flex: none; fill: none; stroke: currentColor; stroke-width: 1.2; stroke-linecap: round; stroke-linejoin: round; }
  .summary.preview { color: var(--ink-2); }
  .summary.preview .ts { margin: 0 4px 0 0; }
  /* an imported lecture: the note it carries, quietly under its details */
  .imported { margin: 10px 0 0; padding: 8px 12px; border-radius: var(--r-row); background: var(--sunken); color: var(--ink-2); font-size: 13px; line-height: 1.5; max-width: 46rem; }
  .ready-actions .trash { width: 26px; height: 26px; border-radius: 8px; margin-left: 4px; }
  .ready-actions .trash svg { width: 14px; height: 14px; }

  .draft { margin-top: 22px; padding: 14px 16px; border-radius: 14px; background: var(--sunken); }
  .draft p { margin: 0; font-size: 14.5px; line-height: 1.5; }
  .draft .status { margin-right: 6px; }
  .draft .pill, .draft .trash { margin-top: 12px; }
  /* the small pill's size here ("Make final transcript now"), so the two buttons stand equally tall */
  .draft .trash { margin-left: 4px; vertical-align: top; width: 26px; height: 26px; border-radius: 8px; }
  .draft .trash svg { width: 14px; height: 14px; }

  /* the heading renames in place: pointing at it shows a soft background and a faint pencil, clicking edits it */
  .title-button {
    font: inherit; letter-spacing: inherit; color: inherit; text-align: left; border: 0; background: none;
    padding: 0 8px; margin: 0 -8px; border-radius: 10px; cursor: text; max-width: calc(100% + 16px);
  }
  .title-button:hover, .title-button:focus-visible { background: var(--sunken); }
  .pen {
    display: inline-block; width: 16px; height: 16px; margin-left: 10px; vertical-align: 4px; opacity: 0;
    fill: none; stroke: var(--muted); stroke-width: 1.3; stroke-linecap: round; stroke-linejoin: round; transition: opacity 0.15s;
  }
  .title-button:hover .pen, .title-button:focus-visible .pen { opacity: 1; }
  /* exactly where the heading is: a block like the h1 (so its margin meets the kicker's the same way), and 1px less
     margin on each side to make up for the field's border, so neither the title nor the line below moves */
  .title-wrap {
    display: grid; width: fit-content; max-width: calc(100% + 16px); margin: 7px -8px 7px;
    font-size: 32px; line-height: 1.1; font-weight: 600; letter-spacing: -.035em;
  }
  .title-wrap::after, .title-input {
    grid-area: 1 / 1; font: inherit; letter-spacing: inherit; padding: 0 7px; border: 1px solid transparent; min-width: 0;
  }
  .title-wrap::after { content: attr(data-value) "\00a0"; visibility: hidden; white-space: pre; overflow: hidden; }
  .title-input {
    width: 100%; border-color: var(--hairline); border-radius: 10px; background: var(--surface); color: var(--ink); outline: none;
  }
  .title-input:focus { border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }

  /* deleting: a square icon button in the actions' row, grey until pointed at */
  .trash {
    width: 32px; height: 32px; padding: 0; flex: none; border-radius: var(--r-ctl); display: inline-grid; place-items: center;
    border: 0; background: var(--surface); box-shadow: inset 0 0 0 1px var(--hairline); color: var(--muted);  /* as tall as the buttons beside it */
  }
  .trash svg { display: block; width: 16px; height: 16px; fill: none; stroke: currentColor; stroke-width: 1.3; stroke-linecap: round; stroke-linejoin: round; }
  .trash:hover { color: var(--rec); background: color-mix(in srgb, var(--rec) 8%, var(--surface)); }

  .actions { display: flex; gap: 8px; margin-top: 22px; flex-wrap: wrap; }
  .share-wrap { position: relative; }
  .menu {
    position: absolute; top: calc(100% + 6px); left: 0; z-index: 10; min-width: 250px; padding: 6px;
    background: var(--surface); border-radius: 14px; box-shadow: var(--shadow), inset 0 0 0 1px var(--hairline);
  }
  .menu button { display: flex; flex-direction: column; width: 100%; text-align: left; border: 0; background: none; padding: 8px 10px; border-radius: 8px; }
  .menu button:hover { background: var(--sunken); }
  .menu small { color: var(--muted); font-size: 12px; }
  .menu.floating { position: fixed; top: 0; left: 0; z-index: 40; min-width: 200px; max-width: 260px; }
  .menu .danger { color: var(--rec); }
  .menu-line { height: 1px; background: var(--hairline); margin: 4px 6px; }
  .menu-note { margin: 0; padding: 7px 10px; color: var(--muted); font-size: 12px; line-height: 1.4; }
  .check { display: flex; align-items: center; gap: 8px; margin-top: 14px; color: var(--muted); }
  .check input { accent-color: var(--accent); margin: 0; }
  /* Record a talk or event: the language as segmented tabs, as on the website (a sunken track, a white pill) */
  .talk-language { display: flex; align-items: center; gap: 10px; margin-top: 10px; flex-wrap: wrap; }
  .talk-language .label { color: var(--ink-2); font-weight: 500; }
  .segmented { display: inline-flex; background: var(--sunken); border-radius: var(--r-ctl); padding: 3px; gap: 2px; }
  .segmented button { border: 0; background: none; padding: 4px 10px; border-radius: 8px; color: var(--ink-2); font-weight: 500; }
  .segmented button:hover { color: var(--ink); }
  .segmented button.on { background: var(--surface); color: var(--ink); box-shadow: 0 1px 3px rgba(11, 12, 14, .12); }
  .talk-hint { margin: 8px 0 0; font-size: 12.5px; color: var(--muted); }
  .notice { margin: 12px 0 0; color: var(--muted); }
  .notice.error { color: var(--rec); }
  /* Undo's word for a moment: over everything, bottom middle, never in the way of a click */
  .toast {
    position: fixed; left: 50%; bottom: 22px; transform: translateX(-50%); z-index: 50; pointer-events: none;
    max-width: min(520px, calc(100vw - 32px)); padding: 8px 14px; border-radius: 10px;
    background: var(--surface); color: var(--ink); box-shadow: var(--shadow-sm); font-size: 13px; text-align: center;
  }
  .toast.error { color: var(--rec); }
  .link { border: 0; background: none; padding: 0; text-decoration: underline; text-underline-offset: 2px; color: var(--accent); }

  hr { border: 0; border-top: 1px solid var(--hairline); margin: 30px 0 26px; }
  .quiet { color: var(--muted); }
  .hidden { visibility: hidden; }  /* keeps its line, so nothing moves when it shows */
  .detail .kicker { margin-bottom: 4px; }
  article > .kicker:first-child { color: var(--accent); }

  /* the summary: the docs' reading column, timestamps as small mono chips */
  .summary { font-size: 15px; line-height: 1.65; max-width: 46rem; }
  .summary :global(h2) { font-size: 19px; font-weight: 600; letter-spacing: -.02em; line-height: 1.3; margin: 26px 0 6px; }
  .summary :global(h3) { font-size: 16px; font-weight: 600; letter-spacing: -.01em; margin: 20px 0 4px; }
  .summary :global(p) { margin: 0 0 10px; }
  .summary :global(ul), .summary :global(ol) { margin: 0 0 12px; padding-left: 20px; }
  .summary :global(li) { margin: 0 0 6px; }
  .summary :global(li::marker) { color: var(--muted); }
  /* the note that AI wrote it: quiet, on a grey card */
  .summary :global(blockquote) { margin: 0 0 16px; padding: 10px 14px; border-radius: var(--r-row); background: var(--sunken); color: var(--ink-2); font-size: 13px; line-height: 1.5; }
  .summary :global(blockquote p) { margin: 0; }
  .summary :global(code) { font: 500 .86em var(--mono); background: var(--sunken); border-radius: 6px; padding: .15em .4em; }
  .summary :global(.ts) {
    font: 500 11px/1 var(--mono); color: var(--muted); font-variant-numeric: tabular-nums; white-space: nowrap;
    background: var(--sunken); border-radius: 6px; padding: 3px 6px; margin-left: 4px; vertical-align: 1px;
  }
  .summary :global(strong) { font-weight: 600; }

  .center { height: calc(100% - 16px); display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; text-align: center; padding: 0 40px; }
  .big { font-size: 22px; font-weight: 600; letter-spacing: -.03em; margin: 0; }
  .center p { margin: 0; }
</style>
