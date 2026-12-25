# FrameCut

Video editing for **Claude, Codex and ChatGPT**, maintained by FrameCore Works. FrameCut turns your own footage into a finished, reviewed film: it asks what the film is for, analyses the material, transcribes speech, shows the whole film as a storyboard, then cuts, captions, mixes and renders it. If you want to finish in another editing program, it hands over the list of cuts.

**Current plugin version: 0.26.2.** FrameCut is a complete standalone plugin: it needs no other plugin, starts with its own short brief and takes a film from the footage to the delivered MP4 with subtitle files. It also works as the editing companion of [FrameCore Works Creative Studio](https://github.com/FrameCoreWorks/framecore-works-creative-studio) when both are installed: then Studio keeps the brief, idea, copy, board acceptance and delivery, and FrameCut does the analysis, edit, captions, mix, render and QA. The plugins talk through the shared `framecore-task-result/1` contract also used by FrameMotion, Toolbox and Open Assets.

**Install:** paste this repository's link into your assistant and ask it to install FrameCut; see [Installation](INSTALL.md) for each host.

[![Eight moments of one vertical film: an orange rocket at night with a title, the crawler that carries it, the drive at dawn and the rocket under a blue sky; a line on the left shows how far it has come](assets/demo/film-moments.jpg)](assets/demo/README.md)

One film from public NASA footage: the rocket's slow drive to the launch pad, with a line that shows how far it has come ([about this film](assets/demo/README.md)).

## What it does

- **Ideas**: two or three different films from the same material, with openings, engines and endings you can mix; for a music video it looks up the artist, the song and the genre first. Rough versions can be compared blind.
- **Highlights and clips** from a long recording, interview or podcast, each a complete thought with a hook.
- **Full edits** of footage, screen recordings, photos and mixed material, in several aspect ratios from one timeline.
- **Captions and subtitles**: word-timed captions burned in, SRT and VTT files, readability and platform safe-zone checks, translations as separate approved text.
- **Sound**: a voice that starts before its picture or runs on after it, music lowered under speech and cut to the film's length with its own opening and ending, the right loudness, and with Earshot (from Toolbox or FrameMotion), effects placed on the cuts. With FrameMotion installed, music and effects can be written for the finished cut.
- **Colour and finish**: shots measured and matched to each other, a grade per shot, one look and moving grain over the film, whip and zoom transitions with motion blur.
- **Footage straight from the camera**: HDR from phones converts itself, and log footage from Sony, Canon, Panasonic, Fujifilm, Nikon, DJI, ARRI and Apple becomes a normal picture with one command, also with your own .cube file.
- **One part of the picture**: a face, a number plate or a screen made unreadable, or the light put on one person, following them through the shot.
- **Shaky shots held calmer**, or as still as on a tripod.
- **A master copy**: ProRes, a version without words, and voice, music and effects as separate files.
- **People talking to the camera**: takes of one line side by side as close-ups, jumps inside a take hidden by coming closer, two cameras or a separate sound recorder lined up by their sound, and a recorded voice cleaned of noise, boom and uneven lines. Finding faces and cleaning a voice need a free add-on of about 25 MB, which FrameCut asks about first.
- **Another shape**: a 9:16 version of the same edit, built around the speaker's face or, without one, around detail and movement, and drawn on a sheet to correct by eye. Captions that would cover a face are pointed out.
- **A second look**: checks for repeated footage, long holds, jumps, dead sound and flat rhythm, with both sides of every cut drawn side by side.
- **One project, one memory**: the decisions about idea, look and exact words live in one small file (`framecore-passport.json`) that Creative Studio, FrameMotion and FrameCut all read.
- **Team mode on request**: one agent does the work by default; ask for a team and several work at once, each with its own role. It uses several times the tokens, so FrameCut shows the crew and waits for your yes.
- **Storyboard first**: the whole film as numbered contact sheets for your corrections before the final render.
- **Handoff to DaVinci Resolve or Premiere**: the whole timeline, not only the cuts: dissolves, speed, framing and moves, voice, music and effects on their own tracks with their levels, notes as markers. Titles, grades and special effects are rebuilt there, and the export lists them. When the editor sends the timeline back, FrameCut lists what was changed and takes it over. Opening these files in a named editor has not been tested yet.

## Start here

- [Installation](INSTALL.md) for Claude Code, the Claude apps, Codex and ChatGPT
- [The skill](plugins/framecut/skills/framecut/SKILL.md), its [captions method](plugins/framecut/skills/framecut/captions/CAPTIONS.md) and [editor craft](plugins/framecut/skills/framecut/references/editor-craft.md)
- [Plugin changelog](plugins/framecut/CHANGELOG.md)
- [Development rules](AGENTS.md) and the latest [handover](docs/handover-2026-12-23.md)

## What it needs

The editing core needs no account and no API key, and uploads nothing. Without code execution FrameCut plans the edit, shows the storyboard and writes an Edit Pack for an editor. With Python 3.10+, Pillow and FFmpeg/FFprobe it edits and renders; burning captions or titles into the picture also needs FFmpeg with libass (Homebrew's FFmpeg has none: FrameCut then renders text-free edits and says what is missing, and the SRT/VTT files are still written). Speech-to-text uses PyWhisperCpp with the multilingual Whisper tiny model (the more accurate base model when captions are shown or the speech is not English), installed for the conversation only after you agree. The optional 1:1 rebuild of a client's reel ([reference](plugins/framecut/skills/framecut/references/reference-reel-rebuild.md)) can use paid generators on the user's own account, each step only after a yes with its cost.

## Licence

Apache-2.0. Bundled fonts keep their OFL licence; the music-video editing reference adapts rules from [Vidmoat Skills](https://github.com/vidmoat/skills) (Vidmoat Skills contributors, CC-BY-4.0) with attribution; see [NOTICE](plugins/framecut/NOTICE).
