# Project passport and team mode

Two shared habits of the FrameCore Works plugins. FrameCut has both by itself and works the same with the others.

- [Project passport](#project-passport)
- [From the passport to the look card](#from-the-passport-to-the-look-card)
- [One agent or a team](#one-agent-or-a-team)
- [Team mode, step by step](#team-mode-step-by-step)

## Project passport

`framecore-passport.json` in the project's folder holds what was decided: the idea, the look, the exact words, the sources and what is locked. The user explains the project once and every plugin reads the same page ([example](../assets/passport/example.json), tool: [`passport.py`](../assets/passport/passport.py), Python's standard library, no network). It holds decisions about the project; FrameCut's own project file keeps the edit.

```bash
python3 <skill>/assets/passport/passport.py show                       # finds the file here or up to four folders above
python3 <skill>/assets/passport/passport.py init --title "Harbour lights" --language en
python3 <skill>/assets/passport/passport.py set look.colors.accent "#e8a13a"
python3 <skill>/assets/passport/passport.py decide "Direction 2 with the ending of 3" --about idea --reason "it ends on people" --lock idea
```

1. **Read it first** in every job. What it answers is not asked and not designed again. No file means nothing changes.
2. **Start one** when the work goes on after the first answer and there is none: a direction was chosen, designed pieces join the film, or more than one film comes from the material. Not for a trim, a caption repair or a question. Say it in one line: "I am keeping the decisions in `framecore-passport.json` in this project's folder." Do not write it when the user does not want the file.
3. **The user's newest words win.** Change the file, then the film. Only the user locks a field; a locked one changes with `--user-said "their words"`, and that sentence is never invented.
4. **Propose, do not overwrite.** Another colour, idea or word than the passport's is a question to the user. A detail of the edit is yours: record it with `decide "..." --by framecut` when another plugin has to know it.
5. **Hand on the path** of the file, not a retelling. Before delivery `passport.py compare <project.json>` lists colours outside the palette and locked words that are missing; it reads text, not pixels, so look at the frames too.

No prices, contacts, passwords or private remarks about people. The file is not delivered with the film.

## From the passport to the look card

| Look card ([one film, several engines](one-film-several-engines.md#the-look-card)) | Passport |
| --- | --- |
| Background, main, accent | `look.colors.ground`, `ink`, `accent` (and `second`) |
| Type | `look.fonts.display`, `look.fonts.text` |
| Movement | `look.movement` |
| Light and depth | `look.light` |
| Texture | `look.texture`; its `grain` (0 to 1) says how strong, not which number: start at 8 in FrameCut's `grain` and decide on a frame |
| Sound | `sound.direction`, `sound.leaves_free` |
| Repeats, never | `look.repeats`, `look.never` |

Final titles, captions of approved copy and the end card take their words from `copy`, letter for letter. The footage decides what the passport leaves open: pick the colours from the frame everything else must sit beside, and write them into the passport, so that a title made elsewhere gets the same ones. When the footage contradicts a locked colour, show both on one still and ask.

## One agent or a team

**One agent is the default.** You do every job yourself, one after another. Never start helpers because a task looks big.

**A team works only when the user asks for it in plain words** ("team mode", "tryb zespołu", "use several agents"). It costs about four times the tokens of one agent for one round of ideas and more for a whole production. "One agent" ends it at any moment, and so does the end of the project; the work done so far stays.

A team helps where separate heads matter: watching many hours in parts, several cuts made without seeing each other, finishing jobs that do not touch the same file, a viewer who did not make the film. It does not help with one short edit, and one timeline is always held by one agent. Say so when the user asks for a team for such work, then respect their choice.

## Team mode, step by step

1. **Check the host.** It needs a tool that starts helpers (in Claude Code the Agent or Task tool). Without one, or when the user's settings forbid it, say: "Here I can only play the roles in turn. It is one voice, so treat the review as a self-check." Never describe a role you played as a separate agent.
2. **Write down what is settled** in the passport before anyone starts. Helpers know only what is written.
3. **Show the crew card and wait for yes:** which helpers, what each hands in, how many run in all, and the cost in plain words. When the user named the team and accepted the cost in the same message, show the card and go on. A new stage gets a new card, in one line.
4. **Pick a room:** `python3 <skill>/assets/team/team.py rooms`, then `plan <room>`. Remove every role whose result nobody will use. Three to five at once; more, or a second round of repairs, only when the user asks.
5. **Brief each helper in writing:** `team.py brief footage-logger --task "recordings A and B, ..." --out <absolute path> --passport <file>`. One result file per helper, never the same file. Two helpers in the same role get different tasks.
6. **You are the lead.** You alone talk to the user, change the passport and run `apply` on the project: helpers hand in lists, operations and files. Open what they made, check their times against the footage, decide, and join it into one film. When two disagree, name it and decide by the brief.
7. **Fresh eyes last.** The cold viewer gets a `blind-pack` or the finished file, without author or explanation ([the blind look](edit-ideas.md#4-the-blind-look)).
8. **Report briefly:** the result, what was thrown away, how many helpers ran, the tokens when the host shows them, and what nobody checked.

A helper has no more rights than you: no paid generation, uploads, messages or publishing without the user's yes for that step.
