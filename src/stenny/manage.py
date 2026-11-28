"""Renaming and deleting from Stenny's window: a lecture's own title, a course's (or talk's) name, a lecture.

Nothing is deleted for good: deleted files go to the Trash on macOS (with Finder's Put Back) and the Recycle Bin
on Windows (with Restore), and the window's Undo puts them back (`put_back`). A course rename moves
everything that carries its name, so Obsidian, Claude and the window keep agreeing:
- the vault: the course folder, each lecture's files ("<Course> <date>.md" …), the names and links inside them
  (frontmatter, titles, [[links]], the path of the raw output), the glossary; the course files are made again;
- Stenny's data folder (Recordings/): the course's folder and its raw outputs, the paths inside session and segments files;
- config.toml (the old name stays a calendar word, as the timetable still uses it), the lecturer-OK answers and
  queued final passes.
Both hold the queue lock, so no final pass starts halfway through; while one runs, they wait for it to finish.
"""

import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tomllib
import unicodedata
from pathlib import Path

from . import course_files, courses, jobs
from .config import Config, ConfigError, check_course_name
from .config import load as config_load
from .i18n import tr, trash_name
from .live import control
from .pipeline import home_relative
from .render import parse_frontmatter
from .vault import COURSE_FILES_DIR, GLOSSARY_DIR, TOPICS_DIR, LectureFiles, Vault, _visible, safe_name


class ManageError(Exception):
    """A message for the person using the app."""


# --------------------------------------------------------------------------- the Trash

# macOS: Finder's way, which also says where in the Trash each item went (renamed when the Trash has one of the same
# name), so Undo can put it back. The out-parameters are `$()`: a `Ref()` there crashes osascript.
TRASH_JS = """
function run(argv) {
  ObjC.import("Foundation");
  var fm = $.NSFileManager.defaultManager, failed = [], moved = [];
  argv.forEach(function (p) {
    var err = $(), out = $();
    if (!fm.trashItemAtURLResultingItemURLError($.NSURL.fileURLWithPath(p), out, err))
      failed.push(p + ": " + ObjC.unwrap(err.localizedDescription));
    else
      moved.push([p, ObjC.unwrap(out.path)]);
  });
  return JSON.stringify({failed: failed, moved: moved});
}
"""


# Windows: the Recycle Bin, as Explorer's Delete does (so Restore works). The paths come in an environment variable
# as JSON, so no quoting can go wrong; errors come back one per line, in UTF-8. The list goes into a variable first:
# Windows PowerShell 5.1's ConvertFrom-Json writes a JSON array to the pipeline as ONE object, so
# `foreach ($p in @(… | ConvertFrom-Json))` got every path at once, joined by spaces ("path format not supported").
RECYCLE_PS = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName Microsoft.VisualBasic
$failed = @()
$items = $env:STENNY_TRASH | ConvertFrom-Json
foreach ($item in $items) {
  $p = [string]$item
  try {
    if (Test-Path -LiteralPath $p -PathType Container) {
      [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($p, 'OnlyErrorDialogs', 'SendToRecycleBin')
    } else {
      [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($p, 'OnlyErrorDialogs', 'SendToRecycleBin')
    }
  } catch { $failed += "${p}: $($_.Exception.Message)" }
}
$failed -join "`n"
"""

TRASH_NAME = "Recycle Bin" if sys.platform == "win32" else "Trash"


def trash(items: list[Path]) -> list[dict]:
    """Moves files and folders to the Trash on macOS (as Finder does, so Put Back works) or the Recycle Bin on
    Windows (as Explorer does, so Restore works). Returns what went where, for `put_back`: {"from": the path,
    "to": its place in the Trash (macOS; on Windows None, the Recycle Bin is searched when it's put back)}."""
    items = [p for p in items if p.exists()]
    if not items:
        return []
    if sys.platform == "win32":
        out = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                              "-Command", RECYCLE_PS], capture_output=True, text=True, encoding="utf-8",
                             errors="replace", env={**os.environ, "STENNY_TRASH": json.dumps([str(p) for p in items])},
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        failed, moved = out.stdout.strip(), [{"from": str(p), "to": None} for p in items]
    else:
        out = subprocess.run(["osascript", "-l", "JavaScript", "-e", TRASH_JS, *map(str, items)],
                             capture_output=True, text=True, encoding="utf-8", errors="replace")
        try:
            reply = json.loads(out.stdout)
            failed, moved = "\n".join(reply["failed"]), [{"from": a, "to": b} for a, b in reply["moved"]]
        except (ValueError, KeyError, TypeError):
            failed, moved = out.stdout.strip(), []
    if out.returncode or failed:
        raise ManageError(tr("Couldn't move to the {trash}: {error}", trash=trash_name(),
                              error=(failed or out.stderr).strip()))
    return moved


def _recycle_record(data: bytes) -> tuple[int, str] | None:
    """A Recycle Bin record ($I…): when the item was deleted (a FILETIME) and the path it was deleted from. Version 1
    (Windows Vista to 8.1) keeps the path in a fixed 520 bytes, version 2 (Windows 10 and 11) says its length."""
    if len(data) < 24:
        return None
    version, _size, when = struct.unpack_from("<qqq", data)
    if version == 1:
        raw = data[24:24 + 520]
    elif version == 2 and len(data) >= 28:
        (chars,) = struct.unpack_from("<i", data, 24)
        raw = data[28:28 + 2 * chars]
    else:
        return None
    path = raw.decode("utf-16-le", errors="replace").split("\0", 1)[0]
    return (when, path) if path else None


def _recycle_bin(original: Path) -> Path:
    """The Recycle Bin of the drive `original` was on: a folder per user, each item an $R… with its $I… record."""
    return Path(original.anchor or "C:\\") / "$Recycle.Bin"


def _recycled(original: Path) -> tuple[Path, Path] | None:
    """Windows: where the Recycle Bin keeps `original` (its $R… and $I…), the newest if it was deleted more than once."""
    want = os.path.normcase(os.path.normpath(str(original)))
    best = None
    try:
        users = [d for d in _recycle_bin(original).iterdir() if d.is_dir()]
    except OSError:
        return None
    for user in users:
        try:
            records = [p for p in user.iterdir() if p.name.startswith("$I")]
        except OSError:  # another user's
            continue
        for record in records:
            try:
                found = _recycle_record(record.read_bytes())
            except OSError:
                continue
            item = record.with_name("$R" + record.name[2:])
            if (found and os.path.normcase(os.path.normpath(found[1])) == want and item.exists()
                    and (best is None or found[0] > best[0])):
                best = (found[0], item, record)
    return (best[1], best[2]) if best else None


def _under(path: Path, roots: list[Path]) -> bool:
    p = Path(os.path.realpath(path))
    return any(p == r or r in p.parents for r in (Path(os.path.realpath(root)) for root in roots))


def put_back(moved: list[dict], vault: Vault, roots: list[Path]) -> None:
    """Undo for `trash`: every item back where it was, out of the Trash (macOS) or the Recycle Bin (Windows). Only
    into `roots` (Stenny's own places for what was deleted) and only out of a Trash; nothing moves unless all can."""
    plan = []
    for m in moved:
        try:
            original = Path(m["from"])
        except (KeyError, TypeError):
            raise ManageError(tr("Stenny doesn't know where that was any more.")) from None
        if not _under(original, roots):
            raise ManageError(tr("Stenny only puts back what it moved to the {trash} itself.", trash=trash_name()))
        if original.exists():
            raise ManageError(tr("{name} can't be put back: something else is in its place now.", name=original.name))
        record = None
        if sys.platform == "win32":
            item, record = _recycled(original) or (None, None)
        else:
            item = Path(m["to"]) if m.get("to") else None
            if item and not any(p.name in (".Trash", ".Trashes") for p in item.parents):
                raise ManageError(tr("Stenny only puts back what it moved to the {trash} itself.", trash=trash_name()))
        if not item or not item.exists():
            raise ManageError(tr("{name} isn't in the {trash} any more.", name=original.name, trash=trash_name()))
        plan.append((item, original, record))
    for item, original, record in plan:
        if _under(original, [vault.root]):
            vault.ensure_dir(original.parent)  # the folder rule, as for every folder made in the Stenny folder
        else:
            original.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(item), str(original))
        if record:
            record.unlink(missing_ok=True)


# --------------------------------------------------------------------------- shared checks

class _Quiet:
    """The queue lock, or a message that a transcript is being made right now."""

    def __enter__(self):
        self.lock = jobs.QueueLock()
        if self.lock.__enter__() is None:
            self.lock.__exit__(None, None, None)
            raise ManageError(tr("A transcript is being made right now. Try again when it's done."))
        return self

    def __exit__(self, *exc):
        self.lock.__exit__(*exc)


def _recording() -> dict | None:
    try:
        reply = control.send("status", timeout=3)
    except (control.NoSession, OSError, ValueError):
        return None
    return reply if reply.get("state") not in (None, "idle") else None


def _target(cfg: Config, name: str, event: bool):
    if event:
        return cfg.event(name)
    try:
        check_course_name(name)  # never the talks' folder as if it were a course
    except ConfigError as e:
        raise ManageError(str(e)) from None
    try:
        return cfg.course(name)
    except ConfigError:
        # a past course: only its recordings are left (no table in the config)
        from .config import Course
        return Course(name=name)


def _queue_jobs() -> list[Path]:
    return [*jobs.QUEUE_DIR.glob("*.json"), *jobs.QUEUE_DIR.glob("*.failed")] if jobs.QUEUE_DIR.exists() else []


def _clean_name(name: str) -> str:
    name = unicodedata.normalize("NFC", name).strip()
    if not name:
        raise ManageError(tr("A name can't be empty."))
    if safe_name(name) != name:
        raise ManageError(tr("A name can't contain these characters: / \\ : # ^ [ ] | * ? \" < >. Try '{name}'.",
                             name=safe_name(name)))
    return name


# --------------------------------------------------------------------------- one lecture

def _lecture(cfg: Config, course: str, folder: str, event: bool):
    target = _target(cfg, course, event)
    vault = cfg.vault_for(target)
    lecture_dir = vault.course_dir(target.name) / folder
    files = LectureFiles(lecture_dir, target.name)
    transcript = files.existing("transcript")
    if not transcript:
        raise ManageError(tr("No recording of {course} on {folder}.", course=course, folder=folder))
    return target, vault, lecture_dir, files, transcript


def _busy_lecture(status: str | None, what: str) -> None:
    if status == "live":
        raise ManageError(tr(f"This recording is still running. To {what} it, stop it first, "
                             "or use Cancel Recording… in Stenny's menu."))
    if status == "finalizing":
        raise ManageError(tr("Its transcript is being made right now. Try again when it's done."))


def rename_lecture(cfg: Config, course: str, folder: str, title: str, event: bool = False) -> str:
    """A lecture's own title ("Decision trees"), shown instead of "Lecture 3"; empty brings the number back.
    It's the transcript's `title` property, so the final pass keeps it."""
    _, vault, _, _, transcript = _lecture(cfg, course, folder, event)
    fm = parse_frontmatter(transcript.read_text(encoding="utf-8"))
    _busy_lecture(fm.get("status"), "rename")
    title = " ".join(unicodedata.normalize("NFC", title).split())
    number = fm.get("lecture")
    if not event and number and title.casefold() == f"lecture {number}".casefold():
        title = ""  # renamed back to what it was called anyway: no title of its own
    if len(title) > 120:
        raise ManageError(tr("That title is too long (120 characters at most)."))
    course_files.set_properties(vault, transcript, {"title": title or None})
    return title


def lecture_paths(cfg: Config, course: str, folder: str, event: bool = False) -> list[Path]:
    """Everything a lecture has: its vault folder (transcript, summary, slides), and in Stenny's data folder (Recordings/) its
    audio, raw output, session and segment files, and queued final passes."""
    target, _, lecture_dir, _, _ = _lecture(cfg, course, folder, event)
    data = cfg.data_for(target)
    items = [lecture_dir]
    if data.is_dir():
        items += [p for p in data.iterdir() if p.name.startswith(f"{folder}.")]  # "2026-10-20.opus", ….session.json
        raw = data / f"{safe_name(target.name)} {folder} (raw).md"
        items += [raw] if raw.exists() else []
    inside = {str(p.resolve()) for p in items[1:]}
    for job in _queue_jobs():
        try:
            d = json.loads(job.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if d.get("file") in inside or d.get("live") in inside:
            items.append(job)
    return items


def delete_lecture(cfg: Config, course: str, folder: str, event: bool = False) -> tuple[str, list[dict]]:
    """Moves a lecture to the Trash (see lecture_paths); later lectures of the course move up a number. Returns what
    it says and what went where (for `restore_lecture`)."""
    target, vault, lecture_dir, _, transcript = _lecture(cfg, course, folder, event)
    _busy_lecture(parse_frontmatter(transcript.read_text(encoding="utf-8")).get("status"), "delete")
    with _Quiet():
        moved = trash(lecture_paths(cfg, course, folder, event))
        course_dir = lecture_dir.parent
        if course_dir.is_dir() and not _visible(course_dir):
            for p in course_dir.iterdir():  # .DS_Store
                p.unlink()
            course_dir.rmdir()
        if not target.is_event:
            course_files.rebuild(vault, target.name, log=lambda *_: None)
            course_files.rebuild_topics(vault, log=lambda *_: None)
    return tr("Moved to the {trash}: {name}, {folder}.", trash=trash_name(), name=target.name, folder=folder), moved


def restore_lecture(cfg: Config, course: str, folder: str, moved: list[dict], event: bool = False) -> str:
    """Undo for `delete_lecture`: the lecture back from the Trash (`moved`, what delete_lecture returned) and the
    course's lectures numbered again."""
    target = _target(cfg, course, event)
    vault = cfg.vault_for(target)
    with _Quiet():
        put_back(moved, vault, [vault.course_dir(target.name) / folder, cfg.data_for(target), jobs.QUEUE_DIR])
        if not target.is_event:
            course_files.rebuild(vault, target.name, log=lambda *_: None)
            course_files.rebuild_topics(vault, log=lambda *_: None)
    return tr("Put back: {name}, {folder}.", name=target.name, folder=folder)


def discard_recording(cfg: Config, course, folder: str) -> None:
    """A cancelled recording (live/session.py): its placeholder in the vault and its files in Stenny's data folder (Recordings/)
    (audio, session, chunks, logs) go to the Trash."""
    vault = cfg.vault_for(course)
    lecture_dir = vault.course_dir(course.name) / folder
    data = cfg.data_for(course)
    files = [p for p in data.iterdir() if p.name.startswith(f"{folder}.")] if data.is_dir() else []
    trash([lecture_dir, *files])
    course_dir = lecture_dir.parent
    if course_dir.is_dir() and not _visible(course_dir):
        for p in course_dir.iterdir():
            p.unlink()
        course_dir.rmdir()
    if not course.is_event and course_dir.is_dir():
        course_files.rebuild(vault, course.name, log=lambda *_: None)


# --------------------------------------------------------------------------- a course or talk

def _replace_names(text: str, old: str, new: str, old_data: str, new_data: str, key: str) -> str:
    """The old name where it is a name: file stems ("Old 2026-10-20 (summary)", links too), the frontmatter's
    course/event, titles, paths into Stenny's data folder (Recordings/). The words in the text stay."""
    text = re.sub(re.escape(old) + r"(?= \d{4}-\d{2}-\d{2})", lambda _: new, text)
    text = re.sub(rf'(?m)^{key}: {re.escape(json.dumps(old, ensure_ascii=False))}$',
                  lambda _: f"{key}: {json.dumps(new, ensure_ascii=False)}", text)
    text = re.sub(rf"(?m)^(# (?:Summary: |Raw Whisper output: |Glossary: )?){re.escape(old)}(?= –|$)",
                  lambda m: m.group(1) + new, text)
    return text.replace(old_data, new_data)


def _rewrite(path: Path, change, vault: Vault | None = None) -> None:
    text = path.read_text(encoding="utf-8")
    new = change(text)
    if new != text:
        if vault:
            vault.write(path, new)
        else:
            tmp = path.with_name(f".{path.name}.tmp")
            tmp.write_text(new, encoding="utf-8")
            tmp.replace(path)


def _rename_in_config(cfg: Config, old: str, new: str, undo: bool = False) -> None:
    """The course's table gets the new name; the old one becomes a calendar word (the timetable still says it).
    `undo` (renamed back): the name it gets back leaves its calendar words, and the one it leaves doesn't join them."""
    text = cfg.path.read_text(encoding="utf-8")
    for m in courses.HEADER.finditer(text):
        if old in tomllib.loads(f"{m.group(1)} = 1"):
            break
    else:
        raise ManageError(tr("'{name}' isn't written as its own table in the config.", name=old))
    start, end = courses._section(text, old)
    section = text[start:end]
    calendar = tomllib.loads(section).get("calendar", [])
    words = [w for w in calendar if w != new] if undo else calendar if old in calendar else [*calendar, old]
    if words != calendar:
        line = f"calendar = {json.dumps(words, ensure_ascii=False)}\n" if words else ""
        if re.search(r"(?m)^[ \t]*calendar[ \t]*=", section):
            section = re.sub(r"(?m)^[ \t]*calendar[ \t]*=.*\n?", lambda _: line, section, count=1)
        else:
            section = line + section
    header = f"[courses.{json.dumps(new, ensure_ascii=False)}]"
    line = header + m.group(0)[m.group(0).index("]", len("[courses.") + len(m.group(1))) + 1:]  # its comment stays
    courses._write(cfg.path, text[:m.start()] + line + text[m.end():start] + section + text[end:])


def rename_course(cfg: Config, old: str, new: str, event: bool = False, undo: bool = False) -> str:
    """Renames a course (or a talk) everywhere, see the module's note. Returns the new name. `undo`: renamed back
    (the window's Undo), so the calendar words are as they were (`_rename_in_config`)."""
    new = _clean_name(new)
    target = _target(cfg, old, event)
    if not event:
        _target(cfg, new, event)  # not "Talks"
    old = target.name
    if new == old:
        return new
    same = new.casefold() == old.casefold()  # only the case changes: the same folder on macOS
    if not same:
        taken = (new.casefold() in [g.name.casefold() for g in cfg.vault_for(target).course_dirs()]
                 or (not event and any(new.casefold() == c.casefold() for c in cfg.courses))
                 or (not event and any(new.casefold() in map(str.casefold, c.aliases) for c in cfg.courses.values())))
        if taken:
            raise ManageError(tr(f"There's already {'a talk' if event else 'a course'} called '{{name}}'.", name=new))
    if (rec := _recording()) and rec.get("course") == old:
        raise ManageError(tr("{name} is recording right now. Rename it when the recording is done.", name=old))

    vault = cfg.vault_for(target)
    renamed = _target(cfg, new, event) if event else type(target)(**{**target.__dict__, "name": new})
    old_data, new_data = cfg.data_for(target), cfg.data_for(renamed)
    key = "event" if event else "course"
    swap = lambda text: _replace_names(text, old, new, home_relative(old_data) + "/", home_relative(new_data) + "/", key)

    with _Quiet():
        # 1. the vault: course folder, lecture files and what's in them
        old_dir, new_dir = vault.course_dir(old), vault.course_dir(new)
        if old_dir.is_dir():
            old_dir.rename(new_dir)
            for folder in [d for d in _visible(new_dir) if d.is_dir()]:
                for p in _visible(folder):
                    if p.name.startswith(f"{old} "):
                        p = p.rename(p.with_name(new + p.name[len(old):]))
                    if p.suffix == ".md":
                        _rewrite(p, swap, vault)
        if not event:
            glossary = vault.glossary_path(old)
            if glossary.exists():
                glossary = glossary.rename(vault.root / GLOSSARY_DIR / f"{new} (glossary).md")
                _rewrite(glossary, swap, vault)
            trash([p for p in (vault.root / COURSE_FILES_DIR).glob(f"{old} (*).md")] if not same else [])
            for p in (vault.root / TOPICS_DIR).glob("*.md") if (vault.root / TOPICS_DIR).is_dir() else []:
                _rewrite(p, swap, vault)

        # 2. Stenny's data folder (Recordings/): the folder, raw outputs, paths in its files
        if old_data.is_dir():
            old_data.rename(new_data)
            for p in list(new_data.iterdir()):
                if p.name.startswith(f"{old} "):
                    p = p.rename(p.with_name(new + p.name[len(old):]))
                if p.suffix == ".json":
                    _rewrite(p, lambda t: _replace_json(t, old, new, [(old_data, new_data), (old_dir, new_dir)], swap))
                elif p.suffix == ".md":
                    _rewrite(p, swap)

        # 3. the config, the lecturer's OK, queued final passes
        if not event and old in cfg.courses:
            _rename_in_config(cfg, old, new, undo)
        _rename_consent(old, new, key)
        for job in _queue_jobs():
            _rewrite(job, lambda t: _replace_job(t, old, new, old_data, new_data))

        if not event:
            course_files.rebuild(vault, new, log=lambda *_: None)
            course_files.rebuild_topics(vault, log=lambda *_: None)
    return new


def _replace_json(text: str, old: str, new: str, moves: list[tuple[Path, Path]], swap) -> str:
    """session.json / segments.json: the course's name, absolute paths (its data and vault folders), and file
    names in them."""
    try:
        data = json.loads(text)
    except ValueError:
        return text

    def walk(v, key=None):
        if isinstance(v, dict):
            return {k: walk(x, k) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, str):
            if key in ("course", "event") and v == old:
                return new
            for a, b in moves:  # a path as Path wrote it (backslashes on Windows) or with forward slashes
                for old_dir, new_dir in {(str(a), str(b)), (Path(a).as_posix(), Path(b).as_posix())}:
                    v = v.replace(old_dir + "/", new_dir + "/").replace(old_dir + "\\", new_dir + "\\")
            return swap(v)
        return v

    changed = walk(data)
    return text if changed == data else json.dumps(changed, ensure_ascii=False, indent=1)


def _replace_job(text: str, old: str, new: str, old_data: Path, new_data: Path) -> str:
    try:
        job = json.loads(text)
    except ValueError:
        return text
    if job.get("course") != old:
        return text
    job["course"] = new
    for k in ("file", "live"):
        try:  # as a Path, so "/" and Windows' "\" both count
            job[k] = str(new_data / Path(job[k]).relative_to(old_data)) if job.get(k) else job.get(k)
        except ValueError:
            pass
    return json.dumps(job, indent=1)


def _rename_consent(old: str, new: str, key: str) -> None:
    from . import app_live
    given = app_live._consent()
    kind = "event" if key == "event" else "course"
    moved = {f"{use}/{kind}/{new}" if c == f"{use}/{kind}/{old}" else c
             for c in given for use in [c.split("/", 1)[0]]}
    if moved != given:
        app_live._save_consent(moved)


def delete_course(cfg: Config, name: str, event: bool = False) -> tuple[str, dict]:
    """A whole course (or talk) to the Trash: every lecture in the vault and in Stenny's data folder (Recordings/) (audio, raw
    output, session files), its glossary and course files, queued final passes; a course leaves the config. Returns
    what it says and what `restore_course` needs: what went where, the course's table, the lecturer's OKs."""
    target = _target(cfg, name, event)
    name = target.name
    if (rec := _recording()) and rec.get("course") == name:
        raise ManageError(tr("{name} is recording right now. Delete it when the recording is done.", name=name))
    vault = cfg.vault_for(target)
    data = cfg.data_for(target)
    if not (vault.course_dir(name).exists() or data.exists() or (not event and name in cfg.courses)):
        raise ManageError(tr(f"There's no {'talk' if event else 'course'} called '{{name}}'.", name=name))
    with _Quiet():
        items = [vault.course_dir(name), data]
        if not event:
            items += [vault.glossary_path(name), *(vault.root / COURSE_FILES_DIR).glob(f"{safe_name(name)} (*).md")]
        prefix = str(data) + "/"
        for job in _queue_jobs():
            try:
                d = json.loads(job.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if d.get("course") == name or str(d.get("file", "")).startswith(prefix):
                items.append(job)
        moved = trash(items)
        table = _remove_from_config(cfg, name) if not event and name in cfg.courses else None
        from . import app_live
        kind = "event" if event else "course"
        given = app_live._consent()
        kept = {c for c in given if c.split("/", 1)[-1] != f"{kind}/{name}"}
        if kept != given:
            app_live._save_consent(kept)
        if not event:
            course_files.rebuild_topics(vault, log=lambda *_: None)
    undo = {"moved": moved, "config": table, "consent": sorted(given - kept)}
    return tr("Moved {name} to the {trash}.", name=name, trash=trash_name()), undo


def restore_course(cfg: Config, name: str, moved: list[dict], config: str | None = None,
                   consent: list[str] | None = None, event: bool = False) -> str:
    """Undo for `delete_course`: everything back from the Trash, the course's table back in the config (`config`,
    as it was, comments too) and the lecturer's OKs (`consent`)."""
    target = _target(cfg, name, event)
    name = target.name
    vault = cfg.vault_for(target)
    kind = "event" if event else "course"
    roots = [vault.course_dir(name), cfg.data_for(target), jobs.QUEUE_DIR]
    if not event:
        roots += [vault.glossary_path(name), vault.root / COURSE_FILES_DIR]  # its course files are made again
    if config is not None:
        try:
            table = tomllib.loads(config)
        except tomllib.TOMLDecodeError:
            table = None
        if event or list(table or {}) != ["courses"] or list(table["courses"]) != [name]:
            raise ManageError(tr("That isn't {name}'s part of the config.", name=name))
    with _Quiet():
        put_back(moved, vault, roots)
        if config is not None and name not in config_load(cfg.path).courses:
            text = cfg.path.read_text(encoding="utf-8")
            courses._write(cfg.path, text.rstrip("\n") + "\n\n" + config.strip("\n") + "\n")
        from . import app_live
        ok = {c for c in consent or [] if c.split("/", 1)[-1] == f"{kind}/{name}"}
        given = app_live._consent()
        if ok - given:
            app_live._save_consent(given | ok)
        if not event:
            course_files.rebuild(vault, name, log=lambda *_: None)
            course_files.rebuild_topics(vault, log=lambda *_: None)
    return tr("{name} is back.", name=name)


def forget_course(cfg: Config, name: str) -> str:
    """Undo for adding a course: its table leaves the config again, as long as nothing was recorded for it."""
    target = _target(cfg, name, False)
    vault = cfg.vault_for(target)
    data = cfg.data_for(target)
    if ((vault.course_dir(target.name).is_dir() and _visible(vault.course_dir(target.name)))
            or (data.is_dir() and any(data.iterdir())) or vault.glossary_path(target.name).exists()):
        raise ManageError(tr("{name} has recordings now, so it stays. Remove it from the course list instead.",
                             name=target.name))
    if target.name in cfg.courses:
        _remove_from_config(cfg, target.name)
    return tr("Removed {name}.", name=target.name)


def _remove_from_config(cfg: Config, name: str) -> str:
    """The course's table goes from config.toml, header and settings (comments elsewhere stay). Returns it."""
    text = cfg.path.read_text(encoding="utf-8")
    for m in courses.HEADER.finditer(text):
        if name in tomllib.loads(f"{m.group(1)} = 1"):
            break
    else:
        raise ManageError(tr("'{name}' isn't written as its own table in the config.", name=name))
    _, end = courses._section(text, name)
    rest = text[end:]
    new = text[:m.start()].rstrip("\n") + ("\n\n" + rest.lstrip("\n") if rest.strip() else "\n")
    courses._write(cfg.path, new)
    return text[m.start():end]
