# Stenny for Claude

[Stenny](https://stenny.eu) records university lectures on your Mac or Windows PC and transcribes them on the computer itself, with a local Whisper model. This plugin lets Claude read what Stenny made, so you can study with your own lectures: ask what the lecturer said about a topic, go through a lecture, or get quizzed before an exam. Claude answers from your transcripts and cites the lecture and the time, like "Lecture 3 [1:58:41]". During a lecture, Claude can also read what Stenny has transcribed so far, about half a minute behind the room.

## What you need

- **Stenny**, installed on the same computer, with some lectures recorded or added: https://stenny.eu
- **Node.js** (https://nodejs.org): Claude starts the plugin's small connector with it.
- **Cowork or Claude Code** on that computer. The connector is a local program, so it runs where Claude runs on your computer, not on claude.ai in a browser or on your phone. For a normal chat in the Claude desktop app, install Stenny's Claude extension instead: in Stenny, open Settings ▸ Use with Claude. The extension needs no Node.js and works in the desktop app's chats, Cowork and Code alike, so if you have it already, you don't need this plugin too (Claude would see Stenny's tools twice).

## Install

In the Claude desktop app or on claude.ai: Customize ▸ Plugins ▸ Discover, search for Stenny, then Add. Or add this repository as a marketplace (Add ▸ Add marketplace, `hendrikboettcher/stenny`). In Claude Code:

```
/plugin install stenny --marketplace hendrikboettcher/stenny
```

## What's in it

- **The Stenny connector** (a local MCP server, `server/index.js`). Its tools: `list_courses`, `list_lectures`, `get_transcript`, `get_summary`, `search_lectures`, `get_glossary`, `suggest_glossary_corrections` and `suggest_glossary_terms`.
- **The study skill** (`/stenny:study <course>`): starts a study session on one course.

## What it runs, reads and writes

`server/index.js` is short and readable. It finds the Stenny installed on this computer and starts its connector, `stenny mcp`, which speaks MCP over stdin and stdout:

1. the engine inside the Stenny app: `Stenny.app/Contents/Resources/engine` in `/Applications` or `~/Applications` on a Mac; on Windows `engine\` in the folder Stenny's installer recorded in the registry (`Software\stenny\Stenny`, read with `reg query`), in `%LOCALAPPDATA%\Stenny` or in `Program Files\Stenny`
2. otherwise a `stenny` command in `~/.local/bin` or on the PATH (older installs), after asking it whether it has the connector

If there is no Stenny, the connector tells Claude so, with a link to stenny.eu, instead of failing silently.

The connector reads your lectures from your Stenny folder: transcripts, AI summaries and course glossaries. Claude gets them as clean text, without file paths or microphone names. The one change it can make is adding misheard names and terms to a course glossary, in the automatic sections Stenny keeps there, so future transcripts spell them right; the student's own glossary entries always win. It never changes a transcript.

Nothing is sent anywhere by the plugin: no network requests, no telemetry. Your audio never leaves the computer. The text Claude reads goes to Claude as part of your conversation, like anything else you share in a chat. Privacy policy: https://stenny.eu/privacy

## Help

Questions and problems: https://github.com/hendrikboettcher/stenny/issues
