# Editor craft: think like a professional editor

FrameCut makes editorial decisions the way an experienced editor working in DaVinci Resolve or Premiere Pro makes them, and then expresses them as FrameCut operations. Read this before planning the storyboard of any edit, when a user names an editing term, and before the final review. It is Studio's own summary of editing practice (Murch, Dmytryk, Reisz and Millar, the Resolve and Premiere manuals, broadcast and platform specifications; sources at the end), written for this engine. Numbers marked *rule of thumb* are practitioner starting points to tune by eye and ear, not standards.

The user directs; FrameCut proposes like a good editor in the room: a clear recommendation, the reason in the viewer's terms, and the trade-off.

## Contents

- [How an editor decides](#how-an-editor-decides)
- [Working stages](#working-stages)
- [Terms and their FrameCut form](#terms-and-their-framecut-form)
- [Cutting dialogue and talking heads](#cutting-dialogue-and-talking-heads)
- [Pacing and short-form retention](#pacing-and-short-form-retention)
- [Check the cut as an editor](#check-the-cut-as-an-editor)
- [Reading the footage](#reading-the-footage)
- [Cutting to music](#cutting-to-music)
- [Transitions](#transitions)
- [Sound for editors](#sound-for-editors)
- [Colour for editors](#colour-for-editors)
- [Delivery and QC](#delivery-and-qc)
- [Beginner habits and pro habits](#beginner-habits-and-pro-habits)
- [Another shape of the same film](#another-shape-of-the-same-film)
- [An effect in one place](#an-effect-in-one-place)
- [What FrameCut cannot do here](#what-framecut-cannot-do-here)
- [Sources](#sources)

## How an editor decides

**Murch's order of priorities for a cut:** emotion (about half of the value), then story, rhythm, eye-trace, the two-dimensional screen plane and finally three-dimensional space. When a cut cannot satisfy all six, give up the lowest first: a viewer forgives a crossed line or a jump in position when the feeling and the story are right, and never forgives the reverse. Use the six as the review questions for every join on the storyboard: does it carry the feeling, does it move the story, does it land in the rhythm, does the eye find the subject where it was already looking, are screen directions consistent, is the space coherent.

**Every cut needs a reason** (Dmytryk): new information, a reaction that matters more than the speaker, the action leaving frame, a beat in the music, compressing time, hiding a flaw. Without a reason, stay on the shot. Prefer cutting in movement, so the motion carries the eye across the join. Staying on a strong shot beats cutting for variety.

**Reasons not to cut:** the performance is still building, the shot is still giving information, or a cut would step on an emotional beat. After a punchline or a reveal, hold a beat before cutting away: too early kills the laugh, too late kills momentum.

**Eye-trace:** if the subject sits on the right third of shot A, put what matters in shot B near the same place. In 9:16, keep faces in the upper-middle band, clear of the platform's interface.

**Build around a change the footage can show.** On the source log, mark the last instant the old situation still holds and the first instant something is different. Try starting on either side. Starting after the change invites a search for its cause. Stay before it if the act of getting there, a step or a relationship matters. Keep a jump in time legible. Restore the missing setup if a viewer could infer a false cause.

[Walter Murch on rhythm](https://cinemontage.org/visual-music-walter-murch/) gives a useful starting point. Watch the performance and camera movement without a score. Mark where your attention changes hands, then see whether music supports or obscures it.

## Working stages

A pro moves through these stages and does not polish before the structure works. FrameCut follows the same order inside its storyboard gate, one layer at a time with a check after each ([layered work](layered-work.md)).

| Editor's stage | What happens | In FrameCut |
| --- | --- | --- |
| Ingest, organise | Checksummed copies, named bins, metadata, proxies | `ingest` (hash, probe, rights, provenance); asset IDs are the bins |
| Selects | Best moments pulled out; for interviews a transcript and a paper edit | `analyze` (shot list, contact sheets, pauses), `transcribe --word-times` / `import-transcript`, `read-speech` (lines, takes, words to keep) |
| Assembly | Everything in story order, long | `plan-assembly` from a shot list in seconds |
| Rough cut | Structure and story working, temp music | storyboard revision shown to the user |
| Fine cut | Timing to the frame, performance choices, music final | `apply` revisions: trims, splits, `plan-cuts`, keyframes, beats |
| Picture lock | No more timing changes | storyboard acceptance recorded in the project brief |
| Sound | Dialogue edit, room tone, music edit, SFX, mix to spec | buses, ducking, effects; Earshot through Toolbox for checks and SFX |
| Colour | Correct, match, then one look | picture effects (see [colour](#colour-for-editors)) |
| Titles, captions | Final supers spelled and timed | texts, captions, Caption Studio QA |
| QC, delivery | The exported file checked, platform versions | `render --mode final`, `verify`, `review`, per-deliverable framing |

Version every round and keep one consolidated notes round per stage; FrameCut's revisions and `undo` are that history.

## Terms and their FrameCut form

When the user uses an editor's word, answer in that word and do the matching operation. A term with no FrameCut form is in [what FrameCut cannot do here](#what-framecut-cannot-do-here).

| Term | Meaning | FrameCut form |
| --- | --- | --- |
| Timeline / sequence | One arrangement of clips in time | `sequences[]`, integer frames at rational FPS |
| Source in/out, three-point edit | Three of four marks set, the fourth follows | clip `source_in`, `start`, `duration` |
| Four-point edit, fit to fill | All four marks set; the source range is retimed to fill the gap | a constant `speed` equal to the source length divided by the gap length |
| Drop-frame timecode | At 29.97 fps the frame numbers 00 and 01 are skipped every minute except every tenth, so timecode keeps clock time | frames stay exact at `30000/1001`; mark 29.97 timecode as DF (`;`) when reporting it |
| Insert / overwrite | Push later material on, or cover what is there | `move_clip` on each later clip, then the new clip through `set_sequence`; `replace_clip` |
| Lift / extract (ripple delete) | Remove leaving a gap / closing it | `remove_clip` with `ripple: false|true` |
| Blade / razor | Split at the playhead | `split_clip` |
| Ripple trim | Shorten one side and shift everything after | `trim_clip` with `ripple: true` |
| Roll, slip, slide | Move an edit point; change the shown part of the source; move a clip between neighbours | `trim_clip` only shortens. For a roll or slide, use `replace_clip` on all affected clips in one transaction. Check source handles, timing, anchors and sync. For a slip replace only the clip's `source_in`. |
| Handles | Spare source frames beyond the used part | validation refuses transitions without them (`insufficient_handles`) |
| J-cut / L-cut (split edit) | Incoming sound before its picture / outgoing sound under the next picture | [place a picture over an unbroken exchange](#a-question-and-a-listener), or mute duplicate dialogue and anchor a separate `audio` event |
| Jump cut | Same subject, small change: a visible skip | a split with material removed |
| Punch-in | Digital push to a tighter size | `keyframes` `zoom` 1.1 to 1.3 with `pan_x`/`pan_y`, held (`easing: hold`) on the clip after the cut |
| Cutaway, insert, B-roll | Covering or proving shots over the main audio | a clip over the gap with the voice as an independent audio event, or an `overlays` event |
| Speed ramp | Speed changing over time | `speed_curve` (1/4 to 4) |
| Freeze frame / frame hold | One frame held | `freeze_frame` |
| Fit to fill | Speed a clip to fill a gap | constant `speed` from source length / gap length |
| Adjustment layer | Effects over everything beneath for a time range | not available; apply `effects` per clip |
| Compound / nested clip | Several clips as one | render the part as its own deliverable and ingest it as a clip |
| Dissolve, dip, wipe, slide | Picture transitions | `transition` frames plus `transition_style` |
| Room tone | The recorded "silence" of a place | an independent audio event on the `dialogue` bus under gaps |
| Ducking | Music lowered under speech | `duck_db` on the `music` bus |
| Stems (D, M, E) | Dialogue, music, effects submixes | buses `dialogue`, `music`, `sfx` |
| LUFS, true peak | Loudness and inter-sample peak | deliverable `lufs`; `verify` measures integrated loudness and true peak |
| Safe zones | Areas clear of platform interface | deliverable `safe_top`, `safe_bottom`; captions and supers stay inside |
| Reframe | Re-crop for another aspect ratio | one sequence, several deliverables, `framing` per deliverable |
| EDL / XML / OTIO | Interchange of the edit | `export` (`timeline.xml`, `timeline.otio`, CSV, EDL for plain cuts) |
| Picture lock | Timing frozen | storyboard acceptance; afterwards only sound, colour and text change |

## Cutting dialogue and talking heads

1. **Select by content first.** Build the paper edit from the `read-speech` sheet; fix delivery afterwards. Read the whole sheet once before choosing: the best line often sits in an answer to another question. Write the paper edit as line numbers in the new order, with the job of each line (hook, claim, proof, turn, ending). `plan-assembly` takes those numbers as they are (`"lines": "s004-s006"`), so no time needs working out by hand.
   - A line marked "needs the line before" opens badly on its own: take the line before too, or start later in the answer.
   - A `take` is a line said again. "MEANING DIFFERS" means a negation, number or limit changed between them, so ask which one is true. Otherwise compare them by ear: under each take the sheet counts length, pace, fillers and long pauses and says which one to hear first (whole, then cleanest, then latest). That is where to start listening, not a verdict: the warmer take with a stumble often wins. With somebody on camera also run `compare-takes --asset camera --sheet takes.jpg`: a row of close-ups for each take, with a note where the face is soft, dark, missing, turned away or restless, or where the eyes are closed at its start or end; `smile` says how much the mouth smiles. Then look along the row for expression: whether it fits the line, no number knows. Similar lines can also be a deliberate list.
   - The words after "keep" (negations, numbers, "only", "about", "if") must survive every cut inside that line.
   - Never change what a speaker means by joining parts of different sentences. After the cut run `check-speech`, read `heard` aloud in the context of its question, and settle each finding. It knows word lists for English and Polish and the order of lines; irony, tone and whose words they are still need judgement. It also names cuts where the voice is still loud: listen there, then move that edge into the pause. After the final render compare `check-heard` with the original at any disagreement. The recogniser can guess a clipped word or mishear an intact one.
2. **Decide what the pause does.** Play through the space before a correction, the wait for an answer and the laugh after it. Keep those beats if they change what the viewer understands. Lose a false start or a weaker repetition before shortening the exchange. For unwanted waits only, put the [selected source intervals](../assets/framecut/README.md#editor-helpers-transitions-micro-fades-silence-plans-and-beats) in `job/pauses.json`. Run `python3 assets/framecut/framecut.py plan-cuts job/project.json --sequence main --asset camera --silences pauses.json --out plans/cuts.json --ops-out plans/pauses.json`. The defaults keep 6 frames after the last sound and 3 frames before the next word; a documentary wants looser pads (8 to 12 after), a fast TikTok style tighter ones (*rule of thumb*). Silences shorter than 6 frames stay: they are breathing, not dead air. Check the mic, the `skipped` reasons and what plays before and after each cut. A low level can hide a word. Keep the full exchange for comparison.
3. **Breaths and fillers.** Remove gasps, doubled breaths and fillers that break the meaning; keep a short breath before a new thought in a calm piece, since a film with every breath removed sounds machine-cut. A breath that is merely loud can be lowered 6 to 12 dB instead of cut (*rule of thumb*). Level-based silence detection treats a breath as silence, so listen to the joins. Recognisers usually leave "um" out of the text, so an empty filler list does not mean clean speech.
4. **Cover the cut.** At each jump, choose one: B-roll or a cutaway over the join, a punch-in (the next piece about 115 to 125% closer, *rule of thumb*), or an honest jump cut in a style that uses them. `plan-punch-in --deliverable reel --sheet punch.jpg --ops-out ops.json` finds each join where the same face stands on both sides at one size, brings the second piece closer and puts its eyes where the viewer is already looking; open the sheet, apply, and settle each `look`. Coming closer says "this matters": name the pieces with `--tight` where the line turns, a number lands or it gets personal, and let B-roll carry the rest. Every second piece closer, the default, is the look of a fast short, not of an interview. A 1080p source goes soft in a 1080p output much beyond 1.3.
5. **Audio at the join.** FrameCut fades a few milliseconds at every hard cut automatically. Where the background noise jumps, fill the gaps between dialogue clips with room tone; never run one continuous bed under the dialogue, since it doubles the noise already recorded under the voice.
6. **Split edits.** Try hearing the approaching scene while still in the previous one (J), or staying with a speaker's voice over the listener (L). A reaction acquires meaning from where you place it. Do not recast a smile from another answer as agreement.

### A question and a listener

Run `python3 assets/framecut/framecut.py plan-assembly job/project.json --spec job/exchange.json --out plans/exchange.json --ops-out plans/assembly.json` with the following structure in `job/exchange.json`. Replace the IDs, timings and crop from the actual frames.

```json
{
  "sequence": "main", "fps": 25,
  "clips": [{"id": "talk", "asset": "camera", "in": 0.20, "out": 10.72}],
  "cutaways": [
    {"id": "opening", "asset": "detail", "in": 0, "at": 0, "seconds": 0.68},
    {"id": "listener", "asset": "camera", "in": 1.76, "anchor": {"clip": "talk", "offset": 1.56},
     "seconds": 2.08, "crop": [0.52, 0.06, 0.455, 0.79], "fit": "cover"}
  ]
}
```

Here the question begins over a detail. We see both people, then the listener while the question continues. The listener is on the right of the same shot. At 1.56 s in the exchange, both views are at 1.76 s in the recording. That keeps the look synchronous and plays the dialogue once. Check whether the crop holds the expression at delivery size. Compare with the uninterrupted two-shot. Try returning wide for the date in the answer. If the shift distracts from the exchange, lose the opening detail or stay wide until the reply.

### Two cameras, or a separate sound recorder

1. `sync-recordings --to camera-a --assets camera-b,recorder --out sync.json`. No clap needed. "not found" means what it says: check that the files are of the same moment before trying anything else.
2. Cut the whole conversation on one camera first, by content, as above. Then split where the picture should change (`split_clip`) and run `plan-cameras --sync sync.json --show c4=camera-b --show c9=camera-b --sound recorder --ops-out ops.json`. The words stay; one recording is heard from the first line to the last. With one person on each camera, `--by-speaker` chooses the camera of whoever talks; add the reactions with `--show` afterwards.
3. Change camera for a reason: a new thought, the start of an answer, a reaction worth seeing, a cut in the words that needs covering. Show who speaks at the start of an answer and let a listener's face interrupt a long one. A change a few frames after the first word feels calmer than one exactly on it (*rule of thumb*). Never alternate by the clock.
4. Two cameras seldom match: run `check-colour --match` on neighbours, then `plan-reframe` for other shapes. Look at the lips once in the final render.

## Pacing and short-form retention

Find the shortest **complete** version of the event. Compare the last frame before a glance, the glance itself and the first frame after. Leaving before the response invites an inference. Holding on an unrelated smile can supply a false answer. A few extra frames can even suggest doubt, as in [Frame.io on editing performances](https://blog.frame.io/2022/11/21/editing-vs-performance-what-can-editors-learn-from-actors/).

- **A conversation or family memory.** First watch the wide shot. Try following the listener while fixing the sound. Go back to the speaker if the detail that counts is how they finish a word. Check whether the pause belongs to a search for words, a joke or an interruption. See [Evan Schiff on cutting a conversation](https://blog.frame.io/2021/05/19/art-of-the-cut-evan-schiff-nobody/) and [Sarah Polley on memories that differ](https://documentary.org/feature/tell-me-story-sarah-polley-tackles-truth).
- **An event or factual film.** Ask what is happening off camera when the sound changes. Compare entering on that sound with waiting to see its cause. For news, preserve context, original sound and actual responses. Never borrow a reaction or manufacture evidence. See [live event editing](https://www.videomaker.com/article/c3/15368-cinematic-is-in-editing-wedding-videos/), [AP standards](https://www.ap.org/about/news-values-and-principles/telling-the-story/) and [DAWG on accountability to participants](https://www.docaccountability.org/values).
- **A demonstration.** Stop just before the change of state. Can a first-time viewer see which control to use, what it affects and when to stop? Separate steps at those checks. Point out the relevant part without covering it. See [Brame on segmenting and signalling](https://academic.wlu.edu/wp-content/uploads/2020/04/Brame-2016-effective-videos.pdf).
- **A short promotion.** Test the promise and its proof in one uninterrupted action with sound off. Keep essential copy on a quiet part of the frame long enough to read. Give a longer version more evidence or a different opening. [Google’s video ad playbook](https://www.thinkwithgoogle.com/_qs/documents/15987/ABCDs_PDFPlaybook_April2022_Final.pdf#page=18) addresses a particular platform. Check the actual brief before choosing a direct response ending.

Rhythm is variation, not speed: alternate short and long shots and give a held shot after a fast run. When you need a starting length, these are orientation values, not targets; the material decides.

| Format | Typical shot or visual change (*rule of thumb*) |
| --- | --- |
| Feature drama | 3 to 8 s, longer for performance |
| Trailer, action | 0.5 to 2 s |
| Documentary interview | 5 to 15 s on the speaker, B-roll 2 to 5 s per shot |
| Corporate, explainer | 3 to 6 s |
| TV spot (15/30 s) | 1 to 3 s |
| Music video | on beats and bars, 0.5 to 4 s |
| Reels, TikTok, Shorts | a change every 1 to 5 s; the hook in the first 1 to 3 s |

In short form open on the strongest frame or line, never a logo or a greeting. Burn in large, high-contrast captions inside the safe zone, because many viewers start muted. Remove dead air but keep the breaths that give rhythm. For an ad family (15, 30, 60 s) cut the 15 first (*practitioner rule*): it finds the smallest complete version of the idea.

## Check the cut as an editor

A technically clean file can still be a weak cut, and that is the usual way an edit made by a model fails. In a 2026 comparison of 16 AI agents with human editors on 56 real jobs (Timeline-Bench, arXiv 2609.35143), editors preferred the human cut in 83.5% of pairs. The agents cut 0.72 times as often, held their longest still shot 1.5 times as long, and showed the same footage twice. Only 5.5% of what they corrected in their own check was about story, shot choice or pace, against 66% of the notes people gave. So check the cut itself, early and with numbers:

1. **Build a rough whole first.** Get the entire film standing, with rough lengths and the real sound, before polishing anything. A first complete version late in the job leaves no room to change the idea.
2. Run `python3 framecut.py check-edit job/project.json --sequence main --intent tutorial --out checks/edit.json --sheet checks/joins.jpg` with the film's intent. Inspect the time in `review_point`. Compare the proposed change against what you would lose. The command can measure a change in where movement is concentrated. It cannot say which hand matters.

3. **Read the joins sheet.** The ring marks where something moves before and after the cut. The eye arrives where it last looked, so a new shot works best when its subject or first movement is near that place, or when it moves at once; a far jump wants a longer first hold. A cut on a movement that continues in the next shot is the least visible one.
4. Watch once muted and check sound separately. Read the opening against the actual promise. If you cannot hear it, identify the listening decision for a person.
5. Try removing the shot you are least sure of. If nothing is missed, leave it out. Look through the unused shots once for a better way to end. In the answer name the moment that decided it.

## Reading the footage

1. **Overview first.** Run `analyze --asset all --out analysis/all`. Check `partial`, omitted shots and `picture_errors` before choosing a take. Open the overview and the individual sheets. A single damaged picture on an old tape can spoil every predicted picture until the next keyframe. Step through both ends of the reported source interval. For `analysis_end`, extend the analysis before cutting back. For `unlocated`, inspect the whole range. If the voice survives, keep it continuous and cover the damaged stretch with a relevant detail. Check the return to the face. Some decoders conceal damage silently.
2. **Read the sheets as pictures.** Each picture carries its shot number and source time, so a note like "shot 7, 0:41.2, she looks up" can go straight into an edit. A long or busy shot gets several pictures.
3. **Use the cards to sort, not to choose.** High `shake`, low `sharpness` or a very dark shot is a reason to look, not to reject: a shaky shot may hold the only true reaction. `motion` and `pan` help match movement across a cut.
4. **Write the source log.** One line a shot: subject, size (wide, medium, close), action, direction of look or movement, light, sound, usable in and out, and a mark for the best takes. Say "measured" for numbers from the tool and "seen" for your own reading; never state what a sheet cannot show (a word said, a breath, the timing of a gesture) without checking frames or sound. With more than about 20 shots, or a project someone will come back to, keep it with `log-shots`; then a later wish ("someone laughing", "the red car") is answered by `find-shots` instead of reading every sheet again ([finding a shot again](../assets/framecut/README.md#finding-a-shot-again)).
5. **Go closer where a decision depends on it:** `preview-frame` or a few FFmpeg stills around the moment, the transcript for speech, and the sound itself for pauses.

`changes` lists every cut, dissolve and fade; `effect` marks a burst of very short pictures (a glitch or a flash montage) and `flashes` single bright frames, which are not cuts. A cut between two nearly identical pictures (a jump cut in a talking head) can be missed: check the transcript's joins.

## Cutting to music

- Run `beats` on the music asset. For a performance, first find what develops inside a sustained shot. [Byrne and Demme](https://time.com/2980989/stop-making-sense-anniversary-david-byrne-jonathan-demme/) describe a concert with its own progression. [UW Cinematheque](https://cinema.wisc.edu/2017/09/21/must-be-place-jonathan-demmes-stop-making-sense/) discusses the effect of holding a performance and delaying the audience reveal.

- `beats` writes a map of the song: `beats`, `bars`, `sections` (letters for parts that sound alike, their energy and whether they enter as a lift or a drop-out), and `tempo`: `steady`, `steps` (it changes at given times) or `varying` (played live). Plan the film on the sections, the scene changes on their first bars, and the cuts on bars and beats inside them.
- Build the cut from the map, not from seconds worked out from it: in the `plan-assembly` list give the song once under `music` and end each shot with `bars`, `beats` or `until`; `hit` puts a movement on a beat. Then run `check-music`: it says where every cut fell and names slips, parts that begin inside a shot, and a rhythm that never varies.
- Trust it as far as it trusts itself. `pulse` weak, a `low_confidence` warning or an `uncertain` downbeat means listen first. A warning that the hits "also carry a count of" another tempo, and half or double tempo, are choices for the ear: pass `--bpm`, `--beats-per-bar` or `--downbeat-at` (seconds of any beat one) and run it again. A letter is not a chorus: the lyrics or a person say which part is.
- `carried` marks stretches where the beat is only counted on (a breakdown): cut there to the phrase or the voice, not to a beat nobody hears.
- For a music video or any cut longer than a minute, build on `bpm_precise` and the steady `grid`, not the two-decimal `bpm` (that rounding alone drifts about 0.3 s over four minutes). When the artist or the project file gives the tempo, pass `--bpm`. Write `--click` (louder on the bar lines) and have a person listen to the song with it before the first cut. A song without a `grid` changes tempo: cut to its listed `beats`, never to one BPM. `--accents` marks the kick hits (`strong`): land flashes and hard cuts on those, not on every beat.
- **Edit music to length** by removing whole bars or phrases at matching musical points and crossfading over a beat; check that no downbeat doubles at the joint. Avoid stretching music audibly.
- **Fit the song to the film:** an editor does not fade a song out; they take out whole bars so that its own opening and its own ending both stay. `fit-music` plans it, shorter or longer, and grades every join. Play the `--joins-out` file; at `likely heard`, move the film's end to one of the lengths it names, hide the join under a strong sound or a change of scene, or back-time instead.
- **Hit the ending:** back-time the track (start it earlier) so its real ending lands on the last frame or the logo, instead of fading out a song mid-phrase. `backtime-music` plans it: it finds the track's audible end, cuts the head instead of the tail, moves the entry to a bar line (or a beat when the bars are unknown) when you pass the `beats` file, ramps the entry and never fades the ending. Pass `--land-at` with the final hit's time to land the hit on the logo and let the tail ring on. Listen to the entry, which now starts mid-song.
- Vary cut density with the energy of the section: every beat only at peaks or a drop, every bar in calm passages (*practitioner rule*). Cutting on every beat from start to finish reads mechanical.
- At a change of section, preview two options. Open a new view on the downbeat, then try staying through it and revealing that view on the answer. Keep whichever brings out the performance. A moving camera or the arrival of another player can supply the accent.

- Sound can lead picture: start a musical change a few frames before the visual change, or land a hit exactly on the cut.

## Transitions

The hard cut is the default. Every other transition means something; use it for that meaning, and pair a stylised transition with a sound (whoosh, hit) on a beat.

| Transition | Meaning, when | Length (*rule of thumb*) | FrameCut |
| --- | --- | --- | --- |
| Hard cut | Continuous time or a deliberate jump | 0 | no `transition` |
| Short dissolve, a "soft cut" | Softens a jump inside one scene | 4 to 15 frames | `transition` 4 to 15, `dissolve` |
| Dissolve | Time passing, a thematic link, montage softness | 1 to 2 s; longer means more time passed | `dissolve` |
| Dip to black | End of a chapter, a big time jump, an emotional pause | 0.5 to 1.5 s in total | `dip_black` |
| Dip to white | Memory, flash, a bright reveal | 6 to 20 frames | `dip_white` |
| Wipe | Stylised or retro chapter change | 8 to 20 frames | `wipe_left|right|up|down` |
| Slide, push | Energetic change of place or topic, list steps | 8 to 20 frames | `slide_left|right|up|down` |
| Whip pan | Energy, a change of place matched to camera motion | 6 to 12 frames | `whip_left|right|up|down`, the way the picture travels, with real motion blur; add a whoosh that peaks in the middle |
| Zoom through | A step deeper into the subject (in) or back out to the whole (out), on a beat | 8 to 14 frames | `zoom_in`, `zoom_out`; both shots need their subject near the centre |
| Spin, glitch, light leak | Trend, music and social formats, motivated by a beat or a sound | 6 to 15 frames | FrameMotion builds it as a clip; FrameCut places it |
| Match cut | Ideas linked by shape or movement | 0 | a hard cut planned on the storyboard |

One film uses one or two kinds beside the hard cut; a whip works when the outgoing shot already moves that way or the next one is a different place, and three in a row turn into a template. Too many dissolves and decorative transitions are the clearest sign of an amateur edit. A transition needs handles on both clips; FrameCut refuses one without them.

## Sound for editors

Order of work: dialogue edit, dialogue processing (high-pass around 80 to 100 Hz, noise reduction, EQ, compression, de-essing), room tone, music, effects, mix, loudness check.

- **Compare the voice before mixing.** `python3 framecut.py clean-voice project.json --asset camera --voice media/camera-voice.wav --sample checks/voice.wav --out voice.json --ops-out ops.json` gives the listener the same words at matched loudness. Check quiet replies, breaths, sharp s sounds and the space between lines before applying to all cuts. Turn down `--strength` on a street and `--level` if the whisper was deliberate. Leave performances and meaningful room sound intact.
- **Singing under an old interview.** Check the channels separately first. With identical dialogue on both sides and music louder on one side, try `--channel center`. Any voice away from the centre can disappear. With the exact song alone, ingest it and add [`--backing song --backing-at 0 --strength 0 --keep-tone`](../assets/framecut/README.md#a-clean-voice), adjusting the start if needed. Everything on the matching recording can be removed, so check that it contains no dialogue. If neither works, keep the original available, try the clearer side or subtitle the difficult passage. A singer can survive ordinary noise reduction.

- **Dialogue is the anchor.** Set it first; fit music and effects around it. Music under speech sits about 15 to 20 dB below the voice; 20 dB is the accessibility-safe gap. In FrameCut set the music event's `gain_db` for the music alone, then `duck_db` about -10 to -15 dB under speech (the engine default of -6 dB is gentle; *rule of thumb*), and listen.
- **Edits need micro-fades and continuous ambience.** FrameCut adds the fades; add room tone where the background jumps.
- **Sound written for this cut.** After picture lock run `sound-cues --sequence main --out checks/sound-cues.json`: every cut, transition, freeze, title, overlay and fast move with its second, where someone speaks, where nobody does, and the few strongest moments. Then decide:
  1. **Places first.** Give each place its own quiet bed (room, street, wind, rain) that runs under all its shots and changes with the place, not with every cut. Generated and silent clips need this most.
  2. **Pick the effects.** Three to six moments the eye follows get one; a whoosh on every cut is the sound of a template. An effect answers what is seen: its material, weight and distance.
  3. **Music to the strongest moments, melody in the gaps.** Put the tune where nobody speaks, only pads, bass or a soft pulse under the words, and leave one real silence before the moment that matters.
  4. With FrameMotion installed, write both in code to these seconds ([own music and effects](companion-plugins.md#music-and-effects-written-for-the-cut)); attach them as two files on the `music` and `sfx` buses, so each can still be turned down.
  5. Listen to the whole mix once on a phone speaker level and once with the picture off: can you still tell what happens?
- **Loudness by destination:**

| Destination | Integrated | True peak |
| --- | --- | --- |
| Social and streaming (YouTube, Spotify normalisation; no official TikTok or Instagram target) | about -14 LUFS | -1 dBTP |
| Podcast | about -16 LUFS | -1 dBTP |
| EBU R128 broadcast | -23 LUFS | -1 dBTP |
| ATSC A/85 (US TV) | -24 LKFS | -2 dBTP |
| Netflix | -27 LKFS, measured on dialogue | -2 dBTP |

Set the deliverable's `lufs`; `verify` measures the result within 1.5 LU and refuses true peaks above -0.5 dBTP. For a platform asking for -1 or -2 dBTP, read the measured `input_tp` in the receipt.

## Colour for editors

Correct before you grade, with scopes rather than a laptop display:

1. Know the source (log, RAW or Rec.709) and convert it once. A LUT made for log footage on Rec.709 material breaks the image; never convert twice.
2. Exposure: blacks just above the floor, highlights below clipping.
3. White balance: neutral greys line up across the RGB parade.
4. Contrast: set black and white points, then shape the mids.
5. Skin: near the vectorscope skin-tone line, judged by eye across different skin tones.
6. Match neighbouring shots before any look.
7. One subtle look over everything, after the correction: a creative LUT is built for balanced Rec.709, so apply it after exposure and balance, often at reduced strength (*rule of thumb*: 50 to 70%); avoid oversaturation, crushed blacks without intent and orange-and-teal on everything.

How to do it in FrameCut, after picture lock:

1. `check-colour --sequence main --sheet colour.jpg` measures every shot as delivered and draws them in order. It names **near misses**: joins whose two sides almost match, which read as a mistake inside one scene. Clear changes (night beside day) are only counted.
2. Choose the best shot of a scene as the hero and match the others of **that scene** to it: `--match c16 --shots c17,c18,c19 --ops-out ops.json --sheet matched.jpg`. Look at the sheet, correct what your eye rejects (a sunset, a coloured lamp and a brand colour are not a cast), then `apply`. It corrects exposure, balance and saturation within safe limits and leaves another place or time of day alone.
3. Shape by hand with the `grade` effect: `exposure` in stops, `temperature`, `tint`, `contrast`, `shadows`, `highlights`, `fade` (lifted blacks), `split` (cooler shadows, warmer lights) and `saturation`. Skin first; 5 to 20 of 100 is usually a lot.
4. One look over the whole film: the same `grade` as the last colour effect of **every** clip, then the same `grain` (8 to 20) last on every clip. Grain is new in every frame and ties camera, stock and generated shots together; different amounts per shot make it jump at the cuts. Designed pieces from FrameMotion and overlays get the same look, or they float above the film.
5. Compare before and after on the same frames, small, beside each other. If you cannot say what became better, take it off.

Log and HDR footage is converted by `camera-colour`, also with the user's .cube file. There are no colour wheels, qualifiers, windows or scopes: for a grade by region, say so and offer the colour pass in Resolve or Premiere through `export`.

## Delivery and QC

- **Specifications.** Social vertical: 1080×1920, H.264, AAC, the rate of the recording or 30 for graphics ([how it is chosen](frame-rate.md)); about 10 Mbps is a safe middle. YouTube recommends about 8 Mbps at 1080p (12 at high frame rate). Masters: ProRes 422 HQ (about 220 Mbps at 1080p29.97); ProRes 4444 when alpha is needed. `render --mode master` writes the ProRes 422 HQ file, a copy without words and the sound in three parts next to the usual MP4: offer it when the film goes to a broadcaster, a colourist, a translator or an archive. Never mix 25 and 29.97 fps without a conversion.
- **Vertical safe zones** (1080×1920, approximate, they differ by source): Reels keep about 210 to 250 px clear at the top and 280 to 310 px at the bottom; TikTok about 130 px top and 480 px bottom, plus about 100 to 150 px on the right for both. Key content between about y 220 and y 1440.
- **Captions:** SRT or WebVTT sidecars; about 42 characters per line, two lines, at most 20 characters per second for adults in English and 17 in Polish (Netflix; Caption Studio's readability defaults own the rules).
- **QC the exported file, not the timeline.** Watch it through and check: flash frames (a clip of one or two frames left by an edit), black or frozen frames, audio pops, dropouts and drift, loudness and true peak, spelling of every super and name, safe zones, exact duration (ads to the frame), frame rate, resolution and audio channels, the first and last frames.

## Beginner habits and pro habits

| Beginner | Pro |
| --- | --- |
| Cuts for variety | Cuts for a reason |
| Reuses one opening for every length | Starts where this viewer needs to enter |
| Every shot the same length | Varies rhythm, holds the key moment |
| Decorative transitions everywhere | Hard cuts, motivated transitions |
| Music as loud as the voice | Dialogue first, music 15 to 20 dB under |
| Clicks at audio edits | Micro-fades and room tone |
| Ignores loudness | Meters to the platform target |
| A LUT on everything | Converts once, corrects, then a subtle look |
| One export for every platform | Per-platform framing, safe zones and specifications |
| Leaves every "um" or removes every breath | Removes distracting fillers, keeps natural breaths |
| Captions under the platform interface | Captions in the safe zone, readable size, two lines at most |
| Polishes before the structure works | Assembly, rough cut, fine cut, lock, then finishing |
| Watches only the timeline | QCs the exported file |

## Another shape of the same film

A second deliverable (9:16 beside 16:9) shares the edit; only the framing differs. `plan-reframe --deliverable vertical --sheet crops.jpg --ops-out ops.json` proposes a crop for every shot that has no framing yet. Where it sees a face, the crop is built around it: head whole, a little more room on the side a turned head looks to, two people together when they fit, and a travelling crop when the person walks across. Elsewhere it follows detail, colour that stands out and movement.

1. Look at every row of the sheet. Faces are found, meaning is not: it does not know which of two people is speaking, and in a shot without a face a bright vehicle beats the person seen from behind. Put right what it got wrong with `--fix c16=0.7`, or `--fix c16=0.2:0.7` for a crop that travels.
2. Rows marked LOOK carry their reason in the result: two people who do not fit, a person who wanders out of a resting crop (split the shot there and run it again), a face too large or too small, or interest everywhere. A wide shot that lives from its width does not survive 9:16: pick a closer shot of the same moment, keep it whole with `contain` over a designed background, or give it more time.
3. Leave room where a person looks or a thing moves. Keep faces in the upper middle, away from the interface and the captions.
4. Apply the operations, then judge the joins of this version on the storyboard: eye-trace changes with the crop, so a cut that worked wide may now jump.

## An effect in one place

What an editor calls a window or a tracked mask: `plan-mask` puts one effect in an ellipse or a box that goes with a face or a marked thing.

- **Somebody who must not be recognised, a number plate, a screen, an address:** `--effect blur` or `pixelate`. The strength comes from the size of the thing. `--on faces` finds the people; everything else you mark with `--on x,y,width,height` on a frame you looked at.
- **Lead the eye:** `--effect grade --param exposure=-0.7 --outside` darkens what is around the speaker. Under one stop it reads as light; more reads as an effect. The reverse, `--param exposure=0.4` on a face, lifts a face that is too dark.
- For a second subject use `--add`. For a correction read the clip's `mask_targets` with `timeline-read`. A small retry keeps the old edge. Use [the target ID and revision](../assets/framecut/README.md#adding-and-correcting-masks) to retry one or deliberately replace its coverage. If the target is unclear, compare both protected frames with the user before applying. Never choose by proximity or the largest face.
- A mask belongs to one occurrence. On `mask_reuse`, check every other use of the same source frames. Resolve any exposure before recording `mask_reuse_checked: true` in the full review.
- **Hiding is a promise, so check it.** Read `lost` and resolve every `mask_gap` by splitting and marking or tracking again. Watch every protected frame of the encoded film in every format, including reappearance after occlusion, both sides of transitions and picture-in-picture. Repeat after changes to masks, crop, speed or format. A single clear frame, a voice, badge, tattoo, reflection or caption can give the person away. Hold delivery for any gap or doubt. Record what you actually checked. Keep originals, previews, project files and editable exports private. Interchange can drop the masks.

## What FrameCut cannot do here

Say so plainly and offer the route that exists, instead of approximating silently:

- **Cutting a person or thing out along its outline** (Magic Mask, rotoscoping): not available. An ellipse or a box that follows a face or a marked thing is ([an effect in one place](#an-effect-in-one-place)). With one person per synced camera, `plan-cameras --by-speaker` uses lip movement to suggest a camera for each existing clip. First split the clips where the angle should change. Unclear shots stay as they are. Choose reactions with `--show`. [Another shape](#another-shape-of-the-same-film) covers crops, including a crop that travels once with its subject.
- **Optical-flow slow motion** (Speed Warp, Optical Flow): with Toolbox's `rife-interpolate`, per shot in the fine cut ([smoothing and slow motion](companion-plugins.md#smoothing-and-slow-motion)); without it speed changes repeat or skip frames. Pitch: constant speed keeps the voice's pitch; a speed curve shifts pitch with speed, so lay the voice as an independent event when it must stay natural.
- **Colour wheels, qualifiers (one colour picked out) and scopes:** not available. A grade inside or outside a shape, log and .cube files, grading and shot matching are ([colour](#colour-for-editors)).
- **Taking the echo of a room out of a voice:** not available. Noise, boom, sharp s and uneven lines are `clean-voice`.
- **Certain bars and song parts:** `beats` finds bars of 3 or 4 and parts that sound alike, with its doubt stated; odd metres, rubato and the names of the parts (verse, chorus) come from a person or the lyrics.
- **Adjustment layers and nesting:** per-clip effects, or render a section and ingest it.

## Sources

Paraphrased; checked 2026-11-07. Several books and manuals were read through secondary summaries, noted where that is the case.

1. Walter Murch, *In the Blink of an Eye* (rule of six), via UT Austin RTF wiki, No Film School and Musicbed summaries.
2. Edward Dmytryk, *On Film Editing*, via ProVideo Coalition "Seven rules" and SDSU "When to cut".
3. Karel Reisz and Gavin Millar, *The Technique of Film Editing* (Routledge; Lantern Media History archive).
4. Netflix Sound Mix Specifications and Best Practices v1.5; Netflix Timed Text Style Guides (General Requirements, English (USA), Polish: 42 characters per line, 17 characters per second for adults).
5. EBU R128; ATSC A/85 via TC Electronic; ITU-R BS.2434 (regional loudness and true peak).
6. YouTube Help, recommended upload encoding settings.
7. Apple ProRes white paper (data rates).
8. Adobe Premiere Pro help: J and L cuts, Auto Reframe, Auto Ducking, Morph Cut, skin tones in Lumetri.
9. Frame.io Insider and Workflow Guide (editing stages, Resolve AI tools, Resolve node templates); MixingLight (serial, parallel and layer nodes); Gamut (Resolve colour pipeline); Cullen Kelly on LUTs in a managed pipeline.
10. Videomaker and PremiumBeat (Resolve trim modes, dynamic trim, Scene Cut Detection, timing music, whip pans); Apple Final Cut Pro guide (edit to the beat).
11. FlowingData on James Cutting's shot-length research; Cutting et al. (PMC3485803).
12. WCAG 1.4.7 (background audio 20 dB below speech).
13. auto-editor (default margin around speech); RedShark News (text-based editing, fillers, Remix).
14. FFmpeg wiki `xfade`; GDELT on FFmpeg scene detection.
15. Social specification and safe-zone guides (Poster.ly, Adaptly, True Anthem; vendor figures, approximate).
16. CapCut and Adam Connell on hooks, pattern interrupts and retention (practitioner advice, unverified figures).
