import json
import shutil

import pytest

from stenny import app_live, app_server, jobs, manage, paths, share
from stenny import config as config_mod
from stenny.pipeline import home_relative
from stenny.render import Lecture, parse_frontmatter, raw_md, summary_md, transcript_md

PARAGRAPHS = [{"start": 4.0, "text": "Welcome to Data Analytics 2026 edition."}]
SECTIONS = [{"at": 0, "title": "Intro"}]
NAME = "Data Analytics"


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A vault with three lectures of one course (the second one queued), its data folder, a queue job, the
    lecturer's OK; the Trash is a folder."""
    vault, data, system = tmp_path / "vault", tmp_path / "data", tmp_path / "data" / "_System"
    system.mkdir(parents=True)
    (system / "config.toml").write_text(f'folder = "{(vault / "Lectures").as_posix()}"\ndata_dir = "{data.as_posix()}"\n\n'
                                        f'[courses."{NAME}"]  # mine\nlanguage = "en"\naliases = ["da"]\n\n'
                                        '[courses.Other]\nlanguage = "fr"\n', encoding="utf-8")
    monkeypatch.setattr(paths, "CONFIG_DIR", system)
    monkeypatch.setattr(jobs, "LOGS_DIR", system)
    monkeypatch.setattr(jobs, "QUEUE_DIR", data / "Queue")
    monkeypatch.setattr(manage, "_recording", lambda: None)
    trashed = tmp_path / ".Trash"
    trashed.mkdir()

    def trash(items):  # as the real Trash: a name it has already gets a number
        moved = []
        for p in [p for p in items if p.exists()]:
            to, n = trashed / p.name, 1
            while to.exists():
                n += 1
                to = trashed / f"{p.name} {n}"
            moved.append({"from": str(p), "to": shutil.move(p, to)})
        return moved

    monkeypatch.setattr(manage, "trash", trash)
    monkeypatch.setattr(manage.sys, "platform", "darwin")
    root, course_data = vault / "Lectures", data / "Recordings" / NAME
    course_data.mkdir(parents=True)
    dates = ["2026-10-20", "2026-10-27", "2026-10-29"]
    for n, date in enumerate(dates, 1):
        folder = root / NAME / date
        folder.mkdir(parents=True)
        names = {"transcript": f"{NAME} {date}.md", "summary": f"{NAME} {date} (summary).md"}
        lec = Lecture(course=NAME, date=date, start_time="10:00", duration=60, languages=["en"], language_note="en",
                      model="m", source=f"live {date}", number=n, names=names, status="queued" if n == 2 else "final",
                      audio=f"{home_relative(course_data)}/{date}.opus",
                      raw_file=f"{home_relative(course_data)}/{NAME} {date} (raw).md")
        (folder / names["transcript"]).write_text(transcript_md(lec, PARAGRAPHS, SECTIONS), encoding="utf-8")
        if n != 2:
            (folder / names["summary"]).write_text(summary_md(lec, "About it.", "x"), encoding="utf-8")
        (course_data / f"{date}.opus").write_bytes(b"x")
        (course_data / f"{NAME} {date} (raw).md").write_text(raw_md(lec, []), encoding="utf-8")
        (course_data / f"{date}.session.json").write_text(json.dumps(
            {"course": NAME, "recording": str(course_data / f"{date}.live.pcm"), "folder": date}), encoding="utf-8")
        (course_data / f"{date}.segments.json").write_text(json.dumps(
            {"meta": {"folder": str(folder), "lecture": {"course": NAME}}, "segments": []}), encoding="utf-8")
    (root / "_Glossaries").mkdir()
    (root / "_Glossaries" / f"{NAME} (glossary).md").write_text(
        f'---\ncourse: "{NAME}"\n---\n# Glossary: {NAME}\n\n## Terms\n- kNN\n', encoding="utf-8")
    jobs.QUEUE_DIR.mkdir()
    (jobs.QUEUE_DIR / "j.json").write_text(json.dumps(
        {"file": str(course_data / "2026-10-27.live.pcm"), "course": NAME, "live": str(course_data / "2026-10-27.session.json")}), encoding="utf-8")
    (system / "consent.json").write_text(json.dumps([f"record/course/{NAME}", "share/course/Other"]), encoding="utf-8")
    cfg = config_mod.load(system / "config.toml")
    from stenny import course_files
    course_files.rebuild(cfg.vault_for(), NAME, log=lambda *_: None)
    return cfg, trashed


def test_rename_lecture_sets_a_title_the_library_and_shared_copies_show(env):
    cfg, _ = env
    manage.rename_lecture(cfg, NAME, "2026-10-29", "  Decision   trees ")
    entry = share.find(cfg, NAME, "2026-10-29")
    assert entry["title"] == "Decision trees" and entry["number"] == 3
    assert "# Data Analytics – Lecture 3: Decision trees (2026-10-29)" in share.shared_text(entry)
    assert share.share_name(entry, "pdf") == "Data Analytics – Lecture 3 – Decision trees (2026-10-29).pdf"
    manage.rename_lecture(cfg, NAME, "2026-10-29", "")
    assert share.find(cfg, NAME, "2026-10-29")["title"] is None


def test_renaming_back_to_the_number_is_no_title(env):
    cfg, _ = env
    manage.rename_lecture(cfg, NAME, "2026-10-29", "Decision trees")
    assert manage.rename_lecture(cfg, NAME, "2026-10-29", "lecture 3") == ""
    assert share.find(cfg, NAME, "2026-10-29")["title"] is None


def test_the_final_pass_keeps_the_title(env):
    from stenny.pipeline import own_title
    from stenny.vault import LectureFiles
    cfg, _ = env
    manage.rename_lecture(cfg, NAME, "2026-10-27", "Trees")
    assert own_title(LectureFiles(cfg.folder / NAME / "2026-10-27", NAME)) == "Trees"
    lec = Lecture(course=NAME, date="2026-10-27", start_time="10:00", duration=60, languages=["en"], language_note="",
                  model="m", source="s", number=2, name="Trees")
    assert parse_frontmatter(transcript_md(lec, PARAGRAPHS, SECTIONS))["title"] == "Trees"


def test_delete_lecture_trashes_everything_and_renumbers(env):
    cfg, trashed = env
    manage.delete_lecture(cfg, NAME, "2026-10-27")
    assert not (cfg.folder / NAME / "2026-10-27").exists()
    assert {p.name for p in trashed.iterdir()} == {"2026-10-27", "2026-10-27.opus", "2026-10-27.session.json",
                                                   "2026-10-27.segments.json",
                                                   f"{NAME} 2026-10-27 (raw).md", "j.json"}
    assert (cfg.recordings_dir / NAME / "2026-10-20.opus").exists()
    third = parse_frontmatter((cfg.folder / NAME / "2026-10-29" / f"{NAME} 2026-10-29.md").read_text(encoding="utf-8"))
    assert third["lecture"] == 2 and third["previous"] == f"[[{NAME} 2026-10-20]]"


def test_deleting_the_last_lecture_removes_the_course_folder(env):
    cfg, _ = env
    for d in ["2026-10-20", "2026-10-27", "2026-10-29"]:
        manage.delete_lecture(cfg, NAME, d)
    assert not (cfg.folder / NAME).exists()


def test_a_running_recording_is_neither_renamed_nor_deleted(env):
    cfg, _ = env
    path = cfg.folder / NAME / "2026-10-29" / f"{NAME} 2026-10-29.md"
    path.write_text(path.read_text(encoding="utf-8").replace('status: "final"', 'status: "live"'), encoding="utf-8")
    for call in (lambda: manage.delete_lecture(cfg, NAME, "2026-10-29"),
                 lambda: manage.rename_lecture(cfg, NAME, "2026-10-29", "x")):
        with pytest.raises(manage.ManageError, match="still running"):
            call()


def test_rename_course_everywhere(env):
    cfg, _ = env
    new = "Data Analytics – Fall"
    manage.rename_course(cfg, "da", new)
    root, data = cfg.folder, cfg.recordings_dir
    assert not (root / NAME).exists() and not (data / NAME).exists()
    transcript = root / new / "2026-10-29" / f"{new} 2026-10-29.md"
    text = transcript.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)
    assert fm["course"] == new and fm["previous"] == f"[[{new} 2026-10-27]]"
    assert f"# {new} – Lecture 3 (2026-10-29)" in text
    assert f"{home_relative(data / new)}/{new} 2026-10-29 (raw).md" in text and fm["audio"].startswith(home_relative(data / new))
    assert "Welcome to Data Analytics 2026 edition." in text  # the words of the lecture stay
    assert (root / new / "2026-10-29" / f"{new} 2026-10-29 (summary).md").exists()
    assert (root / "_Glossaries" / f"{new} (glossary).md").read_text(encoding="utf-8").count(new) == 2
    assert not list((root / "_Course Files").glob(f"{NAME} (*"))
    assert (root / "_Course Files" / f"{new} (overview).md").exists()
    assert (data / new / f"{new} 2026-10-20 (raw).md").exists()
    session = json.loads((data / new / "2026-10-20.session.json").read_text(encoding="utf-8"))
    assert session["course"] == new and session["recording"] == str(data / new / "2026-10-20.live.pcm")
    meta = json.loads((data / new / "2026-10-20.segments.json").read_text(encoding="utf-8"))["meta"]
    assert meta == {"folder": str(root / new / "2026-10-20"), "lecture": {"course": new}}
    job = json.loads((jobs.QUEUE_DIR / "j.json").read_text(encoding="utf-8"))
    assert job["course"] == new and job["live"] == str(data / new / "2026-10-27.session.json")
    assert json.loads((paths.CONFIG_DIR / "consent.json").read_text(encoding="utf-8")) == ["record/course/" + new, "share/course/Other"]
    text = cfg.path.read_text(encoding="utf-8")
    assert "# mine" in text
    course = config_mod.load(cfg.path).course(new)
    assert course.aliases == ["da"] and course.calendar == [NAME] and course.language == "en"
    assert [e["course"] for e in share.library(config_mod.load(cfg.path))] == [new] * 3


def test_rename_course_refuses_a_taken_name(env):
    cfg, _ = env
    for name in ("Other", "other", "da"):
        with pytest.raises(manage.ManageError, match="already"):
            manage.rename_course(cfg, NAME, name)
    with pytest.raises(manage.ManageError, match="can't contain"):
        manage.rename_course(cfg, NAME, "A/B")
    assert (cfg.folder / NAME).exists()


def test_rename_course_waits_for_a_running_final_pass(env):
    cfg, _ = env
    with jobs.QueueLock():
        with pytest.raises(manage.ManageError, match="being made"):
            manage.rename_course(cfg, NAME, "New")
    assert (cfg.folder / NAME).exists()


def test_the_app_server_reports_problems_as_messages(env):
    cfg, _ = env
    assert app_server.handle(cfg, {"id": 1, "method": "rename_course", "params": {"course": NAME, "name": "Other"}}) \
        == {"id": 1, "error": "There's already a course called 'Other'."}
    reply = app_server.handle(cfg, {"id": 2, "method": "rename_lecture",
                                    "params": {"course": NAME, "folder": "2026-10-20", "title": "Intro"}})
    assert reply["result"] == {"title": "Intro"}
    reply = app_server.handle(cfg, {"id": 3, "method": "add_course", "params": {"name": "Stats", "language": "de"}})
    assert reply["result"]["message"] == "Added Stats."
    assert app_live._consent() == {f"record/course/{NAME}", "share/course/Other"}


def test_delete_course_trashes_it_all_and_leaves_the_config(env):
    cfg, trashed = env
    manage.delete_course(cfg, "da")
    root = cfg.folder
    assert not (root / NAME).exists() and not (cfg.recordings_dir / NAME).exists()
    assert {p.name for p in trashed.iterdir()} >= {NAME, f"{NAME} (glossary).md", f"{NAME} (overview).md", "j.json"}
    left = config_mod.load(cfg.path)
    assert list(left.courses) == ["Other"] and "# mine" not in cfg.path.read_text(encoding="utf-8")
    assert json.loads((paths.CONFIG_DIR / "consent.json").read_text(encoding="utf-8")) == ["share/course/Other"]
    assert share.library(left) == []


def test_delete_a_talk(env, tmp_path):
    cfg, trashed = env
    talk = cfg.events_root / "Guest Talk" / "2026-10-22"
    talk.mkdir(parents=True)
    (talk / "Guest Talk 2026-10-22.md").write_text('---\nevent: "Guest Talk"\n---\n# Guest Talk – 2026-10-22\n', encoding="utf-8")
    (cfg.recordings_dir / "Talks" / "Guest Talk").mkdir(parents=True)
    manage.delete_course(cfg, "Guest Talk", event=True)
    assert not (cfg.events_root / "Guest Talk").exists() and not (cfg.recordings_dir / "Talks" / "Guest Talk").exists()
    assert list(config_mod.load(cfg.path).courses) == [NAME, "Other"]


def test_deleting_what_isnt_there_says_so(env):
    cfg, _ = env
    with pytest.raises(manage.ManageError, match="no talk called"):
        manage.delete_course(cfg, "Nope", event=True)


def test_trash_on_windows_uses_the_recycle_bin(tmp_path, monkeypatch):
    """On Windows the files go to the Recycle Bin through PowerShell, the paths as JSON in an environment variable
    (never in the command line, so no quoting can break); an error it reports becomes a ManageError."""
    import subprocess
    import sys
    a, b = tmp_path / "Lectures" / "Kurs", tmp_path / "Ä ü's file.md"
    a.mkdir(parents=True)
    b.write_text("x", encoding="utf-8")
    calls = []

    def run(cmd, **kw):
        calls.append((cmd, kw))
        return subprocess.CompletedProcess(cmd, 0, stdout=calls[0][1].get("stdout_reply", ""), stderr="")

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", run)
    manage.trash([a, b, tmp_path / "gone"])
    cmd, kw = calls[0]
    assert cmd[0] == "powershell.exe" and cmd[-1] == manage.RECYCLE_PS and "SendToRecycleBin" in cmd[-1]
    assert json.loads(kw["env"]["STENNY_TRASH"]) == [str(a), str(b)]  # what doesn't exist is left out
    assert all(str(a) not in part for part in cmd)
    # Windows PowerShell 5.1 hands ConvertFrom-Json's array on as one object: it must be enumerated from a variable,
    # never from @(… | ConvertFrom-Json) (that passed every path at once: "path format not supported")
    assert "$items = $env:STENNY_TRASH | ConvertFrom-Json" in manage.RECYCLE_PS
    assert "@($env:STENNY_TRASH" not in manage.RECYCLE_PS

    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout="x: in use\n", stderr=""))
    with pytest.raises(manage.ManageError, match="in use"):
        manage.trash([a])


# --------------------------------------------------------------------------- the window's Undo

def tree(root):
    return {str(p.relative_to(root)): p.read_bytes() if p.is_file() else None for p in sorted(root.rglob("*"))}


def test_undo_puts_a_deleted_lecture_back_and_numbers_it_again(env, tmp_path):
    cfg, trashed = env
    vault, data = cfg.folder, tmp_path / "data"
    before = tree(vault / NAME), tree(data / "Recordings"), sorted(p.name for p in jobs.QUEUE_DIR.glob("*.json"))
    message, moved = manage.delete_lecture(cfg, NAME, "2026-10-27")
    assert "Trash" in message and {m["from"] for m in moved} >= {str(vault / NAME / "2026-10-27")}
    reply = app_server.handle(cfg, {"id": 1, "method": "restore_lecture",
                                    "params": {"course": NAME, "folder": "2026-10-27", "moved": moved}})
    assert "error" not in reply, reply
    assert (tree(vault / NAME), tree(data / "Recordings"), sorted(p.name for p in jobs.QUEUE_DIR.glob("*.json"))) == before
    assert not list(trashed.iterdir())
    third = parse_frontmatter((vault / NAME / "2026-10-29" / f"{NAME} 2026-10-29.md").read_text(encoding="utf-8"))
    assert third["lecture"] == 3


def test_undo_puts_back_the_last_lecture_and_its_course_folder(env):
    cfg, _ = env
    undo = [manage.delete_lecture(cfg, NAME, d)[1] for d in ["2026-10-20", "2026-10-27", "2026-10-29"]]
    assert not (cfg.folder / NAME).exists()
    manage.restore_lecture(cfg, NAME, "2026-10-29", undo[-1])
    assert (cfg.folder / NAME / "2026-10-29" / f"{NAME} 2026-10-29.md").exists()


def test_undo_never_moves_over_something_new_or_from_outside_the_trash(env, tmp_path):
    cfg, trashed = env
    _, moved = manage.delete_lecture(cfg, NAME, "2026-10-27")
    (cfg.folder / NAME / "2026-10-27").mkdir()
    with pytest.raises(manage.ManageError, match="something else is in its place"):
        manage.restore_lecture(cfg, NAME, "2026-10-27", moved)
    (cfg.folder / NAME / "2026-10-27").rmdir()
    assert len(list(trashed.iterdir())) == len(moved)  # nothing moved
    elsewhere = tmp_path / "elsewhere.md"
    elsewhere.write_text("x", encoding="utf-8")
    with pytest.raises(manage.ManageError, match="only puts back"):  # not out of a Trash
        manage.restore_lecture(cfg, NAME, "2026-10-27", [{"from": str(cfg.folder / NAME / "2026-10-27" / "x.md"),
                                                          "to": str(elsewhere)}])
    with pytest.raises(manage.ManageError, match="only puts back"):  # not into the lecture's places
        manage.restore_lecture(cfg, NAME, "2026-10-27", [{"from": str(tmp_path / "x.md"), "to": moved[0]["to"]}])
    gone = [{**m, "to": str(trashed / "gone")} if i == 0 else m for i, m in enumerate(moved)]
    with pytest.raises(manage.ManageError, match="isn't in the Trash any more"):
        manage.restore_lecture(cfg, NAME, "2026-10-27", gone)
    manage.restore_lecture(cfg, NAME, "2026-10-27", moved)
    assert (cfg.folder / NAME / "2026-10-27").is_dir()


def test_undo_brings_a_deleted_course_back_with_its_settings(env, tmp_path):
    cfg, trashed = env
    config_before = cfg.path.read_text(encoding="utf-8")
    vault_before = tree(cfg.folder)
    reply = app_server.handle(cfg, {"id": 1, "method": "delete_course", "params": {"course": "da"}})
    undo = reply["result"]["undo"]
    assert undo["config"].startswith(f'[courses."{NAME}"]  # mine') and undo["consent"] == [f"record/course/{NAME}"]
    reply = app_server.handle(cfg, {"id": 2, "method": "restore_course", "params": {"course": NAME, **undo}})
    assert "error" not in reply, reply
    cfg = config_mod.load(cfg.path)
    assert cfg.courses[NAME].aliases == ["da"] and "# mine" in cfg.path.read_text(encoding="utf-8")
    assert sorted(config_before.split("\n")) == sorted(cfg.path.read_text(encoding="utf-8").split("\n"))
    assert app_live._consent() == {f"record/course/{NAME}", "share/course/Other"}
    assert tree(cfg.folder) == vault_before
    assert [e["folder"] for e in share.library(cfg) if e["course"] == NAME] == ["2026-10-20", "2026-10-27", "2026-10-29"]


def test_undo_brings_back_only_the_course_s_own_table(env):
    cfg, _ = env
    _, undo = manage.delete_course(cfg, "da")
    with pytest.raises(manage.ManageError, match="isn't"):
        manage.restore_course(cfg, NAME, undo["moved"], '[courses."Other"]\nlanguage = "de"\nfolder = "/"\n')
    with pytest.raises(manage.ManageError, match="isn't"):
        manage.restore_course(cfg, NAME, undo["moved"], f'folder = "/"\n[courses."{NAME}"]\n')


def test_undo_a_course_rename_leaves_the_calendar_words_as_they_were(env):
    cfg, _ = env
    before = cfg.path.read_text(encoding="utf-8")
    new = manage.rename_course(cfg, NAME, "Statistics")
    assert config_mod.load(cfg.path).courses["Statistics"].calendar == [NAME]
    manage.rename_course(config_mod.load(cfg.path), new, NAME, undo=True)
    assert cfg.path.read_text(encoding="utf-8") == before
    assert (cfg.folder / NAME / "2026-10-29" / f"{NAME} 2026-10-29.md").exists()


def test_undo_adding_a_course_takes_it_out_again_until_it_has_recordings(env):
    cfg, _ = env
    before = cfg.path.read_text(encoding="utf-8")
    reply = app_server.handle(cfg, {"id": 1, "method": "add_course", "params": {"name": "Stats", "language": "de"}})
    assert reply["result"]["back"] is False
    manage.forget_course(config_mod.load(cfg.path), "Stats")
    assert cfg.path.read_text(encoding="utf-8") == before
    with pytest.raises(manage.ManageError, match="has recordings"):
        manage.forget_course(cfg, NAME)
    app_server.handle(cfg, {"id": 2, "method": "remove_course", "params": {"course": "Other"}})
    reply = app_server.handle(config_mod.load(cfg.path), {"id": 3, "method": "add_course", "params": {"name": "Other"}})
    assert reply["result"]["back"] is True


def test_trash_on_macos_says_where_each_item_went(tmp_path, monkeypatch):
    import subprocess
    import sys
    a = tmp_path / "a.md"
    a.write_text("x", encoding="utf-8")
    monkeypatch.setattr(sys, "platform", "darwin")
    reply = json.dumps({"failed": [], "moved": [[str(a), "/Users/x/.Trash/a 10-31-02-123.md"]]})
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout=reply, stderr=""))
    assert manage.trash([a]) == [{"from": str(a), "to": "/Users/x/.Trash/a 10-31-02-123.md"}]
    failed = json.dumps({"failed": [f"{a}: in use"], "moved": []})
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout=failed, stderr=""))
    with pytest.raises(manage.ManageError, match="in use"):
        manage.trash([a])


def recycle_record(path: str, when: int, version: int = 2) -> bytes:
    import struct
    text = (path + "\0").encode("utf-16-le")
    if version == 1:
        return struct.pack("<qqq", 1, 10, when) + text.ljust(520, b"\0")
    return struct.pack("<qqqi", 2, 10, when, len(text) // 2) + text


def test_the_recycle_bin_s_records_are_read(tmp_path):
    for version in (1, 2):
        assert manage._recycle_record(recycle_record(r"C:\Users\x\Stenny\Kurs\2026-10-20", 7, version)) == (
            7, r"C:\Users\x\Stenny\Kurs\2026-10-20")
    assert manage._recycle_record(b"\x03" + b"\0" * 40) is None and manage._recycle_record(b"") is None


def test_undo_on_windows_takes_the_newest_from_the_recycle_bin(tmp_path, monkeypatch):
    """Windows: the Recycle Bin is searched for the path ($I… records), the newest one wins, and both its files go."""
    import sys
    bin_dir = tmp_path / "$Recycle.Bin"
    mine, other = bin_dir / "S-1-5-21-1", bin_dir / "S-1-5-21-2"
    mine.mkdir(parents=True)
    other.mkdir()
    lecture = tmp_path / "Stenny" / "Kurs" / "2026-10-20"
    (tmp_path / "Stenny" / "Kurs").mkdir(parents=True)
    for name, when in (("$IAAAAAA", 5), ("$IBBBBBB", 9)):
        (mine / name).write_bytes(recycle_record(str(lecture), when))
        (mine / ("$R" + name[2:])).mkdir()
        (mine / ("$R" + name[2:]) / f"from {when}.md").write_text("x", encoding="utf-8")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(manage, "_recycle_bin", lambda original: bin_dir)
    vault = manage.Vault(tmp_path / "Stenny")
    manage.put_back([{"from": str(lecture), "to": None}], vault, [tmp_path / "Stenny" / "Kurs"])
    assert [p.name for p in lecture.iterdir()] == ["from 9.md"]
    assert sorted(p.name for p in mine.iterdir()) == ["$IAAAAAA", "$RAAAAAA"]
    with pytest.raises(manage.ManageError, match="isn't in the Recycle Bin"):
        manage.put_back([{"from": str(tmp_path / "Stenny" / "Kurs" / "gone"), "to": None}], vault,
                        [tmp_path / "Stenny" / "Kurs"])
