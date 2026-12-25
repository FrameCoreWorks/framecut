# Taste memory

What this user chose, rejected (with the reason) and already made, and rules they stated: one file in their home folder, `~/.framecore-studio/taste.json`, the same one Creative Studio reads. [`taste.py`](taste.py) is Creative Studio's, copied here byte for byte (a test holds its hash): change it there first. Python's standard library only, no network.

```bash
python3 taste.py card --medium film --brand "Example Watches"      # before the first idea; --brand only for a named brand
python3 taste.py add liked "opens on hands, the face comes later" --why "calm" --medium film --project harbour
python3 taste.py add rejected "zoom on every beat" --why "tiring" --about movement --medium film --project harbour
python3 taste.py add used "a repair ticket becomes the timeline" --brand "Example Watches"
python3 taste.py on --user-said "yes, remember it"                 # or: off
python3 taste.py list                                              # remove t3, export, import, forget --yes
```

- **Ask once, after useful work.** When the card says the user was not asked, give the ideas first. After their first real choice end the reply with one question: may I remember what you choose and reject? It stays in one file on this computer, nothing is sent, and it can be switched off or deleted. Then `on` or `off`. Never save first and tell later. "Remember that I like..." is already a yes.
- **It removes and tilts, it does not write the ideas.** The user's words now, the [passport](../../references/passport-and-team.md) and the brand come first. Leave out what was rejected for a reason that still holds and what was already made; keep one direction the card would not predict.
- **Say in a few words what you used** ("no zoom on every beat, as you asked last time"), so the user can correct it.
- **A note with `--brand` shows only for that brand.** Taste stays out of briefs, client files and handoffs unless the user asks.
- Each `--bar --picture` keeps a separate local copy in `bar/` beside the selected profile. Only attach a still the user wants to keep. The original stays where it is.
- `remove t3` deletes a verified copy after its last note goes away. Use `forget --yes` only when the user asks to delete that profile and its verified copies. If a warning appears, tell the user that pictures may remain. Old copies such as `bar/t1.png`, moved or changed files and links need manual review. Never clear the directory.
- `export` and `import` transfer notes without picture names or local ownership records. Use `export out.json --without-brands` to omit client notes. Nothing synchronizes by itself.
- A cloud computer is deleted after the session: keep the file in a private folder the user names (`--file` or `FRAMECORE_TASTE`) or give them the `export`. Never in a public repository.
- Skip it for an exact edit or a finished concept, and when Studio sent the task: Studio has read it.
