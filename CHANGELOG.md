# Repository changelog

The plugin's own changes are in [plugins/framecut/CHANGELOG.md](plugins/framecut/CHANGELOG.md).

## 2026-12-27

- FrameCut 0.29.1: music that keeps its last hit and replaces only itself, checks that point at the right cut, and much faster reviews of long recordings.
- FrameCut 0.29.0: a first cut that fits the kind of film, pictures over unbroken speech, a song removed from under an old interview, damaged recordings found early, and faster checks and boards.

## 2026-12-25

- FrameCut 0.28.0: starts for small everyday video edits, a short route for small jobs, a bundled caption font and readable caption sizes.
- FrameCut 0.27.0: chooses the frame rate of a new film, says why in one sentence and keeps it changeable.
- FrameCut 0.26.5: captions follow the right audio and warn about meaning changes.
- FrameCut 0.26.4: taste memory deletes only its own pictures.
- FrameCut 0.26.3: fixes from the post-release review.

## 2026-12-25

- FrameCut 0.26.2: fixes to short overlays, music ducking, quote checks, review stills, the export timing check and render reuse.

## 2026-12-24

- FrameCut 0.26.1: a smooth sky from a 10-bit camera no longer falls into faint bands.
- FrameCut 0.26.0: films of an hour and more: long shots, hundreds of cuts, sounds and overlays are worked on in parts, with level memory and no failure at the sound mix; finds a shot again by its description or its words.
- FrameCut 0.25.0: an effect in one part of the picture that follows a face or a marked thing: hide a face or a number plate, or put the light on one person.
- FrameCut 0.24.0: makes a song exactly as long as the film by leaving out or repeating whole bars, with its own opening and ending, and grades every join.
- FrameCut 0.23.0: takes back a timeline that an editor changed in DaVinci Resolve or Premiere and lists the changes in words, and remembers, if the user agrees, which ideas they liked and rejected.
- FrameCut 0.22.0: hands the whole timeline to DaVinci Resolve or Premiere: dissolves, speed, framing, voice and music with their levels.
- FrameCut 0.21.0: holds shaky shots calmer, or as still as on a tripod, without extra programs.
- FrameCut 0.20.0: takes HDR footage from phones as it is and turns log footage from cameras and drones into a normal picture, writes a ProRes master with separate sound parts, and keeps the exact brightness and colour tags of the source.
- FrameCut 0.19.0: cleans a recorded voice (noise, boom, sharp s, uneven lines) with one command, under every cut and without touching the recording.
- FrameCut 0.18.1: captions stay whole across a cut inside a sentence and after "Mr.", and `align-words` no longer stops on a word it did not hear.
- FrameCut 0.18.0: names cuts on closed eyes, measures the smile of a take, and lets the vertical crop and the camera follow the person who talks, with two of Google's MediaPipe models run locally.

## 2026-12-23

- FrameCut 0.17.3: the final loudness step raises the whole mix by one amount, so quiet music between the lines stays quiet.
- FrameCut 0.17.2: captions are transcribed with the more accurate base model, by FrameCut's own command, and a mistyped recording name gets a clear answer.
- FrameCut 0.17.1: the assistant uses FrameCut's own commands for short reels too, a thin black line at the edge of an old recording stays out of the vertical crop, an empty plan says so, and the README names the work with people talking to the camera.
- FrameCut 0.17.0: `compare-takes` puts the takes of a line side by side as close-ups and names the soft, dark, missing, turned or restless face; `sync-recordings` and `plan-cameras` cut between cameras with one sound throughout.
- FrameCut 0.16.0: `plan-punch-in` hides the jumps inside a speaker's take by coming closer with the eyes in place, and `check-edit` accepts a clear change of size.
- FrameCut 0.15.0: 9:16 crops are built around the speaker's face, and `check-legibility` names writing that covers a face.
- README: a picture of a finished film, how to install in one line, and plainer words. The plugin itself is unchanged.
- FrameCut 0.14.0: `sound-cues` gives the composer the moments, words and gaps of a locked cut; music and effects written for it with FrameMotion go on separate buses.
- FrameCut 0.13.1: corrected passport tool, and public texts say ChatGPT.
- FrameCut 0.13.0: hears clipped words at a cut and checks the finished film for planned words that nobody can hear.
- FrameCut 0.12.0: measures whether captions and titles can be read against the picture, and compares takes of a line side by side.
- FrameCut 0.11.0: reads and keeps the project passport shared by all plugins, and works with several agents when the user asks for it.
- FrameCut 0.10.0: large sources stay clean when reduced, and renders with graphics and grading take a fraction of the time.
- FrameCut 0.9.0: `plan-reframe` proposes and draws a crop for every shot when a wide edit is delivered in another shape.
- FrameCut 0.8.0: one path in nine steps, a shorter skill page, and a guide for making footage and several motion engines read as one film.
- FrameCut 0.7.0: a full grade and moving grain per shot, shots measured and matched to each other, whip and zoom transitions with motion blur.
- FrameCut 0.6.0: automatic research on the artist, song and genre, edit ideas with parts to mix, a step aside, blind choices between rough cuts, and faster work from long recordings.
- FrameCut 0.5.0: `check-edit` measures how a cut reads (repeats, long holds, jumps, silence, rhythm) and draws both sides of every join.
- Removed `fc030.tar`, a 2.6 MB package committed by accident with 0.4.0.

## 2026-12-22

- FrameCut 0.4.3: burned captions no longer shift the colours of a film tagged BT.709.
- FrameCut 0.4.2: caption burn-in keeps BT.709 colour tags with FFmpeg 8 and later.
- FrameCut 0.4.1: `plan-assembly` and `check-music` also read an Earshot sound map from Toolbox; without Toolbox nothing changes.
- FrameCut 0.4.0: `plan-assembly` counts shots in bars and beats of a song and puts a movement on a beat; `check-music` says where every finished cut falls.
- FrameCut 0.3.0: `read-speech` turns a transcript into a sheet of lines, takes and words that carry meaning; `plan-assembly` cuts by those line numbers and shortens long pauses; `check-speech` reads a cut back and names what changed; word times from `transcribe` keep the pauses.
- FrameCut 0.2.0: `analyze` gives a shot list with contact sheets and pauses measured against the recording's noise, for one source or all of them; `beats` gives a music map with bars, sections and tempo changes; the skill reads the sheets before it plans.

## 2026-12-15

- FrameCut 0.1.31: `beats` measures a precise tempo over the whole song (line fit), reports drift per 20 s, takes a known `--bpm`, marks kick accents and writes a click file to check the grid by ear.
- FrameCut 0.1.30: music-video editing page version 3 (shared with Creative Studio): precise tempo with a drift test, accent map, measured dance tempo, AI-clip joins and repairs, colour lessons, client notes and file checks; its hash is pinned in both repositories.

## 2026-12-14

- FrameCut 0.1.29: `qa-frames` in bounded memory: boards split into parts, density thinned above the frame cap instead of a refusal, and a report of density and peak memory (a synthetic 10-minute film: 530 MB to 77 MB).
- FrameCut 0.1.28: render time estimate and step budgets instead of a fixed 600 s, a stall watchdog, long renders started as background jobs, and review stills in one decoding pass (143 s to 8 s on a synthetic 2:37 film).
- FrameCut 0.1.27: `plan-assembly` builds a sequence from a shot list in source seconds (gain, fades, transitions, intro, outro, independent audio) and writes reviewed operations instead of hand-written ones or a script.
- FrameCut 0.1.26: honest documentation (HDR conform runs before `ingest`, editor export is picture cuts only) and the plugin release named in capabilities, receipts and `verify`; `tools/check.py` keeps the changelogs and README in step, `tools/bump.py` sets the release everywhere.

## 2026-12-11

- FrameCut 0.1.25: precise word times (`align-words`): CTC forced alignment adapted from WhisperX (BSD-2-Clause) with local wav2vec2 models, offered at first setup only for word-timed captions. See the [handover](docs/handover-2026-12-11.md).

## 2026-12-08

- FrameCut 0.1.24: meme and reaction beats: native zoom punch, shake, freeze and speed ramp, FrameMotion's drawn meme inserts as overlays, and famous reaction clips from the user or the Vlipsy MCP, offered once at the moment of need and recorded with their rights. See the [handover](docs/handover-2026-12-08b.md).
- FrameCut 0.1.23: a music-video editing compendium (`references/music-video-editing.md`, byte-identical with Creative Studio's copy), crediting Vidmoat Skills (CC-BY-4.0).

## 2026-12-07

- FrameCut 0.1.22: the skill description names FrameMotion for designed motion pieces.
- FrameCut 0.1.21: orchestration fixes: the renderer copy matches FrameMotion 0.16.1 (BT.709 export, glyph check), offers of other plugins install from the marketplace FrameCut came from, and FrameMotion is named instead of "Motion Graphics". See the [handover](docs/handover-2026-12-07.md).

## 2026-12-03

- FrameCut 0.1.20: dense QA frames around every cut (`qa-frames`) and back-timed music (`backtime-music`).
- FrameCut 0.1.19: the render receipt records whether loudnorm stayed linear (`technical.loudnorm_mode`, warning `loudness_dynamic`).
- FrameCut 0.1.18: `capabilities.json` names a readiness command, as the shared contract requires.

## 2026-12-02

- FrameCut 0.1.17: the render disk check uses an estimate of what the render writes instead of a fixed 2 GiB floor.

## 2026-11-29

- FrameCut 0.1.16: renders without libass when no text is burned in, `task-result` returns `framecore-task-result/1`, documentation drift from two audits fixed.

## 2026-11-27

- FrameCut 0.1.15: route choice for a 1:1 reel rebuild (person swap or generated frames).
- FrameCut 0.1.14: rebuilding a client's reel 1:1 from a reference.
- FrameCut 0.1.13: RIFE in the cloud and rules from real use.
- FrameCut 0.1.12: slow motion and smoother footage with Toolbox's RIFE.

## 2026-11-19

- FrameCut 0.1.11: link to FrameMotion's reel workflow, version 2.
- FrameCut 0.1.10: ready motion assets through FrameMotion's registry page.

## 2026-11-18

- FrameCut 0.1.9: YouTube outro fixes.
- FrameCut 0.1.8: mixed-source footage.
- FrameCut 0.1.7: YouTube intro and outro in the edit.

## 2026-11-17

- FrameCut 0.1.6: the checkpoint records the current layer.
- FrameCut 0.1.5: mandatory layered work (assembly to QC), one layer at a time with a check after each.
- FrameCut 0.1.4: Earshot through FrameMotion when Toolbox is absent, and motion returns as ProRes 4444 (alpha) or H.264.

## 2026-11-14

- FrameCut 0.1.3: a fixed, owner-approved welcome on a bare invocation, with a byte-check test.

## 2026-11-13

- FrameCut 0.1.2: caption size floor for phone-read films, Whisper base offered for non-English speech.
- FrameCut 0.1.1: music for reels, installation through FrameCut's own marketplace, a corrected credit; the repository check prints failing test output.

## 2026-11-12

- FrameCut 0.1.0: repository created with the plugin, a single-plugin marketplace, installation guide, repository check, reproducible package script and CI.
