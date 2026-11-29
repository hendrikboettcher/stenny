// Undo and Redo for what was done in Stenny's window: ⌘Z / ⇧⌘Z on a Mac (Edit ▸ Undo, Redo), Ctrl+Z / Ctrl+Y or
// Ctrl+Shift+Z on Windows. Each change the window makes (rename, delete, remove or add a course, a file added, a
// ready recording's date or language) leaves a step here with its way back and forward; deletes come back out of the
// Trash or the Recycle Bin (src/stenny/manage.py, `put_back`). Typing in a text field keeps its own undo: while one
// has the focus, the keys undo its typing first, then the window's changes.
//
// On a Mac the app menu's Undo and Redo are Stenny's own items (src-tauri/src/app_menu.rs), not the system's: they
// send "edit" to the window in front, and `editCommand` decides there (the field's undo, else Stenny's). Windows has
// no app menu, so the keys are caught here; so they are in a browser during development.

import { t } from "$lib/i18n.svelte";

export interface Step {
  name: string; // what it was, for when it can't be undone: "Couldn't undo “Delete Lecture 3”: …"
  undo: () => Promise<unknown>;
  redo: () => Promise<unknown>;
}

const MAX = 50;
const done: Step[] = [];
const undone: Step[] = [];
let running = false;
// counts up after every undo or redo, so views showing what changed (Settings ▸ Courses) look again; `failed`: why the
// last one didn't work, for the window to say (Undo says nothing when it works: the change itself shows)
export const history = $state<{ changes: number; failed: string | null }>({ changes: 0, failed: null });

/** A change the window just made, with its way back. Anything new done ends what could be redone. */
export function did(step: Step) {
  done.push(step);
  if (done.length > MAX) done.shift();
  undone.length = 0;
}

export type Outcome = { step: Step | null; redo: boolean; error?: string };

/** The last step undone (or with `redo`, the last undone step done again); a step that fails stays where it was. */
export async function step(redo: boolean): Promise<Outcome | null> {
  if (running) return null;
  const from = redo ? undone : done;
  const to = redo ? done : undone;
  const s = from.pop();
  if (!s) return { step: null, redo };
  running = true;
  try {
    await (redo ? s.redo() : s.undo());
    to.push(s);
    history.failed = null;
    return { step: s, redo };
  } catch (e) {
    from.push(s);
    history.failed = t(redo ? "undo.redoFailed" : "undo.failed", { name: s.name, error: String(e) });
    return { step: s, redo, error: history.failed };
  } finally {
    running = false;
    history.changes += 1;
  }
}

// A field that has its own undo: what is typed in it
const TEXT_INPUTS = new Set(["text", "search", "url", "tel", "email", "password", "number", "date", "time"]);
export function typingIn(el: Element | null): boolean {
  if (!(el instanceof HTMLElement)) return false;
  if (el.isContentEditable || el instanceof HTMLTextAreaElement) return true;
  return el instanceof HTMLInputElement && TEXT_INPUTS.has(el.type) && !el.readOnly && !el.disabled;
}

// the window's own undo (the library page sets it); none in a window without one (Send Feedback)
let handler: ((redo: boolean) => void) | null = null;
export function onUndo(fn: (redo: boolean) => void): () => void {
  handler = fn;
  return () => { if (handler === fn) handler = null; };
}

/** Edit ▸ Undo or Redo, from the app menu or the keys: the field's typing first, while one has the focus; once it has
 *  none left to undo (or a field was never typed in, like the summary's instructions after Reset to default), the
 *  window's, as in any Mac app. execCommand says whether the field had something (false: nothing to undo or redo). */
export function editCommand(redo: boolean) {
  if (typingIn(document.activeElement) && document.execCommand(redo ? "redo" : "undo")) return;
  handler?.(redo);
}

/** The keys, where no app menu has them (Windows; a browser during development). In a text field the field's own
 *  undo comes first (editCommand), so the keys work there as ever. */
export function undoKey(e: KeyboardEvent, onWindows: boolean) {
  if (e.altKey || !(onWindows ? e.ctrlKey && !e.metaKey : e.metaKey && !e.ctrlKey)) return;
  const key = e.key.toLowerCase();
  const redo = (key === "z" && e.shiftKey) || (onWindows && key === "y" && !e.shiftKey);
  if (!(key === "z" || redo)) return;
  e.preventDefault();
  editCommand(redo);
}
