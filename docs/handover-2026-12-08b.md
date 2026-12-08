# Handover 2026-12-08 (b): meme and reaction beats, FrameCut 0.1.24

Owner request 2026-12-08: creators drop meme reaction clips into their edits. After a review of Vlipsy (vlipsy.com) the owner chose on a decision card "Vlipsy przez MCP + własne wstawki": use Vlipsy only through its official MCP when the user connects it, plus our own inserts.

## Facts behind the rule

- Vlipsy's terms (2025-05-08): it owns none of the clips and offers them under US fair use; use is the user's responsibility; no scraping, no bulk download, no API without permission; the old API is halted.
- Official MCP `https://mcp.vlipsy.com/mcp`: five read-only tools, Google sign-in for every tier; free returns watermarked 480p, Pro (paid) HD.

## Done

- `references/meme-and-reaction-clips.md`: native moves (zoom punch, shake, freeze, speed ramp), FrameMotion's `meme-inserts` overlays (FrameMotion 0.18.0), famous clips with the shared offer rule and `--rights`/`--provenance` at ingest.
- `SKILL.md` bullet and a `companion-plugins.md` row.

## Next

- Creative Studio routes "meme insert / reaction clip" to FrameMotion and FrameCut and pins FrameCut 0.1.24 and FrameMotion 0.18.0.

## Evidence

`python3 tools/check.py` in the Claude cloud sandbox. Fresh-client behaviour `NOT_RUN`. Codex and ChatGPT Work untested there by policy.
