// The app's only door to Stenny's engine (`stenny app-server`, see src-tauri/src/engine.rs).
import { invoke } from "@tauri-apps/api/core";

// "ready": added from a file, waiting for Transcribe (src/stenny/ready.py)
export type Status = "final" | "draft" | "live" | "queued" | "finalizing" | "ready";

export interface Entry {
  kind: "lecture" | "event";
  course: string;
  folder: string;           // "2026-10-20" or "2026-10-20 (2)"
  number: number;           // 0 for talks
  title: string | null;     // its own title, given in this window ("Decision trees")
  date: string;
  start: string | null;
  duration: string | null;
  language: string | null;
  status: Status;
  draft_note: string | null; // a live draft: where its final transcript is
  waiting?: string | null;  // why it waits (a draft: "battery"; a recording from a file: "recording", "power", "night", "memory")
  transcript: string | null; // null only for a recording from a file that isn't transcribed yet (`ready`)
  summary: string | null;
  live?: Live;              // only the recording that is running now (app_server._with_live)
  final_pass?: FinalPass | null; // "finalizing": how far it is (null before it reports anything)
  ready?: Ready;            // a recording or transcript added from a file, not transcribed or added yet
  imported?: Imported | null; // a transcript someone sent, added as it is (#138)
}

// A transcript someone sent, as it was added: the file's name, the app that made it (when the file says), and whether
// it has timestamps
export interface Imported {
  from: string | null;
  by: string | null;
  timestamps: boolean;
}

// A recording added from a file (the file button next to Record, or dropped on a course): the original file, which
// Stenny only reads, and why its last pass failed, if it did
export interface Ready {
  id: string;
  file: string;
  name: string;
  error: string | null;
  night_start: string;      // when the queue's night starts ("01:00"), for "Starts at night, from 01:00."
  // a transcript, not a recording (src/stenny/transcripts.py): Add puts it in as it is, nothing is transcribed
  transcript?: {
    by: string | null;      // "Stenny", "Otter", "Zoom", "Teams", "MacWhisper", "Word" or null (another app)
    summary: boolean;       // a Stenny copy with its summary
    timestamps: boolean;
    preview: { start: string | null; text: string }[];
  };
}

// The running recording, as the menu bar sees it: its length (pauses left out) and whether it is counting up now,
// whether the text so far is being transcribed, and a warning (battery or memory low, disk full) while one applies
export interface Live {
  length_s: number;
  counting: boolean;
  draft: boolean;
  transcribing: boolean;
  warning: string;
}

// How far a final pass is (src/stenny/progress.py): the banner, the list's row and the activity bar read the same
export interface FinalPass {
  step: "transcribing" | "tidying" | "saving";
  fraction: number;       // 0…1 of the whole pass
  at: number;             // lecture seconds transcribed so far
  of: number;             // the lecture's length in seconds
  left_s: number | null;  // seconds of transcribing left, once the speed is known
}

export interface Library {
  entries: Entry[];
  courses: { name: string; hidden: boolean }[];
}

// Whether the chosen option of the AI step works right now (src/stenny/claude_setup.py, no tokens spent)
export interface AiStatus {
  backend: "claude-code" | "api" | "none";
  state: "ready" | "missing" | "signed_out" | "unknown" | "no_key" | "bad_key" | "unchecked" | "off";
  account?: string | null;
  // Claude Code missing and Stenny installing it (install_claude_code): running, or failed (its last lines in detail)
  install?: "running" | "failed";
  source?: "keychain" | "environment";
  hint?: string;
  detail?: string;
}
// The Stenny connector in Claude Desktop (and Claude Code)
export interface ConnectorStatus {
  desktop: boolean;
  installed: boolean;
  // how Claude Desktop has it: Stenny.mcpb installed in Claude, or an entry in Claude's settings file (Stenny 0.5.7 on
  // Windows wrote one; "Remove…" takes it out)
  via: "extension" | "config" | null;
  enabled: boolean;
  version: string | null;
  file: string | null;
  store: boolean;  // Windows: Claude from the Microsoft Store, which can't be handed the file (paste its path)
  code: { available: boolean; added: boolean };
  used: string | null;  // when Claude last read something through the connector (ISO time): it's connected
}
// The calendar, as Settings ▸ Calendar and the setup card show it (src/stenny/calendars.py): counts and names only.
// "ask": macOS hasn't been asked yet; "unknown": Stenny couldn't tell; null: not this system's (Windows has no
// calendar access to give)
export type Permission = "allowed" | "denied" | "ask" | "unknown";
export interface CalendarLink {
  id: string;
  name: string | null;       // the calendar's own name, if it says one
  host: string | null;       // where the link points ("calendar.google.com"); the link itself stays in the password store
  provider: "google" | "outlook" | "icloud" | null;
  state: "ok" | "broken" | "unreachable";
  last_ok: number | null;    // when it last worked (seconds since 1970)
  events: number;
  lectures: number;          // this term's events that belong to a course
}
export interface CalendarStatus {
  platform: "mac" | "windows" | "other";
  access: Permission | null;
  notifications: Permission | null;
  notifications_problem?: string | null; // macOS: why it turned the last Allow… down (the app adds it)
  sources: { name: string; calendars: number; lectures: number }[]; // the Mac's accounts (iCloud, Google …)
  links: CalendarLink[];
  lectures: number;
  connected: boolean;        // Stenny can read at least one calendar
  reminders: boolean;        // "Record this lecture?" is on
}
// The library window's "Finish setting up Stenny" card (app_server.setup_status): show is false once it's gone
// for good, and then nothing else is checked
export interface SetupStatus {
  show: boolean;
  courses?: number;
  ai?: AiStatus;
  connector?: ConnectorStatus;
  calendar?: CalendarStatus;
}

const inApp = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

// In the app: through Rust (engine.rs). In a browser during development: through dev/engine-bridge.js.
export async function engine<T>(method: string, params: Record<string, unknown> = {}): Promise<T> {
  if (inApp) return invoke<T>("engine", { method, params });
  const reply = await (await fetch("/__engine", { method: "POST", body: JSON.stringify({ method, params }) })).json();
  if (reply.error) throw reply.error;
  return reply.result as T;
}

const where = (e: Entry) => ({ course: e.course, folder: e.folder, event: e.kind === "event" });

export const library = () => engine<Library>("library");
// in the app the Mac's helper looks at the calendar permission again first (menubar.rs, calendar_check)
export const setupStatus = async () => {
  if (inApp) await invoke("calendar_check").catch(() => {});
  return engine<SetupStatus>("setup_status");
};
// Settings ▸ Calendar. In the app through Rust: the Mac's helper checks the calendar permission again first, and the
// app adds whether it may show notifications (both systems).
export const calendarStatus = () =>
  inApp ? invoke<CalendarStatus>("calendar_status") : engine<CalendarStatus>("calendar_status");
// after a link was added or removed, or the reminders switched: the menu bar follows now, not at its next look
export const calendarChanged = () => { if (inApp) invoke("calendar_changed").catch(() => {}); };
export const addCalendarLink = (link: string) =>
  engine<CalendarStatus>("add_calendar_link", { link }).finally(calendarChanged);
export const removeCalendarLink = (id: string) =>
  engine<CalendarStatus>("remove_calendar_link", { id }).finally(calendarChanged);
// macOS's own question for the calendar or for notifications (only while it hasn't been answered yet)
export const calendarAllow = (what: "calendar" | "notifications") =>
  inApp ? invoke<void>("calendar_allow", { what }) : Promise.resolve(console.log("allow", what));
// the system's settings: the calendar's privacy list and Internet Accounts (macOS), notifications (both)
export const openSystemSettings = (pane: "calendar" | "accounts" | "notifications") =>
  inApp ? invoke<void>("open_system_settings", { pane }) : Promise.resolve(console.log("system settings", pane));
// progress: the text so far of a recording whose transcript isn't done yet
export const lecture = (e: Entry) =>
  engine<{ entry: Entry; summary: string | null; progress: string | null }>("lecture", where(e));
export const makeCopy = (e: Entry, format: string, withSummary: boolean) =>
  engine<{ path: string }>("make_copy", { ...where(e), format, with_summary: withSummary });
// The running recording, as the engine reports it (LiveSession.status in src/stenny/live/session.py; while a start
// is under way {state: "starting", course}, else {state: "idle"}). The library window's activity bar shows it.
export interface LiveStatus {
  state: "idle" | "starting" | "recording" | "paused" | "stopping" | "stopped" | "cancelling" | "finalizing" | "done";
  course?: string;
  kind?: "lecture" | "event";
  folder?: string;          // the recording's folder in the library ("2026-10-20")
  number?: number;          // its lecture number, 0 for a talk
  elapsed_s?: number;       // lecture time (pauses included), as the menu bar's clock
  paused_s?: number;
  draft?: boolean;          // live text switched on for this recording
  transcribing?: boolean;   // and making it right now
  warning?: string;         // low memory, low disk …
  input_lost?: boolean;     // no audio from the microphone
}
export interface Activity {
  status: LiveStatus;
  suggestion: { course: string; range: string } | null; // the calendar's lecture on now (menu bar only)
  seq?: number; // the menu bar's count of statuses (menubar.rs, window_activity): the newest wins
}
// In the app the menu bar's own path (src-tauri/src/menubar.rs), so the window and the menu never behave differently;
// in a browser during development straight to the engine (VITE_STENNY_TEST_FILE: record that file, not the microphone)
export const recordingStatus = () =>
  inApp ? invoke<Activity>("recording_status")
    : engine<LiveStatus>("status").then((status) => ({ status, suggestion: null }) as Activity);
// null: the lecturer hasn't agreed yet (asked first, once per course)
export const startRecording = (course: string, event: boolean) => {
  if (inApp) return invoke<LiveStatus | null>("start_recording", { course, event });
  const file = import.meta.env.VITE_STENNY_TEST_FILE;
  return engine<LiveStatus>("start", { [event ? "event" : "course"]: course, ...(file ? { file, llm: false } : {}) });
};
export const recordingCommand = (cmd: "toggle" | "stop" | "cancel") =>
  inApp ? invoke<LiveStatus>("recording_command", { cmd }) : engine<LiveStatus>("command", { cmd });
// "Record a Talk or Event": its own small window, as from the menu
// A PDF from an HTML copy (stenny-agent on a Mac, WebView2 on Windows: make_pdf in src-tauri/src/lib.rs); in a browser the HTML stays
export const makePdf = (html: string) => (inApp ? invoke<string>("make_pdf", { html }) : Promise.resolve(html));
export const finishNow = (e: Entry) => engine<{ started: boolean }>("finish_now", where(e));

// Recordings from a file (src/stenny/ready.py): added at their date, transcribed only once Transcribe is clicked.
// In a browser during development there is no file dialog: the path is typed in.
export const pickRecordings = async (): Promise<string[]> => {
  if (inApp) return invoke<string[]>("pick_recordings");
  const path = window.prompt("Path of a recording");
  return path ? [path] : [];
};
export const addRecording = (course: string, event: boolean, path: string, language?: string) =>
  engine<Entry>("add_recording", event ? { event: course, path, language } : { course, path });
const which = (e: Entry) => ({ course: e.course, event: e.kind === "event", id: e.ready?.id });
export const setReady = (e: Entry, change: { date?: string; language?: string }) =>
  engine<Entry>("set_ready", { ...which(e), ...change });
// Transcribe a recording (an Entry back), or Add a transcript ({added, folder}: it's a lecture in that folder now)
export const transcribeReady = (e: Entry, now = false) =>
  engine<Entry & { added?: boolean }>("transcribe_ready", { ...which(e), now });
export type ReadyBack = { path: string; language: string | null; date: string };
export const removeReady = (e: Entry) => engine<{ removed: boolean; restore: ReadyBack }>("remove_ready", which(e));
// Undo for Remove: the same file again, at its date and in its language
export const restoreReady = (course: string, event: boolean, back: ReadyBack) =>
  engine<Entry>("restore_ready", { course, event, ...back });
export const openTranscript = (path: string) => (inApp ? invoke("open_transcript", { path }) : console.log("open", path));
export const reveal = (path: string) => (inApp ? invoke("reveal", { path }) : console.log("reveal", path));
// the system's share menu for these files: on macOS below `anchor` (the Share button), on Windows the Share panel
export const shareFiles = (paths: string[], anchor: DOMRect) =>
  inApp
    ? invoke<void>("share_files", { paths, x: anchor.left, y: anchor.top, width: anchor.width, height: anchor.height })
    : Promise.resolve(console.log("share", paths));
// "Did the lecturer agree?", asked once per course before sharing (in a browser during development: yes)
export const lecturerAgreed = (e: Entry, use: "share" | "record") =>
  inApp ? invoke<boolean>("lecturer_agreed", { purpose: use, course: e.course, event: e.kind === "event" }) : Promise.resolve(true);

// After the course list changed: the menu bar's Start Lecture menu reads it again now, not at its next minute
async function coursesChanged<T>(done: Promise<T>): Promise<T> {
  const result = await done;
  if (inApp) invoke("courses_changed").catch(() => {});
  return result;
}

// Renaming, deleting (to the Trash or Recycle Bin) and the course list (src/stenny/manage.py, courses.py)
export const renameLecture = (e: Entry, title: string) =>
  engine<{ title: string | null }>("rename_lecture", { ...where(e), title });
// what went where in the Trash or Recycle Bin, for Undo (manage.put_back)
export type Moved = { from: string; to: string | null }[];
export const deleteLecture = (e: Entry) =>
  engine<{ message: string; undo: { moved: Moved } }>("delete_lecture", where(e));
export const restoreLecture = (e: Entry, moved: Moved) => engine<{ message: string }>("restore_lecture", { ...where(e), moved });
// `undo`: renamed back by Undo, so the course's calendar words are as they were
export const renameCourse = (course: string, event: boolean, name: string, undo = false) =>
  coursesChanged(engine<{ name: string }>("rename_course", { course, event, name, undo }));
// `back`: it was a removed course, brought back
export const addCourse = (name: string, language: string, alias: string) =>
  coursesChanged(engine<{ message: string; back: boolean }>("add_course", { name, language, alias }));
// Undo for adding a new course: out of the list again, while nothing was recorded for it
export const forgetCourse = (course: string) => coursesChanged(engine<{ message: string }>("forget_course", { course }));
// to the clipboard (in a browser during development: the browser's)
// What the library shows, for the app menu's items that act on it (src-tauri/src/app_menu.rs; macOS only, harmless
// elsewhere): the next lecture's number if a course is shown and may record now, and what the lecture shown allows.
export type MenuState = { record: number | null; addFile: boolean; transcript: boolean; rename: boolean };
export const menuState = (state: MenuState) => { if (inApp) invoke("menu_state", { state }).catch(() => {}); };
export const copyText = (text: string) => (inApp ? invoke<void>("copy_text", { text }) : navigator.clipboard.writeText(text));
// a whole course or talk and all its recordings to the Trash (Recycle Bin on Windows)
export type CourseBack = { moved: Moved; config: string | null; consent: string[] };
export const deleteCourse = (course: string, event: boolean) =>
  coursesChanged(engine<{ message: string; undo: CourseBack }>("delete_course", { course, event }));
export const restoreCourse = (course: string, event: boolean, back: CourseBack) =>
  coursesChanged(engine<{ message: string }>("restore_course", { course, event, ...back }));
export const removeCourse = (course: string) => coursesChanged(engine<{ message: string }>("remove_course", { course }));
// a removed course back: `add` restores it with its earlier settings (the language counts only for a new one)
export const bringBack = (course: string) =>
  coursesChanged(engine<{ message: string }>("add_course", { name: course, language: "auto" }));
