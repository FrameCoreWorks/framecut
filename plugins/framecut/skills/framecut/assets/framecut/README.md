# FrameCut runtime

One project, source clocks, edit decisions, captions, motion placements, mix and delivery. Python 3.10+, Pillow, plus FFmpeg/FFprobe with output `-fps_mode passthrough` support (libx264, AAC, overlay, xfade, loudnorm; libass only when captions or titles are burned in). `task-result` turns a verified bundle into a `framecore-task-result/1` for Creative Studio or another caller. No network, MCP daemon, GPU or private package required. PyWhisperCpp/model and official OpenTimelineIO are optional explicit runtimes. Run `python3 framecut.py --help` for the complete command surface. All commands return JSON; failures exit 2 with a typed error.

## Workflow

Run these examples from the folder containing `framecut.py`. Read `--spec`, `--ops` and `--transcript` from the shell directory. Read `--batch`, `--notes`, `--analysis` and `--silences` and write outputs relative to the project file’s parent. Place/copy authorized source media there without changing originals. Filenames may contain spaces/Unicode. Paths stored in the project are relative; traversal, symlinks, source replacement and output overwrite are rejected. Give each source, clip, sequence and deliverable a stable ID. Scripts never download models or install tools.

```bash
python3 framecut.py capabilities
python3 framecut.py init job/project.json --id job
python3 framecut.py ingest job/project.json --asset camera --media media/camera.mp4 --base-revision 1
python3 framecut.py analyze job/project.json --asset camera --out analysis/camera
python3 framecut.py import-transcript job/project.json --asset camera --transcript checked-transcript.json --base-revision 2
# With a known script: spelling from the script, timing from the speech (needs word times); prints the coverage report
python3 framecut.py align-script job/project.json --asset camera --script script.txt --base-revision 3
# align-script wrote revision 4; without it, apply at 3. Read the current revision from `validate` rather than counting
python3 framecut.py apply job/project.json --ops edit-operations.json --base-revision 4 --reason "Apply the requested edit"
python3 framecut.py compile job/project.json --deliverable vertical --out plans/r4.json
# The host first presents the full storyboard, applies user feedback and records acceptance.
# Revision r4 here is illustrative: use the current project and accepted board.
python3 framecut.py render job/project.json --deliverable vertical --out renders/r4-final --mode final
python3 framecut.py verify job/project.json --bundle renders/r4-final
python3 framecut.py export job/project.json --sequence main --out handoff/r4
```

FrameCut's host workflow is onboarding → complete visual storyboard/contact sheets → user feedback and revisions → acceptance of the current board → final render and review. The host coordinates Sequence Architect and Board Architect to generate actual stills and readable sheets covering every scene and meaningful moment, including the ending. A table or sparse source thumbnails alone do not complete the board. The existing `board_compose.py` produces PNG pages/PDF without rendering a video first. Display the pages in chat and retain stable IDs, timing, exact copy, motion/transition/audio notes and a coverage map in the project checkpoint.

A preview video is optional on user request, for example `python3 framecut.py render job/project.json --deliverable vertical --out renders/rN-sample --mode preview`. This command renders the selected deliverable's whole sequence; for a short sample, create an explicitly scoped derived sequence/deliverable while retaining the full master sequence. It is not a mandatory stage or acceptance of the complete film. Record the actual request and sample scope. Technical QA after final rendering remains required even with no sample.

The host retains `framecut_context` in Project State and the free-form project `brief`: stage, board revision, covered sequences/formats, ordered panel map and sheets, pending feedback, approval evidence and optional sample status. Confirm that the current edit implements the accepted board before final rendering; changed creative decisions return to board review. Ordinary revision-number changes do not themselves revoke an unchanged design. These are workflow assertions checked by the host, not a new runtime schema or a CLI-enforced storyboard gate. The CLI's existing `authorization` records execution scope, not acceptance of an unseen board.

Numbers above illustrate revision increments; always read the actual revision. Omit transcript import for non-speech work and adjust the next base revision accordingly. `analyze`/`compile`/`render` do not change editorial revision. `ingest`, transcript import, `transcribe`, `apply`, `attach-motion` and `undo` do. No finalized output is overwritten. Review precedes delivery: `review --bundle ... --evidence review.json` records who inspected which intervals, observations, outcome (`pass`, `needs_revision`, `blocked`), `picture_watched` and `audio_heard`. Do not fabricate either flag. Declare `coverage: "sampled"|"full"`; omitted coverage is conservatively sampled. A deliberately silent film may explicitly set `audio_intentionally_silent: true`. `verify.status` remains the technical result; `delivery_readiness.status` is READY only for recorded full picture review plus heard audio (or intentional silence) with a passing outcome. Failed review is BLOCKED; absent or partial review is REVIEW_REQUIRED. These are recorded assertions, not proof of listening or user acceptance. Later review evidence archives the previous record under `review/history/` before updating the current record. Technical verification and human/agent review remain distinct.

`transcribe --asset camera --python /absolute/isolated/bin/python --model /absolute/ggml-tiny.bin --language pl --base-revision N` uses an existing PyWhisperCpp environment and explicit local model. Discover them through the existing inventory, not hardcoded home directories. It returns draft segment times. Add `--word-times` for real ASR token timestamps (approximate, not forced alignment); inspect/correct boundaries before kinetic delivery or import checked word times. Text is never split into fabricated equally spaced times. Transcript format: `{ "timing": "manual|aligned|asr_word|segment|unknown", "language": "pl", "engine": "...", "source_hash": "...", "words": [{"id":"w1","start":0.2,"end":0.6,"text":"Hello"}], "segments": [...] }`. Times are seconds relative to the selected source stream start, not the edited sequence. Unknown times are null. Preserve verbatim speech; display corrections live in sequence caption settings under `asset:word_id`.

For a fresh pass without reading or saving a cached draft, add `--no-cache` to `transcribe` or `check-heard`. Otherwise both can keep draft text and times under `.framecut/PROJECT_ID/cache/asr/`. A picture or caption change can reuse a draft if the decoded mono WAV, model bytes, language, recognition mode and recogniser match. FrameCut checks the draft, fits word times again and checks the current edit. An unidentified runtime skips reuse. This cache contains speech text. You can clear that folder without losing the project's transcript. Repeating `transcribe` still replaces that transcript, including corrections.

`align-script --asset camera --script script.txt --base-revision N` aligns a known script to the asset's timed words (Needleman-Wunsch on words with case, punctuation and diacritics folded for matching only). Matched words keep the script's spelling and the heard word's times, a word between two matched neighbours is interpolated by its length, and a word without anchors stays untimed and is listed. It writes a new revision and prints `coverage`, `unaligned` and `heard_not_in_script`; it refuses (`qa_failed`) when less than `--min-match` (default 0.6) of the script matches the speech, and it needs word times, not only segments. Caption cues break at a finished sentence, then at punctuation, a clause start or a pause, and never after a one-letter word of the brief's language (Caption Studio's own cut rules). A caption font that cannot draw a character of the text gives the blocking `font_missing_glyphs` warning.

`align-words --asset camera --python /absolute/align/bin/python --align-model /absolute/wav2vec2-large-xlsr-53-polish --base-revision N` places the asset's timed words (from `transcribe --word-times`, an imported transcript or `align-script`) on their actual sounds with CTC forced alignment (`ctc_align.py`, adapted from WhisperX under BSD-2-Clause). The words and their spelling never change; only start and end move, and `confidence` becomes the alignment score. Words the model did not hear (score under `--min-score`, default 0.3, or a whole window the model did not hear, such as speech under loud music) keep their earlier times and are listed in `word_alignment.kept_recogniser_times`. It needs a Python with numpy, torch and transformers and a local model folder for the speech language ([first setup](../../references/first-setup.md)); nothing is downloaded. On 2026-12-11 it moved word starts from about 240 ms to about 50 ms from the truth on Polish test speech (CPU, about 3 s per 30 s of audio).

`transcribe --word-times`, and `import-transcript` for a transcript whose `timing` is `asr_word`, move word edges beside a pause onto the measured sound, because a recogniser hands out time without gaps; edges inside running speech stay estimates. Words placed after the end of the file are cut to it or left out, with a note in `limitations`.

`read-speech --asset camera --out speech.json` needs no revision and writes `speech.json` plus `speech.txt`, the sheet to read: one numbered line a sentence with source times, speaker, pauses inside and before it, and marks for unfinished lines, lines that lean on the one before, takes of the same line (with the words that differ, and length, pace, fillers and pauses side by side) and `keep` words (negations, numbers, limits). `fillers` say whether both sides leave room for a clean cut; `repeats` are doubled words. Word lists cover English and Polish; other languages get the structure and a warning.

For a line marked `has_untimed`, the text includes every transcribed word. The edges and word IDs cover only timed words. Listen around each `[untimed: …]` in a plan or readback before trusting the cut, especially at the start or end of a claim. A missing time can hide a qualification. Check line IDs again after correcting the transcript.

`check-speech --sequence main --out check.json` reads the heard clips and sound events of a sequence back as text (`heard`, `|` at each join) and lists `findings`: `meaning_word_removed`, `sentence_shortened`, `sentences_spliced`, `thought_cut_off`, `starts_without_context`, `answer_under_another_question`, `cut_inside_word`. It needs word times. Findings are places to read and hear; no finding is not proof that the meaning survived.

`propose --asset camera` returns source transcript intervals and neighboring context for editorial assessment. It does not select highlights or rate virality. The host evaluates whole thoughts, relevance, context, visual support, diversity and pacing. Scene changes, pauses and repeated takes do not decide edits automatically. `analyze` writes evidence for the whole source (or the first `--max-seconds`): `changes` (every cut, dissolve, fade and burst of effects, with its start and end), `shots` (one card each: brightness, contrast, motion, pan, shake, sharpness, sound level), `flashes`, `silences` measured against the recording's own noise (`silence_gate`), and `sheets`, contact-sheet pictures with the shot number and source time on every still. `scenes` keeps the times where a new shot starts. Shots and sheets need Pillow; without it `analyze` says so and gives the plain scene times. `--asset all` analyses every video source into its own folder under `--out` and adds overview sheets of all shots; a source already analysed there is reused. Open the sheets, and inspect the actual media beyond them where the decision needs it ([reading the footage](../../references/editor-craft.md#reading-the-footage)).

## Authoritative contract, version 1

`schema.json` documents shape; `fc_core.validate` is the authoritative strict semantic validator. Unknown operation/schema types fail. Source `probe` comes from `ingest`, not model guesses. Project fields: schema_version, id, revision, brief, authorization, assets, analyses, sequences, deliverables, locks, status, history. The free-form `brief` retains the working agreement: intended viewer/result, materials, outputs, separate speech/caption languages, protected content, visual direction and accepted/delegated/provisional decisions. It is not another user form. Translations are separate approved copy with phrase timing or a specialist composition; source-word corrections cannot express translated word alignment. `authorization` records the user's real request already covering the edit/final; it is not a new mandatory confirmation. `locks` is a list of protected clip IDs. History snapshots are immutable. Undo keeps current locks unless explicitly unlocked in a separate authorized edit.

Master FPS is `{ "num": 30000, "den": 1001 }`, never rounded 29.97. All `start`, `duration`, `transition` and anchor offsets are integer sequence frames, half-open intervals. Audio boundaries are rounded once at 48 kHz, nearest/ties away from zero. Each clip references an asset and `source_in` in that asset's PTS ticks. For source-relative seconds `s`, use `start_pts + round_boundary(Fraction(str(s)) / Fraction(time_base))`. Do not multiply by nominal source FPS, especially for VFR. Clip source duration is `duration / fps * speed`; speed is a positive rational from 1/4 to 4. Original PTS, rotation, SAR and stream/color metadata remain in the asset. FFmpeg conforms picture to master CFR; the source map retains source intervals. Tagged HLG and PQ are converted to Rec.709 automatically. Set the camera profile for log footage. Delivery is SDR.

A sequence contains `id`, `fps`, `duration`, ordered `clips`, optional `audio`, `overlays`, `texts`, `captions`, `background` and editorial notes. Clips contain id, asset, start, duration, source_in, optional speed, mute, gain_db, fit (`contain|cover`), crop (`[x,y,width,height]` normalized), transition (overlap frames with previous picture), fade (seconds), note. Start must be explicit on base clips. Gaps are rendered background. A transition overlaps actual source media and reduces sequence length according to placement; it cannot exceed available handles. One sequence may contain no base clips for motion-only work.

Audio/overlay/text events have `start` OR `anchor: {"clip":"id","offset":frames}`. Orphaned anchors fail. Audio carries asset/source_in/duration, gain_db, fade, bus (`dialogue|music|sfx`) and duck_db (negative music gain while dialogue is active; default -6 dB for the `music` bus, `0` disables; it follows the timed transcript of the speaking clips with smooth ramps, or the clip's whole extent when there is none). Linked source audio follows picture unless muted; independent events provide J/L cuts and replacement sound. Ducking is an event schedule, not speech recognition. Audio never independently shortens the sequence. Deliverable `lufs` opts into measured two-pass normalization, otherwise gain/mix is retained; silence is not a measured target match. Denoising through the existing specialist must produce an explicit derived asset with compensated delay; no unrequested denoising is applied.

Overlays additionally require normalized `rect: [x,y,width,height]` and alpha (`opaque|straight`). Premultiplied alpha must be conformed explicitly. Use a normal media clip for rendered HyperFrames/Remotion/Manim/Blender content. `motion-request --event event.json --deliverable ID --out request.json` gives Motion Graphics local origin 0, duration, FPS and parent revision/global placement. `attach-motion --asset ID --contract relative.motion.json --request request.json --fps 30/1 --base-revision N` checks the originating project/history, unchanged sequence, brief and deliverable, then decoded frame count, FPS, dimensions and alpha before hashing the authoring contract. Ingest may advance the revision without changing the requested edit. An affected edit/brief change needs a fresh request. Compile rejects moved, trimmed, retimed or differently formatted bound motion; legacy bindings without a request are preview-only until rebound. Changes to that contract require a new binding; the composition's global placement remains here. No generated request or media metadata is executable code.

Text events contain text, size (fraction of height), color (#RRGGBB), position (`top|center|bottom`) and animation (`none|fade|pop`). These are finishing primitives. Richer motion belongs to the motion owner.

For a recording with several audio streams, use `ingest --audio-index 2` when the agreed stream has absolute FFprobe index 2. Omitting the option retains the first audio stream. The asset's `probe.audio_index` controls transcription, alignment and mixing. Import times relative to the first picture, or the selected audio start for an audio-only file. Check stream selection again in an external editor.

### Ingest a shoot together

For several files, write the selected sources in `job/inputs.json`. Give each a unique ID. Paths are relative to the project directory.

```json
[
  {"asset": "wide", "media": "media/wide.mov", "audio_index": 2},
  {"asset": "listener", "media": "media/reverse.mp4", "provenance": "second camera"},
  {"asset": "room", "media": "media/room.wav", "rights": "unknown"}
]
```

```bash
python3 framecut.py ingest job/project.json --batch inputs.json --base-revision 1
```

Use the actual revision from `validate`. Shared `--rights` and `--provenance` apply where an entry omits them. Set `audio_index` per recording. FrameCut probes and hashes each file. All entries commit together, so a bad path, unavailable stream or reused ID leaves the project unchanged. One `undo` restores the previous selection. For a shoot still arriving, group the available sources by scene or recording day.

Captions follow unmuted dialogue across picture clips and independent audio at each edit. A silent edit can still use a supplied picture transcript. Set `captions.sources` to a list of clip or audio event IDs to override the selection, including for translated copy. An empty list selects nothing. A freeze contributes no words. Source-boundary comparisons allow only half a source PTS tick for quantization. Captions contain enabled, mode (`sentence|kinetic`), size, bottom, color, highlight, max_words, font, corrections. Kinetic color follows checked word intervals while the complete group stays visible. Partial words, partial sentence ASR, layout overflow and text/caption collisions block final rendering. Preview reports warnings for diagnosis. Framing of faces/products/UI requires actual image review.

Set the caption target in `brief.caption_language`. Otherwise FrameCut uses `brief.language`, then the common language of the projected transcripts. Check `caption-qa.json` even on PASS. It flags an unknown reading speed, excessive speed (17 characters/s for Polish adults), changed digits or signs and a missing Polish “nie” against the same cue's verbatim text. These warnings leave copy, timing and final rendering intact.

Sentence captions from aligned or recognised words can use up to half a second of free picture after speech. If a six-word limit would still flash a phrase too briefly, the default can keep two adjoining parts of that phrase together when they meet the reading limits and fit each captioned format. Set `captions.max_words` explicitly to keep a strict limit, for example to hold back the last word of a reveal. Check the break again when adding a narrower delivery.

Deliverables contain id, sequence, width, height, fit, captions, optional lufs/safe_top/safe_bottom. Same sequence with two deliverables means the same edit in two aspect ratios. Different highlights are different sequences. Clip crops are defaults shared by variants; `deliverable.framing[event_id]` overrides crop/fit and selected animation tracks for that variant. Use per-deliverable `framing` for distinct static crops and animated zoom/pan/position/scale; the common edit and source clocks remain unchanged.

## Revision operations

`apply --ops operations.json --base-revision N --reason ...` accepts an array of closed typed operations (plus the native edit operations listed below): `add_sequence`, `set_sequence`, `replace_clip`, `set_captions` (a partial value changes those settings and keeps the rest), `set_audio`, `set_overlays`, `set_texts`, `set_brief`, `set_authorization`, `set_locks`, `set_deliverables`, `set_voice` ([a clean voice](#a-clean-voice)), `set_camera` ([HDR and log footage](#hdr-and-log-footage)), `set_steady` ([a shaky shot](#a-shaky-shot-held-calmer)). Every operation has `op` and `value`; sequence-scoped edits include `sequence`, and replace_clip includes `id`. `set_sequence` preserves its ID. Changes create a new revision; stale base revision fails. No arbitrary JSON Patch, filtergraph, shell string or callback is accepted.

```json
[
  {"op":"add_sequence","value":{"id":"main","fps":{"num":30,"den":1},"duration":90,"clips":[{"id":"take","asset":"camera","start":0,"duration":90,"source_in":0}],"captions":{"enabled":true,"mode":"sentence"}}},
  {"op":"set_deliverables","value":[{"id":"vertical","sequence":"main","width":1080,"height":1920,"fit":"contain"}]},
  {"op":"set_authorization","value":"The user's actual instruction to edit and deliver this material"}
]
```

This is data-shape guidance, not a creative template; replace duration/source_in with the probed source clock and chosen edit. `undo --revision K --base-revision N` restores K as N+1, never overwrites accepted outputs. A caption-size revision invalidates the final composite but reuses hash-verified source normalization/audio. Source changes fail; ingest a new asset identity. Cache receipts bind source, relevant settings, engine and FFmpeg environment. Delete only explicitly identified unused cache data when needed, never the source/project/history/finals.

## Supported scope and honest delivery

Cuts/gaps, explicit transitions (dissolve, dips, wipes, slides, whips, zooms), audio micro-fades at hard cuts, constant and variable speed, freeze frames, independent audio, variant framing, keyed transforms, still/video overlays, animated text, versioned effects, timed captions and requested loudness targets are executable. Advanced tracking, multicam, HDR mastering, NLE-native project editing and diarization remain unsupported here. Optional specialists may prepare tested derived assets without changing the master timeline.

Render stages have child time budgets, a stall watchdog, bounded inputs, a disk budget check and atomic final directory publication. Interrupting the CLI kills its active child; completed stages resume after hash checks. A machine/process kill may leave `render.lock`; inspect the owning process before removing an abandoned lock. No final is published until full decode, frame count, dimensions/rate/audio length and requested loudness checks pass. Receipt/project hashes prevent stale delivery. The default 2 GiB budget is a cache ceiling, not an OS memory quota; each stage can temporarily consume disk before the next checkpoint. Use host quotas for hard disk/RAM ceilings.

Bundles include video, SRT/VTT, Caption Studio QA, exact source map, project snapshot, projection, technical receipt and review frames. The snapshot retains original relative source paths; relink to the original project root when moved. `export` hands the edit to an editor's own program; see [The edit in Resolve or Premiere](#the-edit-in-resolve-or-premiere).

### The edit in Resolve or Premiere

```bash
python3 framecut.py export job/project.json --sequence main --out handoff/r5 --deliverable wide --media-root "/Volumes/Disk/film"
```

| File | What it carries |
| --- | --- |
| `timeline.xml` | Final Cut Pro 7 XML for Premiere Pro and DaVinci Resolve: cuts, gaps, dissolves with their handles, speed and ramps, framing, moves, turn, opacity and crop as keyframes, picture in picture on its own track, the sound of every clip (the cleaned voice when there is one), music and effects on their own stereo tracks with their level curve (fades, level keys, music stepping back under speech), linked picture and sound, notes and titles as markers |
| `timeline.otio` | OpenTimelineIO for Resolve and newer Premiere: the same cuts, dissolves, constant speed, tracks and markers, without framing and levels |
| `picture.edl`, `shots.csv` | a plain cut list, only when there is no change of speed and no dissolve; the shot table always |
| `media/`, `looks/`, `captions.srt` | held frames as stills, the camera conversion of each log or HDR source as a .cube file, the captions |
| `loss-report.json` | what the editor has to rebuild: graded clips, steadied shots, special transitions, titles, the final loudness |

No library is needed; `--otio` additionally reads `timeline.otio` back with OpenTimelineIO when it is installed. Framing is laid out for one deliverable (`--deliverable`, by default the sequence's first). Media is not copied: the files point to the project folder, and `--media-root` names that folder as the editor's computer sees it when the job was made elsewhere. Positions are rounded to the sequence's frames. Import into a named program is `NOT_RUN`; check the first and last clip, a dissolve and one framed shot after importing.

`read-edit` is the way back:

```bash
python3 framecut.py read-edit job/project.json --sequence main --file back/edit-v2.xml --out back/changes.json --ops-out back/ops.json
```

It takes the `.xml` (Final Cut Pro 7 XML) or `.otio` saved by the editor's program, at the sequence's frame rate. Each clip finds its own event by name, otherwise by file and the part of the recording it plays. Cuts, order, gaps, dissolves, constant speed, tracks, fades, framing with its keyframes and levels are laid into a new sequence (`--as` names it) with copies of its deliverables; a sound that no longer lies exactly under its picture becomes an audio event of its own. An untouched file gives `unchanged` and no operations. The new sequence is written out again and compared with the editor's file, and every remaining difference is in `not_taken`. `--only cuts` leaves framing and levels as they were, `--deliverable` names the format that was exported.

## Native development commands

These are original FrameCut implementations. Concat was a functional research reference; no Concat code, binary, AGPL dependency or model is included. The native renderer uses Pillow for bounded RGBA transforms and FFmpeg for source decoding, composition, captions, audio and encoding. `capabilities` reports the Pillow requirement; install nothing implicitly. No GPU/MCP daemon or external service is needed.

```bash
python3 framecut.py timeline-read job/project.json --sequence main
python3 framecut.py apply job/project.json --ops edits.json --base-revision 4 --reason "Requested correction" --dry-run
python3 framecut.py apply job/project.json --ops edits.json --base-revision 4 --reason "Requested correction"
python3 framecut.py preview-frame job/project.json --deliverable vertical --frame 45 --out boards/r5-detail.png
python3 framecut.py storyboard job/project.json --deliverable vertical --panels authored-panels.json --out boards/r5
python3 framecut.py storyboard job/project.json --deliverable vertical --panels revised-panels.json --reuse boards/r5 --out boards/r6
python3 framecut.py effects
python3 framecut.py effects --check
```

All timeline positions below are integer master frames. Operations are an atomic array; a bad member rejects the whole transaction. `--dry-run` checks locks, IDs, source bounds and dependent geometry and reports impact without a revision. Re-read before saving if another edit changed the base revision.

| Operation | `value` | Semantics |
| --- | --- | --- |
| `split_clip` | `{"frame":45,"right_id":"shot-b"}` | Absolute split frame inside the named clip; source and animation windows survive; later anchors and explicit caption sources follow the new right ID. |
| `trim_clip` | `{"in":5,"out":50,"ripple":true}` | Half-open offsets within the old clip. Ripple preserves its start and moves downstream absolute lanes by the removed duration; without ripple the new start advances by `in`. |
| `move_clip` | `{"start":90}` | Move the named clip and its anchored dependents; overlap without a valid transition fails. |
| `remove_clip` | `{"ripple":true,"dependents":"remove"}` | Explicit dependent policy `reject` (default), `detach` or `remove`; caption references and variant framing are reconciled. |
| `freeze_frame` | `{"frame":45,"duration":15,"hold_id":"hold","right_id":"tail"}` | Split inside a clip, insert a silent held source frame, and ripple subsequent events. |
| `set_keyframes` | parameter-to-points object | Replace the named event's animation and reset its local animation offset. |
| `set_speed_curve` | ordered speed-point array | Replace constant speed with a continuous piecewise-linear speed curve. |
| `set_effects` | applied-effect array | Replace the event's versioned picture or audio effects. Preserve existing hiding effects. |
| `edit_mask` | generated by `plan-mask` | Check the planned project hash and update one target on a clip or overlay. |
| `set_framing` | `{"deliverable":"vertical","framing":{"shot-a":{"crop":[0.2,0,0.5,1]}}}` | Replace that deliverable's visual-event overrides; do not duplicate the master edit. |

Every structural operation includes `sequence`, and all except `set_framing` include the stable event `id`. Transitions and absolute events spanning a ripple boundary can require an explicit preliminary edit; the runtime fails with `edit_conflict` instead of guessing. Locks remain enforced across the whole transaction and at save time.

### Animation and framing

An event's `keyframes` maps parameters to 1..128 ordered points, each `{ "frame": 0, "value": 1, "easing": "smooth" }`. Easing is `linear`, `smooth` (smoothstep) or `hold`; it belongs to the outgoing segment. Values hold outside the first/last point. The shared evaluator is used by stills and encoded frames. `keyframe_offset` preserves the original animation window after a trim/split; callers normally leave it to edit operations.

Picture parameters: `x`/`y` are offsets in output-width/height units from the centered fit; `scale` is a factor, `rotation` is degrees clockwise, `opacity` is 0..1. `zoom` is 1..8 inside the crop, with normalized `pan_x`/`pan_y` selecting its position. `gain_db` is an additional audio envelope. Text supports position/scale/rotation/opacity; audio events support gain only. Explicit keyed text replaces its simple fade/pop animation. Subjects are not tracked; `plan-reframe` proposes one resting or travelling crop per shot, to be checked on its sheet.

`deliverable.framing[event_id]` can override `crop`, `fit` and picture keyframe tracks. Crop is a normalized source rectangle; the variant's tracks override only matching event tracks. Source clocks, edit order, sound and captions remain shared. Native source decode is bounded to a 4096-pixel long side before these transforms; this is not a 16K-detail mastering path. A picture that ends smaller than its source is reduced by FFmpeg's filtered scaler while decoding, at the largest zoom the event reaches, so fine detail from 4K footage does not turn into false patterns; a still or freeze frame is computed only where it changes. POSIX uses cancellable bounded pipes; other hosts use a bounded file-backed fallback. Cross-platform runtime parity still requires host tests.

### Variable speed and freeze

`speed_curve` contains 2..64 points such as `[{"frame":0,"speed":{"num":1,"den":2}},{"frame":60,"speed":{"num":2,"den":1}}]`, covering frame 0 through `duration`. Speeds are rational 1/4..4, interpolated linearly. Source consumption is the integral of this curve; captions use its inverse. Split/trim preserve the actual source interval and slice the curve. A sub-PTS `source_remainder` preserves exact mapping rather than rounding repeatedly. Constant `speed` and `speed_curve` are mutually exclusive.

Variable-speed source audio is resampled continuously at 48 kHz stereo PCM: tempo **and pitch** follow speed. Use an independent voice/music event to keep it unchanged; this path is not pitch-preserving time stretch or optical-flow interpolation. Freeze holds picture and emits no source dialogue/captions for its inserted interval. Retimed/frozen native edits are retained in JSON; basic EDL/OTIO is withheld with a loss report where it cannot represent them.

### Full storyboard and actual stills

`preview-frame` returns one composited PNG with its frame, project revision/hash, deliverable and digest. `storyboard` generates structural moments across the whole sequence, including all clips/layers, boundaries, transitions, keyframes, captions and ending. The optional `--panels` JSON array adds authored action/reveal/camera/audio moments, e.g. `[{"id":"reveal","frame":37,"action":"Product becomes fully visible","audio":"Music accent"}]`; it does not remove structural coverage. The host must add meaningful content beats and inspect them. Structural completeness does not establish semantic coverage, motion quality or heard audio.

Read the returned `sheets` in order. Alongside `frames/*.png` and the complete `board.json`, the command writes numbered `sheets/board-p*.png` pages and `sheets/board.pdf`. Above 512 moments it composes numbered parts of up to 96 panels each (`board-001.json`, `sheets/board-001-p1.png`, `sheets/board-001.pdf` and so on). Review every part. One `receipt.json` includes the project hash, panel hashes, event coverage, warnings and `awaiting_user_review`. Allow space for a full-size PNG per panel. Above 16,384 panels or the 16 MiB record limit, split the work into reviewed sequences.

No full video is rendered first. Available assets are required. The host supplies clearly labelled planned stills for missing imagery through the existing storyboard owner. Raster still/video comparisons account for H.264 4:2:0 compression, but must preserve the same source frame, transform and exact copy.

On revisions give `--reuse` the previous local board directory (or `"reuse":"boards/r5"` in a storyboard job). Reapply the same authored beats with any corrected timings and notes. FrameCut compiles the current edit, checks the sources, copies matching PNGs into the **new** board and rebuilds its labels, pages and coverage. `reused_panels` counts the copies. Changed framing, layer timing, picture sources, software or burned copy can mean redrawing some or all panels. Host fonts and unknown fallback glyphs disable reuse. Omit the option to redraw everything, including after changing the local font environment or when the previous board predates picture proofs.

### Durable jobs and retry

```bash
python3 framecut.py job-start job/project.json --request render-job.json
python3 framecut.py job-status job/project.json --job job-ID
python3 framecut.py job-cancel job/project.json --job job-ID
python3 framecut.py job-resume job/project.json --job job-ID
```

The request is `{ "kind":"render", "deliverable":"vertical", "out":"renders/r5", "mode":"final" }` (an optional `"timeout"` fixes each step's budget; without it the budget comes from the time estimate below); `kind:"storyboard"` accepts an optional inline `panels` array. `max_disk_mb` (optional) is the cache budget, not a free-space floor; left out, it follows the size of the film. Before a render FrameCut estimates what it will write (frame size, length, each source's bit rate, audio stages, with a 1.5 x margin) and stops with `resource_limit` only when free space is below that estimate; free space under the budget gives `disk.status: "low_headroom"` in the result and receipt. Preserve the real storyboard acceptance before starting a final. Each job stores an immutable project snapshot, request, worker log and atomic state under `.framecut/<project>/jobs/<job-id>/`. State survives CLI/session restarts. `queued`, `running`, `completed`, `failed`, `cancelled` and `interrupted` are distinct; progress names its stage and, where measured, processed frames/samples/panels. Never interpret one stage's counter as overall percent.

Cancellation is cooperative and targets only this worker's work. Wait for a terminal state before resuming. Resume creates a linked attempt only when the project hash and source hashes still match; finished cache stages are verified and reused. A proven dead job may recover only its own render lock. A changed project needs a new job/output. Hosts may terminate background processes; the API does not promise a persistent server. There is no automatic retry of invalid input, a changed source, failed QA or an unknown effect, and no paid calls. A completed technical render still needs the existing picture/audio review and delivery gate.

### Finding a shot again

FrameCut does not recognise pictures; you do, once, when you read the contact sheets. `log-shots` keeps what you saw and `find-shots` searches it together with the words spoken in each shot. Nothing is downloaded or sent anywhere.

```bash
python3 framecut.py analyze project.json --asset all --out analysis/all
python3 framecut.py log-shots project.json --analysis analysis/all                        # shots without a note, and the sheet that shows each
python3 framecut.py log-shots project.json --analysis analysis/all --notes notes.json
python3 framecut.py find-shots project.json --query "someone laughs" --query "smile, joy" --unused --sheet found.jpg
```

Notes are `{"cam": {"7": "close: an old man laughs, looks left, warm light *", "0:41.2-0:44": "a long pause, wipes a tear"}}`: a shot number, or a stretch of a long shot; a star at the end marks a best take. Write a whole line: size, who, action, direction, place, light. Describe a shot of more than a minute by its moments. Later notes are added; the same shot or stretch is replaced. The file (`shot-log.json`, or `--log`) belongs to the recordings by their hash, so another project with the same recordings can use a copy.

Write notes and questions in one language. Other endings and missing accents still match; synonyms do not, so repeat `--query` with other wordings. Each answer gives the recording, shot, start and end in source seconds (ready for `plan-assembly`), the words that matched, what is said there and where the edits already use it. A score tells how much of the question was answered, not how good the shot is: look at the sheet before choosing.

### Films of an hour and more

Length does not change how a film is ordered; the render works in parts by itself (limit: 6 hours, 2000 clips, 2000 sounds):

- A shot above 1500 frames is made in sections side by side. A stopped render keeps the finished sections and goes on from them.
- More than 32 joins, sounds or overlays are taken in groups, so memory stays level. Parts that meet at hard cuts are copied, not encoded again; no transition is cut in two.
- The sound of a cut far into an MP4, MOV, M4A or WAV recording is read from just before the cut. Other containers are read from their start, which is slower with many cuts: convert those first.
- The cache budget follows the film; the render stops before it starts only when the disk is too small.

`analyze` looks at the first 30 minutes unless `--max-seconds` sets a different length (at most 21600). Check `partial` and `picture_errors`. A window marked `analysis_end` may extend beyond the sample. For `unlocated` the decoder reported a problem without a reliable picture time.

Repeat `analyze --asset all` with the same `--out` to resume or add sources. FrameCut checks the selected streams, colour settings, sample length, thumbnail count, measurement code, tools and saved files. Unchanged sources and overview pages need no decoding. Added pictures get a new overview alongside the original. Use the page names the command returns. Choose a fresh folder after changing settings or if a saved file is missing, altered or from a previous engine.

### Render time budget and long renders

`render --estimate` reports, without rendering, the typical seconds of an uncached render, its longest step and the time budget each step gets. The model was measured in the Claude cloud sandbox (2026-12-14, and again on 2026-12-23: a clip stage 0.056 s per frame per megapixel of source plus delivery, a still about a fifth of that, pictures made side by side on half the cores, at most four; the rest of a final about 0.03 s per delivery megapixel-frame). Each step's budget is 8 times its own typical time, at least 600 s and at most 12 hours, so a slower computer or heavier footage still finishes. A hang is caught separately: every FFmpeg step writes `-progress`, and a step whose frame, output time and size stop moving for 300 s is stopped as `stalled`, long before its budget ends. `--timeout N` sets every step's budget by hand.

When the typical time is above 300 s, `render` starts the same render as a background job (above) instead of running it in the foreground, after the same refusals (authorization, blocking warnings, existing output), and returns `status: "job_started"` with the job ID: follow it with `job-status`. A host's limit on one command's run time therefore cannot kill a long final half-way. `--foreground` renders in the foreground anyway.

The receipt's `timing` records the estimate, the budget, whether it was `explicit` or from the `estimate`, and the measured seconds of each stage (`picture`, `audio`, `overlays_and_encode`, `verify`, `review_stills`), so the model can be checked against real renders. Review stills come from one decoding pass of the film; before 0.1.28 each still decoded the film from its start (35 stills of a synthetic 2:37 1080x1920 film: 143 s before, 8 s after).

### Effect packages and verification

Applied effects use `{ "id":"brightness", "version":1, "params":{"amount":1.1}, "enabled":true }`. Picture effects: `grade` (`exposure` -3 to 3 stops; `temperature`, `tint`, `contrast`, `shadows`, `highlights`, `split` -100 to 100; `fade` 0 to 100; `saturation` 0 to 2; curves computed once per shot), `grain` (`amount` 0 to 100, new in every frame, identical on every render), brightness, contrast, saturation, blur, grayscale, vignette and the pixel look: `pixelate` (`block`, whole pixels of 1 to 64, box-averaged down then nearest-neighbour up), `posterize` (`levels` per channel, 2 to 256) and `ordered_dither` (`levels`, a 4x4 Bayer tile pinned to screen coordinates, so it is stable from frame to frame; there is no error diffusion on purpose, it shimmers on video). Their defaults leave a clip unchanged. Independent audio effects: highpass, lowpass and denoise. `effects` exposes exact ranges/defaults and the catalogue hash. Disabled effects still validate IDs/parameters. Unknown IDs/versions fail; catalogue content is part of the cache environment.

Add a new versioned manifest under `effects/` using bounded supported primitives, numeric parameters and executable fixtures. Manifests cannot inject Python, shell commands or raw FFmpeg expressions. Picture fixtures check actual pixels/alpha; audio manifest fixtures check the compiled filter contract, supplemented by decoded-audio regressions. `effects --check` runs the catalogue fixtures. Run `tests/framecut_test.py` and `tests/framecut_development_test.py` from the plugin root's parent path as appropriate, plus the repository release gates. This catalogue does not add preselected creative directions.

### Assembly from a list in seconds

```bash
python3 framecut.py plan-assembly job/project.json --spec plans/assembly.json --out plans/assembly-plan.json --ops-out plans/assembly-ops.json
python3 framecut.py apply job/project.json --ops job/plans/assembly-ops.json --base-revision 4 --reason "assembly" --dry-run
```

`plan-assembly` builds a whole sequence from an editor's list instead of hand-written operations. The list (`--spec`) names `sequence`, `fps` (25, `"30000/1001"`, or `{num, den}`; a rebuilt sequence keeps its own; left out or `"auto"`, the recordings decide and `fps_choice` says why in one sentence, with the other options: tell the user both), for that choice `motion` (`calm`, `fast` when fast graphics go over the film, `poses`) and `place` (`web`, `instagram`, `facebook`, `tiktok`, `youtube`, `tv`; [frame rate](../../references/frame-rate.md)), optional `intro` and `outro` shots, `clips` in order, independent `audio`, and an optional `deliverable` (`{id, width, height, ...}`, added when missing):

- a video shot: `asset`, source `in` and `out` in seconds; a still: `asset` and `seconds`. Optional `id` (default `c01`, `c02`, ...; `intro`, `outro`), `speed` (`2`, `"1/2"`), `gain_db`, `mute`, `fit`, `crop`, `fade` (the shot's audio fade, seconds), `transition` (`{"style": "dissolve", "seconds": 0.5}`, any `transition_style`), `picture_fade_in` and `picture_fade_out` (seconds, opacity over the background), `note`;
- a shot by what is said: `asset` and `lines` (`"s013"` or `"s004-s006"` from `read-speech`) instead of `in` and `out`. It keeps 0.1 s before the first word and 0.2 s after the last, never into a neighbouring word. `tighten` (seconds, 0.25 or more) cuts every longer pause inside the passage down to 0.25 s; `drop` takes word ids to leave out (`w0042`, the `word` of a filler). Each cut inside the passage becomes its own shot (`c01`, `c01-2`, ...), the shot table shows its text, and an edge without a pause warns. Needs word times;
- an audio event: `asset`, `bus` (`dialogue|music|sfx`, required), source `in` (default 0) and `out`, or `until_end: true` to the sequence end; placed with `at` (timeline seconds) or `anchor: {"clip": "u03", "offset": 0.2}`; optional `id` (default `a01`, ...), `gain_db`, `fade`, `duck_db`, `note`.

Pictures use whole source ticks (`start_pts + round(s / time_base)`) and timeline frames. Independent audio, including a back-timed cue, keeps a fractional `source_remainder` when its start falls between picture ticks. The plan’s `audio` table shows the position in seconds as `actual_in`. The `shots` table shows each shot's actual in and out, its start, its length in frames and `out_error_frames` (at most half a frame from the asked out point). A transition overlaps the previous shot, so the film is shorter by its length. A shot past its source end is refused (`insufficient_handles`); audio longer than its source or the sequence stops there and warns. An existing sequence is rebuilt only with `"replace": true`: its clips and audio come from the list, its captions settings, background, titles and overlays stay. The operations (`add_sequence` or `set_sequence`, and `set_deliverables`) are validated through the same path as `apply`; nothing is saved until you apply them at the `base_revision` the plan names.

### A cutaway over unbroken speech

Start with the full answer. Add `cutaways` to the same assembly file for a listener, a detail the speaker names or a clearly labelled illustration over damaged picture.

```json
{
  "sequence": "visit",
  "clips": [{"id": "answer", "asset": "interview", "in": 10, "out": 20}],
  "cutaways": [
    {"asset": "door", "in": 6, "at": 0, "seconds": 1.2},
    {"asset": "photo", "anchor": {"clip": "answer", "offset": 4.56}, "seconds": 1.6}
  ]
}
```

Here the voice starts over the door before we see the speaker (J-cut). Then the same voice continues over a photo (L-cut). Each insert takes `seconds` on the timeline, a source `in` for video and either `at` or a shot `anchor` in seconds. A negative offset starts before its shot. Use `id`, `crop`, `fit`, `speed` and `note` as needed. Choose a synchronous listener shot when its timing conveys a reaction. Check the reported start and duration in frames against both edges of a damaged interval. The picture underneath still decodes, so completely unreadable media may need repair first.

The assembly puts muted full-frame inserts below existing overlays. Speech, room tone, titles and captions keep their clocks. For an audible incoming scene, place its sound separately in `audio` and mute the duplicate. Keep inserts apart and inside the film. A rebuild keeps existing overlays. Use `set_overlays` with the complete updated list to move or remove one.

### Shots measured and matched

```bash
python3 framecut.py check-colour project.json --sequence main --out colour.json --sheet colour.jpg
python3 framecut.py check-colour project.json --sequence main --match c16 --shots c17,c18 --out matched.json --ops-out ops.json --sheet matched.jpg
```

Three frames of every base shot, as delivered, give its brightness, the colour of what is nearly grey, and its saturation. `near_misses` are neighbours between one and three times the working limits (a third of a stop, 5 of 255 in balance); larger differences are counted as `clear_changes`. `--match` solves a `grade` for each named shot by applying the real effect and measuring again, writes it after the shot's own corrections and before its grain, and skips a shot that is clearly another place or time. Without anything near grey in a shot its colour balance is left alone. The numbers point; the sheet decides.

### What is said, against the finished film

`check-speech` also measures the recording itself at every cut: `voice_cut_in_mid_sound` names an edge where the voice is still loud on both sides, which word times (estimates) can miss. Recordings without a clear quiet level, such as speech over music, are listed in `voice_not_judged`.

Use `check-speech --no-cache` to measure afresh. For complete recordings from two minutes to six hours, `analyze` and `check-speech` can reuse 20 ms levels in `.framecut/PROJECT_ID/cache/levels/`. Each check still reads the current cuts. A different track, clock or applied voice needs its own measurement. Partial analyses cannot supply levels for a whole recording.

```bash
python3 framecut.py check-heard project.json --bundle renders/r5 --python /absolute/isolated/bin/python --model /absolute/ggml-base.bin --out heard.json
```

Compare the delivered film with the planned words. Listen first at `meaning_mismatch`, where even one added or lost negation, qualification or number matters. The check recognises digits and selected English and Polish words. A spoken number written another way can also trigger a finding. `word_lost_at_cut` covers words within two of a join and `words_not_heard` covers runs of four or more. At `check_wording` the recogniser heard a similar word, such as “went” for “wet”. Compare the movie with the original before changing the cut or the captions. Other isolated differences are listed for reference. The check needs word times and the same optional PyWhisperCpp runtime as `transcribe`. A recogniser can fill in clipped words from context or mishear names.

### What is written, against the picture behind it

```bash
python3 framecut.py check-legibility project.json --deliverable reel --out legibility.json --sheet legibility.jpg
```

Captions, native titles and transparent overlays are measured on composed frames: one in every stretch where neither the shot nor the writing changes, and at the quarter points of each piece (at most 80, `frames_left_out` counts the rest). A place is reported when more than 40 % of what is drawn there differs by less than 3:1 in brightness from what is right beside it, shadow included; letters with their own outline count as readable. Colour alone does not count, so a white arrow on an orange glow over a pale sky is reported although the eye finds it. Writing across somebody's eyes, nose or mouth is reported with `covers`, whatever its contrast; for that the frame is also composed without the writing and searched for faces (`--python` as below). It does not know meaning or words inside an opaque plate.

### Another shape of the same edit

```bash
python3 framecut.py plan-reframe project.json --deliverable vertical --out reframe.json --ops-out reframe-ops.json --sheet crops.jpg [--fix c16=0.7] [--python /absolute/isolated/bin/python]
```

Faces come first: two pictures a second of each shot (at most 60) go through the bundled [face model](../face/README.md) on this machine, and a shot with `faces` is framed around that many people. It needs onnxruntime and numpy in the Python running FrameCut or in the one named with `--python`; without them the crop follows the measurement below and `limitations` says so.

For every base clip without its own framing the command writes a crop into that deliverable's `framing`. Without a face, columns (or rows, when the delivery is wider than the source) are scored by detail, colour away from the common one and movement in five frames. `holds` is the share of that interest inside the crop, `by_chance` what any crop would hold; close together means `look`: the shot is spread out. A travelling crop becomes an `x` or `y` track and is proposed only for one-way movement over an eighth of the picture. `--fix ID=CENTRE` or `ID=START:END` replaces the proposal and may also reframe a clip that already has framing. The master edit and other deliverables stay as they are.

A thin black line along an edge of the recording (at most 4 % of it, black in every picture looked at, ending at once) is kept outside a resting crop, and the shot says so in `black_edge_cut`. A travelling crop still shows it and says `look`.

With several people who do not fit together, the lips are read ten times a second in the middle five seconds of the shot: the crop holds the one who talks (`look` says so), and the largest face only when nobody or everybody seems to.

### Several cameras and a sound recorder

```bash
python3 framecut.py sync-recordings project.json --to camera-a --assets camera-b,recorder --out sync.json
python3 framecut.py plan-cameras project.json --sequence main --sync sync.json --show c4=camera-b [--by-speaker] [--sound recorder] --out cameras.json --ops-out cameras-ops.json
```

`sync-recordings` compares the rises of the voice for a first estimate and then seven stretches of four seconds in full detail. `offset` and `drift` give the time in the other recording: `t * (1 + drift) + offset`; `agreement` counts the points on one line within 4 ms and `spread_ms` their distance from it. Fewer than three clear points: `found` is false. It needs only FFmpeg, and up to three hours a file.

`plan-cameras` replaces the asset and source time of the named clips, mutes the pictures of synced recordings and lays the `--sound` recording (default: the reference) under them as `voice-...` events anchored to the clips; sound that runs on under a change of camera stays one event. A crop, effect or keyframe made for the old camera is left out and named in `warnings`. It stops when a camera was not running at that moment. Captions follow the recording that is heard, so that one needs the transcript.

`--by-speaker` looks at every synced camera during each clip and shows the one where the lips move clearly more than on the others; `speakers` lists the measured movement. A clip where nobody or more than one camera shows moving lips (a wide shot beside a close one) stays as it is, `--show` wins over the measurement, and nothing is split: cut the clips where the speaker changes first. Needs the face models.

### A master for the archive, a colourist or a translation

```bash
python3 framecut.py render project.json --deliverable main --out renders/r5-master --mode master
```

A master passes the gates of a final and holds its files, and adds `master.mov` (ProRes 422 HQ, 10-bit 4:2:2, 24-bit sound), `master-textless.mov` (the same film without captions and titles, only when there are any) and `stems/dialogue.wav`, `music.wav` and `sfx.wav` (48 kHz, 32-bit float, the length of the film). The parts carry the gain of the mix, with the music already lowered under speech, and no limiter: laid together they are the mix, except on peaks the limiter lowered (`master.peaks_over_db` in the receipt). A sound belongs to the part named by its `bus`; a clip's own sound is dialogue.

Inside, clips are kept finer than for a final, but FrameCut works on the picture in 8 bits per channel (10-bit footage is stepped down with a fine pattern, so smooth tones do not band): this is a clean copy of the finished film, not the camera's 10 bits. ProRes takes about 220 Mb/s at 1080p; the disk check counts it.

### HDR and log footage

HDR (HLG from phones, PQ) is recognised by its tags and shown in Rec.709 everywhere: sheets, stills, boards and renders. The compile warning `hdr_converted` names it. Log carries no tag, so name the profile:

```bash
python3 framecut.py camera-colour project.json --assets a7-1,a7-2 --profile slog3 [--exposure 0.5] --sheet checks/colour.jpg --out colour.json --ops-out colour-ops.json
python3 framecut.py camera-colour project.json --assets drone --lut luts/maker-to-709.cube [--range full] --sheet checks/drone.jpg --out drone.json --ops-out drone-ops.json
```

Profiles: `slog3` (S-Gamut3.Cine), `slog3-sgamut3`, `vlog`, `logc3`, `logc4`, `clog2`, `clog3`, `flog`, `flog2`, `nlog`, `dlog` (D-Gamut; not the D-Log M of smaller drones: use DJI's .cube), `applelog`, `hlg`, `pq`, `none`. The sheet shows each recording as stored and as converted; open it before applying. `--exposure` moves the recorded light by stops, before the bright parts are bent, so a dark or bright take is corrected here and not with an effect.

The operation is `{"op":"set_camera","id":"a7-1","value":{"profile":"slog3","exposure":0.5}}` or `{"lut":{"path":"...","sha256":"..."}}`; `null` returns to the automatic choice. The recording stays as it is. FFmpeg applies one 3D table in 16 bits while decoding, before crop, effects and 8-bit work. White of the scene lands near 85 to 90 % and brighter light is bent, not cut. A .cube from a maker usually expects the picture from black to white (`--range video`); if the sheet looks crushed or milky, try `full`. The output stays SDR Rec.709.

### A shaky shot held calmer

```bash
python3 framecut.py plan-steady project.json --sequence main --out steady.json --ops-out steady-ops.json
python3 framecut.py plan-steady project.json --sequence main --clips interview-2 --mode still --out steady.json --ops-out steady-ops.json
```

Without `--clips` it measures every filmed clip and plans only those that really shake. `calm` (the default) keeps pans and walks and takes the trembling out; `--seconds` says how slow a movement must be to stay. `still` holds the room as on a tripod: for an interview or a shot that should not move, not for a walk. The picture comes closer by the reported `zoom`, at most `--most` (1.15), to hide its moving edges; what that cannot hide is left in, softly, and reported as `weak`.

`shake` and `left` are the typical trembling before and after, in pixels of a 1080-pixel-high picture. The camera is read from the sides and the top of the picture, because the person in the middle moves on their own. A shot whose sides are full of moving people or water needs your eyes. Blur inside a shaken frame, bending from a fast rolling shutter and a camera that walks past near things are not corrected.

`set_steady` stores the measured path with the clip (`null` takes it off) and the recording stays as it is. Splitting and trimming keep it; after a change of speed, or a trim that shows new frames, the compile stops and asks for a new `plan-steady`. Do it before crops, grading and captions. It needs numpy and about 30 ms per frame.

### An effect in one part of the picture

```bash
python3 framecut.py plan-mask project.json --sequence main --clip street-2 --on faces --effect blur --sheet mask.jpg --out mask.json --ops-out mask-ops.json
python3 framecut.py plan-mask project.json --sequence main --clip car --on 0.42,0.61,0.12,0.06 --at 1.5 --shape box --effect pixelate --sheet plate.jpg --out plate.json --ops-out plate-ops.json
python3 framecut.py plan-mask project.json --sequence main --clip interview --on face --effect grade --param exposure=-0.7 --outside --sheet light.jpg --out light.json --ops-out light-ops.json
```

`--on faces` takes every face, `face` the largest one (onnxruntime), and four numbers a place you marked: x, y, width and height in shares of the recording's own picture, before crop and zoom, as seen `--at` seconds into the clip. A marked thing is followed from there both ways (numpy, about 40 ms per frame); `--stay` keeps the shape where it is. It is followed by its pattern, so mark something with detail in it. A cut inside the clip ends it: split there first.

#### Adding and correcting masks

Use `--add` for another subject, even with identical boxes. Apply each plan at its `base_revision` before planning the next. Read `timeline-read` for the current `mask_targets` on the clip or overlay. Each gives the zero-based effect `index`, stable `target_id` and current `target_revision`. A plan returns the values that will apply **after** saving it. Use the token in full. The integer in `mask.revision` just counts edits.

| Intent | Options on `plan-mask` | Result |
| --- | --- | --- |
| Another target | `--add` | Append with a fresh ID. The 16-effect limit still applies. |
| Retry one | `--retry ID --target-revision TOKEN` | Same path or small fixed adjustment. Keeps earlier inside blur or pixelation outlines and strength. |
| Change one | `--replace ID --target-revision TOKEN` | Rebuild this target in place, discarding its earlier coverage. Review the vacated area. Keep the same effect and inside/outside setting. |

Without options a first mask or a disjoint fixed inside box is added. A single matching enabled effect can be retried with the same shape, feather and hiding strength. For a fixed inside mask, keep the same dimensions and move at most one eighth of each dimension from every retained position. Up to 15 previous outlines fit in `retained`. This keeps a small adjustment from opening a strip at the old edge. A tracked path or outside shape must match exactly. Other ambiguous changes stop with `edit_conflict`. Compare protected frames and select the intent explicitly. After a conflict or a stale revision, read the timeline and plan again.

Targets belong to the named project, sequence and clip or overlay. After a split read the two sides separately. Legacy masks get provisional IDs until edited. Read them again after any change to the effects list. Whole-list writes (`set_effects`, `replace_clip`, `set_sequence`, `set_overlays`) that would discard an active inside blur or pixelation are refused. For a deliberate bulk removal only, an authored operation may supply `replace_masks_at` alongside `op` with the exact `project_hash` immediately before that operation. This can expose every subject. Never add it to retry a failed plan.

#### Checking coverage

Mask each occurrence separately. If the same recording frames also appear without a hiding mask in this sequence, including in an overlay, `mask_reuse` holds delivery readiness for review. Correct any exposure. If a crop safely excludes the subject or the reuse is otherwise intentional and safe, record `mask_reuse_checked: true` in the full review only after checking every occurrence. A different recording or an incorrectly placed mask can still show the person without a warning.

An effect's `mask` carries `shape` (`ellipse` or `box`), `rect` or followed `path`, `feather` (edge fade as a share of the smaller side) and `outside`. The geometry moves with the recording through crop, zoom, turning, steadying and format changes. Default blur and pixelation strength depends on the size of the subject. Check strength in each output.

Inside blur and pixelation on video inspect faces on each displayed frame in batches. This takes longer than the sampled creative effects. For `faces`, `people` is the maximum simultaneous count detected. A lower count flags a gap, even on a real entrance or exit. For `face` a missing lead also flags a gap. Use `--stay` only for manually marked areas. A detector can miss a person entirely or follow the wrong one.

`lost` lists uncertain seconds within this clip. Tracked hiding masks keep gaps in their path files. Preview pictures from an affected clip go black during a gap. A `mask_gap` blocks final and master output. Split at entrances or exits and mark or track again. Re-track older paths lacking gap data and paths after changes to source sampling. A trim or split that stays on known frame intervals preserves the track. The sheet samples up to twelve frames from the clip in its first format. Inspect the whole finished film for every target in every format before delivery.

### A clean voice

```bash
python3 framecut.py clean-voice project.json --asset camera --voice media/camera-voice.wav --sample checks/voice.wav --out voice.json --ops-out voice-ops.json [--strength 18] [--level 6] [--keep-tone] [--channel auto|mix|left|right|center] [--python /absolute/isolated/bin/python]
python3 framecut.py apply project.json --ops voice-ops.json --base-revision N --reason "Clean voice"
```

It processes the selected channel, cuts below 80 Hz and lowers room noise with the bundled [voice model](../voice/README.md). It corrects broad tone by up to 5 dB, softens sharp s sounds and brings the voice to -20 dB with peaks under -2 dB. `--strength` sets the room reduction in dB. Echo, singing and other voices can remain.

For music under an interview, check each side first. If the dialogue is identical on the left and right and a steady song is louder on one side, try `--channel center` with `--sample`. The difference between channels supplies the music to subtract. **A speaker louder on one side can disappear.** Avoid this with separate microphones, moving people or different voices on each channel. Compare the sample before applying. This mode is always explicit.

For mono or stereo when you have the separate music recording, ingest that track alone, including the singer if present. Try a comparison before applying.

```bash
python3 framecut.py clean-voice project.json --asset tape --backing song --backing-at 12.4 --strength 0 --keep-tone --voice media/dialogue.wav --sample checks/compare.wav --out match.json --ops-out dialogue-ops.json
```

Here the song starts 12.4 seconds after the first sound on the tape. Use a negative value if it was already playing. The default is zero. FrameCut searches within two seconds for a steady match at 48 kHz and subtracts it before the regular processing. See `backing` for the signed offset in samples, the gain and the number of matching passages. It leaves uncertain sections alone. A different performance, changes of speed, edits or a moving level can prevent a match. A refusal writes no voice or operation. **Any matched sound can disappear.** Never supply a track containing the interview. Check the original, the sample and both ends of the overlap for lost words, echoes or a change of room sound.

The gain can move up or down by `--level` dB before the final loudness adjustment. Sustained level changes can split a line for this measurement even without a pause. Check the times in `level_changes_seconds` against the recording. The meter cannot identify speakers or distinguish an intentional change in delivery. Use a smaller value or `--level 0` to keep the original dynamics.

The result is a mono sound file on the recording's own clock. `set_voice` (`{"op":"set_voice","id":"camera","value":{"path":"...","sha256":"..."}}`) lays it under every clip and audio event of that recording, also ones cut later; the recording, its transcript and all cuts stay as they are, and `"value":null` takes it off. Existing `gain_db` values were set for the old level: read the mix again.

If competing sound hides words, compare the sample and apply the chosen voice **before** `transcribe --word-times` or `align-words`. Both commands use the applied voice on the picture clock and record its `voice_hash`. The level check in `check-speech` uses it too. Transcribing again replaces the transcript, so keep a checked script or manual corrections.

`before` and `after` give the voice, the room between the words and how far the lines lie apart; `taken_from_speech_db` above 3 warns that more than noise went. `--sample` holds ten seconds before and the same ten after at one loudness: let a person listen before it is applied. Needs onnxruntime and numpy (without them `missing_capability`); `--strength 0` needs numpy only. About a minute for fifteen minutes of sound on four cores, up to three hours a file. The result can differ in the last bits between machines.

### Takes side by side

```bash
python3 framecut.py compare-takes project.json --asset camera --out takes.json --sheet takes.jpg [--takes s004,s011,camera2:12.5-16] [--python /absolute/isolated/bin/python]
```

Up to four pictures a second of each take (at most 24) go through the face model. `face_seen` and `looks_away` are shares of those pictures, `sharpness` is the detail of the face against the sharpest take, `moves` the travel of the eyes between two pictures in face widths, `light` the brightness of the face, `smile` (0 to 1) how far the corners of the mouth are raised (the median). Closed or lowered eyes on the first or last of those pictures are a note. `notes` compares only takes of one group. Without `--takes` the groups are the lines `read-speech` found said twice; with it, the named lines or seconds are one group and may come from several recordings. The sheet shows eight close-ups a take. Whether an expression fits the line is not measured: that is what the sheet is for. Without onnxruntime the command stops with `missing_capability`.

### Closer on a jump cut

```bash
python3 framecut.py plan-punch-in project.json --deliverable reel --out punch.json --ops-out punch-ops.json --sheet punch.jpg [--tight c4,c9] [--size 1.22] [--python /absolute/isolated/bin/python]
```

Finds every hard cut between touching clips where the same face stands on both sides at nearly the same size and place, and writes a closer `crop` for the second clip into that deliverable's `framing`; the next piece returns to the wider size. `eyes_move` is how far the eyes travel over the cut, in frame widths. `--tight` names the clips that come closer instead. A join under an overlay that fills the frame is `covered_by` it. Clips that already move, or stand inside bars, are left alone and said so in `look`, like a face too large to come closer and a picture enlarged more than 1.3 times. Needs the face model (above); without onnxruntime the command stops with `missing_capability`. Dissolves, cuts to another person or place and the master edit stay as they are.

### Editor helpers: transitions, micro-fades, silence plans and beats

A base clip with `transition` overlap frames may set `transition_style`: `dissolve` (default), `dip_black`, `dip_white`, `wipe_left|right|up|down` or `slide_left|right|up|down`, rendered with FFmpeg `xfade`; `whip_left|right|up|down`, `zoom_in` and `zoom_out` are camera moves with motion blur drawn by `fc_moves.py`, in the still and in the render alike. Audio still crossfades over the same overlap. Stills and storyboards draw wipes and slides with the same geometry as the render; dips are a linear approximation of FFmpeg's curve, so check a dip's darkest frame in the video. Which transition fits, and for how long, is in [editor craft](../../references/editor-craft.md#transitions).

Every hard cut between clips whose sound does not continue gets a 6 ms audio fade on both sides, so a cut inside a waveform does not click. An untouched split (same asset, contiguous source, same speed) stays seamless, and transitions keep their own crossfade.

```bash
python3 framecut.py analyze job/project.json --asset camera --out analysis/camera
python3 framecut.py plan-cuts job/project.json --sequence main --silences analysis/camera/analysis.json --out plans/cuts.json --ops-out plans/cut-ops.json
python3 framecut.py apply job/project.json --ops job/plans/cut-ops.json --base-revision 4 --reason "Remove dead air" --dry-run
python3 framecut.py beats job/project.json --asset music --fps 30000/1001 --out analysis/music-beats.json
python3 framecut.py beats job/project.json --asset music --fps 25 --accents --click checks/click.wav --out analysis/music-beats.json
```

Review `plans/cuts.json` before applying. To keep a hesitation, a breath or the space before a punchline, run `plan-cuts` again to new paths with just the pauses to shorten. Use a JSON list such as `[{"start":4.2,"end":5.6}]` in **source seconds**. A full analysis checks the recording and selected mic. For a hand-picked list, check these yourself. When several assets appear, name the one you measured with `--asset`.

Each cut keeps `--post-pad` frames after the last sound (default 6) and `--pre-pad` frames before the next word (default 3). Cuts shorter than `--min-cut` (default 6) stay. Defaults grow above 30 fps. Check `skipped` for speech, uncertain times, other events, transitions, speed curves and freezes. Listen for quiet speech the transcript missed.

The plan simulates ripple splits and removals from the end backwards and trims any empty tail. Above 500 operations it writes the resulting sequence and affected framing together, retaining every cut in the report. Dry-run the complete plan against its original revision. After applying, check the joins and ending in a preview. Undo restores the previous edit in one step.

For a performance with more than one recorded track, select the sound at ingest. Run `beats` on that asset. Its map, accents and click track follow the selected sound and its delay against the picture. Run it again if you switch tracks or apply a voice. Older maps without a track ID cannot distinguish microphones in the same file.

`beats` writes the music map of a song (`music_map.py`, FFmpeg and Python only; about 4 s for a three-minute song): `beats` in seconds (and frames with `--fps`, bars in `bar_frames`), `bars` with their level in three bands, `meter` (3 or 4 beats a bar, with the confidence of the downbeat), `sections` and `tempo`. A letter in `sections` marks parts that sound alike; `energy`, `enters` (`lift`, `drop_out`, `even`) and `builds` say how a part feels, not what it is called. `tempo.kind` is `steady` (then `bpm_precise`, `grid` and `drift` hold for the whole song), `steps` (each segment has its own BPM), `varying` (live playing: only the listed beats are right) or `none`. `pulse` is `clear`, `weak` or `none`; the doubts are in `warnings`: another count that also fits, an uncertain downbeat, a tempo that changes. `carried` lists stretches where the beat is only counted on.

**Cutting to the song.** Give the assembly list a `music` part and count shots in bars and beats; do not turn the map into seconds by hand:

```json
{"sequence": "main", "fps": 25,
 "music": {"asset": "song", "beats": "analysis/music-beats.json", "from_bar": 33, "lead_frames": 1},
 "clips": [
  {"asset": "stage", "in": 4.0, "bars": 2},
  {"asset": "crowd", "in": 1.5, "beats": 2},
  {"asset": "dance", "bars": 2, "hit": {"source": 12.4, "on": {"bar": 36}}},
  {"asset": "stage", "in": 20.0, "until": {"bar": 41}}]}
```

- `music`: the song and its `beats` file; `from_bar` or `from` (song seconds) is where the film enters the song. `lead_frames` (0 to 6) puts every cut that much before the beat. The song is laid on the music bus to the end of the film, so do not list it again under `audio`; `gain_db`, `fade` and `id` are optional.
- `beats` also takes an Earshot sound map (`framecore-sound-map/1` from Toolbox) of the same song file, here and in `check-music`.
- A shot gives `in` and one of `bars`, `beats` (to the nth next bar line or beat) or `until` (`{"bar": 9}`, `{"bar": 9, "beat": 3}`, or song seconds for an accent) instead of `out`. Stills and `speed` work the same way. The bar after the last one names the last bar line. A shot whose source is too short is refused with the missing length.
- `hit` puts a moment of the source (a jump landing, a hand strike) on a beat and finds the `in` point itself.
- A transition is complete on the beat. Every cut is rounded once from the song, so nothing drifts, also in a song whose tempo changes. The shot table gives each shot's bar, beat and part.

`check-music --sequence main --beats analysis/music-beats.json --out checks/music.json` follows the mapped recording on the music bus. If there is no such cue it checks matching unmuted sound, including the performance recorded with the picture. Check the selected track if a song appears twice. See each visible cut under `cuts` (`bar`, `beat`, `half_beat`, `early`, `late` or `outside_the_map`). The on-beat window allows a slightly early cut and scales with frame rate. `shot_beats` counts played intervals to the nearest half beat through tempo and speed changes. A missing count means no mapped music there or a shot extending outside the map. Review `off_the_beat`, `drift`, `section_without_cut` and `even_rhythm` (at least eight shots with the same count) against the performance.

`sound-cues --sequence main --out checks/sound-cues.json` lists what sound can answer in a locked cut: `moments` (`cut`, `transition`, `freeze`, `title`, `overlay`, `move`) with second and frame, `speech` and `free_of_speech` in seconds (from word times; a dialogue clip without them counts as speech and is named), and `strongest`, at most six moments as `[second, label]` for a tempo. It judges nothing: which moment gets a sound is a decision.

`check-edit --sequence main --out checks/edit.json --sheet checks/joins.jpg` measures how a finished sequence reads, whatever it was cut from. It reports cuts per minute, shot lengths, the first change, how many cuts have a sound running across them and the unused assets. With onnxruntime (here or in the Python named with `--python`) it also looks at the eyes on the first and last picture of every shot: `eyes_closed_at_cut` gives the `edge` and `open_after_frames`, how many frames further in they are open again; faces from the side or under 60 pixels wide are left out. `findings` are places to look at:

| Finding | Measured as |
| --- | --- |
| `picture_decode_error` | With `--analysis analysis/all` from `analyze --asset all`, a decoder warning intersects a visible shot, inset or freeze. Review `timeline_frames` from the first frame through the frame before the second number. A full opaque insert can hide the picture, leaving the soundtrack to check separately. See `limitations` for partial or missing scans. |
| `slow_opening` | no new shot, text or overlay in the first 3 s (short) or 10 s (long) |
| `long_hold` | more than 4 s (short) or 12 s (long) between edits, text or overlay changes without a keyed move. Twice that for shots with mostly timed speech |
| `repeated_footage` | the same source seconds shown twice, more than 1 s |
| `looks_the_same` | two shots that are not neighbours with almost the same picture |
| `jump_cut` | a hard cut that keeps almost the same framing; a piece of the same take at least 1.15 times closer or wider is noted as `new_size` instead |
| `cut_changes_nothing` | the next clip only continues the last one |
| `even_rhythm` | 7 or more shots of one length in a row (within 10%) |
| `no_sound`, `silent_stretch` | nothing to hear for more than 1 s (short) or 3 s (long); a clip whose recording holds only digital silence counts as silent |
| `sound_stops_at_every_cut` | clip sound changes on every cut and nothing runs across |
| `text_too_short` | less than 0.5 s plus one second for 17 characters |

Try `python3 framecut.py check-edit job/project.json --sequence main --intent interview --analysis analysis/all --out checks/edit.json --sheet checks/joins.jpg`. Use the folder from `analyze --asset all` if available. It adds `picture_decode_error` intervals for visible damage in this edit.

Choose `--intent interview|event|tutorial|family|ad|documentary|music` from the brief. `review_point` gives a time, an observation and an alternative to try. For instance, a tutorial can use the largest shift in visible movement across a join to check whether viewers can still follow the step. The intent keeps timing measurements and practical warnings. To ask for `slow_opening` and `long_hold` as well, supply an explicit `--format`. Without an intent the usual length checks still run.

`--format short|long` replaces the default (short up to 90 s). The sheet shows the last picture before and the first after every join as delivered, with a ring where something moves; `joins` in the JSON holds the same as numbers (`difference`, `light_change`, `motion_before`, `motion_after`, `eye_travel` in frame widths). Pictures need Pillow; without it the rest still runs and `limitations` says so. At most 240 shots are compared as pictures. Shots inside one source file that the edit does not split are seen as one shot. No finding does not mean a good film ([check the cut as an editor](../../references/editor-craft.md#check-the-cut-as-an-editor)).

### Alternatives and a blind look

```bash
python3 framecut.py compare-edits job/project.json --sequences main,alt --out checks/compare.json
python3 framecut.py blind-pack job/project.json --items plans/blind.json --out checks/blind
python3 framecut.py blind-result job/project.json --pack checks/blind --ballot checks/b1.json --ballot checks/b2.json --out checks/blind-result.json
```

`compare-edits` reports `shared_footage` as a fraction of the shorter selection in source seconds. A repeated moment counts only as many times as both cuts show it. A freeze counts as a hold of that source instant. For `shared_order`, each shot pairs with its first unused match in the other cut. Compare each pair of matched shots in playback order, weighting it by the product of their shared source durations. Swapping two long exchanges counts more than swapping two brief flashes. `same_opening` and `same_ending` check the first and last visible shots, up to one second of playback from each edge. The report also gives `same_music` and a verdict per pair (`same_film`, `another_order` or `different_film`). `status` is `too_alike` when a pair is the same film or shares its opening and ending. Check ambiguous overlaps and the meaning of a return by eye.

`blind-pack` takes 2 to 6 `items`, each with an `id` and one of `text` (an idea), `sequence` (drawn as one picture per shot with times, sounds and on-screen text) or `file` (a video, picture or sound inside the project, copied without its metadata), an optional `intent`, and a `viewer` and `question` for all. `pack/` holds the lettered items and two ballots with opposite reading orders; `key.json` beside it holds names and intentions and stays with you. `blind-result` checks the answered ballots, puts the names back and prints what was understood beside what was intended. A winner needs both orders to agree. How to use them: [edit ideas](../../references/edit-ideas.md#4-the-blind-look).

Known facts replace detection: `--bpm`, `--beats-per-bar`, `--downbeat-at` (seconds of any beat one). `--accents` adds each beat's 30-120 Hz energy relative to the median beat (`strong` lists beats at 1.5 and up: the kicks). `--click` writes a mono WAV of the song with a click on every beat, louder on the bar lines (or every `--accent-every` beats from beat number `--downbeat`), for checking by ear before cutting ([cutting to music](../../references/editor-craft.md#cutting-to-music)). Half and double tempo stay a matter of reading: check that the count feels right.

### Music fitted to a length, back-timed music and dense QA frames

```bash
python3 framecut.py fit-music job/project.json --sequence main --asset music --beats analysis/music-beats.json --out plans/music.json --ops-out plans/music-ops.json --joins-out plans/music-joins.wav
python3 framecut.py backtime-music job/project.json --sequence main --asset music --beats analysis/music-beats.json --out plans/ending.json --ops-out plans/ending-ops.json
python3 framecut.py qa-frames job/project.json --bundle renders/r7 --out qa/r7
```

`fit-music` aims to keep the opening and ending while fitting the song from `--start-frame` to `--end-frame` (default the whole sequence). It can skip bars or repeat them, comparing chords and levels for four beats on each side. A small speed adjustment can cover the rest. `--stretch` accepts 0 to 4 percent and defaults to 2. Pitch changes with speed. Check `ends_early_seconds` and, on a partial map, which bars were actually available. A `tail_clipped` warning means that the allowed speed and whole frames leave some of the last sound out. Listen there and consider another length or back-time the ending.

Review `replaced` before applying either plan. Both replace the audio event named by `--id` (default `music`) and follow its numbered pieces while the original crossfades and recording match. Check for detached pieces after hand edits. Use a fresh `--id` to keep the existing cue.

Play the `--joins-out` WAV with four seconds on either side of each join. The report names the time, bars skipped (negative for repeats), how `unlike` the excerpts are and a verdict of `clean`, `listen` or `likely heard`. If the roughly 1/30 s blend crosses a timed word, the planner looks for a nearby gap on **both** sides, keeping the beat alignment. `shift_frames` records a move. At a `vocal_join` warning the proposed edit still crosses the listed words. Listen for a broken syllable or changed lyric before applying. Consider keeping that phrase and moving the picture ending. `clean_lengths_seconds` suggests other lengths by musical similarity alone. The events `music`, `music-2` and so on replace those of an earlier run. Without a steady beat use `backtime-music`.

`backtime-music` starts a track early so its real ending lands on `--end-frame` (default: the sequence end) instead of fading out mid-phrase. The ending is the last sound above `--threshold-db` (default -50 dBFS) in 10 ms blocks; `--land-at` picks another moment of the track, such as the final hit, and lets the tail ring on to the sequence end. The head is cut instead: with `--beats` (a `beats` file of the same song) the entry moves to the next bar line, or the next beat when the bars are uncertain, at most one frame early so its attack is kept; without it the entry is mid-bar and warns. The cut entry gets a gain ramp (3 frames on a beat, 0.5 s otherwise, or `--fade-in-frames`); the ending never fades. A track shorter than the slot starts late and warns. It writes one `set_audio` operation (replacing an event with the same `--id`, default `music`) and saves nothing: dry-run it with `apply`, then listen to the entry and the ending. Removing bars to fit is not planned.

`qa-frames` decodes frames from a rendered bundle's `video.mp4` (checked against its receipt and the current project revision): a grid every `--every` seconds (default 0.5) over the whole film, plus every `--step`-th frame (default every frame) within `--window` seconds (default 0.5) of each hard cut, transition, gap, the opening and the ending. Frames go to `frames/` (720 px on the long side), labelled contact sheets per window and for the grid to `sheets/` (frame number, time, and the join marked on its frame), and `qa-frames.json` lists them with hashes. At most 4,000 frames per run. Memory is bounded: the run measures the free memory (or takes `--max-memory-mb`, 64 to 65536), splits a long grid into board parts (`grid-01`, `grid-02`, ...) so no PDF holds more pages than fit, and, when a film has more frames than the cap, thins the frames inside the cut windows first and then the grid, never dropping a join; `qa-frames.json` and the result report the requested and actual density (`density`, with a `density_reduced` warning) and the memory plan with the measured peak memory of the child processes (`resources`). Extracting frames is not a review: look at every sheet, then record what you watched with `review`.
