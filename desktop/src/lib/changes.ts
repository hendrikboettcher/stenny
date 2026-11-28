// The changes Stenny's window makes, each left as a step for Undo and Redo (lib/undo.svelte.ts), with the engine call
// that takes it back and the one that does it again. The library page and Settings ▸ Courses use the same ones.
import {
  addCourse, bringBack, deleteCourse, deleteLecture, forgetCourse, removeCourse, removeReady, renameCourse,
  renameLecture, restoreCourse, restoreLecture, restoreReady, setReady,
  type CourseBack, type Entry, type Moved, type ReadyBack,
} from "$lib/engine";
import { t } from "$lib/i18n.svelte";
import { did } from "$lib/undo.svelte";

/** A course (or with `event`, a talk) renamed from `old` to `name`; `follow` moves what the window shows along. */
export function renamedCourse(old: string, name: string, event: boolean, follow?: (from: string, to: string) => void) {
  if (old === name) return;
  did({
    name: t("undo.rename", { name }),
    undo: async () => { const back = (await renameCourse(name, event, old, true)).name; follow?.(name, back); },
    redo: async () => { const again = (await renameCourse(old, event, name)).name; follow?.(old, again); },
  });
}

/** A course added: a new one (it leaves the list again while nothing was recorded for it) or a removed one back. */
export function addedCourse(name: string, back: boolean, language: string, alias: string) {
  did({
    name: t(back ? "undo.bringBack" : "undo.addCourse", { name }),
    undo: () => (back ? removeCourse(name) : forgetCourse(name)),
    redo: () => (back ? bringBack(name) : addCourse(name, language, alias)),
  });
}

/** A removed course brought back from Settings ▸ Courses ▸ Past courses. */
export function broughtBack(name: string) {
  did({ name: t("undo.bringBack", { name }), undo: () => removeCourse(name), redo: () => bringBack(name) });
}

/** A course taken out of the list (its recordings stay). */
export function removedCourse(name: string) {
  did({ name: t("undo.removeCourse", { name }), undo: () => bringBack(name), redo: () => removeCourse(name) });
}

/** A whole course or talk moved to the Trash: it comes back out of it, with its part of the config. */
export function deletedCourse(name: string, event: boolean, back: CourseBack) {
  did({
    name: t("undo.delete", { name }),
    undo: () => restoreCourse(name, event, back),
    redo: async () => { back = (await deleteCourse(name, event)).undo; },
  });
}

/** A lecture's own title changed (`""`: back to its number). */
export function renamedLecture(e: Entry, before: string, after: string, name: string) {
  if (before === after) return;
  did({ name: t("undo.rename", { name }), undo: () => renameLecture(e, before), redo: () => renameLecture(e, after) });
}

/** A lecture moved to the Trash (`name`: as the window calls it). */
export function deletedLecture(e: Entry, moved: Moved, name: string) {
  did({
    name: t("undo.delete", { name }),
    undo: () => restoreLecture(e, moved),
    redo: async () => { moved = (await deleteLecture(e)).undo.moved; },
  });
}

/** Files added to a course or talk, ready to transcribe: Undo removes them again (the files stay where they are). */
export function addedFiles(course: string, event: boolean, entries: Entry[]) {
  if (!entries.length) return;
  let now = entries;
  let backs: ReadyBack[] = [];
  did({
    name: entries.length === 1 ? t("undo.add", { name: entries[0].ready?.name ?? "" }) : t("undo.addFiles", { n: entries.length }),
    undo: async () => { backs = []; for (const e of now) backs.push((await removeReady(e)).restore); },
    redo: async () => { now = []; for (const b of backs) now.push(await restoreReady(course, event, b)); },
  });
}

/** A recording or transcript from a file taken out of Stenny again (its file stays where it is). */
export function removedReady(e: Entry, back: ReadyBack, name: string) {
  let now: Entry | null = null;
  did({
    name: t("undo.remove", { name }),
    undo: async () => { now = await restoreReady(e.course, e.kind === "event", back); },
    redo: async () => { if (now) back = (await removeReady(now)).restore; },
  });
}

/** A ready recording's date or language changed (`e` as it was before). */
export function changedReady(e: Entry, change: { date?: string; language?: string }) {
  const before = change.date !== undefined ? { date: e.date } : { language: e.language ?? "" };
  if (change.date !== undefined ? change.date === e.date : change.language === (e.language ?? "")) return;
  did({
    name: t(change.date !== undefined ? "undo.date" : "undo.language"),
    undo: () => setReady(e, before),
    redo: () => setReady(e, change),
  });
}
