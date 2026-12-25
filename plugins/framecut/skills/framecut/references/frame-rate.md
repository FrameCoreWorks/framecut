# Frame rate: choose it, say why, keep it changeable

A film file has one frame rate. FrameCut chooses it from the job; the user does not have to know the number. Say the choice in one plain sentence with the reason and the other option, for example: "25 frames a second, because that is how the interview was recorded; 50 if you want the graphics to move more smoothly." Do not stop to ask; go on with it, and change it when the user says so.

`plan-assembly` does this when the list has no `fps` (or `"fps": "auto"`): it returns `fps_choice` with the sentence and the other options. For a question before the edit exists:

```bash
python3 assets/framecut/frame_rate.py interview.mp4 broll.mov --place instagram
python3 assets/framecut/frame_rate.py interview.mp4 --motion fast
```

## The rule

| The film | Rate | Why |
|---|---|---|
| Cut from recordings | The rate of the recording seen longest | Every picture is shown once |
| Recordings with fast graphics or interface animation over them (`"motion": "fast"`) | Exactly double: 25 → 50, 30 → 60, 24 → 48, 29.97 → 59.94 | The graphics move smoothly and every camera picture is shown exactly twice |
| Recordings at 24 or 25 for Instagram (`"place": "instagram"`) | 48 or 50 | Instagram asks for at least 30 |
| Graphics, lyrics and titles that mostly stand | 30; 25 when they join material made at 25 | More pictures would only double the rendering |
| A hand, a cursor, a swipe, scrolling or travelling type, no recording | 60; 50 when they join material made at 25 | The movement is continuous, and steps show at its edges |
| Drawn poses, cut paper, stop motion | 24; 30 for Instagram | Drawings held for two frames |
| Television, or an order that names a rate | What the specification says, with its scan and field order | Take it from the station's own sheet |
| A film already accepted | Its own rate | Another rate moves the cuts by up to half a frame and changes the feel |

The user's own words win over all of this. When their choice shows recordings unevenly, do it and say what it costs: 25 in a 60 file shows pictures two or three times in turn, so slow pans pulse, while 50 is even. Never say that 60 is better as such: more pictures do not add detail to a recording, and a file at twice the rate takes about twice the rendering.

A new rate for an accepted film is a new version with its own sequence, never a change in place.

## What stays the same in seconds

Lengths, pauses, fades and beats are planned in seconds, so a film lasts the same at every rate. The limits that are written in frames (how early a cut may be on the beat, the pads around removed silence) are meant for 24 to 30 frames a second; at 48, 50 and 60 FrameCut multiplies them, so they last the same time. A number you type yourself is taken as it is.

## Mixed rates

- `frame_rate.py` and `plan-assembly` name every recording that does not fall evenly on the film. Look at its slow pans on a preview before the final render.
- A difference of 24, 25 and 30 is best met by choosing the rate of the longest recording and using the others in short or quiet shots ([mixed-source footage](mixed-source-footage.md#conform-recipes)).
- 23.976, 29.97 and 59.94 are the exact fractions 24000/1001, 30000/1001 and 60000/1001. Keep them; do not round them to 24, 30 or 60.
- Making new pictures between the recorded ones (RIFE) is a separate decision for one shot ([smoothing and slow motion](companion-plugins.md#smoothing-and-slow-motion)), not a way to choose a rate.

## What the services publish

Read on 2026-12-25; check again when a delivery depends on it. These are limits of the upload. How a service plays the film afterwards was not measured.

| Place | Frame rate | Source |
|---|---|---|
| Instagram reels | At least 30 | [Instagram Help](https://help.instagram.com/1038071743007909) |
| Facebook reels (publishing API) | 24 to 60 | [Meta for Developers](https://developers.facebook.com/docs/video-api/guides/reels-publishing) |
| TikTok (posting API) | 23 to 60 | [TikTok for Developers](https://developers.tiktok.com/docs/en/content-posting-api-media-requirements) |
| YouTube | The rate it was recorded at; 24, 25, 30, 48, 50 and 60 are common | [YouTube Help](https://support.google.com/youtube/answer/1722171) |
| Television | No common rate | The station's own sheet |
