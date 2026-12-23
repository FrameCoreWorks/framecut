# One film, several engines

Read this when a film combines footage with designed pieces, or designed pieces from more than one engine (HyperFrames, Remotion, three.js, a painterly or diagram kit, generated shots). Using several is a strength: each does what it is best at. It fails in one way, and viewers feel it at once: the parts look as if they came from different films.

## Choose engines by moment, not by film

List the moments first, then ask of each: what must the viewer see here, and what draws that best? Real people and places: footage. Exact words and numbers, interface, type: HTML or React. Depth, light, a camera flying through: 3D. Hand-made feeling: the illustrated kits. Something impossible to film: a generated shot. Reasons to stay with one: the film is under about 15 seconds, or the second engine would serve a single moment that the first can do nearly as well. Two or three are usually enough; every added one costs one more seam.

FrameMotion chooses the engine inside its own pieces; FrameCut decides which moments are designed at all, and holds the film together. Without FrameMotion, FrameCut's native titles and moves follow the same card.

## The look card

Write it into the project `brief` as `look` after the rough cut and before the first designed piece. Every handoff carries it unchanged. With real values, no adjectives alone. A [project passport](passport-and-team.md#from-the-passport-to-the-look-card) fills it first; what you pick from the footage goes back into the passport:

| Field | Write down |
| --- | --- |
| Source of the look | the frame of the footage everything else must sit beside (clip ID and time), and the artist card when there is one |
| Colours | background, main, one accent, as hex values picked from that frame; where the accent may appear |
| Black and white | how dark black and how bright white are in this film: a pure `#000000` panel beside a lifted night shot is the most common giveaway |
| Type | family, weights, case, size of the largest and smallest text, where it sits |
| Movement | one easing family, how long an entrance takes, how fast the camera moves, which direction things travel |
| Light and depth | where the light comes from, soft or hard, how blurred the background is, how strong motion blur is |
| Texture | grain and softness; added once at the end, never inside a piece |
| Sound | the family of effects, how dry or roomy, what the music leaves free |
| Repeats | one shape, movement or sound that returns in footage and in designed parts |
| Never | two or three things that would break it |

## Make the seams invisible

- **Order:** footage cut first, then the card, then one designed still per engine beside its footage neighbours. Fix the card there, on stills, before anything moves.
- **Something crosses every join:** a colour, a shape in the same place, a direction of movement, a sound that starts before the picture. A whip or zoom with motion blur (`whip_*`, `zoom_in`) carries a move from footage into a designed piece.
- **Same clock:** pieces are made at the film's frame rate and exact length, start and end on held frames with a few spare frames where a transition needs them.
- **Same finish:** pieces arrive clean, without grain, vignette or their own grade. FrameCut then gives all clips, footage and designed, the same last `grade` and the same `grain`, so the texture lies over the whole film. A caption or logo that must keep its exact colour stays above it.
- **Same air:** a designed piece needs room sound or ambience under it like the shots around it, or the film seems to stop.

## Check it as one film

1. `check-colour --sheet` with footage and designed pieces together, in order. Squint: which one jumps out? It should be the one you meant.
2. `check-edit --sheet` for both sides of every join.
3. Cover the text and ask which pictures belong to another film. Show the sheet to fresh eyes when the job is worth it ([the blind look](edit-ideas.md#4-the-blind-look)).
4. A piece that sticks out goes back to its engine with one named difference ("black is `#000000`, the film's is `#0b0d12`"), not with "make it fit better".

A returned piece is never stretched, recoloured beyond the common grade or covered with an effect to hide a mismatch.
