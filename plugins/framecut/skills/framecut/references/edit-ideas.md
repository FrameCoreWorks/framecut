# Edit ideas: several directions, a step aside, a blind look

Read this when the user has footage and no idea, asks for proposals, hands over the decision, or when a rough cut works but feels ordinary. A user who brings a precise brief gets exactly that brief; at most one twist is offered beside it.

The first idea is usually everyone's first idea. In our own trial separate runs on one recording set aside the same obvious film and then proposed nearly the same alternatives. Studies of language models agree: many short ideas with an honest guess at how common each one is, ideas from ordinary people's viewpoints, and a deliberate second round for difference give a wider spread than one careful answer; a polished format too early narrows it (sources below).

## 1. Look for what only this footage has

Before any idea, list 8 to 12 concrete things from the sheets and the sound: an odd detail, a face, something that goes wrong, a contrast, two shots that match, a sound worth hearing alone, the strongest ending, and what is missing. An idea that would work with somebody else's footage has not used this list.

After `log-shots`, run `python3 assets/framecut/framecut.py find-shots job/project.json --query "smiles" --sheet checks/looks.jpg`. Substitute a detail or exact words from the recordings. Check the sheet if made and read around the hit on `read-speech`. A gap in the log may hide the best picture. Try `--unused` when looking for a way out of a rough cut.

In the example below a listener smiles **during** a question. A speaker corrects the month. A flower opens but the photo they mention is missing. Which of these could someone remember tomorrow? Which would be dishonest to imply? The correction belongs with the mistake. Moving that smile could make someone appear to laugh at a loss.

## 2. Many short ideas, then distance

1. Write at least twelve one-line ideas, no explanations. Beside each, how likely another editor with this material would offer it (0 to 100%).
2. Take several from ordinary people, not from "a creative": someone who was there, someone who works in it, someone who finds it boring, a child, the person it was made for. What would each of them show a friend first?
3. At least four must be under 10%. If none is, change what drives the film, not its decoration:

| | What drives the film | What it asks of the edit |
| --- | --- | --- |
| 1 | A question held open | show parts, answer late |
| 2 | One cut | the whole film prepares a single join |
| 3 | A sound | one real sound leads, the picture follows |
| 4 | The wrong genre, played straight | the grammar of one kind of film on the material of another |
| 5 | A rule | something is never shown, or only one thing is |
| 6 | Backwards | start with the result and ask how it came to this |
| 7 | Return | the same picture comes back and means something else |
| 8 | Two lines at once | two things that meet in the last shot |
| 9 | A voice over another scene | what is said and what is seen disagree or complete each other |
| 10 | One person's view | the edit knows only what they know |
| 11 | A list | numbered, counted or alphabetical, and one item breaks it |
| 12 | A letter | everything is addressed to one named person or thing |
| 13 | The part nobody films | before, after, waiting, cleaning up |
| 14 | One shot, left alone | almost no cuts; what happens inside the frame is the film |
| 15 | A mistake kept | the slip, the noise or the bad take is the point |
| 16 | A change of owner | the story belongs to an object, an animal, a place |

These are engines, not a menu for the user, and the best one may not be here.

4. **Let chance in.** You will reach for the same few engines every time, whoever asks. Draw three numbers with real randomness and write one idea for each, seriously, even when it looks wrong for this footage: `python3 -c "import random; print(random.sample(range(1, 17), 3))"`. At least one of the directions you bring must come from a drawn number, alone or crossed with another idea; draw again once only if all three truly cannot be made from this footage. Do not tell the user about the draw.
5. **Cross two distant ideas.** Take the engine of one and the subject, sound or ending of another. This is often where the good one is.
6. Cross out the common ones and every pair that shares an opening or an engine: that is one idea. Keep two or three, developed only now.

### Three films from the same rushes

Two people try to date a flower; alone on a porch one of them remembers the day it was planted and corrects the month; there is also a close shot of a hand by the bud. Here are three cuts of those recordings. Each block is one assembly list. Source times are in seconds. Substitute the real material and use the rate returned by the planner.

**1. Who was missing?** Open on two people trying to date a flower. Leave out the false start. As soon as we think we know the answer, see the questioner alone remembering the day they planted it. Cut back from the flower before “My sister was not there to see it.” Stay on the face. I'd pick this for family. It asks them to sit with a loss.

```json
{"sequence":"witness","clips":[
  {"asset":"pair","in":0.2,"out":10.72},
  {"asset":"porch","in":5.8,"out":16.12}],
 "cutaways":[{"asset":"hand","in":0.12,"at":14.4,"seconds":3.32}]}
```

**2. Which date?** Start on “March.” Keep the restart through “May” in one shot. Now hear the two people distinguish the first sighting from the planting. Lose the private ending. End on the flower while they mention the back of the photo. Identify this shot as an illustration. We never saw the photo and cannot settle its date.

```json
{"sequence":"doubt","clips":[
  {"asset":"porch","in":0.12,"out":10.2},
  {"asset":"pair","in":0.2,"out":10.72}],
 "cutaways":[{"asset":"hand","in":0.48,"at":16.6,"seconds":4}]}
```

With these 25 fps recordings append this operation to the generated operations list before the dry run. Match the title to the actual cutaway frames if the rate or trim changes. If illustration would still mislead, hold on the pair.

```json
{"op":"set_texts","sequence":"doubt","value":[
  {"id":"context","text":"Illustration","position":"bottom","size":0.056,"start":415,"duration":100,"animation":"none"}]}
```

**3. What survives?** Begin close to the bud with the porch voice already on the soundtrack. Bring in the speaker 4.08 seconds later, in sync. After the loss, end on the people who still have the picture. That changes the last feeling to company, at the risk of moving on too soon. You could swap in the continuous correction from 2 if the uncertainty matters more than the reveal.

```json
{"sequence":"echo","clips":[
  {"asset":"hand","in":0.32,"out":4.4,"mute":true},
  {"asset":"porch","in":9.2,"out":16.12,"mute":true},
  {"asset":"pair","in":0.2,"out":10.72}],
 "audio":[{"asset":"porch","bus":"dialogue","in":5.12,"out":16.12,"at":0}]}
```

## 3. Step aside

Do this after choosing the ideas, again on the first rough cut, and once before the final. Put the work down and look as someone who did not make it:

- What is the viewer supposed to feel or know at the end, in one sentence? Does this film do that, or something nearby that was easier?
- What if the best shot did not exist? If the film collapses, the idea is one shot; if nothing changes, the shot is decoration.
- Half the length? The end first? No text? No music? Which of these would be better, not only different?
- What would someone solve in a completely different way with the same material?
- What am I keeping because it took work?

If one answer looks better, build it as a second rough sequence in the same project (a list for `plan-assembly` costs minutes; name it for example `alt`) instead of arguing about it. `compare-edits --sequences main,alt` says whether it is another film or the same one with changes. Nothing changes, too, is a valid result: say why the first version stands.

When building, save the chosen list as `plans/witness.json` and run the following from the skill folder, adjusting paths. Inspect warnings, timings and impact. Use the returned base revision for N. Apply again without `--dry-run` only after that check.

```sh
python3 assets/framecut/framecut.py plan-assembly job/project.json --spec plans/witness.json --out checks/witness.json --ops-out checks/witness.ops.json
python3 assets/framecut/framecut.py apply job/project.json --ops job/checks/witness.ops.json --base-revision N --reason "hold on the sister line" --dry-run
```

```sh
python3 assets/framecut/framecut.py compare-edits job/project.json --sequences witness,doubt,echo --out checks/compare.json
```

Here 1 and 3 share 83% of the shorter cut's source picture yet the long passages trade places. Check the edges, shared order and where the attention moves. Read `check-speech` in playback order. A changed voice over the same pictures can reverse the meaning without changing the comparison. Keep the stronger cut, even if it was the first. Respect picture lock.

## 4. The blind look

A maker cannot judge their own favourite. `blind-pack` gives ideas (text), rough sequences or finished files neutral letters, keeps the names and intentions in a separate key, and writes two ballots with opposite reading orders, because what is read first tends to win (a 2026 study of language models judging video edits measured 35 points from order alone). Describe the viewer as a real person in a real moment. Skip it for a small job or when the user has already chosen.

If fresh viewers are available and the choice is open, put this in `job/items.json`. For proposals replace each `sequence` with `text` describing what we see and hear, with equal detail. Sequence sheets show selected stills and a sound summary. For rhythm or speech use `file` with a project-relative video path when a render is available.

```json
{"viewer":"someone outside this family","question":"What did the photograph tell you?",
 "items":[{"id":"first","sequence":"witness","intent":"Someone missed the moment."},
          {"id":"second","sequence":"doubt","intent":"There are two different dates to remember."},
          {"id":"third","sequence":"echo","intent":"Someone kept the picture."}]}
```

```sh
python3 assets/framecut/framecut.py blind-pack job/project.json --items items.json --out anonymous
```

Keep the key private. The user can share `anonymous/pack` with one independent viewer per reading order. Use fresh agents only on an explicit request for team mode. A maker can report observations as a self-check. Leave the ballots unanswered in that case. With the actual answers saved in the project, run

```sh
python3 assets/framecut/framecut.py blind-result job/project.json --pack anonymous --ballot first.json --ballot second.json --out checks/result.json
```

Compare what they understood with the intent before looking at rank. Disagreement or both picking the first thing shown can leave the choice open. Never present this as audience data.

## 5. Bring it to the user

Name the obvious film you set aside in one line. Then two or three directions, each in a few lines: a short name, what is on screen in the first three seconds, what drives it, the moment people will remember, source times, and its honest weak side. Recommend one.

Then make mixing easy. Many people do not invent from nothing but combine very well, so end with the parts as a short numbered list: openings (1, 2, 3), what drives it (A, B, C), endings (X, Y, Z), and one combination you like that is not on the list of directions. "2, A, Z" is a complete answer. When they mix, build that, and say if two parts pull against each other.

In a project with a [passport](passport-and-team.md), run `python3 assets/passport/passport.py shown "first direction in a few words" "second direction in a few words"` after showing them, chosen or not, and read `show` before offering more: a direction the user has already seen does not come back under a new name.

When the user has handed over the decision, choose, say in two sentences what and why, and build.

## Sources

Verbalized sampling (arXiv 2510.01171); prompting for idea variety with revision and ordinary-person personas (arXiv 2602.20408); order effect in judging video edits, MEDit-Bench (arXiv 2607.25300). Read 2026-12-23. Whether these ideas are better films is for people to say: NOT_RUN.
