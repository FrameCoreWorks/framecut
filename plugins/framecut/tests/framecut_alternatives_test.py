"""compare-edits, blind-pack and blind-result: are the alternatives different films, and which one wins when nobody knows whose it is."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[1] / "skills/framecut/assets/framecut"
sys.path.insert(0, str(ENGINE))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fc_alternatives import blind_result, compare_edits  # noqa: E402
from fc_core import FrameCutError  # noqa: E402
from framecut_craft_test import project  # noqa: E402


def films(**cuts):
    base = None
    for name, clips in cuts.items():
        p = project(*clips)
        p["sequences"][0]["id"] = name
        base = base or p
        if base is not p:
            base["sequences"] += p["sequences"]
    return base


A = [{"source_in": n * 200, "duration": 50} for n in range(8)]


class Compare(unittest.TestCase):
    def pair(self, other, **k):
        return compare_edits(films(one=A, two=other), ["one", "two"])["pairs"][0]

    def test_the_three_lists_in_edit_ideas_cut_the_same_recordings_differently(self):
        from fc_assembly import plan_assembly
        from fc_core import apply_operations
        page = (ENGINE.parents[1] / "references/edit-ideas.md").read_text(encoding="utf-8")
        first, second, title, third, pack = [json.loads(block.split("```")[0]) for block in page.split("```json\n")[1:]]
        p = project()
        p["sequences"] = []
        cam = p["assets"]["cam"]
        cam["probe"]["fps"] = "25/1"
        p["assets"] = {name: dict(cam, sha256=digest * 64) for name, digest in zip(["pair", "porch", "hand"], "abc")}
        for spec in (first, second, third):
            plan = plan_assembly(p, spec)
            self.assertEqual(plan["fps"], "25/1")
            p, _ = apply_operations(p, plan["operations"] + ([title] if spec is second else []))
        _, illustrated, reveal = p["sequences"]
        text, insert = illustrated["texts"][0], illustrated["overlays"][0]
        for k in ("start", "duration"):
            self.assertEqual(text[k], insert[k])
        self.assertEqual(reveal["audio"][0]["source_in"] + reveal["clips"][0]["duration"], reveal["clips"][1]["source_in"])
        compared = compare_edits(p, [item["sequence"] for item in pack["items"]])
        self.assertEqual(compared["status"], "different")
        self.assertEqual(len(compared["pairs"]), 3)
        self.assertFalse(any(pair["same_opening"] or pair["same_ending"] for pair in compared["pairs"]))
        self.assertEqual(compared["pairs"][1]["shared_footage"], .83)

    def test_a_cutaway_replaces_footage_while_a_label_or_inset_leaves_it_visible(self):
        p = films(original=[{'duration': 100}], version=[{'duration': 100}])
        p['assets']['spare']['sha256'] = 'b' * 64
        seq = p['sequences'][1]
        cover = {'id': 'scene', 'asset': 'spare', 'anchor': {'clip': 'c1', 'offset': 0}, 'duration': 60, 'rect': [0, 0, 1, 1]}
        for layer, expected in ((cover, .4), ({**cover, 'rect': [0, 0, .5, .5]}, 1), ({**cover, 'alpha': 'straight'}, 1)):
            seq['overlays'] = [layer]
            result = compare_edits(p, ['original', 'version'])
            pair = result['pairs'][0]
            self.assertEqual((pair['shared_footage'], pair['same_opening'], pair['same_ending']), (expected, expected == 1, True))
            self.assertEqual(result['films'][1]['shots'], 2 if expected < 1 else 1)

    def test_a_second_cover_and_a_resumed_ramp_keep_their_own_source_clocks(self):
        from fc_time import visible_clips
        from fc_core import span_seconds
        from fractions import Fraction
        ramp = [{'frame': 0, 'speed': {'num': 1, 'den': 2}}, {'frame': 100, 'speed': {'num': 3, 'den': 2}}]
        p = films(a=[{'duration': 100, 'speed_curve': ramp}])
        seq = p['sequences'][0]
        full = {'asset': 'spare', 'rect': [0, 0, 1, 1]}
        seq['overlays'] = [dict(full, id='wide', start=10, duration=40), dict(full, id='detail', start=20, duration=10)]
        visible = visible_clips(p, seq)
        self.assertEqual([(e['id'], e['duration']) for e in visible], [('c1', 10), ('wide', 10), ('detail', 10), ('wide', 20), ('c1', 50)])
        self.assertEqual(visible[-2]['source_in'], 20)
        self.assertEqual(span_seconds(p['assets']['cam'], visible[-1], Fraction(25)), (Fraction(3, 2), Fraction(5, 2)))
        self.assertEqual(seq['clips'][0]['duration'], 100)

    def test_blind_sheet_shows_the_insert_and_counts_the_sound_only_once(self):
        from unittest.mock import patch
        from fc_alternatives import _draw_sequence
        p = project({'duration': 100}, {'duration': 100, 'transition': 25},
                    overlays=[{'id': 'listen', 'asset': 'spare', 'start': 10, 'duration': 20, 'rect': [0, 0, 1, 1]}])
        with patch('fc_alternatives._strip'), patch('fc_render.compile_project'), patch('fc_board.composed_frame') as frame:
            lines = _draw_sequence(p, None, 'main', None)
        self.assertEqual([call.args[-1] for call in frame.call_args_list], [5, 20, 65, 125])
        self.assertIn('4 shots', lines[0])
        self.assertIn('7.0 s', lines[-1])

    def test_a_trimmed_copy_is_the_same_film(self):
        r = self.pair([{**c, "duration": 40} for c in A])
        self.assertEqual((r["verdict"], r["same_opening"], r["same_ending"], r["shared_footage"]), ("same_film", True, True, 1.0))

    def test_the_same_take_does_not_mean_the_same_opening_or_ending(self):
        a = {"source_in": 3, "duration": 252}
        b = {"source_in": 145, "duration": 258}
        r = compare_edits(films(one=[a], two=[b]), ["one", "two"])["pairs"][0]
        self.assertGreater(r["shared_footage"], .4)
        self.assertEqual((r["same_opening"], r["same_ending"]), (False, False))

    def test_edge_comparison_follows_playback_speed_and_keeps_a_still_the_same(self):
        fast = {"duration": 100, "speed": {"num": 3, "den": 1}}
        other = {**fast, "source_in": 50}
        still = {"duration": 200, "freeze": True}
        r = compare_edits(films(one=[fast, still], two=[other, {**still, "duration": 5}]), ["one", "two"])["pairs"][0]
        self.assertTrue(r["same_opening"])
        self.assertTrue(r["same_ending"])

    def test_the_same_shots_in_another_order_are_another_version(self):
        r = self.pair(A[::-1])
        self.assertEqual((r["verdict"], r["shared_order"], r["same_opening"]), ("another_order", 0.0, False))

    def test_other_footage_is_another_film(self):
        r = self.pair([{"source_in": 5000 + n * 200, "duration": 50} for n in range(8)])
        self.assertEqual((r["verdict"], r["shared_footage"]), ("different_film", 0.0))

    def test_a_loop_does_not_fill_in_footage_it_never_shows(self):
        whole = [{"source_in": 0, "duration": 25}]
        loop = [{"source_in": 0, "duration": 10}] * 5
        for a, b in ((whole, loop), (loop, whole)):
            result = compare_edits(films(a=a, b=b), ["a", "b"])["pairs"][0]
            self.assertEqual((result["shared_footage"], result["verdict"]), (.4, "different_film"))

    def test_each_reprise_matches_once_in_playback_order(self):
        motif = [A[0], A[1], A[0], A[2]]
        copy = [{**c, "duration": 40} for c in motif]
        for a, b in ((motif, copy), (copy, motif)):
            result = compare_edits(films(a=a, b=b), ["a", "b"])["pairs"][0]
            self.assertEqual((result["shared_order"], result["verdict"]), (1, "same_film"))
        reverse = compare_edits(films(a=motif, b=motif[::-1]), ["a", "b"])["pairs"][0]
        self.assertEqual(reverse["verdict"], "another_order")

    def test_common_seconds_are_independent_of_splits_and_asset_names(self):
        whole = [{"source_in": 0, "duration": 50}]
        pieces = [{"source_in": 0, "duration": 25}, {"source_in": 20, "duration": 25}]
        result = compare_edits(films(a=whole, b=pieces), ["a", "b"])["pairs"][0]
        self.assertEqual(result["shared_footage"], .9)
        pieces[1].update(asset="spare", source_in=25)
        p = films(a=whole, b=pieces)
        self.assertEqual(compare_edits(p, ["a", "b"])["pairs"][0]["shared_footage"], 1)
        p["assets"]["spare"]["sha256"] = "b" * 64
        self.assertEqual(compare_edits(p, ["a", "b"])["pairs"][0]["shared_footage"], .5)

    def test_fast_music_repeats_count_as_shots_too(self):
        hits = [{"source_in": i * 25, "duration": 4} for i in range(8)]
        result = compare_edits(films(a=hits, b=hits[::-1]), ["a", "b"])["pairs"][0]
        self.assertEqual((result["verdict"], result["shared_order"]), ("another_order", 0))
        loops = [hits[0]] * 1000
        result = compare_edits(films(a=loops, b=loops), ["a", "b"])["pairs"][0]
        self.assertEqual((result["shared_order"], result["same_ending"]), (1, True))

    def test_brief_shared_flashes_do_not_hide_a_reversal_of_both_long_passages(self):
        a, b, *flashes = [{"duration": n, "source_in": i * 400} for i, n in enumerate([250, 250, 5, 5, 5, 5])]
        for n in (0, 1, 4):
            p = films(one=[a, b, *flashes[:n]], two=[b, a, *flashes[:n]])
            for order in (["one", "two"], ["two", "one"]):
                pair = compare_edits(p, order)["pairs"][0]
                self.assertEqual((pair["verdict"], pair["shared_footage"]), ("another_order", 1))
                self.assertLess(pair["shared_order"], .15)

    def test_a_hold_is_one_specific_picture_not_all_the_seconds_after_it(self):
        held = {"source_in": 0, "duration": 200, "freeze": True}
        for change, overlap in (({"duration": 25}, 1), ({"source_in": 50}, 0), ({"freeze": False}, 0)):
            p = films(a=[held], b=[{**held, **change}])
            self.assertEqual(compare_edits(p, ["a", "b"])["pairs"][0]["shared_footage"], overlap)

    def test_only_unmuted_music_counts_and_identical_files_can_have_different_ids(self):
        p = films(one=A, two=A)
        p["assets"]["copy"] = dict(p["assets"]["song"])
        first, second = p["sequences"]
        first["audio"] = [{"asset": "song", "bus": "music"}]
        def same():
            return compare_edits(p, ["one", "two"])["pairs"][0]["same_music"]
        for bus in ("dialogue", "sfx", None):
            second["audio"] = [{"asset": "song", "bus": bus}]
            self.assertFalse(same())
        second["audio"] = [{"asset": "copy", "bus": "music"}]
        self.assertTrue(same())
        second["audio"][0].update(asset="song", mute=True)
        self.assertFalse(same())

    def test_music_can_play_from_a_base_clip(self):
        clip = {"duration": 50, "source_in": 0, "bus": "music"}
        for change, shared in (({}, True), ({"mute": True}, False), ({"freeze": True}, False), ({"bus": "sfx"}, False)):
            p = films(one=[clip], two=[{**clip, **change}])
            self.assertEqual(compare_edits(p, ["one", "two"])["pairs"][0]["same_music"], shared)

    def test_needs_two_known_sequences(self):
        for names in (["one"], ["one", "nope"], ["one", "one"]):
            with self.assertRaises(FrameCutError):
                compare_edits(films(one=A, two=A), names)


KEY = {"labels": {"A": "scale", "B": "night", "C": "slow"}, "intents": {"scale": "the rocket is enormous"}, "orders": [["A", "B", "C"], ["C", "B", "A"]]}


def ballot(order, *ranked, **more):
    return {"order": order, "answers": [{"label": x, "rank": i + 1, "understood": f"about {x}", "stops_at": "never", "remembers": "a wheel"} for i, x in enumerate(ranked)], **more}


class Result(unittest.TestCase):
    def test_a_winner_in_both_orders(self):
        r = blind_result(KEY, [ballot(1, "B", "A", "C"), ballot(2, "B", "C", "A")])
        self.assertEqual((r["status"], r["winner"]), ("winner", "night"))
        self.assertEqual([i["id"] for i in r["items"]][0], "night")
        scale = next(i for i in r["items"] if i["id"] == "scale")
        self.assertEqual((scale["intended"], scale["understood"]), ("the rocket is enormous", ["about A", "about A"]))

    def test_whatever_was_read_first_wins_is_no_winner(self):
        r = blind_result(KEY, [ballot(1, "A", "B", "C"), ballot(2, "C", "B", "A")])
        self.assertEqual((r["status"], r["winner"]), ("no_clear_winner", None))
        self.assertIn("read first", r["note"])

    def test_one_order_only_is_not_enough(self):
        r = blind_result(KEY, [ballot(1, "A", "B", "C")])
        self.assertEqual((r["status"], r["winner"]), ("no_clear_winner", None))
        self.assertIn("one order", r["note"])

    def test_incomplete_ballots_are_refused(self):
        bad = ballot(1, "A", "B")
        ties = ballot(1, "A", "B", "C")
        ties["answers"][1]["rank"] = 1
        for b in (bad, ties, ballot(3, "A", "B", "C")):
            with self.assertRaises(FrameCutError):
                blind_result(KEY, [b])


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is missing")
class Pack(unittest.TestCase):
    def fc(self, root, command, *args, ok=True):
        run = subprocess.run([sys.executable, str(ENGINE / "framecut.py"), command, str(root / "project.json"), *args], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0 if ok else 2, run.stderr)
        return json.loads(run.stdout or run.stderr)

    def test_the_pack_hides_who_made_what(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=20", "-pix_fmt", "yuv420p", "-metadata", "title=secret", str(root / "a.mp4")], check=True)
            self.fc(root, "init", "--id", "cut")
            self.fc(root, "ingest", "--asset", "cam", "--media", "a.mp4", "--base-revision", "1")
            p = json.loads((root / "project.json").read_text())
            tick = p["assets"]["cam"]["probe"]["clock"]["den"]
            p["sequences"] = [{"id": "first-idea", "fps": {"num": 25, "den": 1}, "duration": 75, "clips": [{"id": f"c{i}", "asset": "cam", "start": i * 25, "duration": 25, "source_in": s * tick} for i, s in enumerate((2, 9, 15))],
                               "texts": [{"id": "t", "text": "Hello", "start": 0, "duration": 25}]}]
            (root / "project.json").write_text(json.dumps(p))
            items = {"question": "Which would you watch to the end?", "viewer": "a parent on a phone", "items": [
                {"id": "first-idea", "sequence": "first-idea", "intent": "a greeting"}, {"id": "film-b", "file": "a.mp4"}, {"id": "words", "text": "A wheel turns. Only at the end we see what it carries."}]}
            (root / "items.json").write_text(json.dumps(items))
            r = self.fc(root, "blind-pack", "--items", "items.json", "--out", "blind")
            self.assertIn("Sequence sheets show stills", r["next"])
            self.assertIn("only if the user asked", r["next"])
            pack = root / "blind/pack"
            key = json.loads((root / "blind/key.json").read_text())
            self.assertEqual(sorted(key["labels"]), ["A", "B", "C"])
            self.assertEqual(key["orders"][1], key["orders"][0][::-1])
            text = "".join(f.read_text() for f in pack.rglob("*.md"))
            for hidden in ("first-idea", "film-b", "a greeting", "words\n"):
                self.assertNotIn(hidden, text)
            self.assertIn("a parent on a phone", text)
            film = next(k for k, v in key["labels"].items() if v == "film-b")
            tags = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags", "-of", "json", str(pack / f"{film}.mp4")], capture_output=True, text=True).stdout
            self.assertNotIn("secret", tags)
            for item in ("first-idea", "film-b"):
                self.assertTrue((pack / f"{next(k for k, v in key['labels'].items() if v == item)}.jpg").is_file())
            self.assertEqual(r["give_the_viewer"], "blind/pack")
            ballots = []
            for n in (1, 2):
                name = f"b{n}.json"
                ranked = sorted(key["labels"], key=lambda x: key["labels"][x] != "words")
                (root / name).write_text(json.dumps(ballot(n, *ranked)))
                ballots += ["--ballot", name]
            r = self.fc(root, "blind-result", "--pack", "blind", *ballots, "--out", "result.json")
            self.assertEqual(r["winner"], "words")


if __name__ == "__main__":
    unittest.main()
