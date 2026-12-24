# First setup

FrameCut is complete on its own and needs no other plugin. Other FrameCore Works plugins can add to it; they are offered once, as a question, and installed only on the user's answer (owner decision 2026-11-12: the plugins stay standalone and complement each other when installed together; none requires another).

## When to run it

- In the conversation that installed FrameCut, as the installation guide's last step.
- When the user asks to configure FrameCut ("Configure FrameCut", in their language), or the host runs the plugin's setup action.
- Not on a bare invocation, a greeting or a direct task: those start the brief or the task. A direct task in the installing message is done first; setup is offered after it.
- **With Creative Studio**: when `framecore-work-creative-studio` is in the skill list and its own first setup runs in this conversation, Studio's setup already shows these plugins; skip step 3 here and say in one line that they are in Studio's list.

## Steps

The user is assumed to know nothing about plugins or terminals: say in one plain sentence what each step does, show no command unless asked, and report each result in one line.

1. **What can run here.** Say what FrameCut can do on this host: with no code execution, an edit plan, storyboard and editor handoff (Edit Pack); with code execution, the full edit and render. Where code runs, run `python3 assets/framecut/framecut.py capabilities` and report it in plain words.
2. **Tools for editing, one question if something is missing.** The edit needs Python 3.10+ with Pillow and FFmpeg/FFprobe with libx264, AAC, `xfade` and `loudnorm`, plus libass when captions or titles are burned into the picture ([the tool table](#tools)); Homebrew's FFmpeg on macOS has no libass, so say so before a captioned render and offer a build that lists the `ass` filter, while text-free edits and SRT/VTT files work without it. Speech-to-text needs PyWhisperCpp and the multilingual Whisper tiny model; offer the base model instead of tiny in the same question when captions will be shown or the speech is not English (Polish included): on an 80-second English interview tiny wrote "has" for "hasn't" and a "slushy body" for a celestial one where base was right, for 8 more seconds of work (2026-12-23), and it turns non-English words into near-misses and shifts word times by up to a second (owner test 2026-11-13); when people are on screen, name onnxruntime in the same question; an editor's OTIO file needs OpenTimelineIO. When something is missing, list it in one message with what it is for and what will be written, and install only after the user's yes, into a folder of this conversation (`S=${TMPDIR:-/tmp}/framecore-session`: a venv in `$S/python/framecut`, the model in `$S/models`, `FRAMECORE_WHISPER_MODEL` pointing to it). Never change the system Python or a project lockfile, and keep anything that already works.
3. **Plugins that add to FrameCut, one question.** Check the skill list for each plugin below under any of its [names by host](companion-plugins.md#names-and-installation). Show the ones that are not installed as one numbered list, short enough to read on a phone, one line each on what it adds to FrameCut, then ask: "Which numbers do you want? You can say all, none, or ask about one number." Say in the same message what will be written: the chosen plugins through this host's plugin manager, Toolbox first when an entry needs it; nothing is uploaded. When everything is installed, say so in one line and skip the question.
4. **Install what was picked**, one by one, through the host routes in [names and installation](companion-plugins.md#names-and-installation), and report each as installed, waiting for the user's step (Claude apps, Work without Plugin Creator) or not available on this host. Earshot's engine is a separate step: after Toolbox is installed, relay Toolbox's own tier question ([Earshot through Toolbox](companion-plugins.md#earshot-through-toolbox)). A new conversation lists newly installed skills.
5. **Done.** Say in one line that setup is finished and how to start: send the footage and say what the film is for, or call FrameCut for its brief.

The picked numbers are the consent for those items only. Never install anything that was not picked, never repeat a declined offer in later conversations unless the user asks, and keep FrameCut's own route for every step whose plugin is missing.

## The list

1. **FrameMotion**: designed motion inside the edit (animated titles, kinetic type, data animation, logo endings, shader transitions) rendered and placed on FrameCut's timeline.
2. **FrameCore Works Toolbox**: Earshot for sound (effects placed on the cuts, sound kits, loudness check before delivery), and `rife-interpolate` for smooth slow motion and frame-rate changes of footage (RIFE, downloads its program once after your yes).
3. **FrameCore Open Assets**: free stills, b-roll pictures, music, ambience and sound effects with verified licences and provenance.
4. **FrameCore Works Creative Studio**: briefs, scripts, copy, storyboards, campaigns and prompts around the edit; with it, Studio leads the project and FrameCut edits.

## Tools

| Tool | Needed for | Check | Pinned source |
| --- | --- | --- | --- |
| Python 3.10+ and Pillow | every edit, storyboard and render | `framecut.py capabilities` | host Python or a session venv |
| FFmpeg and FFprobe with libx264, AAC, `xfade`, `loudnorm`; libass for burned captions and titles | decode, cut, mix, encode; libass draws burned-in text | `ffmpeg -hide_banner -filters` lists `xfade` and `loudnorm`, and `ass` for burned text | host package manager (Homebrew's `ffmpeg` has no libass: render without burned text, or install a build that lists `ass`) |
| PyWhisperCpp | draft speech-to-text and word times | `python -c "import pywhispercpp.model"` | PyPI `pywhispercpp==1.5.1` in a venv |
| Whisper tiny (multilingual, `ggml-tiny.bin`) | the model PyWhisperCpp reads | SHA-256 `be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21` | `https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-tiny.bin` |
| Whisper base (multilingual, `ggml-base.bin`, 148 MB), for captions and non-English speech | a more accurate draft transcript | SHA-256 `60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe` | `https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-base.bin` |
| Whisper small (multilingual, `ggml-small.bin`, 488 MB), optional: speech with fillers and restarts, or when `base` returns a line that does not make sense | in one interview `base` joined two sentences and turned "might not have. He cared about me" into its opposite; `small` heard both (2026-12-24) | SHA-256 `1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b` | `https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-small.bin` |
| Alignment runtime (optional): numpy, torch, transformers | `align-words`: word boundaries on the actual sounds for kinetic or karaoke captions; offered only when the user wants captions timed to the word | `python -c "import torch, transformers"` | PyPI `torch==2.8.0` (CPU build; the macOS wheel is about 74 MB), `transformers==4.57.1`, `numpy` in its own venv (`$S/python/align`) |
| Polish alignment model `jonatasgrosman/wav2vec2-large-xlsr-53-polish` (Apache-2.0, 1.26 GB) | the model `align-words` reads for Polish speech | SHA-256 of `pytorch_model.bin` `1bd2a29f3b6093cc7a0f9ad39d56b5b11ae00f588878035e117e379dd3c204a6` | `https://huggingface.co/jonatasgrosman/wav2vec2-large-xlsr-53-polish/tree/6b1cea36bd8bc5f65ec8081667cd9c0207d51970`: `config.json`, `preprocessor_config.json`, `vocab.json`, `special_tokens_map.json`, `pytorch_model.bin` into one folder |
| English alignment model `jonatasgrosman/wav2vec2-large-xlsr-53-english` (Apache-2.0, 1.26 GB) | the same for English speech; it heard sung words over music where the smaller `facebook/wav2vec2-base-960h` heard nothing (2026-12-11) | SHA-256 of `pytorch_model.bin` `7b7688644eeefe1f5760bb4c4a61d085793a3740159fdbf19fd37c5d4f3729bf` | `https://huggingface.co/jonatasgrosman/wav2vec2-large-xlsr-53-english/tree/569a6236e92bd5f7652a0420bfe9bb94c5664080`: the same five files |
| onnxruntime and numpy (optional, about 25 MB to download) | finding faces: 9:16 crops that keep the speaker, captions that stay off the face, closed eyes at a cut, the smile of a take, who talks; cleaning a recorded voice; the models themselves ship with FrameCut | `python -c "import onnxruntime"` | PyPI `onnxruntime==1.29.0`, `numpy` in the session venv |
| OpenTimelineIO (optional) | `.otio` round-trip check for an editor | `python -c "import opentimelineio"` | PyPI `opentimelineio==0.18.1` in a venv |

An English-only `*.en` model is not a substitute for the multilingual one. The alignment runtime and models are a separate, larger download (about 1.3 GB per language plus torch): ask for them only when word-timed captions are wanted, say the size, and never use WhisperX's own package, whose speaker-detection dependency sends usage data by default. A hash mismatch is a blocker: keep the file, report it and do not use it.

## Evidence

Record what ran on which host. The tool check, the question and installs on Claude apps, Codex and ChatGPT are NOT_RUN until a run on that host is reported.
