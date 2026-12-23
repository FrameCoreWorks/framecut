# Edit ideas: several directions, a step aside, a blind look

Read this when the user has footage and no idea, asks for proposals, hands over the decision, or when a rough cut works but feels ordinary. A user who brings a precise brief gets exactly that brief; at most one twist is offered beside it.

The first idea is usually everyone's first idea. In our own trial separate runs on one recording set aside the same obvious film and then proposed nearly the same alternatives. Studies of language models agree: many short ideas with an honest guess at how common each one is, ideas from ordinary people's viewpoints, and a deliberate second round for difference give a wider spread than one careful answer; a polished format too early narrows it (sources below).

## 1. Look for what only this footage has

Before any idea, list 8 to 12 concrete things from the sheets and the sound: an odd detail, a face, something that goes wrong, a contrast, two shots that match, a sound worth hearing alone, the strongest ending, and what is missing. An idea that would work with somebody else's footage has not used this list.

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

## 3. Step aside

Do this after choosing the ideas, again on the first rough cut, and once before the final. Put the work down and look as someone who did not make it:

- What is the viewer supposed to feel or know at the end, in one sentence? Does this film do that, or something nearby that was easier?
- What if the best shot did not exist? If the film collapses, the idea is one shot; if nothing changes, the shot is decoration.
- Half the length? The end first? No text? No music? Which of these would be better, not only different?
- What would someone solve in a completely different way with the same material?
- What am I keeping because it took work?

If one answer looks better, build it as a second rough sequence in the same project (a list for `plan-assembly` costs minutes; name it for example `alt`) instead of arguing about it. `compare-edits --sequences main,alt` says whether it is another film or the same one with changes. Nothing changes, too, is a valid result: say why the first version stands.

## 4. The blind look

A maker cannot judge their own favourite. `blind-pack` gives ideas (text), rough sequences or finished files neutral letters, keeps the names and intentions in a separate key, and writes two ballots with opposite reading orders, because what is read first tends to win (a 2026 study of language models judging video edits measured 35 points from order alone).

```json
{"viewer": "a parent scrolling on a phone in the evening, sound off",
 "question": "Which would you watch to the end?",
 "items": [
  {"id": "one-cut", "sequence": "main", "intent": "the empty table and the full one are the same evening"},
  {"id": "hands", "sequence": "alt", "intent": "nobody is seen, everybody is known by their hands"}]}
```

1. Describe the viewer as a real person in a real moment. For ideas write each `text` in the same length and tone, as what is seen and heard, with no praise and no reasons.
2. Each ballot goes to someone who sees only the `pack` folder: a fresh agent without this conversation where the host has one, or a person (the user can send the two folders to friends). Reading the pack yourself in the same conversation is not blind; when that is all there is, answer both ballots strictly from the pictures and call it a self-check.
3. `blind-result` puts the names back. Read `understood` beside `intended` first, then where people would stop, then the rank. A favourite that is misunderstood needs work. No clear winner is a real answer: ask the user.

Never present it as audience data. Skip it for a small job or when the user has already chosen.

## 5. Bring it to the user

Name the obvious film you set aside in one line. Then two or three directions, each in a few lines: a short name, what is on screen in the first three seconds, what drives it, the moment people will remember, source times, and its honest weak side. Recommend one.

Then make mixing easy. Many people do not invent from nothing but combine very well, so end with the parts as a short numbered list: openings (1, 2, 3), what drives it (A, B, C), endings (X, Y, Z), and one combination you like that is not on the list of directions. "2, A, Z" is a complete answer. When they mix, build that, and say if two parts pull against each other.

When the user has handed over the decision, choose, say in two sentences what and why, and build.

## Sources

Verbalized sampling (arXiv 2510.01171); prompting for idea variety with revision and ordinary-person personas (arXiv 2602.20408); order effect in judging video edits, MEDit-Bench (arXiv 2607.25300). Read 2026-12-23. Whether these ideas are better films is for people to say: NOT_RUN.
