# Several films from the same rushes

## 1. Find the turn

After `log-shots`, run `python3 assets/framecut/framecut.py find-shots job/project.json --query "smiles" --sheet checks/looks.jpg`. Substitute a detail or exact words from the recordings. Check the sheet if made and read around the hit on `read-speech`. A gap in the log may hide the best picture. Try `--unused` when looking for a way out of a rough cut.

A listener smiles **during** a question. A speaker corrects the month. A flower opens but the photo they mention is missing. Which of these could someone remember tomorrow? Which would be dishonest to imply? The correction belongs with the mistake. Moving that smile could make someone appear to laugh at a loss.

## 2. Make the choice visible

A precise brief takes priority. For proposals, offer two or three numbered directions in one reply, in the user's language. Give a viewer a reason to choose. Show how to mix compatible parts and flag a swap that would change the facts. When the user delegates the choice, recommend a direction briefly and build it.

Here are three cuts of those same recordings. Each block is one assembly list. Source times are in seconds. Substitute the real material and use the rate returned by the planner.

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

When building, save the chosen list as `plans/witness.json` and run the following from the skill folder, adjusting paths. Inspect warnings, timings and impact. Use the returned base revision for N. Apply again without `--dry-run` only after that check.

```sh
python3 assets/framecut/framecut.py plan-assembly job/project.json --spec plans/witness.json --out checks/witness.json --ops-out checks/witness.ops.json
python3 assets/framecut/framecut.py apply job/project.json --ops job/checks/witness.ops.json --base-revision N --reason "hold on the sister line" --dry-run
```

What would be lost if you dropped the most impressive shot? If another cut could answer the viewer's question better, give it a separate sequence and fresh paths. Repeat the plan and apply steps on the current revision. Compare the versions you actually made.

```sh
python3 assets/framecut/framecut.py compare-edits job/project.json --sequences witness,doubt,echo --out checks/compare.json
```

Here 1 and 3 share 83% of the shorter cut's source picture yet the long passages trade places. Check the edges, shared order and where the attention moves. Read `check-speech` in playback order. A changed voice over the same pictures can reverse the meaning without changing the comparison. Keep the stronger cut, even if it was the first. Respect picture lock.

## 4. The blind look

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
