# Changelog

## 0.29.1 (2026-12-27)

Trigger: the second half of the owner's 2026-12-27 request, found by cutting the same real and generated films again with 0.29.0.

**Music**

- `fit-music` keeps the last hit of a song, replaces only its own earlier pieces and leaves other sounds alone; both music planners name the tracks that really overlap and give a ready dry run.
- The song's ending is found on the track that will play, also in a file with several tracks. `check-music` counts beats through a change of tempo and follows a performance whose sound stays with the picture.
- A sound placed between two camera frames starts on time instead of up to a frame early.

**Words and pictures**

- A word without a time stays in the quote and is marked, so a missing "not" cannot turn a sentence around unnoticed.
- `check-heard` and `check-speech` name the cut that clipped or changed a line. `check-edit` points at a listener shown under the wrong words, and measures silence on the sound that will be heard.
- A caption that would flash too briefly joins its neighbour when both still fit; an explicit `max_words` stays a strict limit.
- Damaged MPEG-4 AVI recordings decode the same way every time, with fewer broken faces.

**Speed, same result**

- Measured on this engine's own test material, processor time: a repeated speech check of a 20-minute recording 2.45 to 0.26 s, text beside 800 cuts 4.6 to 0.3 s, 64 short sounds 3.8 to 0.6 s, a retimed two-minute stereo clip 6.8 to 0.9 s, joins to listen to 9.9 to 2.9 s. The face check of 80 shots needs about a third of the memory.

**Not tested:** people have not listened to the music joins or judged the edits; Windows, and an editing program opening the timeline.

## 0.29.0 (2026-12-27)

Trigger: the owner's request to deepen FrameCut, speed up its engine and make its edits less alike. An audit ran real and damaged recordings, long interviews and seven kinds of film through 0.28.0 and fixed what failed.

**The edit**

- `check-edit --intent interview|event|tutorial|family|ad|documentary|music` points at one passage worth trying another way, instead of one deadline for every film. `SKILL.md` gives a first assembly to try for each kind.
- `cutaways` in an assembly list put a picture over unbroken speech, and every check, board and comparison now sees what the viewer sees.
- Edit ideas keep their method and gain one worked set: three different films from the same recordings, with lists that run as written. Offered directions can be stored in the project passport, so they do not come back.
- `compare-edits` counts loops, retimed shots and swapped passages for what they are.

**Sound and words**

- `clean-voice --backing` takes a known song out from under an old interview, `--channel center` does it for some stereo recordings, and voices of different loudness are evened out inside one line. Both report how well the match held and refuse a poor one.
- Two takes that say different things (another date, an added "not") are marked for a decision instead of being ranked. Words the recogniser could not time are shown, and pauses are not cut across them.
- Music is mapped and checked on the track the editor selected, also in a file with several microphones, a delayed start or a cleaned voice. `check-music` follows a song that `fit-music` cut into pieces or sped up, and a map that covers only part of a long recording says so.
- `fit-music` looks for a gap in the timed lyrics on both sides of a join and warns when the join still crosses a word. Comparing the joins took about a third of the processor time and a seventh of the memory in one 1,801-beat trial.
- A short reply next to a pause keeps its own side of the pause: on six generated recordings 7 of 26 sentence starts were more than 0.5 s off before, none after.
- `check-heard` compares the film with its render receipt first, and `check_wording` marks a similar but different word for a listen.
- A cleaned voice is used for the transcript, alignment and checks. A sound on the last frame is no longer lost.
- Short captions stay long enough to read when there is room; a title starts and ends on its own frame.

**Damaged and awkward recordings**

- Broken pictures in old AVI files are found at intake and flagged again if they reach the edit. Coarse timestamps no longer shift shots by a frame.

**Speed, same result**

- Measured on this engine's own test material: `ingest --batch` for 24 sources 7.6 to 1.4 s of processor time, a repeated `storyboard --reuse` 9.1 to 1.5 s, `check-heard` 47.6 to 26.7 s and 18.1 to 0.9 s when nothing changed, planning a 320-shot music edit 2.0 to 0.1 s. A final render itself is not much faster.
- Storyboards of more than 512 pictures are written in parts instead of refused.

**Not tested:** people have not judged the edit advice or listened to the cleaned voices; macOS, Windows, and an editing program opening the timeline.

## 0.28.0 (2026-12-25)

Trigger: a fresh-install test. One short talking clip took 18 minutes in FrameCut and 4 minutes without it, its captions came out small and in a fallback font, and a client copy got burned-in subtitles where a separate file was wanted.

- A single edit or one short talk takes a short route: at most one question, one render, and the finished file is what the user looks at instead of a storyboard. The checks of the file stay.
- Captions and titles of a new film use the bundled Inter Bold with Polish letters, on every machine, without installing a font. A project made earlier, or with a named font, keeps its look.
- Small lower text on a phone film is reported (`text_small_for_phone`) with the size that reads on a phone.
- Subtitles for someone else's copy go out twice: the clean film with an SRT, and a film with them burned in.
- Secret numbers, codes and faces get a solid cover instead of a blur.
- FrameCut starts for small everyday edits too: cutting the start, hiding something on screen, choosing the voice track, adding subtitles. On a working copy the new skill description was loaded for 4 of 4 such requests (one run each, Claude Sonnet, Claude Code on Linux), against 0 of 4 before.
- One repeat of the same talking-clip request with this version: 13 minutes of work instead of 18, one finished file, captions in Inter and readable at phone size. One run each, Claude Sonnet on Linux; sound not heard by a person.

## 0.27.0 (2026-12-25)

Trigger: the owner's request to put the frame-rate research into the plugins.

- FrameCut chooses the frame rate of a new film itself: the recording seen longest decides, twice its rate under fast graphics or for Instagram, 30 for quiet graphics and 60 for fast ones. `plan-assembly` without `fps` returns the choice with its reason in one sentence and the other options; a named rate always wins, and a sequence that exists keeps its own.
- `frame_rate.py` answers the same question for any recordings before the edit exists.
- A recording that does not fall evenly on the film is named, with the rate that would be even.
- Limits written in frames (early cuts on the beat, steady drift, pads around removed silence, blinks) last the same time at 48, 50 and 60 frames a second. Films at 30 and slower are judged and cut exactly as before.
- New reference: how the rate is chosen and what the services publish, read at the source on 2026-12-25.

## 0.26.5 (2026-12-25)

Trigger: items C1 and C2 of the plugin audit.

- Captions come from the recording that carries the speech, and a chosen audio stream of a file is used with its own timing.
- Caption checks warn about lines too fast for the language, a changed number or a dropped "nie"; they do not block the render.

## 0.26.4 (2026-12-25)

Trigger: item A10 of the plugin audit.

- Taste memory deletes only the pictures it saved itself, and no longer exports or imports picture paths.

## 0.26.3 (2026-12-25)

Trigger: hostile post-release review of 0.26.2.

- Hiding a second face or plate no longer replaces the first mask: a new area is added, and replacing one needs its id.
- Automatic face hiding checks every shown frame; a clip with a gap is covered in previews and cannot be rendered as final.
- The project passport keeps locked copy lines when the whole list is replaced (now identical to Creative Studio).
- The final check fails when picture and sound do not start together.
- Only a render job writes a render receipt, and comparing edits reads the same music events as the mixer.

## 0.26.2 (2026-12-25)

Trigger: the owner's full review of the plugins (Codex GPT-6.3 Astra analysis, reviewed patch by patch).

- Beats and bars halfway between frames now line up with cuts made to the music.
- Short graphics appear on their intended first frame and disappear on time.
- The export check catches a late picture even when the frame count and average rate look right.
- Changing caption settings lists every affected output format.
- Comparing edits checks unmuted music tracks and no longer counts shared dialogue or effects as music.
- Music rises again in timed pauses when dialogue comes from a separate recorder.
- Each use of a quote is checked for missing words, even if the full quote appears elsewhere.
- Review pictures cover the whole edit, including the last frame.
- Spoken words are found in parts of a shot left out of its notes.
- Camera planning warns when a recording is expected to slip more than one frame out of sync.
- More of the previous render is reused after changes to crops, audio fades or unused caption fonts.
- An empty set of authoring details is refused when a motion graphic is attached.
- The editing guide explains automatic HDR conversion, moving a cut and choosing camera angles by speaker.
- Evidence: 572 tests in 49 files passed on the series. `NOT_RUN`: human viewing and listening, installed clients.
- Left open: a second blur on the same clip still replaces the first; check every hidden area in the delivery.

## 0.26.1 (2026-12-24)

Trigger: the comparison with a professional editor's workshop asked about 10-bit work. Measured: a smooth sky from a 10-bit camera was up to half a level off after the step to 8 bits, which draws faint bands.

- **10-bit footage keeps its smooth tones.** The step to 8 bits is spread over a fine, still pattern below one level, so a small area keeps the tone in between. 8-bit footage is untouched.
- Evidence: a clean 10-bit gradient with more contrast, encoded twice as in a render, was 0.46 of a level off before and 0.24 after; with camera grain 0.42 and 0.32. Decoding a 1080p frame takes 35 ms instead of 18. The picture is still worked on in 8 bits per channel; a grade from the camera's own 10 bits belongs in Resolve (`export`). `NOT_RUN`: a file straight from a 10-bit camera.

## 0.26.0 (2026-12-24)

Trigger: the comparison with a professional editor's workshop asked for very long films and for finding a shot by its description. Measured on 0.25.0: a film with 600 cuts stopped at the sound mix ("Argument list too long"), its joins took 5.4 GB of memory at 320x180, and every command needed minutes for the captions of an hour of speech.

- **Long shots are made in sections** of 1500 frames, side by side. A stopped render keeps the finished ones. The pictures are the same, frame for frame.
- **Joins, sounds and overlays are taken in groups** of at most 32. Stretches with only hard cuts are copied instead of encoded again.
- **A sound deep inside a recording is read from just before the cut**, not from the start of the file each time (MP4, MOV, M4A, WAV).
- **Captions of a long talk are placed at once**: only words near each clip are looked at. The result is identical.
- The cache budget follows the size of the film unless `--max-disk-mb` is given; the fixed 2 GB stopped a long render after its pictures had been made. A step may take up to 12 hours; a hung one is still stopped after 300 s.
- `analyze` says plainly when it looked at only a part of a recording, and lists picture times without decoding the file again.
- **A sharp hit no longer fails a finished film.** At 192k the AAC encoder can lift one hit by 3 dB, over the ceiling; the sound is tried first and gets 320k when that happens. Found by the 66-minute trial film, which the last check refused after all its work.
- **`log-shots` and `find-shots`**: the agent describes each shot once from the contact sheets; after that a shot is found by what is seen or said in it, in any language and word ending, with `--unused` for shots the film does not have yet and a sheet to look at. No image recognition, nothing sent anywhere.
- Evidence: a film of 66 min 18 s (854x480, one uncut shot of 20 minutes, then 600 cuts, 24 dissolves, 40 overlays, captions for 10,000 words) came out whole in 65 minutes on four cores without a graphics card: all 119,332 frames, sound to the end, -14.3 LUFS, peak -1.0 dB. 600 cuts at 320x180 are joined in 1.7 s and 65 MB (before: 15.5 s and 5.4 GB). 15 shots described and found again by Polish questions. `NOT_RUN`: an hour in 1080p or 4K, a client's film, a Mac.

## 0.25.0 (2026-12-24)

Trigger: the comparison with a professional editor's workshop: every effect covered the whole picture, so a face or a number plate could not be hidden.

- **`plan-mask` puts an effect in one place and lets it follow**: all faces, the largest face, or a thing you mark once. Blur and pixelate choose their strength from its size; `--outside` works on the surroundings.
- **It says when it did not see the thing** (a hand in front of it, a turned head) and draws a sheet with those frames. A clip that shows frames the mask does not know is refused instead of rendered.
- Effects accept a `mask`; `blur` goes to 200 and `pixelate` to 256 so a large face can be hidden.
- The list of what FrameCut cannot do is up to date again: log footage, steadying and voice cleaning have been possible since 0.19.0 to 0.21.0.
- Evidence: two faces in a 6 s NASA clip rendered and looked at; a badge on a shirt followed for 12 s, found again after a hand had covered it. `NOT_RUN`: a crowd, a moving car on a street, a client's film.

## 0.24.0 (2026-12-24)

Trigger: the comparison with a professional editor's workshop: a song longer than the film could only lose its opening, and a shorter one could not be made longer.

- **`fit-music` makes a song as long as the film** and keeps its real opening and ending: whole bars are left out or repeated where the song resembles itself, and the last bit is taken up by at most 2 percent of speed.
- **Every join is graded** (`clean`, `listen`, `likely heard`) and can be written to a short file to listen to. When the song does not repeat well enough, the nearest lengths that work are named.
- No join inside a sung word when the song has a transcript; a song without a steady beat is refused with the other way to do it.
- Evidence: a 69 s piece at 140 BPM fitted to 34.5, 58.7 and 96.7 s ends on time and its beat stays even through the joins in the mixed sound (measured). `NOT_RUN`: a person listening to the joins, a commercial song with vocals.

## 0.23.0 (2026-12-24)

Trigger: the comparison with a professional editor's workshop: a timeline changed in Resolve or Premiere could not come back, and FrameCut offered again what a user had already turned down.

- **`read-edit` takes the editor's timeline back** (`.xml` or `.otio`): trims, new order, removed, split and added shots, dissolves, fades, speed, framing, levels and sound that runs under the next picture. It becomes a new sequence beside the old one; looks, steadying, captions and ducking stay.
- **The changes come as a list in words**, with the editor's own markers as remarks, the media that is missing and everything that could not be taken over.
- **Taste memory**: Creative Studio's `taste.py`, byte for byte, reads before the first direction what this user chose, rejected and already made. Nothing is kept before they agree; one file on their computer, no network.
- Evidence: a real 21-clip interview and a film with every kind of clip come back unchanged from both formats; 270 random changes of cut, speed, framing and level came back at the same frames and framing. `NOT_RUN`: a file saved by Resolve or Premiere itself.

## 0.22.0 (2026-12-24)

Trigger: the comparison with a professional editor's workshop: one dissolve or change of speed stopped the whole export, and sound never left FrameCut.

- **`export` hands over the whole timeline.** `timeline.xml` opens in Premiere Pro and DaVinci Resolve with cuts, dissolves, speed and ramps, framing and its moves, picture in picture, every sound on its track with fades and the music stepping back under speech, and notes and titles as markers.
- **`timeline.otio` is written without any library**, now with dissolves, speed, sound tracks and markers. It replaces `picture.otio`.
- Held frames go along as stills, camera conversions as .cube files, captions as SRT, and the cleaned voice instead of the noisy one.
- `--deliverable` picks the format to lay out, `--media-root` names the footage folder on the editor's computer, and the report lists what has to be rebuilt.
- Evidence: a point in the picture lands where FrameCut's own frame shows it, within about a pixel, also zoomed, panned and turned; OpenTimelineIO 0.18.1 and its Final Cut Pro adapter read a real 21-clip interview with the same positions from both files. `NOT_RUN`: import into Resolve or Premiere.

## 0.21.0 (2026-12-24)

Trigger: the comparison with a professional editor's workshop named stabilisation as missing, and FFmpeg's own tool for it is absent from common builds (Homebrew).

- **New command `plan-steady`**: measures how the camera trembled in every filmed clip and holds the shaky ones calmer. `calm` keeps pans, `still` holds an interview as on a tripod. The picture comes only as much closer as its edges need, the recording stays as it is, and splits and trims keep the result.
- It follows the room and not the person: the sides and the top of the picture decide. A real interview showed why: a checked shirt had more to follow than the wall behind it.
- Works with any FFmpeg, needs only numpy, and sends nothing anywhere.
- Evidence: on real clips shaken on purpose the camera's way is found to about 0.1 pixel per frame; in a hand-held interview the trembling of the wall fell from 1.9 to 0.3 pixels of 1080. `NOT_RUN`: a walking shot, a strong rolling shutter, a Mac, a viewer's eyes.

## 0.20.0 (2026-12-24)

Trigger: the comparison with a professional editor's workshop: FrameCut refused HDR, which phones record by default, and showed log footage flat and grey.

- **HDR footage works as it is.** HLG and PQ recordings used to stop the render; now they are recognised by their tags and shown in normal Rec.709 on every sheet, still, board and render, with a warning that names them.
- **New command `camera-colour` for log footage**: Sony S-Log3, Panasonic V-Log, Canon Log 2 and 3, Fujifilm F-Log and F-Log2, Nikon N-Log, DJI D-Log, ARRI LogC3 and LogC4, Apple Log, or a .cube file of the user. A sheet shows each recording as stored and as converted, and `--exposure` corrects a dark or bright take on the recorded light.
- The conversion runs in 16 bits while the source is decoded, before the 8-bit work. The recording is untouched and nothing new has to be installed: it uses FFmpeg's `lut3d`, which every build has, and no `zscale`.
- **New `render --mode master`**: next to the usual MP4 a ProRes 422 HQ file, a copy without captions and titles, and the voice, music and effects as three WAV files that add up to the mix.
- **The picture keeps its brightness.** FFmpeg's quick conversion to RGB darkened every film by about one level of 255; an untouched clip now leaves with the level it came with (0.02 of a level on real footage).
- **Colour tags survive new FFmpeg versions.** From FFmpeg 8 (Homebrew) finished files lost two of the three colour tags, and a player may then show other colours.
- Evidence: all test suites pass with FFmpeg 6.1 and 9.0. Curves and colour spaces agree with the independent library colour-science to five digits; NASA footage encoded as S-Log3 and HLG with that library came back looking like the original. `NOT_RUN`: files straight from these cameras, a Mac, HDR delivery (the output stays SDR).

## 0.19.0 (2026-12-24)

Trigger: the comparison with a professional editor's workshop and the test on a raw interview both named the same gap: the voice had to be cleaned outside FrameCut.

- **New command `clean-voice`.** One pass over a recording takes out room noise, boom and sharp s, brings quiet and loud lines together and sets the voice to one level. It also finds the side of a stereo recording that holds the voice. The recording stays untouched; the clean voice is laid under every cut of it, also cuts made later, and comes off with one operation (`set_voice`).
- **The noise model ships with FrameCut** (`assets/voice`, 5.5 MB, DPDFNet by Ceva, Apache-2.0) and runs in the onnxruntime already used for faces: nothing new to install, and no sound leaves the machine.
- Some of the room stays on purpose, and `--sample` writes ten seconds before and after at one loudness for a person to compare.
- It says when nothing should be done or trusted: no voice found, music or a crowd in the recording, clipping, two people on two sides.
- Evidence: a raw classroom interview (15 minutes in about 70 seconds on four cores; spread of the lines from 15 to 6.5 dB, the same transcript before and after in a 45-second check, no delay; in the first interview the voice stands 34 dB above the room instead of 22) and three public NASA recordings (in the noisiest 32 dB instead of 9). `NOT_RUN`: a listener's judgement, a Mac, a client's film, strong echo.

## 0.18.1 (2026-12-24)

Trigger: a full test on a raw classroom interview, 6.5 minutes cut to 65 seconds.

- **A caption no longer breaks where a pause was cut out of a sentence.** Every cut used to start a new cue, so "I want to be / someone they refer to" flashed by in pieces. A cue now runs over a cut inside one speaker's unfinished sentence (same recording, at most 20 seconds further on). Another recording, a finished sentence, a pause or a step back still start a new one.
- **"Mr." and other short titles do not end a cue**, so a name stays together.
- **Burned captions break into two balanced lines**, as the SRT already did; one word used to be left alone on the second line.
- **`align-words` no longer fails with "Unordered transcript interval"** after minutes of work: a word the aligner did not hear takes the place left for it when its neighbour moved.
- First setup names Whisper `small` as an option: on this recording `base` changed the meaning of a sentence.

## 0.18.0 (2026-12-24)

Trigger: a comparison with a professional editor's workshop named eyes, expression and the speaking person as gaps; the owner asked for Google's MediaPipe.

- **Two MediaPipe models ship with FrameCut** (`assets/expression`, 3.5 MB, Apache-2.0) and run in the onnxruntime it already uses for faces: nothing new to install. MediaPipe's own library stays out, because it reports its use to Google with no way to switch that off.
- **`check-edit` names a cut on closed eyes** (`eyes_closed_at_cut`) for the first and last picture of every shot, and says how many frames further in the eyes are open again.
- **`compare-takes`** notes closed eyes at the start or end of a take and measures the `smile`.
- **`plan-reframe` holds the one who talks** when two people do not fit into the new shape; before, it held the larger face. In a NASA studio recording it now follows the woman who speaks, where 0.17.3 held the man who listens.
- **`plan-cameras --by-speaker`** shows each clip on the camera of the person whose lips move; clips where that is not clear stay.
- A face from the side or under 60 pixels wide gets no verdict on its eyes. Lowered eyes (reading notes) count like closed ones, and the message says "closed or lowered".
- Evidence: six public NASA recordings with a beard, glasses, profiles, small faces and two people; the lips of the speaking person moved about ten times more than the listener's. `NOT_RUN`: two real cameras, a client's film, children, a Mac.

## 0.17.3 (2026-12-23)

Trigger: a trial film with speech, title cards and music. The mix reached -14 LUFS, but the last step had turned into a compressor, and the assistant had to rebuild the sound outside FrameCut.

- **One gain for the whole film, and a limiter for the peaks only.** `loudnorm` drops its linear mode when the gain would push a peak over the ceiling, which speech nearly always does, and then raises everything quiet. Measured on a NASA interview with ten seconds of music alone in the middle: the music sat 11.4 LU below the voice in the mix, 6.2 LU after the old step and 11.2 LU after the new one, at the same loudness.
- The receipt's `loudnorm_mode` says `linear` (gain only), `limited` (gain and limiter) or `dynamic` (the old step, now the last resort when a limiter cannot reach the target, still with the warning `loudness_dynamic`).
- Films with a `lufs` target get a new mix on their next render; the picture stays from the cache.

## 0.17.2 (2026-12-23)

Trigger: the same fresh-eyes review. Every test run left `transcribe` aside for a recogniser that broke on the current audio library, and captions made with the smallest model can say the opposite of the speaker.

- **Transcription first by its own command:** the skill says that `transcribe` needs PyWhisperCpp, installed in seconds, and not to look for another recogniser.
- **The base model for captions, also in English:** on an 80-second public NASA interview the tiny model wrote "has" for "hasn't" and "slushy body" for "celestial body"; base had both right in 24 seconds instead of 16.
- **An unknown asset is named** together with the assets the project has, instead of `KeyError`.

## 0.17.1 (2026-12-23)

Trigger: a fresh-eyes review of 0.14.0 to 0.17.0 in an empty installation. Asked for a 25-second vertical reel from an interview, the assistant read this plugin and then wrote its own FFmpeg script and transcriber: the film was good, but none of the face, breath and jump checks ran and no project was left to correct.

- **The skill says first that its commands are the edit**, names the eight for one person talking, and when a script of your own is right.
- **An empty plan says so:** `apply` with a plan that found nothing to change answers `nothing_to_apply` instead of "Expected bounded operations list".
- **A black line at the edge of a recording stays out of the crop:** `plan-reframe` finds thin black lines (old broadcasts, converted files), crops inside them and names them in `black_edge_cut`; a dark scene that fades and a bar somebody put there are left alone. A NASA interview has five black rows at the top, which became a visible strip in 9:16.
- Evidence: the same request after the change ran through FrameCut's own commands (assembly, crop, checks, render, one correction in the same project) and returned a better edit: a stutter and the interviewer's voice cut out, and the missing context named.
- README: names the work with people talking to the camera (0.15.0 to 0.17.0) and music written for the cut (0.14.0).
- Checked by hand with public NASA footage: `sync-recordings` with a turned phone clip at 29.97 fps, a 96 kHz recorder and sound that starts late, `plan-cameras`, `plan-reframe`, `plan-punch-in`, `compare-takes`, `sound-cues`, and a render of the result.

## 0.17.0 (2026-12-23)

Owner request 2026-12-23 (keep improving on your own). Trigger: `read-speech` compares takes of a line by words and pauses only, so a take with closed eyes or a soft face could be chosen unseen; and an interview shot with two cameras or a separate sound recorder could not be cut at all.

- **`compare-takes`:** a row of close-ups for each take of a line, with a note where the face is softer, darker, missing, turned away, restless or cut by the edge of the frame. Takes come from `read-speech`, or are named by line or seconds, also across recordings.
- **`sync-recordings`:** puts cameras and sound recorders of one moment on one clock by their sound, including two clocks that drift apart, and refuses recordings that do not belong together.
- **`plan-cameras`:** another camera shows the named clips while one recording is heard throughout, so the change of camera cannot be heard.
- Evidence for cameras: a public interview against a second copy made far, dull, echoing and 80 ppm fast: offset found within 1 ms, drift within 3 ppm; a different interview refused. In the finished test render the picture changed camera at the same moment and the sound stayed identical to the single-camera version. NOT_RUN: two real cameras on one set, recordings over ten minutes.
- Evidence for takes: six pieces of a public NASA interview; the sheet showed a blink and a long look down that no measurement named, which is why it asks to be opened. Each measured flaw is tested on drawn faces. NOT_RUN: real repeated takes of one line, a client's film, a Mac.

## 0.16.0 (2026-12-23)

Owner request 2026-12-23 (keep improving on your own). Trigger: cutting pauses out of one take leaves a jump at every cut; FrameCut told the editor to come closer but left the crop to be guessed.

- **`plan-punch-in`:** finds the cuts where the same face stands on both sides at one size, brings the second piece closer with its eyes where the viewer already looks, and shows both sides of every cut now and planned. `--tight` puts the closer size on the lines that matter. It says when a cut stays open: a face that already fills the frame, a clip that moves, a picture that would go soft.
- **`check-edit`** no longer calls a cut to a clearly closer or wider piece of the same take a jump cut.
- Evidence: a ten-piece test edit of public NASA interviews, 7 jumps found wide and 6 in 9:16, all closed, eyes moving under .07 of the frame; the cut between two different speakers was left alone. NOT_RUN: a client's film, two people talking over each other, a Mac.

## 0.15.0 (2026-12-23)

Owner request 2026-12-23 (keep improving on your own). Trigger: the comparison with similar plugins named a person talking to camera as FrameCut's weak side, and `plan-reframe` cut a speaker's face in half on NASA interview footage because it knew only detail, colour and movement.

- **Crops led by the face:** `plan-reframe` finds faces and keeps the head whole, leaves room on the side a turned head looks to, holds two people when they fit, follows someone who walks across, and says why when a crop cannot work (two people too far apart, a person who wanders, a face too large or too small).
- **Writing on a face:** `check-legibility` reports captions, titles and transparent graphics that cover somebody's eyes, nose or mouth.
- **A small face model ships with FrameCut** (YuNet, 232 KB, MIT). It runs on the user's machine with onnxruntime, which is optional: without it both commands work as before and say that faces were not looked at. It recognises nobody and sends nothing.
- Evidence (Claude cloud sandbox): 85 frames of eight public-domain recordings (seven people alone or in pairs, light and dark skin, full face to profile): every face turned to the camera found in 71 frames, none invented in the other 14; five shots cropped to 9:16 and looked at, where 0.14.0 halved one face and 0.15.0 held all five; a title over a face named, the same film's low title not. 10 new tests with a drawn face. Masks, children, crowds, a Mac: `NOT_RUN`.

## 0.14.0 (2026-12-23)

Owner request 2026-12-23 (better sound effects and music across the plugins). Trigger: after picture lock nobody told the composer where the cuts, titles, words and gaps are, so music and effects were laid by eye.

- **`sound-cues`** (`fc_sound.py`): the moments of a locked cut in seconds and frames, where someone speaks, where nobody does, and the few strongest moments for a tempo.
- **Sound for editors:** places before effects, a few effects instead of one per cut, melody in the gaps between words, one real silence.
- **Music and effects written for the cut** with FrameMotion 0.40.0 or later: tempo from the strongest moments, music that steps back under words, two files for the `music` and `sfx` buses.
- Evidence: 4 new tests and one extended end-to-end test (Claude cloud sandbox). Nobody has judged a finished film's sound by ear yet: `NOT_RUN`.

## 0.13.1 (2026-12-23)

Trigger: a fresh-eyes check of the shared passport and team files.

- **Passport tool:** approved words with `&amp;` in a web page are found, `rgb()` colours are compared, and a hand-edited file with a wrong value gives a clear message instead of a crash. The team list shows English names first. Both files are Creative Studio 1.195.1's, byte for byte.
- Public texts say ChatGPT.

## 0.13.0 (2026-12-23)

Owner request 2026-12-23 (compare with similar plugins and take over what is good). Trigger: `check-speech` trusted word times, so a word clipped because its time was wrong passed unseen, and nobody checked the words of the finished file.

- **`check-speech` listens to the recording:** a cut where the voice is still loud on both sides is named, whatever the word times say. Speech over music is listed as not judged.
- **`check-heard`** (`fc_heard.py`): transcribes the delivered film with the local recogniser and names planned words that are gone at a join, and stretches where something is louder than the voice.
- **Team rooms for ideas:** the lead writes its own directions first, helpers hand in short ones, and the cold viewer shows what is unclear instead of picking. Creative Studio measured this order against the earlier one with model judges; in FrameCut a team at work is `NOT_RUN`.
- Evidence (Claude cloud sandbox, two public-domain Polish readings, whisper.cpp base model): in a film with six words cut in half and word times that hid it, the old check found none, the new one named 4 of 6; two films cut in the pauses gave no voice finding, and `check-heard` run on one of them gave none after its spelling comparison was corrected. With noise laid over 15 to 20 s of that film, `check-heard` named exactly that stretch. Archaic words gave one false place. 7 new tests. Client speech, several speakers, music under the voice, a Mac: `NOT_RUN`.

## 0.12.0 (2026-12-23)

Owner request 2026-12-23 (compare with similar plugins and take over what is good). Trigger: small white labels in a trial film sank into bright shots, and nothing but a careful eye found them.

- **`check-legibility`** (`fc_legibility.py`): composes the frames of a deliverable and measures captions, titles and transparent graphics against the picture right beside each stroke, shadow and outline included. It names what is weak, when and where, and draws the places on a sheet. Brightness only; faces and meaning stay with the reviewer.
- **Takes side by side:** `read-speech` counts length, pace, fillers, repeats and long pauses of every take of a line and says which one to hear first.
- A frame of a still image is read at once, also late in a long shot; sheets with stills come faster.
- Guidance for log footage without a tag and pictures lying on their side.
- Evidence (Claude cloud sandbox): on the trial film, 53 frames in 42 seconds gave 8 places; read by eye, they were small labels, a thin line and one title edge that are hard to read, and one marker that stands out by colour alone; the large titles were not named. 11 new tests. People on screen, a client film, a Mac: `NOT_RUN`.

## 0.11.0 (2026-12-23)

Owner request 2026-12-23: one project passport for all plugins, and a team of agents that works only on an explicit wish.

- **Project passport:** FrameCut looks for `framecore-passport.json` in the project's folder and above it before the first question. The look card, the exact titles and the idea come from it, colours picked from the footage go back into it, and a field the user locked changes only on the user's words. Working alone, FrameCut starts the file itself when a job goes on.
- **Team mode, off by default:** one agent does everything unless the user asks for several. Then a crew card with who, what and how many, and the cost, waits for a yes. FrameCut brings ten roles, among them assistant editor, editor, music video editor, colourist and captions, and five small rooms (logging, three cuts, music video, finishing, second opinion). One agent always holds the timeline. The welcome says it in one sentence.
- `passport.py` and `team.py` are copies of Creative Studio's files, held by hash; the guide is [passport and team](skills/framecut/references/passport-and-team.md).
- Evidence (headless Claude Code in an empty configuration, one run each): with a passport beside the footage, the look card, the idea and the exact end line came from it and the locked parts stayed; asked for several agents, FrameCut showed the crew, the cost of about four times the tokens and waited, starting nobody; a large job without that wish was done by one agent. 7 new tests. A team really at work, a passport passed on from FrameMotion, other hosts: `NOT_RUN`.

## 0.10.0 (2026-12-23)

Owner request 2026-12-23 (develop editing). Trigger: a 31-second trial film with a grade, grain and 14 graphics took about a quarter of an hour to render, and 4K footage in a 1080 film showed false patterns in fine detail.

- **Sharper from large sources:** a picture that ends smaller than its source is reduced with a proper filter, at the largest zoom the shot reaches. Before, a 4K picture was sampled too sparsely.
- **Faster renders:** a still or a freeze frame is computed only where it changes, unrotated pictures take a quicker path with the same result, and pictures are made side by side on half the cores (at most four). A cancel or a failure still stops the rest.
- **Time estimate** follows the new speeds.
- Evidence (Claude cloud sandbox, 4 cores): the same film rendered in 4:01, about 16 minutes before; six frames across it compared by eye and by number match the old film (mean difference 1.1 to 1.9 of 255, grain included). On a fine test pattern reduced from 4K, false contrast fell from 84 to 0.5 (0.64 with a reference filter). 12 new tests. A Mac and a client film: `NOT_RUN`.

## 0.9.0 (2026-12-23)

Owner request 2026-12-23 (develop editing). Trigger: turning a wide edit into 9:16 meant typing a crop for every shot by hand.

- **`plan-reframe`** (`fc_reframe.py`): for a deliverable in another shape it proposes a crop per shot from detail, colour that stands out and movement, lets the crop travel once when the subject crosses the picture, says when a shot is too spread out to survive, and draws every crop on a sheet. `--fix` corrects a shot; framing done by hand is left alone; the edit itself and other deliverables do not change.
- **Editor craft:** [another shape of the same film](skills/framecut/references/editor-craft.md#another-shape-of-the-same-film), and a complete contents list.
- Evidence (Claude cloud sandbox): 8 new tests with a subject at the side, one that travels, a tall picture in a wide delivery and a picture with interest everywhere. On a real 25-shot NASA edit the sheet, read by eye, held the subject in 24 shots; in one it chose a truck in the foreground instead of the rocket, which `--fix` put right. Faces, dialogue with two people in frame, a client film: `NOT_RUN`.

## 0.8.0 (2026-12-23)

Owner request 2026-12-23 (orchestration, several engines in one coherent film). Trigger: the skill page had grown to 43 KB of long steps, so a run could lose its place, and nothing said how footage, coded motion and generated pieces become one film.

- **One path in nine steps** in `SKILL.md`: understand, research, look and listen, idea, rough whole, look card, storyboard, finish, deliver; each with what "done" means and the page to open. The page is a quarter shorter; the details moved unchanged to `run-the-edit.md` and `storyboard-and-acceptance.md`.
- **`one-film-several-engines.md`:** choosing the engine by moment, one look card for all of them, seams nobody notices, and checking the result as one film.
- **Welcome and README** name the ideas, the colour work and the start "I have footage but no idea".
- Evidence (Claude cloud sandbox): text only; repository checks and all test files pass. One headless run of a music-video request opened with findings about the song and the artist's earlier videos and gave three different films tied to them. Several engines in one client film, listening: `NOT_RUN`.

## 0.7.0 (2026-12-23)

Owner request 2026-12-23 (develop editing towards a professional result). Trigger: colour stopped at brightness, contrast and saturation, nothing compared shots with each other, and a whip or zoom had to be built elsewhere. In the 2026 comparison of agents with human editors, polish, transitions and colour were among the main reasons people preferred the human cut.

- **`grade`:** exposure in stops with a soft highlight roll-off, temperature, tint, contrast, shadows, highlights, lifted blacks, split tone and saturation in one effect, computed as one curve. **`grain`:** new in every frame, identical on every render, strongest in the middle tones.
- **`check-colour`** (`fc_colour.py`): measures every shot as delivered, names neighbours that almost match, draws all shots in order, and with `--match` writes the grade that brings the other shots of a scene to the chosen one. It leaves another place or time of day alone, and the colour balance of a shot without anything near grey.
- **Camera-move transitions** (`fc_moves.py`): `whip_left|right|up|down`, `zoom_in`, `zoom_out` with real motion blur, drawn by the same code in the storyboard still and in the render.
- **Editor craft:** colour in five steps, one look and one grain on every shot, when a whip or a zoom is earned.
- Evidence (Claude cloud sandbox): 10 new tests, among them nine frames of a render compared with their storyboard stills. On a real NASA recording three daylight shots with planted casts and exposure errors came back to the chosen shot, checked by eye on the sheet, and a night shot was left alone; an 11-second film with four moves was rendered and read frame by frame. Skin tones, a client film, a colourist's judgement and macOS: NOT_RUN.

## 0.6.0 (2026-12-23)

Owner requests 2026-12-23: support creativity (several directions, looking at the work from the side, blind choices), and research the artist, song and genre by itself before a music video is planned.

- **Artist, song and genre research** ([page](skills/framecut/references/artist-and-song-research.md)): starts by itself when a job names or contains a song, artist, brand, show or channel. Six things to look up, an artist card that opens the answer, three directions that differ in how they stand to the artist's work, and one test: put another artist under it.
- **Edit ideas** ([page](skills/framecut/references/edit-ideas.md)): what only this footage has, many short ideas with how common each is, a random draw against the editor's own habits, crossing two ideas, stepping aside, and parts to mix (openings, engines, endings) for people who combine better than they invent.
- **`compare-edits`** says whether two rough cuts are different films or one with changes; **`blind-pack`** and **`blind-result`** hide names and intentions, give two reading orders and put the names back.
- **Faster stills, storyboards and renders from long recordings:** decoding starts shortly before the clip instead of at the start of the file, for containers with an index (MP4, MOV, MKV, WebM). The frames are identical.
- `check-edit` draws joins from the same frames as the render.
- Evidence (Claude cloud sandbox): 9 tests for alternatives and a frame-by-frame comparison for seeking. Headless trials with Opus 5.6, few runs each, read by the developer and not blind: on a music-video request 0.4.3 looked up the song and offered one plan; the first draft of this release came to nearly the same idea; after the page named the six searches the run looked at the band's other videos and brought three different films. On five minutes of footage without an idea every run now names the obvious film and offers parts to mix; separate runs still share some directions (hiding the subject, one cut). Whether the ideas make better films, a full blind round with people and macOS: NOT_RUN.

## 0.5.0 (2026-12-23)

Owner request 2026-12-23 (develop editing, orchestration and creativity). Trigger: a file could pass every technical check and still be a weak cut, and nothing in FrameCut said so. In a 2026 comparison of AI agents with human editors (Timeline-Bench, arXiv 2609.35143) that was the usual failure: longer still shots, fewer cuts, footage shown twice, and self-checks that almost never touch pace or choice.

- **`check-edit`** (`fc_craft.py`): measures how a finished sequence reads and names places to look at: a slow opening, long holds, footage shown twice, two shots that look the same, jumps inside one framing, cuts that change nothing, an even rhythm, silence (also a recording that is digitally silent), sound that stops at every cut, and text too short to read.
- **Joins sheet** (`--sheet`): the last picture before and the first after every cut, as delivered, with a ring where something moves.
- **Editor craft:** "Check the cut as an editor": build a rough whole first, settle the findings, read the joins, watch without sound, try to remove.
- Evidence (Claude cloud sandbox): 16 new tests. On a test cut of 25 shots from a real five-minute NASA recording with one repeat and one jump planted, it found both, and the nine seconds where that recording has no sound, with no false jump or repeat among the other 23 joins (12 s of work). The working limits against a professional editor's judgement, a client film and macOS: NOT_RUN.

## 0.4.3 (2026-12-22)

- `captions.py burn` keeps the colours of a film tagged BT.709. It decoded the picture with BT.709 and wrote it back with FFmpeg's default BT.601 and without tags, so a player showed a green of 200 as 168. A film without the tag is handled as before. Found while checking the final trial films of the Opus 5.6 evaluation.

## 0.4.2 (2026-12-22)

- Caption burn-in keeps the BT.709 colour tags with FFmpeg 8 and later (the renderer copy matches FrameMotion 0.33.1).

## 0.4.1 (2026-12-22)

Owner request 2026-12-22 (evaluation of the whole set, package 4: one sound map for editing and motion).

- **`plan-assembly` and `check-music` read an Earshot sound map** (`framecore-sound-map/1`, Toolbox 1.20.0) of the song as well as a `beats` file, with the same cuts and the map's doubts repeated. FrameCut's own `beats` stays the default and needs no Toolbox.
- **Companion page:** when to map a recording with Earshot before planning the edit, and what FrameCut does without it.
- Evidence (Claude cloud sandbox): 3 new tests; the same song planned from both files gives an identical plan. A client film and macOS: NOT_RUN.

## 0.4.0 (2026-12-22)

Owner request 2026-12-22 (music videos and cutting to beats, bars and tempo). Trigger: 0.2.0 gave a map of the song, but an editor still had to turn bars into seconds by hand, and nothing said whether the finished cuts landed on the music.

- **`plan-assembly` to the song** (`fc_music.py`): `music` lays the song under the film; a shot ends with `bars`, `beats` or `until`, and `hit` puts a moment of the source on a beat. Every cut is computed from the song and rounded once. The shot table names bar, beat and part.
- **`check-music`**: where every cut of a sequence falls in the song, with findings for cuts off the beat, lengths that drift, parts of the song that begin inside a shot and an even rhythm.
- **Skill, README and editor craft:** cutting to a song goes through both.
- Evidence (Claude cloud sandbox): 22 new tests; random bar plans on the 20 public-domain recordings and 12 test songs that have a beat map, at 25, 29.97 and 60 fps, with and without lead frames: no cut off the map, also where the tempo changes. The same music-video request, one run each on a steady 124 BPM test song: 0.3.0 and 0.4.0 both put every cut on a beat, 0.3.0 through a script the model wrote for itself, 0.4.0 through `bars`, `beats` and `check-music`. The map itself against a person's ear, real music-video footage and macOS: NOT_RUN.

## 0.3.0 (2026-12-22)

Owner request 2026-12-22 (evaluation of the whole set with Opus 5.6: understanding of recordings and speech). Trigger: a real seven-minute interview. `transcribe` threw the whole transcript away because the last word ended after the file, and with a word-timed transcript `plan-cuts` cut none of its pauses, because the recogniser stretches words through them.

- **`read-speech`** (`fc_speech.py`): a transcript as numbered lines with times and pauses, takes of the same line with the words that differ, unfinished lines, lines that need the one before, negations, numbers and limits to keep, fillers and doubled words. English and Polish word lists; other languages get the structure and a warning.
- **`plan-assembly` by lines**: a shot may name `read-speech` lines (`"lines": "s004-s006"`) instead of seconds; `tighten` shortens long pauses and `drop` leaves out fillers.
- **`check-speech`**: reads a cut sequence back as it will be heard and names dropped negations and limits, spliced and half-said sentences, an answer under another question, and cuts inside words.
- **Fixed: recogniser word times** (`transcribe --word-times`, and an imported transcript with `asr_word` timing): FrameCut moves word edges beside a pause onto the measured sound, and cuts or leaves out words placed after the end of the file instead of failing. Checked and aligned times are never moved.
- **Skill and editor craft:** the paper edit starts from the sheet; every cut of speech is read back.
- Evidence (Claude cloud sandbox): on two minutes of a public-domain NASA interview `plan-cuts` with word times went from 0 cuts (24 pauses refused as "overlaps a word") to 24 cuts, 7.6 s. `analyze` read the same seven minutes of real camera footage as one shot after a fade-in. Takes and Polish speech are tested on written examples only; a listening check and macOS `NOT_RUN`.

## 0.2.0 (2026-12-22)

Owner request 2026-12-22 (evaluation of the whole set with Opus 5.6: material analysis, scene understanding, cutting to bars, beats and tempo). Trigger: in the evaluation the old analysis found 12 of 35 shot changes in test clips and no pause in a noisy recording, `beats` was wrong without a warning on several songs, and the model skipped both and wrote its own.

- **`analyze` shot list** (`fc_shots.py`): cuts, dissolves, fades and effect bursts, a card for every shot (motion, pan, shake, sharpness, brightness, level), contact sheets with shot number and source time, `flashes`, and pauses measured against the recording's own noise. `--asset all` analyses every video source and adds overview sheets. Needs Pillow; without it the earlier scene times remain and the report says so.
- **`beats` music map** (`music_map.py`): bars of 3 or 4, sections with energy and entry, a steady tempo, tempo steps or live tempo told apart, stretches where the beat is only counted on, and stated doubt (other counts that fit, uncertain downbeat). New `--beats-per-bar` and `--downbeat-at`; `--click` is louder on the detected bar lines. The earlier fields stay; a song whose tempo changes no longer gets a single `grid`.
- **`backtime-music`** brings the track in on a bar line when the bars are known.
- **Skill and editor craft:** look at the sheets and write a source log before planning; measured and judged facts stay apart; when to trust the map.
- Evidence (Claude cloud sandbox): shot changes 35 of 35 on the first set and 69 of 69 on three unseen sets, no false ones (synthetic clips). Tempo on 26 public-domain songs not used for the design of the method: 18 right and 4 at half or double (0.1.31: 6 and 4); the final threshold was adjusted with these songs in view. Real camera footage, a listening check and macOS `NOT_RUN`.

## 0.1.31 (2026-12-15)

Owner request 2026-12-15 ("Tak, wszystkie 4 PR-y"), from the generative music-video compendium v3: the client heard cuts drift off the beat after two minutes because the tempo was measured to two decimals, and cuts landed beside the bass hits.

- **`beats` precise tempo:** every clear onset is numbered by its whole-beat distance from the previous one and a straight line is fitted through them, so `bpm_precise` (three decimals) and the steady `grid` (`first_beat`, `period`) hold over a whole song; the grid is then re-snapped from that line. A synthetic 128.37 BPM, three-minute track now measures within 0.02 BPM with late beats within 15 ms (the old grid was 0.5 BPM off).
- **Drift test:** `drift` gives the median offset of the snapped beats from the steady line per 20 s window, with a `tempo_drift` warning over 20 ms (live playing or a tempo change).
- **`--bpm`** takes the tempo from the artist or the project file and detects only the phase; **`--accents`** adds each beat's 30-120 Hz energy against the median beat and lists the kick hits (`strong`); **`--click`** writes the song with a click on every grid beat (louder every `--accent-every` beats from `--downbeat`) to check by ear before cutting.
- Editor craft and the runtime README describe the new fields. Evidence: `python3 tools/check.py` in the Claude cloud sandbox with synthetic tracks; a real song and macOS `NOT_RUN`. Dance-tempo measurement and `qa-frames --compare` are not in this release.

## 0.1.30 (2026-12-15)

Owner request 2026-12-15 ("Tak, wszystkie 4 PR-y"): the lessons from the owner's generative music-video compendium v3, gathered on two complete music-video and lyric-video productions from AI clips. Trigger: real-use defects the client caught (cuts about 0.2 s off the beat from 2:20 after a 126.15 instead of 126.00 BPM measurement, cuts half a bar beside a bass hit, a character entering 0.33 s after the chorus kick, a dance tempo guessed by eye, an old repeat brought back by a rebuild).

- **`references/music-video-editing.md` version 3** (shared byte for byte with Creative Studio 1.188.0): precise tempo measurement with a drift test and a tempo map for live songs (1.1), the bass-accent map and the measured chorus entry (1.2), cutting on accents, a repeated gesture of fixed length and the carry-over move (3), the ECC join of a zoomed first frame (8.2), repairs only with consent and the methods that worked (8.4), 25 to 24 fps conform and RIFE slow motion (8.5), colour and grain lessons (9), singing in frame, the artist's master kept with one constant gain, measured dance tempo (10, 10.1), title and closing frame (10.2), flashes (10.3), an edit built in code (10.4), client notes (11.1) and the delivery checklist (12).
- **Corrected:** a bar at 126 BPM and 25 fps is 47.62 frames (was 47.56) and adding 48 frames drifts about 0.3 s after 20 bars (was 0.4 s); 104 to 126 BPM is ×1.2115 (was ×1.208).
- **Copy pin:** `tools/check.py` pins the page's SHA-256, the same hash Creative Studio's `knowledge_wiring_test.py` pins, so the two copies cannot drift apart unnoticed.
- Evidence: `python3 tools/check.py` in the Claude cloud sandbox. The tools that measure drift, accents and dance tempo follow in the next releases; fresh-client behaviour `NOT_RUN`.

## 0.1.29 (2026-12-14)

Owner request 2026-12-14, fourth step of the plan from the 2026-12-14 evaluation (item P0-3). Before: `qa-frames` built each storyboard PDF with every page in memory, so a long film's grid board grew with its length (a 10-minute film peaked at 530 MB), and a run over the 4,000-frame cap was refused instead of thinned.

- **Bounded memory:** the run reads the free memory (Linux `/proc/meminfo`, macOS `vm_stat`) or takes `--max-memory-mb` (64 to 65536), plans how many panels one board may hold and splits longer boards into parts (`grid-01`, `grid-02`, ...). A limit below the floor is refused with `resource_limit`.
- **Density instead of refusal:** above the frame cap the frames inside cut windows are thinned first (step doubled, up to every 30th frame), then the grid; every join keeps its frames. `density` (requested, actual, reason) and a `density_reduced` warning say so.
- **Report:** `qa-frames.json` and the result carry `resources` (the memory plan, the measured peak memory of the child processes, seconds) and the plugin release. The run's budget follows the render estimate (at least 900 s).
- Measured in the Claude cloud sandbox, same frames and sheets: a synthetic 2:37 1080x1920 film with 17 cuts (714 frames) peaked at 164 MB before and 84 MB after; a synthetic 10-minute 480x854 film with 60 cuts (2,621 frames, 63 grid sheets) at 530 MB before and 77 MB after. FFmpeg extraction alone peaks at about 76 MB.
- Evidence: `tests/framecut_qa_memory_test.py` (six tests: a limit below the decoding need is refused with the need, a smaller limit gives smaller board parts, the default follows the free memory, a long film is thinned with a report instead of refused, a short film keeps the asked density, boards split into parts with every frame kept). `python3 tools/check.py` in the Claude cloud sandbox. A real long film on the owner's computer `NOT_RUN`; the memory reading on macOS `NOT_RUN`.

## 0.1.28 (2026-12-14)

Owner request 2026-12-14, third step of the plan from the 2026-12-14 evaluation (item P0-2). Before: every render step had a fixed 600 s budget; a real final of about 2:37 in 1080x1920 failed on it and needed `--timeout 3600` by hand, and a hung step was only noticed when its budget ran out. Raising the default for everyone was rejected: it hides the missing estimate and delays the detection of a hang.

- **Time estimate and step budget:** `render --estimate` reports the typical seconds of an uncached render, its longest step and each step's budget, without rendering. The model was measured in the Claude cloud sandbox (clip stage 0.056 s per frame per megapixel of source plus delivery, the rest about 0.03 s per delivery megapixel-frame; a 10 s 1080x1920 final: estimate 72 s, measured 74 s). Each step's budget is 8 times its typical time, at least 600 s, at most 7200 s; `--timeout` still sets it by hand. `verify` uses the same budget instead of a fixed 300 s.
- **Stall watchdog:** every FFmpeg step writes `-progress`; one whose frame, output time and size stop moving for 300 s is stopped with the new error code `stalled`. The budget message now names the frame reached and points to the background job.
- **Long renders as jobs:** when the typical time is above 300 s, `render` checks the same refusals (authorization, blocking warnings, existing output) and starts a background job, returning `job_started` and the job ID, so a host's command time limit cannot kill a long final; `--foreground` keeps the old behaviour. A job request's `timeout` is now optional (absent: from the estimate).
- **Review stills in one pass:** the receipt's review stills were extracted one FFmpeg run per still, each decoding the film from its start; now one pass extracts all. On a synthetic 2:37 1080x1920 film, 35 stills took 143 s before and 8 s after.
- **Receipt `timing`:** the estimate, the budget and its source (`explicit` or `estimate`) and the measured seconds of each stage, to check the model against real renders.
- Evidence: `tests/framecut_render_budget_test.py` (11 tests: estimate floor, the 2:37 17-shot case goes to a job with a budget above 600 s, the cap; a child without progress is stopped as `stalled` in seconds, a progressing one is not; the budget message; a long estimate starts a job that completes with `timing` in the receipt; a final without authorization is refused before any job; `--foreground` and `--timeout` kept; review stills on both sides of a cut). `python3 tools/check.py` in the Claude cloud sandbox. A real 2:37 final on the owner's computer `NOT_RUN` (heavy renders run only on the user's computer); the model's figures on macOS `NOT_RUN`.

## 0.1.27 (2026-12-14)

Owner request 2026-12-14, second step of the plan from the 2026-12-14 evaluation (item P0-1). Before: an assembly meant hand-written operations with source PTS, frame starts and the base revision worked out by the agent; a 17-shot rebuild needed its own `build_ops.py`, and one film was cut with bare FFmpeg scripts outside FrameCut, losing revisions, QA and the authorization gate.

- **New command `plan-assembly`:** an editor's list of shots in source seconds (asset, `in`/`out` or a still's `seconds`, order, `gain_db`, `mute`, audio `fade`, `transition` with style and seconds, `picture_fade_in`/`picture_fade_out`, `speed`, an `intro` and an `outro`) plus independent audio placed at timeline seconds or against a shot (`until_end` for a bed) and an optional deliverable. It converts seconds to source PTS and frames once with the engine's rounding, validates the result through the same path as `apply`, and writes the operations (`add_sequence`, or `set_sequence` with `"replace": true`, plus `set_deliverables`) and a plan with a shot table (actual in/out, start, frames, `out_error_frames`), warnings, the dry-run impact and the `base_revision` to apply at. It saves nothing. A rebuilt sequence keeps its captions settings, background, titles and overlays. The project model, the PTS time map and the closed operation set are unchanged.
- **Docs:** runtime README section "Assembly from a list in seconds", a `SKILL.md` sentence at the apply step, and the assembly rows of `layered-work.md` and `editor-craft.md`.
- Evidence: `tests/framecut_assembly_test.py` (six tests): 17 shots compile to the same operations as hand-written ones, to the frame; intro, outro, transition, music bed, anchored line and deliverable, rendered, with picture fades checked on pixels (first and last frame black); a short music track stops at its end and warns; typed refusals naming the shot; a rebuild needs `replace` and keeps titles and captions; the CLI writes the plan and saves nothing, then `apply` commits it. `python3 tools/check.py` in the Claude cloud sandbox. Timing an assembly before and after on a real 17-shot film `NOT_RUN`; fresh-client behaviour `NOT_RUN`.

## 0.1.26 (2026-12-14)

Owner request 2026-12-14 ("wprowadzaj to, co sprawi, że FrameCut będzie pełnoprawnym narzędziem do montażu w kodzie"), first step of the plan from the 2026-12-14 evaluation (items P1-8 and P1-7): documentation that promised more than the engine does, and version drift.

- **HDR:** `SKILL.md` said mixed sources are conformed "HDR to Rec.709" without saying where; the engine has no tone mapping and refuses HLG and PQ sources at render (`unsupported_operation`). `SKILL.md` and `references/mixed-source-footage.md` now say the conform runs with the reference's FFmpeg commands on the source before `ingest`.
- **Editor export:** the READMEs promised "EDL, OTIO and CSV handoff"; the export carries picture cuts only. They now say picture-cut EDL/OTIO, name what stays in the project (independent audio, gain and ducking, titles, caption styling, motion, keyframes, effects, framing), point to the loss report and keep editor import `NOT_RUN`.
- **Release in every report:** `capabilities`, the render receipt (`plugin_version`) and `verify` (`rendered_by`, `verified_by`) now name the plugin release read from `plugin.json`, next to the engine format `engine` (1.1.0, the cache and project format, unchanged). `task-result` already named it and now shares the same reader.
- **One release history:** the repository changelog lacked 0.1.25, 0.1.23, 0.1.4 and a 0.1.0 line, and the README still said 0.1.24. Both are fixed, and `tools/check.py` now fails when a plugin changelog entry has no repository line, when the plugin changelog does not start with the manifest version, or when the README names another version.
- **`tools/bump.py X.Y.Z`** sets the release in the three manifests, `capabilities.json`, the marketplace and the README in one command.
- Evidence: new test `test_receipt_and_verify_name_the_plugin_release`; `python3 tools/check.py` in the Claude cloud sandbox. Fresh-client behaviour `NOT_RUN`.

## 0.1.25 (2026-12-11)

Owner decision 2026-12-11 (decision card "Tak, adaptacja + test" after the WhisperX and librosa review). Before: word times came only from Whisper's token timestamps, which FrameCut itself calls estimates; on Polish test speech they started about 240 ms from the truth.

- **New command `align-words`:** moves the asset's timed words onto their actual sounds by CTC forced alignment with a local wav2vec2 model, run in an isolated Python by the new `assets/framecut/ctc_align.py`. Adapted from WhisperX's alignment (BSD-2-Clause, licence in the file header and `NOTICE`), without its pyannote dependency, which sends usage data by default. Changes from WhisperX: CTC repeats allowed while a sound is held, a word ends half-way into the silence before the next word (at most 0.25 s), words the model did not hear keep their recogniser times, and times stay in order. Spelling never changes, so it combines with `align-script`.
- **First setup:** the optional alignment runtime (torch 2.8.0 CPU, transformers 4.57.1) and the Polish and English models (Apache-2.0, 1.26 GB each), pinned by Hugging Face revision and SHA-256, offered only when word-timed captions are wanted.
- **Test (2026-12-11, Claude cloud sandbox, CPU):** two Polish test speeches built word by word with Piper TTS (exact truth). Median start error: whisper.cpp base 242 and 260 ms, with `align-words` 51 and 53 ms; mean end error 271 and 235 ms, with it 52 and 44 ms; words within 100 ms 7 and 10 %, with it 83 and 72 %; about 3 s per 30 s of audio. The same command run through the CLI on the first clip: 36 of 39 words aligned, 3 kept. Synthetic speech, not a real recording: real interviews `NOT_RUN`. Scripts and results: project files `framecut/ctc-test-2026-12-11/`.
- **Tests:** `tests/framecut_ctc_align_test.py` drives the alignment with a scripted emission and checks the refusals (no word times, no model folder); torch is not needed in CI.
- Evidence: `python3 tools/check.py` in the Claude cloud sandbox. Fresh-client behaviour `NOT_RUN`. Codex and ChatGPT Work untested there by policy.

## 0.1.24 (2026-12-08)

Owner request 2026-12-08 (Kamil: creators drop meme reaction clips into their edits; decision card "Vlipsy przez MCP + własne wstawki"). Before: FrameCut had no guidance for a reaction beat and no rule for famous reaction clips or their rights.

- **New reference `references/meme-and-reaction-clips.md`:** native reaction moves (zoom punch, shake, freeze, speed ramp) with values, FrameMotion's drawn meme inserts placed as alpha overlays through `motion-request`, and famous reaction clips from the user or a connected Vlipsy MCP (`https://mcp.vlipsy.com/mcp`), never downloaded from the website. The user hears about Vlipsy once, at the moment of need, never at installation; a declined offer is not repeated; client and ad work gets one licence sentence; every third-party clip is ingested with `--rights "third-party, not licensed (user's choice)"` and its provenance. The same rule is in FrameMotion 0.18.0 and Creative Studio.
- **`SKILL.md`** routes meme and reaction beats to the reference; **companion plugins** list FrameMotion's `meme-inserts` engine.
- Evidence: `python3 tools/check.py` in the Claude cloud sandbox. Fresh-client behaviour `NOT_RUN`. Codex and ChatGPT Work untested there by policy.

## 0.1.23 (2026-12-08)

Owner request 2026-12-08 ("Wprowadź to kompendium do repo i wtyczki Creative Studio (creative-music-video-director i FrameCut). Zachowaj atrybucję vidmoat (CC-BY-4.0)").

- **New reference `references/music-video-editing.md`:** a music-video editing compendium for AI clips over a song: beat grid by formula, shot length per section, cut placement, transitions, joins of frame-extended AI clips at the matched frame, colour and grain continuity, sync limits, dance retimed to the tempo, beginner mistakes, a delivery checklist, research findings and graded sources, with [F]/[P]/[W] evidence markers. Translated to English from the owner's Polish v2; client-specific details removed. Byte-identical with Creative Studio's copy in `creative-music-video-director`.
- **`SKILL.md`:** a "Music videos" paragraph points to sections 1, 8.2, 9, 10 and 12 next to `beats`, `qa-frames` and `backtime-music`.
- **Attribution:** section 13b adapts rules from Vidmoat Skills (CC-BY-4.0), credited in the file, `NOTICE` and the README; no Vidmoat text or code copied.
- Evidence: `python3 tools/check.py` in the Claude cloud sandbox. Codex and ChatGPT Work untested there by policy.

## 0.1.22 (2026-12-07)

Same owner request as 0.1.21. Collaboration tests in Claude showed that a plugin used alone routes by its skill description before reading `SKILL.md`.

- **Skill description:** adds "Designed motion pieces come from FrameMotion.", the counterpart of FrameMotion 0.16.2's "editing footage (FrameCut)", so either plugin alone names the other for the other half of a mixed film.
- Evidence: `python3 tools/check.py` in the Claude cloud sandbox; the collaboration prompts are in the handover. Codex and ChatGPT Work untested there by policy.

## 0.1.21 (2026-12-07)

Owner request 2026-12-07 ("stwórz prawidłową orkiestrację między głównym pluginem, FrameMotion i FrameCut"): fixes from an audit of the Studio, FrameMotion and FrameCut handoffs on main.

- **Renderer copy (`assets/captions/render.py`)** refreshed to FrameMotion 0.16.1's bytes: caption burn-in now gets FrameMotion's glyph check without fontTools (Pillow outline comparison) and an H.264 export converted and tagged as BT.709 in limited range, like FrameCut's own renders. Before: an older copy (Studio 1.178.1) with untagged BT.601 output; after: byte-identical with FrameMotion, hash recorded in the captions README.
- **One installation route for the other plugins (`references/companion-plugins.md`):** the offer to add FrameMotion, Toolbox, Open Assets or Creative Studio always named each plugin's own marketplace and said Studio needed three more marketplaces first, which next to Studio's single `framecore-works` marketplace installed a second copy. Now it installs from the marketplace FrameCut came from, Toolbox catalog entries from Toolbox's marketplace, as `INSTALL.md` already said.
- The old owner name "Motion Graphics" is now FrameMotion in `references/data-motion-and-feedback.md`, `references/editor-craft.md`, `assets/framecut/fc_render.py` and the captions README.
- Evidence: `python3 tools/check.py` in the Claude cloud sandbox. Codex and ChatGPT Work untested there by policy.

## 0.1.20 (2026-12-03)

- **Dense QA frames** (owner's OK 2026-12-03 for the Blind Eye "dense windows" item). New `framecut.py qa-frames <project> --bundle <render> --out <folder>` decodes frames from the delivered `video.mp4` (checked against the receipt and the current revision): a grid every 0.5 s over the whole film plus every frame within 0.5 s of each hard cut, transition, gap, the opening and the ending, in one FFmpeg pass. It writes the frames (720 px long side), labelled contact sheets per window and for the grid through the bundled board composer (frame number, time, the join marked on its frame) and `qa-frames.json` with hashes; `--every`, `--window` and `--step` change the density, at most 4,000 frames. Extraction is not a review: `SKILL.md`'s final-review step and `layered-work.md` (layer 8) say to look at every sheet before recording `review`.
- **Back-timed music** (same OK; editor craft "Hit the ending"). New `framecut.py backtime-music <project> --sequence <id> --asset <music> --out <plan> --ops-out <ops>` starts a track early so its real ending (the last sound above -50 dBFS) lands on the sequence end or `--end-frame`, cutting the head instead of fading the tail. With `--beats` (a `beats` grid of the same file) the entry moves to the next beat, at most one frame early; the cut entry gets a gain ramp (3 frames on a beat, 0.5 s otherwise) and the ending never fades. `--land-at` lands another moment (the final hit) and lets the tail ring on. A short track starts late and warns; other music in the span is flagged. It writes one reviewed `set_audio` operation and saves nothing. `editor-craft.md`, `layered-work.md` (layer 5), `SKILL.md` and the runtime README name it.
- Evidence: `python3 tools/check.py` in the Claude cloud sandbox; 8 new tests (back-timing arithmetic with and without a beat grid, short track, landing on a hit, event replacement; the dense frame plan; frames decoded from a real render match the right frame; audible end skips trailing silence); a 9:16 sheet inspected by eye. Listening to a back-timed entry on real music `NOT_RUN`; Codex and ChatGPT Work `NOT_TESTED (by policy)`.

## 0.1.19 (2026-12-03)

- **Render receipt says whether loudness stayed linear** (owner OK 2026-12-03 for the loudness item of the 2026-11-30 motion research handover). The mix stage sets a deliverable's `lufs` with two-pass `loudnorm` and `linear=true`, but ffmpeg silently falls back to dynamic compression when the linear gain would break the -1.5 dBTP ceiling or the 11 LU range. The second pass now prints its JSON; `receipt.json` carries `technical.loudnorm_mode` (`linear`, `dynamic`, or null without a target or from an older cache), and `dynamic` adds the non-fatal warning `loudness_dynamic` (lower the mix peaks or the music, then render again). The delivery gate for any master, also one not rendered here, is Toolbox 1.19.0's `audio_gate.py master` (-14 LUFS, true peak <= -1 dBTP).
- Evidence: new test `test_loudness_target_records_loudnorm_mode`; `python3 tools/check.py` in the Claude cloud sandbox. Real client footage `NOT_RUN`; Codex and ChatGPT Work `NOT_TESTED (by policy)`.

## 0.1.18 (2026-12-03)

- **Readiness command in `capabilities.json`** (deep review of 2026-12-02, item 5). The shared contract `framecore-task.schema.json` requires `readiness_command` for every capability; FrameCut's entry had none, so a caller could not ask it whether the host is ready. It now names the existing offline probe `python3 skills/framecut/assets/framecut/framecut.py capabilities` (reports FFmpeg, FFprobe, filters, H.264/AAC and Pillow; installs nothing). `tools/check.py` now fails when a capability lacks a field the shared contract requires or when its readiness command names no packaged script.
- Evidence: `python3 tools/check.py` in the Claude cloud sandbox (the new check failed before the fix); Codex and ChatGPT Work `NOT_TESTED (by policy)`.

## 0.1.17 (2026-12-02)

- **Render disk check follows the real need** (deep review K-2, 2026-12-02). `render` refused to start unless 2 GiB were free (the default `max_disk_mb` cache budget was also used as a free-space floor), so even a few-second preview failed on a small cloud disk. Now `fc_render.estimate_render_bytes` estimates what one render writes from the deliverable size, the length, each clip's own source bit rate (CRF 16 yuv444p cache stages, the assembly, the delivery), overlays, 24-bit audio stages and fixed overhead, with a 1.5 x margin; a 60 s 1080x1920 film from 16 Mbit/s phone footage comes to about 1.4 GB. `render` stops with `resource_limit` only when free space is below that estimate, naming both figures in MB; when free space is below the budget but covers the estimate, the render goes ahead and the result and `receipt.json` carry `disk.status: "low_headroom"` with a note. `max_disk_mb` remains the cache budget (at least 64 MB). Two new tests: the gate passes a render with headroom below the budget and stops one below the estimate without publishing, and the estimate grows with frame size, length and source bit rate.
- Evidence: `python3 tools/check.py` in the Claude cloud sandbox; the bit-rate factors measured with libx264 on 1080x1920 synthetic footage. A render on a nearly full real disk `NOT_RUN`; Codex and ChatGPT Work `NOT_TESTED (by policy)`.

## 0.1.16 (2026-11-29)

- **Render without libass** (two independent audits, 2026-11-29; Gemini F-01 reproduced with an FFmpeg that lacks the `ass` filter: 30 failures and errors in 4 suites, including a lock-timeout cascade). `render` and preview stills required libass for every edit, although only burned captions and titles use it; Homebrew's FFmpeg on macOS has none. Now the `ass` pass runs only when the ASS document has events: text-free edits render and preview without libass, and an edit with burned text stops before the render lock with a clear `missing_capability` message (install an FFmpeg that lists `ass`, or turn burned text off; SRT/VTT are still written). The 7 tests that burn text skip with that reason on such a host, and a new test simulates the missing filter on every host.
- **Task result for callers** (audits F-07 and F-022): new `framecut.py task-result <project> --bundle <render> --out <file> [--request <request.json>]` writes a `framecore-task-result/1` from a bundle that `verify` accepts: every file re-hashed, the plugin version from `plugin.json`, project sources and matching request inputs as inputs, an unreviewed film `partial` with the review listed as unexecuted. Creative Studio's `companion_intake.py` accepts it against the request (checked locally). `SKILL.md`'s companion line names the command.
- **Docs drift**: README version and handover link, the requirements line (libass only for burned text, Whisper base, the core needs no account while the reel rebuild's paid routes are optional), the single-marketplace Claude Code and Claude apps routes in `INSTALL.md`, shader transitions credited to FrameMotion, the `--fast` description in `AGENTS.md`, the root changelog, and a neutral source line in `reference-reel-rebuild.md`.
- Evidence: `python3 tools/check.py` in the Claude cloud sandbox, plus all suites with a no-libass FFmpeg shim. macOS run `NOT_RUN`; Codex and ChatGPT Work `NOT_TESTED (by policy)`.

## 0.1.15 (2026-11-27)

- **Choosing the route for a 1:1 rebuild** (owner's handover section 13, 2026-11-27). `references/reference-reel-rebuild.md` gains "Choosing the route": Recast (person swap, no audio input, original sound returned) for a person-only change; Recast, a voice and video-to-video lip-sync for a new dialogue; start frames and clips for new scenery or props. Lip-sync prices on fal dated 2026-11-27, cost comparison A/B for 16 shots, a warning that VEED dubbing clones the original voice (never on someone else's or a celebrity's footage). Recast's price unit and lip-sync on cartoon 3D faces stay unconfirmed; a test only after the user's yes.
- Evidence: `python3 tools/check.py` in the Claude cloud sandbox; FrameCut's run `NOT_RUN`; Codex and ChatGPT Work `NOT_TESTED (by policy)`.

## 0.1.14 (2026-11-27)

- **Rebuilding a client's reel 1:1 from a reference** (owner's client handover 2026-11-27). New `references/reference-reel-rebuild.md`: free breakdown (ffprobe, `scdet` cut list, stills, Whisper dialogue table, natural translation), start frames and reference-to-video clips one at a time, voices fitted to the mouth, mix to -14 LUFS with a fixed gain, the edit on the reference's cut times, per-shot RIFE (job used rife-v4.6; Toolbox defaults to the TNTwise fork's rife-v4.26), watermarked 540p preview, costs and checklist. Limits stated: client's rights, own or fictional characters, no real likeness or copied logos, soundtrack licence and Content ID warning, each paid step after a yes with its cost, no patching of a finished clip. The owner's scripts (`fit3.py`, `eq_match.py`, `rife-v6.sh`, `montaz-vN.py`) are not in the repository; the page describes their steps. One SKILL.md bullet routes to it.
- Evidence: `python3 tools/check.py` in the Claude cloud sandbox; the process itself `PASS_REPORTED` by the owner, FrameCut's run of it `NOT_RUN`; Codex and ChatGPT Work `NOT_TESTED (by policy)`.

## 0.1.13 (2026-11-27)

- **RIFE in the cloud and rules from real use** (the owner's cloud handover 2026-11-27, together with Toolbox 1.18.1). "Smoothing and slow motion" in `references/companion-plugins.md` adds: one shot per run, captions and watermarks after interpolation, the original sound unchanged, `-nostdin` in scripted shot loops, a v4 model for 24 to 60 fps, and the cloud path (Mesa's software Vulkan driver after a yes, CPU timings, prefer the Mac or a preview) with `minterpolate` as the faster, weaker fallback.
- Evidence: `python3 tools/check.py` in the Claude cloud sandbox; the cloud run is recorded in Toolbox 1.18.1. Mac run `NOT_RUN`; Codex and ChatGPT Work `NOT_TESTED (by policy)`.

## 0.1.12 (2026-11-27)

- **Slow motion and smoother footage with RIFE** (owner request 2026-11-27, together with Toolbox 1.18.0). `references/companion-plugins.md` gains a row and the section "Smoothing and slow motion": with Toolbox's `rife-interpolate` (RIFE frame interpolation, pinned TNTwise/rife-ncnn-vulkan release 20250112) FrameCut interpolates one trimmed shot in the fine cut, binds the result as a new source, and checks the frames with its `sheet` strip; without it `speed` and `fps` repeat frames and FrameCut offers the plugin once. One SKILL.md bullet; `editor-craft.md`, `mixed-source-footage.md` and the first-setup list point to it. Nothing is downloaded without the user's yes.
- **Fix:** the shader-transition row and the first-setup list named `gl-transitions` from Toolbox, which Toolbox removed in 1.16.0; they now point to FrameMotion, which bundles it.
- Evidence: `python3 tools/check.py` in the Claude cloud sandbox. A RIFE run on footage on the Mac `NOT_RUN` at release time; Codex and ChatGPT Work `NOT_TESTED (by policy)`.

## 0.1.11 (2026-11-19)

- **Link to FrameMotion's reel workflow, version 2** (owner messages 2026-11-19). `references/companion-plugins.md`: a reel built mostly from designed motion follows FrameMotion's five-stage workflow (music composed to firm times before the cut, contact sheet on the beats as the picture lock, 540p preview, render on request, quality loop); when it also uses footage, FrameCut cuts the footage to the accepted music grid and a change of scene length goes back to the music stage. The music note names FrameMotion's real CC0 instruments. One sentence in `references/layered-work.md`. No behaviour change in FrameCut's own tools.
- Evidence: `python3 tools/check.py` on the Mac. Codex and ChatGPT Work `NOT_TESTED (by policy)`.

## 0.1.10 (2026-11-19)

- **Ready motion assets through FrameMotion** (owner request 2026-11-19): one sentence in `references/companion-plugins.md` ("FrameMotion inside an edit") sends a request for a ready transition, lower third, grain or light-leak overlay or caption look to FrameMotion, which searches the HyperFrames registry first (FrameMotion 0.4.8, `ready-made-motion-assets.md`). FrameCut installs nothing itself. No new skill, no new dependency.
- Evidence: `tools/check.py` result in the pull request; Codex and ChatGPT Work `NOT_TESTED (by policy)`.

## 0.1.9 (2026-11-18)

- **YouTube outro fixes** (owner review of the day's work, 2026-11-18): the end-screen window no longer puts the speaker in the left two thirds, which collides with FrameMotion's subscribe circle in the lower left; the speaker stays clear of the planned slot boxes. The music-under-speech line now reads "a music bed about 15 to 20 dB under the speech", matching [editor craft](skills/framecut/references/editor-craft.md#sound-for-editors).

## 0.1.8 (2026-11-18)

- **Mixed-source footage** (owner request 2026-11-18, together with FrameMotion 0.4.6). New `references/mixed-source-footage.md` and one SKILL.md bullet: the ingest probe and what each field means (variable frame rate from phones, HLG or PQ HDR, untagged colour, rotation, 48 kHz), conform recipes (constant frame rate with Rec.709 tags, HDR to SDR tone-mapping, 9:16 reframe), choosing the timeline rate with 24 fps AI clips, stabilising client footage, cutting AI clips at their clean range and hiding the drift point, the talking-head layout with FrameMotion pieces, lip-sync limits (ITU-R BT.1359, EBU R37) and ducking, the map onto the eight editing layers and common editing mistakes. The compositing core is FrameMotion's `mixed-media-compositing.md`, linked rather than repeated.
- Evidence: the commands ran on synthetic clips with FFmpeg 6.1 in the Claude cloud sandbox; real client footage `NOT_RUN`; Codex and ChatGPT Work untested by policy.

## 0.1.7 (2026-11-18)

- **YouTube intro and outro in the edit** (owner request 2026-11-18, with FrameMotion 0.4.5): new `references/youtube-intro-outro-edit.md` and one SKILL.md paragraph: hook or cold open first (5 to 15 s, no logo or black frame), a 1.5 to 3 s title sting or none, chapters starting at the hook, the ending order (last content beat, a 2 to 4 s bridge naming the next video, a 15 to 20 s end-screen window with the element areas left clear), sound at the joins, Shorts loop endings and the layer each decision belongs to. Platform facts link to YouTube Help; measured numbers and inferences are labelled. The stings and end-screen graphics are built in FrameMotion.
- Evidence: `python3 tools/check.py` PASS in the Claude cloud sandbox; editing behaviour on real footage `NOT_RUN`; Codex and ChatGPT Work not tested by policy.

## 0.1.6 (2026-11-17)

- The workflow checkpoint field list in `SKILL.md` now includes the current `layer` that the layered-work reference already required (found in the Mac check of 0.1.5); test added.

## 0.1.5 (2026-11-17)

- **Layered work** (owner rule 2026-11-17, mandatory): an edit is built one layer at a time (assembly, rough cut, fine cut, picture lock, sound, colour, captions, QC of the exported file) with a frame or listening check after each. A fix returns to its own layer and the layers above it are checked again; each layer is its own revision or pass; only a very short simple job may take one pass, with the reason in the plan. New `references/layered-work.md`, a short rule in `SKILL.md`, a pointer in the editor-craft stage table and `tests/layers_test.py`. Unverified in ChatGPT Work and Codex (NOT_RUN).

## 0.1.4 (2026-11-17)

- **Earshot through FrameMotion** (owner approval 2026-11-17 after the FrameMotion, Studio and FrameCut cooperation test of 2026-11-17): FrameMotion 0.3.0 bundles Earshot, but FrameCut said Earshot came only through Toolbox, so with FrameCut and FrameMotion and no Toolbox the sound work fell back to FrameCut's own mix. `SKILL.md` and the companion reference now use FrameMotion's bundled copy when Toolbox is absent; both copies share one engine in `~/.framecore-works/earshot`.
- **Motion return formats**: the FrameMotion section asks for straight alpha as ProRes 4444 in a .mov and opaque pieces as H.264, because FrameCut reads no VP9 alpha (seen in the test: a VP9 WebM with alpha was ingested with `has_alpha: false`).

## 0.1.3 (2026-11-14)

- **Fixed welcome on a bare invocation** (owner request and approval 2026-11-14): `skills/framecut/assets/startup-welcome.en.md` holds the approved English text (what FrameCut does, six capabilities, storyboard approval before the final render, three numbered examples, closing question; no link to another plugin). `SKILL.md` embeds the same text in a "Welcome" section: output it alone, copied exactly in English or translated in full, then ask the first missing standalone-brief question after the answer. `tests/welcome_test.py` checks the embedded copy is byte-identical to the asset.

## 0.1.2 (2026-11-13)

- **Captions readable on a phone** (owner test 2026-11-13): the renderer keeps captions at least 4.5 % of the frame height in a vertical film and 4 % in a landscape one, and reports `caption_size_raised` when a sequence asked for less; the readability reference says to shorten or split a cue instead of shrinking it.
- **Whisper base for non-English speech**: first setup offers the pinned multilingual base model (SHA-256 recorded) next to tiny, because tiny garbles Polish words and word times.

## 0.1.1 (2026-11-13)

- **Music for reels and social films** (owner decision 2026-11-13): a bed composed in code comes first, because platforms mute or claim library music even under CC BY; the user is warned before someone else's track is used; about -14 LUFS with the peak below -1 dB.
- Installation guide: FrameCut's only marketplace is `framecut`; Creative Studio 1.180.0 installs it from there as a dependency; how to replace an older `framecut@framecore-works` copy. The Studio install route says which marketplaces to add first.
- The readable hold rule is credited to FrameMotion's motion craft, not to Studio.
- Repository check prints the end of a failing test's output.

## 0.1.0 (2026-11-12)

First release of FrameCut, a complete standalone video editing plugin, which Creative Studio can also use as its editing companion.

- One skill, `framecut`: interview and standalone brief, media analysis, draft transcription and script alignment, typed edit operations on one versioned project, full storyboard before the final render, review records and delivery readiness.
- Edit engine `framecut.py` with 14 modules: cuts, crossfades and dips, speed and freeze frames, J/L cuts, per-format framing, keyframes, 13 versioned picture and audio effects, word-timed captions, music ducked under speech, loudness targets, long renders as resumable jobs.
- Captions and subtitles method (`captions/CAPTIONS.md`) with readability defaults, platform caption specs, talking-head formats and the `captions.py` tool (check, convert, build, contract import, burn-in).
- Editor craft, editor handoff (EDL, OTIO, CSV, relink map), moment roles and clips, data-led feedback.
- First setup: tool check (Python, Pillow, FFmpeg with libass, PyWhisperCpp and the pinned Whisper tiny model, optional OpenTimelineIO) and one numbered question offering FrameMotion, Toolbox (Earshot, shader transitions), Open Assets and Creative Studio; nothing is installed without the user's pick.
- Bundled fonts (OFL), its own board composer and caption renderer, so FrameCut needs no other plugin.
- Shared `framecore-task-result/1` contract schema, byte-identical with Studio, FrameMotion, Toolbox and Open Assets.
- Tests: 8 suites (engine, editor, development commands, pixel effects, scripted edits, audit, editor export, captions).
