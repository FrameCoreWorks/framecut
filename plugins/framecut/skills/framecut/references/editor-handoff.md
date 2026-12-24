# Handing an edit to an editor

An Edit Pack becomes files and steps the editor can follow without guessing: the edit decision list exported with [`edit_export.py`](../scripts/edit_export.py), the captions as an SRT from [Caption Studio](../captions/CAPTIONS.md), and the step list for the user's editor below.

## Export the edit decision list

```bash
python3 scripts/edit_export.py edit.json --out-dir handoff/    # edit.edl, edit.otio, edit-shots.csv
```

For a FrameCut project use `framecut.py export project.json --sequence ID --out handoff/rN` instead: it writes `timeline.xml` and `timeline.otio` with the whole edit, sound included ([what each file carries](../assets/framecut/README.md#the-edit-in-resolve-or-premiere)), and a loss report. The rest of this section is about `edit_export.py`, the plan-only list.

`edit.json` holds the title, the frame rate, an optional start timecode and the clips in order: `source` (file name), `in` and `out` (seconds or `HH:MM:SS:FF`), and optionally `record_in`, `name` and `note`. The tool writes:

- **`.edl`**: CMX 3600, one video track, reel names of up to 8 characters with the full file name in a `FROM CLIP NAME` comment. The format is standard CMX 3600; import into a named editor was not tested here, so check the first import.
- **`.otio`**: an OpenTimelineIO timeline with the same clips and any gaps, for editors that import OTIO.
- **`-shots.csv`**: the shot list with record and source timecodes, for an editor without EDL import and for the client's review.

Only picture cuts travel this way: transitions, speed changes, effects, titles, audio levels and colour stay as written instructions in the Edit Pack. Keep the source files' names unchanged so the editor can relink them. The export was checked by reading both files back with OpenTimelineIO 0.18.1 and its CMX 3600 adapter (2026-10-11); imports into each editor were not run.

## Step lists

Written on 2026-10-11 from the editors' documented features; menus change between versions, so check each step against the installed version and say where it differs.

### DaVinci Resolve

1. Set the timeline resolution (for example 1080 × 1920 for 9:16) and the frame rate in Project Settings before importing anything; the frame rate cannot change once media is in a timeline.
2. Add the source files to the Media Pool.
3. File > Import > Timeline and choose `timeline.xml` (from a FrameCut project; leave importing the media on and turn on "Use sizing information", which brings the framing), otherwise the `.otio` or `.edl`; let it link to the clips in the Media Pool.
4. Import the SRT into the Media Pool and drag it onto a subtitle track, or burn in the captions Studio already rendered.
5. Check every cut against `-shots.csv`, then export on the Deliver page: H.264 or the delivery spec's codec, the timeline's resolution and frame rate.

### Premiere Pro

1. Create a sequence with the delivery size and frame rate (custom frame size for 9:16).
2. File > Import and choose `timeline.xml` (from a FrameCut project; it brings its own sequence with framing, sound and levels, so skip steps 1 and 3), otherwise the `.edl`. Relink the offline clips to the source files when asked.
3. Copy the cuts into the delivery sequence if the imported one has different settings.
4. Import the SRT and drag it onto the timeline as a caption track; style it in the captions panel, or use the burned-in captions.
5. Check against `-shots.csv`, then File > Export > Media: H.264, the sequence's size and frame rate.

### CapCut (desktop)

CapCut does not import EDL or OTIO.

1. Set the canvas ratio (9:16) and add the source files.
2. Place and trim the clips in the order and to the in and out points of `-shots.csv`.
3. Add the captions: import the SRT where the version offers it, or generate captions and correct them word for word against the approved SRT.
4. Export at the delivery resolution and frame rate.

### OpenCut and other editors

Use the OTIO or EDL where the editor imports them; otherwise follow the CSV as in CapCut. Report which file the editor accepted.

## When the editor sends it back

Ask for the timeline, not only the film: File > Export > Final Cut Pro XML in Premiere, File > Export > Timeline as FCP 7 XML V5 (or OTIO) in Resolve. Put the file in the project folder.

```bash
python3 framecut.py read-edit job/project.json --sequence main --file back/edit-v2.xml --out back/changes.json --ops-out back/ops.json
```

1. Read `changes` to the user in their words: which shots were shortened, moved, removed or added, which sound or framing was set differently. `remarks` are the markers the editor wrote; answer each one.
2. `missing_media` names files the project does not have, with their place and length. Get them, `ingest` them and run the command again.
3. `not_taken` is what stays behind: titles and effects made in the editor's program, a wipe, a reversed clip. Rebuild what matters and say what you left.
4. `apply` the operations. They add a new sequence (`main-editor`) and its formats; the first one stays, so `compare-edits` can put both side by side. Render a sheet and look at every changed join.

Looks, steadying, captions, special transitions and automatic ducking stay as FrameCut had them, because no timeline file carries them. If the list says that most shots have new framing and the editor touched none, their program wrote it its own way: add `--only cuts`. The way back was tested on FrameCut's own files changed the way editors change them and on the documented forms of Resolve's and Premiere's exports, not on a file from a real Resolve or Premiere.

## After the edit

Ask for the exported file, not a screen recording, and check it with the delivery QA: duration, frame rate and size by a media inspector, the cuts against the shot list, the captions against the approved text, loudness against the delivery spec.

## Language versions

For an existing FrameCut project, FrameCut keeps the master project, sequence, picture lock and source revision. An existing motion/native project stays with its current execution owner; translation does not transfer it to FrameCut. Reuse the approved edit and brief. Record source speech language, target languages, approved copy per language, locked names/claims/legal lines, glossary and pronunciation, affected caption/VO/super layers, placement, version status and actual files. Do not start a second motion project.

Copy Voice owns translation or transcreation; distinguish literal accessibility captions from adapted advertising copy. Caption Studio owns segmentation and timing; Audio Production owns the chosen available voice route. Fit wording to the existing cut first. If mandatory copy cannot fit, preserve it and present the smallest concrete wording/timing tradeoff. Never silently shorten required text, accelerate speech or change shots.

Translated text needs its own phrase timing and, when available, measured word alignment. Source-language word timestamps cannot become translated-word evidence by changing labels. Inspect rendered glyph coverage, diacritics/RTL, line breaks, reading speed, occlusion, phrase sync and actual VO duration for each language. Missing voice generation yields approved text/timing and an explicit pending audio step, not a dubbed film. Lip-sync is a separate requested capability.

Record each language as specified, created, inspected and accepted independently. Pair the correct captions and VO with the exported master. A changed script/take or picture revision invalidates only dependent language artifacts; keep accepted unrelated work.
