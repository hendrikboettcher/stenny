---
description: Study a university course with the student's own lecture transcripts from Stenny. Use when the student wants to learn, revise, go through a lecture, be quizzed or prepare for an exam on a course that Stenny recorded.
argument-hint: "[course]"
---

I want to study $ARGUMENTS with my lecture transcripts from Stenny.

Use the Stenny tools: list my courses first if no course is named above (and ask which one), then list the lectures of the course, read the summaries, and read the transcripts for details. Then help me learn it: give me a short overview of what the lectures covered so far and ask what I want to do (explain a topic, go through a lecture, quiz me, prepare for the exam).

Name the lecture once and then cite passages by their time only, like [1:58:41]: at most once per point, always with the full timestamp the tools give (never shortened to h:mm). The transcripts are automatic, so check unclear names and terms against the course's glossary.

If the Stenny tools are missing or fail to start, tell me what Stenny's plugin needs and stop there:
- the Stenny app installed on this computer (https://stenny.eu), with at least one lecture
- Node.js on this computer (https://nodejs.org), which Claude uses to start Stenny's connector in Cowork and Claude Code
- in a normal Claude chat, plugins can't start programs on the computer: there Stenny works as the Claude extension that Stenny's Settings ▸ Use with Claude installs
