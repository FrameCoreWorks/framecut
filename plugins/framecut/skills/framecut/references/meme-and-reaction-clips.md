# Meme inserts and reaction clips

Read this when an edit wants a meme-style reaction beat: a zoom punch on a face, a freeze with "*record scratch*", words that slam in, a caption meme, a "3 hours later" card, pixel sunglasses, or a famous reaction clip from a film, show or viral video.

There are three sources. Tell them apart on every job and record which one each beat uses:

1. **FrameCut's own moves on the user's footage** (zoom punch, shake, freeze, speed ramp): native operations, no licence question.
2. **Our own drawn inserts** from FrameMotion's meme inserts engine (nine overlays: `slam-text`, `impact-caption`, `time-card`, `focus-lines`, `pixel-shades`, `doom-vignette`, `pointer-label`, `question-marks`, `record-scratch`). They are FrameCore Works' own drawing, fine for clients and ads. When `framemotion:framemotion` is in the skill list, request them through a `motion-request` (FrameMotion: `references/meme-inserts.md`); when it is not, say once that drawn inserts come from FrameMotion, offer it as in [companion plugins](companion-plugins.md), and meanwhile use native text events (`animation: pop`) and the moves below.
3. **Famous reaction clips** (someone else's film, show or viral video), from the user or from Vlipsy. Those belong to their owners, and nobody grants a licence for them. Creators use them all the time, and platforms often let them through or only claim the money, so this is the user's call. FrameCut places them when asked and never presents them as licensed.

## Native reaction moves

All of them land on the word or cut they react to, within 2 frames, never before it:

- **Zoom punch:** clip keyframes `zoom` from 1 to 1.25 to 1.4 over 3 to 5 frames (`smooth`), held for the reaction, and back with a cut rather than a slow zoom-out. Set `pan_x`/`pan_y` on the face.
- **Shake:** for 6 to 10 frames, key `x`/`y` offsets of about ±0.01 with `hold` easing, a new value every 2 frames, decaying to 0.
- **Freeze:** `freeze_frame` for 1 to 1.5 s on the moment, with the `record-scratch` insert or a text event on top. The source sound stops; a scratch or impact goes on the `sfx` bus.
- **Speed ramp:** `set_speed_curve` that drops to 0.3 to 0.5 for the reaction and comes back on the next beat.

One reaction beat every 8 to 10 s at most. Keep words inside the deliverable's safe area, and check the composite with `preview-frame` at the beat.

## Placing a drawn insert

Ask FrameMotion for the insert with the event's local duration, FPS and `alpha: "straight"`, and say which insert, which words and where the target point is (`x`/`y` read from a `preview-frame` at that moment). Ingest the returned ProRes 4444 file, bind it with `attach-motion --request`, and place it as an overlay with `rect: [0,0,1,1]` and `alpha: "straight"`. `time-card` covers the frame and goes in as an opaque clip. Its sound comes back as a separate WAV with frame positions: place it on the `sfx` bus and let the music duck under it (`duck_db`, about -6 dB).

## Famous reaction clips: Vlipsy and clips the user brings

[Vlipsy](https://vlipsy.com) is a library of short reaction clips with sound (films, shows, viral videos), with an official MCP server at `https://mcp.vlipsy.com/mcp` (five read-only tools: search, tags, trending, favourites, one clip by id). Its terms say it does not own the clips and offers them under US fair use; use is the user's responsibility; scraping the site or downloading the library in bulk is forbidden. So FrameCut never downloads from the Vlipsy website: it uses the MCP when the user has connected it, or a clip the user supplies.

**When the user is told about it** (one rule for Creative Studio, FrameMotion and FrameCut):

1. **Never at installation or in the welcome.**
2. **At the moment of need, once:** the user asks for a meme or reaction clip, or the edit plan has a reaction beat a famous clip would suit, and no Vlipsy tool is in the session. Offer it in one short message, in the user's language: what it is; what it takes (a connector and a Google sign-in; free gives watermarked 480p clips, Vlipsy Pro, paid on their site, gives HD without the watermark); how (Claude apps: Settings, Connectors, Add custom connector, name Vlipsy, URL `https://mcp.vlipsy.com/mcp`; Claude Code: `claude mcp add --transport http vlipsy https://mcp.vlipsy.com/mcp`, then `/mcp`, pick Vlipsy and sign in); and the alternative right now (a native move or a drawn insert).
3. **Declined or ignored:** never offer it again in this conversation, and record the answer in the project's brief notes so later sessions do not ask. Use a native move or a drawn insert.
4. **Connected:** use it. Search with the user's words, show three to five candidates (title, source, length, link), let the user pick, and use the media link the tool returns for that one clip.
5. **Client work, ads and paid promotion:** before the clip goes into the edit, say once, in one sentence, that it has no licence and that platforms can mute, claim or block it. Offer a drawn insert instead. The user decides; do not repeat it.

**Recording it:** ingest every third-party clip with its rights stated, never left `unknown`: `--rights "third-party, not licensed (user's choice)"` and `--provenance "vlipsy:<clip link>; original: <source the clip names>"` (or `"user-supplied; original: <source>"`). The delivery report lists these clips.

**Placing it:** cut it to the reaction itself (usually 1 to 3 s). Either cut to it full frame, or play it as a picture-in-picture overlay near the subject (`rect` about `[0.55,0.2,0.4,0.25]` on 9:16, inside the safe area) with its own sound on the `sfx` bus and the music ducked under it, then cut back on the next beat. A free Vlipsy clip is watermarked and 480p: say so, keep it small (picture-in-picture) rather than full frame, and never crop or blur the watermark away.
