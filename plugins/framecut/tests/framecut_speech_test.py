"""read-speech and check-speech: sentences, takes, fillers and joins that change what a person said."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "skills/framecut/assets/framecut"
sys.path.insert(0, str(ENGINE))
from fc_speech import check_speech, fit_to_sound, read_speech, sheet  # noqa: E402


def talk(*parts, start=0.0, step=0.3, gap=0.05):
    """Words with times; a number between two texts is a pause in seconds."""
    words, t = [], start
    for part in parts:
        if isinstance(part, (int, float)):
            t += part
            continue
        for token in part.split():
            words.append({"id": f"w{len(words):04d}", "text": token, "start": round(t, 3), "end": round(t + step, 3), "speaker": None})
            t += step + gap
    return words


def analysis(words, language="en", segments=()):
    return {"language": language, "words": words, "segments": list(segments)}


class Reading(unittest.TestCase):
    def test_sign_of_a_spoken_amount_survives_the_sheet_and_take_comparison(self):
        r = read_speech(analysis(talk("Our balance is -100 dollars.", .5, "Our balance is 100 dollars.")))
        self.assertEqual(r["sentences"][0]["keep"], ["-100"])
        self.assertTrue(r["takes"][0]["meaning_differs"])
        self.assertIsNone(r["takes"][0]["hear_first"])

    def test_sentences_follow_punctuation_and_long_pauses(self):
        r = read_speech(analysis(talk("We opened in May. It was cold", 3.0, "but nobody came.")))
        self.assertEqual([s["text"] for s in r["sentences"]], ["We opened in May.", "It was cold", "but nobody came."])
        self.assertTrue(r["sentences"][1]["unfinished"])
        self.assertTrue(r["sentences"][2]["leans_on_previous"])
        self.assertAlmostEqual(r["sentences"][2]["pause_before"], 3.05, 2)

    def test_a_hesitation_inside_a_punctuated_sentence_does_not_end_it(self):
        r = read_speech(analysis(talk("You can never make everybody", 0.9, "happy. That is all.")))
        self.assertEqual([s["text"] for s in r["sentences"]], ["You can never make everybody happy.", "That is all."])
        self.assertEqual([(round(p["seconds"], 2), p["after"]) for p in r["sentences"][0]["pauses_inside"]], [(0.95, "everybody")])
        self.assertIn("everybody (0.9 s) happy.", sheet(r).replace("(1.0 s)", "(0.9 s)"))

    def test_without_punctuation_lines_follow_pauses(self):
        r = read_speech(analysis(talk(*["we opened the shop in may and it was very cold", 1.0] * 5)))
        self.assertEqual(len(r["sentences"]), 5)
        self.assertTrue(any("punctuation" in w for w in r["warnings"]))

    def test_an_opening_and_is_harmless_unless_it_points_back(self):
        r = read_speech(analysis(talk("And I felt ready. So they left early. And so we moved. But it failed. That's their job.")))
        self.assertEqual([s["leans_on_previous"] for s in r["sentences"]], [False, True, False, True, True])

    def test_a_long_transcript_without_a_single_filler_is_questioned(self):
        r = read_speech(analysis(talk("We opened the shop in May and it went well. " * 20)))
        self.assertTrue(any("um" in w for w in r["warnings"]))

    def test_a_self_correction_of_one_word_is_a_take(self):
        r = read_speech(analysis(talk("So I didn't look back six months. And we didn't look back six months.")))
        self.assertEqual(len(r["takes"]), 1)

    def test_abbreviations_and_decimals_do_not_end_a_sentence(self):
        r = read_speech(analysis(talk("Dr. Smith paid 3.5 million for it.")))
        self.assertEqual(len(r["sentences"]), 1)
        r = read_speech(analysis(talk("Mamy np. trzy sklepy itd. w Krakowie."), "pl"))
        self.assertEqual(len(r["sentences"]), 1)

    def test_a_sentence_may_end_with_i_or_a_number(self):
        r = read_speech(analysis(talk("So did I. We sold 5. That was all.")))
        self.assertEqual(len(r["sentences"]), 3)

    def test_a_change_of_speaker_ends_a_sentence(self):
        words = talk("Why did you leave I wanted more time")
        for i, w in enumerate(words):
            w["speaker"] = "A" if i < 4 else "B"
        r = read_speech(analysis(words))
        self.assertEqual([(s["speaker"], s["text"]) for s in r["sentences"]], [("A", "Why did you leave"), ("B", "I wanted more time")])

    def test_takes_of_one_line_are_grouped_and_the_difference_is_named(self):
        r = read_speech(analysis(talk("Our coffee is not cheap but it is honest.", 1.0, "Wait.", 1.0,
                                      "Our coffee is cheap but it is honest.", 1.0, "Now something else entirely different here.")))
        self.assertEqual(len(r["takes"]), 1)
        take = r["takes"][0]
        self.assertEqual(len(take["sentences"]), 2)
        self.assertEqual(take["differences"][0]["only_first"], ["not"])
        self.assertTrue(take["meaning_differs"])

    def test_takes_that_differ_only_in_delivery_do_not_differ_in_meaning(self):
        r = read_speech(analysis(talk("Um we roast every bean by hand.", 1.0, "We roast every bean by hand.")))
        self.assertEqual(len(r["takes"]), 1)
        self.assertFalse(r["takes"][0]["meaning_differs"])

    def test_cleaner_pause_does_not_decide_a_correction(self):
        for language, first, second in (
                ("en", "We planted the garden in March.", "We planted the garden in May."),
                ("pl", "Widziałam ten dom w Krakowie.", "Widziałam ten dom w Poznaniu."),
                ("en", "We did approve that change.", "We did not approve that change.")):
            with self.subTest(first=first):
                r = read_speech(analysis(talk(first, 1, second, "Another sentence follows."), language))
                self.assertTrue(r["takes"][0]["wording_differs"])
                self.assertIsNone(r["takes"][0]["hear_first"])
                self.assertNotIn("hear this one first", sheet(r))
                self.assertIn("check the wording", sheet(r))

    def test_takes_are_put_side_by_side_and_the_cleanest_whole_one_is_heard_first(self):
        r = read_speech(analysis(talk("Um we roast every, um, bean by hand.", 1.0, "We roast every bean by hand.", 1.0, "We roast every bean")))
        take = r["takes"][0]
        rows = {row["sentence"]: row for row in take["compare"]}
        self.assertEqual((rows["s001"]["fillers"], rows["s002"]["fillers"], rows["s003"]["whole"]), (2, 0, False))
        self.assertEqual(take["hear_first"], "s002")
        text = sheet(r)
        self.assertIn("s001: ", text)
        self.assertEqual(text.count("hear this one first"), 1)

    def test_between_equal_takes_the_later_one_is_heard_first(self):
        r = read_speech(analysis(talk("We roast every bean by hand.", 1.0, "We roast every bean by hand.")))
        self.assertEqual(r["takes"][0]["hear_first"], "s002")

    def test_a_refrain_word_is_not_a_take(self):
        r = read_speech(analysis(talk("Yes.", 1.0, "Yes.", 1.0, "Thank you.", 1.0, "Thank you.")))
        self.assertEqual(r["takes"], [])

    def test_overlapping_take_groups_keep_order_and_repeated_words_count(self):
        r = read_speech(analysis(talk("We keep the fifth apple.", "Go go go home now.",
                                      "We keep a red apple.", "Go go go home now.", "We keep the red apple.")))
        self.assertEqual([t["sentences"] for t in r["takes"]], [["s002", "s004"], ["s001", "s003", "s005"]])
        self.assertIsNone(r["takes"][1]["hear_first"])

    def test_repeated_lines_do_not_require_every_pair_to_be_compared(self):
        from difflib import SequenceMatcher
        from unittest.mock import patch
        with patch("fc_speech.SequenceMatcher", wraps=SequenceMatcher) as comparisons:
            r = read_speech(analysis(talk(*(["We left the gate open."] * 80))))
        self.assertEqual(len(r["takes"][0]["sentences"]), 80)
        self.assertLessEqual(comparisons.call_count, 160)

    def test_a_broken_start_is_joined_to_its_full_take(self):
        r = read_speech(analysis(talk("The first thing we did was", 1.0, "The first thing we did was buy an old van.")))
        self.assertEqual(len(r["takes"]), 1)
        self.assertEqual(r["takes"][0]["complete"], ["s002"])

    def test_fillers_say_whether_they_can_be_cut_cleanly(self):
        r = read_speech(analysis(talk("So", 0.2, "um", 0.2, "we left early", "uh", "that day.")))
        self.assertEqual([(f["text"], f["clean_cut"]) for f in r["fillers"]], [("um", True), ("uh", False)])

    def test_polish_fillers_and_doubled_words(self):
        r = read_speech(analysis(talk("To jest", 0.2, "yyy", 0.2, "nasza nasza firma."), "pl"))
        self.assertEqual([f["text"] for f in r["fillers"]], ["yyy"])
        self.assertEqual(r["repeats"][0]["text"], "nasza nasza")

    def test_meaning_words_are_marked(self):
        r = read_speech(analysis(talk("Nigdy nie sprzedaliśmy więcej niż 200 sztuk."), "pl"))
        self.assertEqual(r["sentences"][0]["keep"], ["Nigdy", "nie", "więcej", "200"])

    def test_another_language_gets_structure_and_says_what_is_missing(self):
        r = read_speech(analysis(talk("Wir haben nicht viel Zeit."), "de"))
        self.assertEqual(len(r["sentences"]), 1)
        self.assertTrue(any("de" in w and "negation" in w for w in r["warnings"]))

    def test_segments_without_word_times_still_read(self):
        r = read_speech(analysis([], "en", [{"id": "a", "text": "We never lied.", "start": 1.0, "end": 2.5, "speaker": None}]))
        self.assertEqual(r["sentences"][0]["keep"], ["never"])
        self.assertEqual(r["fillers"], [])
        self.assertTrue(any("word times" in w for w in r["warnings"]))

    def test_the_sheet_is_readable_text_with_times(self):
        text = sheet(read_speech(analysis(talk("We opened in May. It was cold."))))
        self.assertIn("s001", text)
        self.assertIn("0:00.0", text)
        self.assertIn("We opened in May.", text)


def rough(*items):
    return [{"text": t, "start": a, "end": b} for t, a, b in items]


class Fitting(unittest.TestCase):
    """Recogniser word times run on through every pause; the measured pauses give them their edges back."""

    def edges(self, words, silences, duration=10.0):
        return [(w["text"], round(w["start"], 2), round(w["end"], 2)) for w in fit_to_sound(words, silences, duration)[0]]

    def test_a_word_that_runs_through_a_pause_ends_where_the_pause_begins(self):
        self.assertEqual(self.edges(rough(("home.", 1.0, 2.6), ("Then", 2.6, 2.9)), [{"start": 1.4, "end": 2.6}]), [("home.", 1.0, 1.4), ("Then", 2.6, 2.9)])

    def test_a_word_that_begins_inside_a_pause_starts_where_the_pause_ends(self):
        self.assertEqual(self.edges(rough(("home.", 1.0, 1.4), ("Then", 1.4, 2.9)), [{"start": 1.4, "end": 2.5}]), [("home.", 1.0, 1.4), ("Then", 2.5, 2.9)])

    def test_a_new_answer_timed_wholly_in_the_pause_does_not_steal_the_previous_word(self):
        words = rough(("have", 6.57, 6.68), ("it.", 6.68, 7.), ("Look", 7., 7.49),
                      ("at", 7.49, 7.55), ("the", 7.55, 7.82), ("dates.", 7.82, 8.29))
        result = self.edges(words, [{"start": 6.88, "end": 7.82}])
        self.assertEqual(result[1], ("it.", 6.68, 6.88))
        self.assertEqual(result[2][:2], ("Look", 7.82))
        self.assertTrue(all(a[2] <= b[1] for a, b in zip(result, result[1:])))

    def test_a_last_word_timed_in_a_pause_can_belong_to_the_earlier_speaker(self):
        words = rough(("I", .6, 1), ("stayed.", 1.7, 1.9), ("Why?", 1.9, 2.4))
        result = self.edges(words, [{"start": 1, "end": 2}])
        self.assertEqual(result[1][2], 1)
        self.assertEqual(result[2][1], 2)

    def test_a_question_does_not_take_over_a_one_word_answer_between_pauses(self):
        words = rough(("you", 11.2, 11.54), ("told", 11.54, 12.01), ("her?", 12.01, 12.76),
                      ("No.", 12.76, 15), ("Not", 15, 15.48))
        result = self.edges(words, [{"start": 11.22, "end": 12.72}, {"start": 13., "end": 14.82}], 16)
        self.assertEqual(result[2][2], 11.22)
        self.assertEqual(result[3], ("No.", 12.76, 13.))
        self.assertGreaterEqual(result[4][1], 14.82)

    def test_an_untimed_last_word_still_marks_the_change_of_sentence(self):
        raw = rough(("open", 5.32, 6), ("it.", 6, 6), ("Who", 6, 6.48), ("sent", 6.48, 6.73), ("it?", 6.73, 8))
        fitted, lost = fit_to_sound(raw, [{"start": 5.84, "end": 7.16}], 9)
        self.assertEqual((fitted[1]["start"], fitted[1]["end"], lost), (None, None, 0))
        self.assertEqual(fitted[2]["start"], 7.16)

    def test_a_pause_with_no_clear_sentence_break_keeps_the_time_evidence(self):
        pause = [{"start": 1, "end": 2}]
        for first, second in (("ask", "me"), ("Dr.", "Lee"), ("Who?", "Lee.")):
            words = rough((first, .6, 1), (second, 1, 1.2), ("Now", 1.9, 2.3))
            self.assertEqual(self.edges(words, pause)[1][2], 1)
        # Even a full stop cannot pull a word that reached actual sound over to the other side.
        words = rough(("Wait.", .5, .8), ("This", .8, 1.2), ("one.", 1.8, 2.1))
        self.assertEqual(self.edges(words, pause)[1][2], 1)

    def test_a_short_word_pushed_out_of_a_pause_keeps_an_audible_length(self):
        out = self.edges(rough(("the", 0.5, 1.0), ("plan.", 1.2, 2.0), ("So", 2.0, 2.4)), [{"start": 1.0, "end": 1.99}])
        self.assertGreaterEqual(round(out[1][2] - out[1][1], 2), 0.1)
        self.assertGreaterEqual(out[2][1], out[1][2])

    def test_words_placed_in_the_silence_before_the_first_sound_move_to_the_sound(self):
        out = self.edges(rough(("Steve,", 0.3, 0.7), ("you", 0.7, 1.3), ("were", 1.3, 1.6)), [{"start": 0.0, "end": 1.2}])
        self.assertGreaterEqual(out[0][1], 1.2)
        self.assertTrue(all(a[2] <= b[1] + 1e-6 and a[2] > a[1] for a, b in zip(out, out[1:])), out)

    def test_words_after_the_end_of_the_file_are_cut_to_it_and_counted(self):
        words, lost = fit_to_sound(rough(("wasn't", 9.6, 10.4), ("there", 10.4, 10.9)), [], 10.0)
        self.assertEqual([(w["text"], w["end"]) for w in words], [("wasn't", 10.0)])
        self.assertEqual(lost, 1)

    def test_many_words_stay_in_order_with_positive_length(self):
        words = rough(*[(f"w{i}", i * 0.2, i * 0.2 + 0.2) for i in range(50)])
        out = self.edges(words, [{"start": s, "end": s + 0.7} for s in (0.0, 1.1, 2.0, 5.05, 9.3)])
        self.assertEqual(len(out), 50)
        self.assertTrue(all(b > a for _, a, b in out), out)
        self.assertTrue(all(a[2] <= b[1] + 1e-6 for a, b in zip(out, out[1:])), out)
        self.assertLessEqual(out[-1][2], 10.0)


def project(words, spans, language="en"):
    """One 25 fps camera; each span is (first word index, last word index) or raw (start, end) seconds as floats."""
    asset = {"id": "cam", "kind": "video", "path": "cam.mp4", "sha256": "0" * 64,
             "probe": {"time_base": "1/1000", "start_pts": 0, "has_audio": True, "duration": 600.0}}
    clips, at = [], 0
    for i, (a, b) in enumerate(spans):
        s, e = (words[a]["start"], words[b]["end"]) if isinstance(a, int) else (a, b)
        frames = round((e - s) * 25)
        clips.append({"id": f"c{i}", "asset": "cam", "start": at, "duration": frames, "source_in": round(s * 1000)})
        at += frames
    return {"assets": {"cam": asset}, "analyses": {"cam": analysis(words, language)},
            "sequences": [{"id": "main", "fps": {"num": 25, "den": 1}, "clips": clips}]}


class Checking(unittest.TestCase):
    def codes(self, words, spans, language="en"):
        return [(f["code"], f.get("words")) for f in check_speech(project(words, spans, language), "main")["findings"]]

    def test_whole_sentences_pass(self):
        words = talk("We opened in May.", 0.5, "It was cold.", 0.5, "People came anyway.")
        self.assertEqual(self.codes(words, [(0, 3), (7, 9)]), [])

    def test_an_unplaced_word_is_flagged_only_near_the_selected_line(self):
        words = talk("Stay here.", 1.0, "My sister was there.")
        words[3].update(start=None, end=None)
        reading = read_speech(analysis(words))
        self.assertIn('sister', sheet(reading))
        self.assertIn(('unknown_timing', ['sister']), self.codes(words, [(2, 5)]))
        self.assertEqual(self.codes(words, [(0, 1)]), [])
        self.assertIsNone(words[3]['start'])

    def test_the_recogniser_can_return_a_whole_word_with_zero_frames(self):
        from fc_media import recognise, transcript_import
        from types import SimpleNamespace
        from unittest.mock import Mock
        parts = [("My", 0, 48), ("sister", 48, 48), ("was", 48, 70), ("not", 70, 70), ("there.", 70, 96), ("!", 96, 96)]
        model = Mock()
        model.transcribe.return_value = [SimpleNamespace(text=text, t0=a, t1=b) for text, a, b in parts]
        _, raw = recognise(model, "audio.wav", "words")
        fitted, lost = fit_to_sound(raw, [{"start": 0, "end": .26}], 1)
        self.assertEqual((len(fitted), lost), (5, 0))
        self.assertEqual([w["start"] for w in fitted], [.26, None, .48, None, .7])
        record = transcript_import({"sha256": "a" * 64}, {"words": fitted, "timing": "asr_word", "language": "en"})
        self.assertIn("My [untimed: sister] was [untimed: not] there.", sheet(read_speech(record)))
        self.assertIn(("unknown_timing", ["not"]), self.codes(record["words"], [(0., 1.)]))

    def test_untimed_first_and_last_words_stay_in_place_on_the_sheet(self):
        words = talk("Only three here today.")
        for w in (words[0], words[-1]):
            w.update(start=None, end=None)
        self.assertIn("[untimed: Only] three here [untimed: today.]", sheet(read_speech(analysis(words))))

    def test_a_missing_time_must_not_make_opposing_takes_equivalent(self):
        words = talk("We did not agree to the plan.", .5, "We did agree to the plan.")
        words[2].update(start=None, end=None)
        reading = read_speech(analysis(words))
        line, take = reading["sentences"][0], reading["takes"][0]
        self.assertEqual(line["text"], "We did not agree to the plan.")
        self.assertTrue(line["has_untimed"])
        self.assertIn("not", line["keep"])
        self.assertNotIn(words[2]["id"], line["words"])
        self.assertTrue(take["meaning_differs"])
        self.assertIsNone(take["hear_first"])
        self.assertIsNone(take["compare"][0]["words_per_minute"])
        self.assertNotIn("hear this one first", sheet(reading))
        review = check_speech(project(words, [(0, 6)]), "main")
        self.assertIn("We did [untimed: not] agree", review["heard"][0]["text"])
        self.assertIn(("unknown_timing", ["not"]), self.codes(words, [(0, 6)]))
        self.assertIsNone(words[2]["start"])

    def test_no_repeat_or_clean_filler_cut_through_missing_words(self):
        words = talk("We", .2, "know we", .2, "um", .2, "cannot stay.")
        for i in (1, 4):
            words[i].update(start=None, end=None)
        r = read_speech(analysis(words))
        self.assertEqual(r["repeats"], [])
        self.assertFalse(r["fillers"][0]["clean_cut"])

    def test_a_cut_exactly_at_the_last_timed_edge_still_flags_an_unplaced_ending(self):
        words = talk("Only last week.", step=.32, gap=.08)
        words[-1].update(start=None, end=None)
        self.assertIn(("unknown_timing", ["week."]), self.codes(words, [(0, 1)]))

    def test_a_dropped_negation_is_found(self):
        words = talk("We did not lie to anyone.")
        found = self.codes(words, [(0, 1), (3, 5)])
        self.assertIn(("meaning_word_removed", ["not"]), found)

    def test_a_negation_elsewhere_cannot_complete_a_shortened_quote(self):
        words = talk("We did not lie to anyone.")
        for spans, event in [([(0, 1), (3, 5), (2, 2)], "c0"), ([(0, 5), (0, 1), (3, 5)], "c1")]:
            with self.subTest(spans):
                found = check_speech(project(words, spans), "main")["findings"]
                lost = [f for f in found if f["code"] == "meaning_word_removed"]
                self.assertEqual([(f["words"], f["events"]) for f in lost], [(["not"], [event])])
        self.assertEqual(self.codes(words, [(0, 5), (0, 1), (2, 5)]), [])

    def test_polish_repetitions_are_checked_each_time(self):
        words = talk("My nie kupujemy kawy.")
        found = self.codes(words, [(0, 3), (0, 0), (2, 3), (0, 0), (2, 3)], "pl")
        self.assertEqual(found.count(("meaning_word_removed", ["nie"])), 2)

    def test_a_dropped_qualifier_at_the_end_is_found(self):
        words = talk("It doubles your sales in some cases only.")
        self.assertIn("meaning_word_removed", [c for c, _ in self.codes(words, [(0, 3)])])

    def test_a_filler_cut_is_not_a_finding(self):
        words = talk("We left", 0.2, "um", 0.2, "early that day.")
        self.assertEqual(self.codes(words, [(0, 1), (3, 5)]), [])

    def test_a_cut_inside_a_word_is_found(self):
        words = talk("We opened in May.", 0.5, "It was cold.")
        self.assertIn(("cut_inside_word", ["May."]), self.codes(words, [(0.0, 1.2)]))

    def test_word_warnings_point_to_the_edge_that_cut_the_word(self):
        p = project(talk("We opened in May."), [(.12, 1.2)])
        p["sequences"][0]["clips"][0]["start"] = 75
        findings = check_speech(p, "main")["findings"]
        self.assertEqual([(f["words"], f["at_seconds"]) for f in findings if f["code"] == "cut_inside_word"],
                         [(["We"], 3), (["May."], 4.08)])
        p = project(talk("Wait.", step=.8), [(.20, .60)])
        self.assertEqual([f["at_seconds"] for f in check_speech(p, "main")["findings"] if f["code"] == "cut_inside_word"], [0, .4])

    def test_the_opening_and_closing_gaps_stay_inside_the_selected_recording(self):
        words = talk("Only last week.", start=4, step=.32, gap=.08)
        for w in (words[0], words[2]):
            w.update(start=None, end=None)
        findings = check_speech(project(words, [(4.2, 4.72)]), "main")["findings"]
        self.assertEqual([(f["words"], f["at_seconds"]) for f in findings if f["code"] == "unknown_timing"],
                         [(["Only"], .2), (["week."], .52)])

    def test_find_the_gap_at_the_known_edge_in_a_retimed_continuation(self):
        words = talk("Stay here. My sister was there.", step=.32, gap=.08)
        words[3].update(start=None, end=None)
        p = project(words, [(0., .8), (.8, 2.4)])
        first, last = p["sequences"][0]["clips"]
        first["start"] = 25
        last.update(start=45, duration=20, speed={"num": 2, "den": 1})
        findings = check_speech(p, "main")["findings"]
        self.assertEqual([(f["events"], f["words"], f["at_seconds"]) for f in findings],
                         [(["c0", "c1"], ["sister"], 1.96)])
        self.assertIsNone(words[3]["start"])

    def test_a_second_omission_points_to_the_cut_that_loses_the_qualifier(self):
        words = talk("We actually did not leave.", step=.32, gap=.08)
        p = project(words, [(0, 0), (2, 2), (4, 4)])
        findings = check_speech(p, "main")["findings"]
        lost = [f for f in findings if f["code"] == "meaning_word_removed"]
        self.assertEqual([(f["events"], f["words"], f["at_seconds"]) for f in lost], [(["c1"], ["not"], .64)])

    def test_a_gap_or_overlap_inside_one_word_is_a_cut_even_with_contiguous_source(self):
        for shift in (0, -2, 1, 25):
            p = project(talk("We opened in May."), [(0.0, .48), (.48, 1.4)])
            p['sequences'][0]['clips'][1]['start'] += shift
            findings = check_speech(p, 'main')['findings']
            broken = [(f['at_seconds'], f['events']) for f in findings if f['code'] == 'cut_inside_word' and f['words'] == ['opened']]
            self.assertEqual(broken, sorted([(.48, ['c0']), ((12 + shift) / 25, ['c1'])]) if shift else [])

    def test_parts_of_two_sentences_joined_into_one_are_found(self):
        words = talk("I love working with clients.", 0.5, "I hate bad coffee.")
        self.assertIn("sentences_spliced", [c for c, _ in self.codes(words, [(0, 1), (7, 8)])])

    def test_an_opening_that_needs_the_line_before_is_found(self):
        words = talk("We lost the shop.", 0.5, "But we kept the people.")
        self.assertIn("starts_without_context", [c for c, _ in self.codes(words, [(4, 8)])])
        self.assertNotIn("starts_without_context", [c for c, _ in self.codes(words, [(0, 3), (4, 8)])])

    def test_a_thought_that_goes_on_after_a_pause_is_not_left_half_said(self):
        words = talk("It works very well", 3.0, "but only in summer.", 0.5, "Thank you all.")
        self.assertIn("thought_cut_off", [c for c, _ in self.codes(words, [(0, 3), (8, 10)])])
        findings = check_speech(project(words, [(0, 3), (8, 10)]), "main")["findings"]
        self.assertEqual([f["at_seconds"] for f in findings if f["code"] == "thought_cut_off"], [1.36])
        self.assertNotIn("thought_cut_off", [c for c, _ in self.codes(words, [(0, 3), (4, 7)])])

    def test_the_second_half_after_a_short_pause_is_missed_too(self):
        words = talk("It works very well", 1.2, "but only in summer.", 0.5, "Thank you all.")
        self.assertIn(("meaning_word_removed", ["only"]), self.codes(words, [(0, 3), (8, 10)]))

    def test_an_answer_moved_under_another_question_is_found(self):
        words = talk("Did you steal it?", 0.5, "No, never.", 0.5, "Do you regret it?", 0.5, "Every single day.")
        for w, who in zip(words, "AAAABBAAAABBB"):
            w["speaker"] = who
        self.assertIn("answer_under_another_question", [c for c, _ in self.codes(words, [(0, 3), (10, 12)])])
        self.assertNotIn("answer_under_another_question", [c for c, _ in self.codes(words, [(0, 3), (4, 5)])])

    def test_a_muted_clip_is_not_heard_and_a_sound_lane_is(self):
        words = talk("We opened in May.", 0.5, "It was cold.")
        p = project(words, [(0, 1)])
        p["sequences"][0]["clips"][0]["mute"] = True
        p["sequences"][0]["audio"] = [{"id": "vo", "asset": "cam", "start": 0, "duration": 35, "source_in": 0}]
        r = check_speech(p, "main")
        self.assertEqual(r["heard"][0]["text"], "We opened in May.")
        self.assertEqual(r["findings"], [])

    def test_the_report_gives_the_words_as_they_will_be_heard(self):
        words = talk("We did not lie to anyone.")
        r = check_speech(project(words, [(0, 1), (3, 5)]), "main")
        self.assertEqual(r["heard"][0]["text"], "We did | lie to anyone.")


class ByLines(unittest.TestCase):
    """plan-assembly clips named by read-speech lines."""
    def plan(self, words, *clips, language="en"):
        from fc_assembly import plan_assembly
        p = project(words, [], language)
        p.update(sequences=[], deliverables=[], revision=1, schema_version=1, id="talk")
        p["assets"]["cam"].pop("id")
        p["assets"]["cam"]["probe"]["clock"] = {"num": 1, "den": 1000}
        p["analyses"]["cam"]["source_hash"] = "0" * 64
        return plan_assembly(p, {"sequence": "main", "fps": 25, "clips": [{"asset": "cam", **c} for c in clips]})

    def cuts(self, plan):
        return [(s["id"], round(s["actual_in"], 2), round(s["actual_out"], 2)) for s in plan["shots"]]

    def test_assembly_calls_out_missing_times_in_the_chosen_passage(self):
        words = talk("Stay here.", 1.0, "My sister was there.")
        words[3].update(start=None, end=None)
        self.assertIn('sister', str(self.plan(words, {'lines': 's002'})['warnings']))
        self.assertNotIn('sister', str(self.plan(words, {'lines': 's001'})['warnings']))

    def setUp(self):
        # s001 0.0-1.35, s002 2.4-3.05 pause 1.05 4.1-4.75, s003 5.8-6.45
        self.words = talk("We opened in May.", 1.0, "It was", 1.0, "very cold.", 1.0, "Nobody came.")

    def test_a_plan_reads_each_transcript_once_even_for_automatic_frame_rate(self):
        from unittest.mock import patch
        from fc_assembly import plan_assembly
        p = project(self.words, [])
        p.update(sequences=[], deliverables=[], revision=1, schema_version=1, id="talk")
        p["assets"]["cam"].pop("id")
        p["assets"]["cam"]["probe"].update(clock={"num": 1, "den": 1000}, fps="25/1")
        p["analyses"]["cam"]["source_hash"] = "0" * 64
        spec = {"sequence": "main", "clips": [{"asset": "cam", "lines": s} for s in ("s003", "s001", "s002")]}
        with patch('fc_speech.read_speech', wraps=read_speech) as reads:
            first = plan_assembly(p, spec)
            self.assertEqual(reads.call_count, 1)
            self.assertEqual(first["shots"][0]["text"], "Nobody came.")
            self.words[-1]["text"] = "stayed."
            self.assertEqual(plan_assembly(p, spec)["shots"][0]["text"], "Nobody stayed.")
            self.assertEqual(reads.call_count, 2)

    def test_a_line_becomes_a_cut_with_room_around_the_words(self):
        r = self.plan(self.words, {"lines": "s002"})
        (_, a, b), = self.cuts(r)
        first, last = self.words[4], self.words[7]
        self.assertAlmostEqual(first["start"] - a, 0.1, 1)
        self.assertAlmostEqual(b - last["end"], 0.2, 1)
        self.assertEqual((r["shots"][0]["lines"], r["shots"][0]["text"]), ("s002", "It was very cold."))

    def test_a_range_is_one_cut_and_the_order_is_the_editors(self):
        r = self.plan(self.words, {"lines": "s003"}, {"lines": "s001-s002", "gain_db": -2})
        self.assertEqual([s["text"] for s in r["shots"]], ["Nobody came.", "We opened in May. It was very cold."])
        self.assertEqual(r["operations"][0]["value"]["clips"][1]["gain_db"], -2)

    def test_tighten_shortens_long_pauses_and_leaves_short_ones(self):
        r = self.plan(self.words, {"lines": "s001-s002", "id": "a", "tighten": 0.5})
        self.assertEqual([s["id"] for s in r["shots"]], ["a", "a-2", "a-3"])
        cuts = self.cuts(r)
        self.assertAlmostEqual(cuts[0][2] - self.words[3]["end"], 0.15, 1)
        self.assertAlmostEqual(self.words[4]["start"] - cuts[1][1], 0.1, 1)
        self.assertEqual(len(self.plan(self.words, {"lines": "s001-s002", "tighten": 2})["shots"]), 1)

    def test_missing_times_are_neither_pauses_nor_an_invitation_to_tighten(self):
        words = talk("My", .3, "sister", .3, "was there.", 1, "We left.")
        words[1].update(start=None, end=None)
        reading = read_speech(analysis(words))
        self.assertEqual(reading['sentences'][0]['pauses_inside'], [])
        plan = self.plan(words, {"lines": "s001-s002", "tighten": .5})
        self.assertEqual([s['text'] for s in plan['shots']], ['My [untimed: sister] was there.', 'We left.'])
        self.assertIn('sister', str(plan['warnings']))

    def test_untimed_endings_separate_the_answer_and_the_next_question(self):
        words = talk("Only a map of the lake.", .9, "I was afraid to open it.", 1.1, "Who sent the letter?")
        for i in (5, 11):
            words[i].update(start=None, end=None)
        lines = read_speech(analysis(words))["sentences"]
        self.assertEqual([s["text"] for s in lines], ["Only a map of the lake.", "I was afraid to open it.", "Who sent the letter?"])
        self.assertIsNone(lines[1]["pause_before"])
        self.assertEqual(lines[0]["end"], words[4]["end"])
        answer = self.plan(words, {"lines": "s001"})
        self.assertEqual(answer["shots"][0]["text"], "Only a map of the [untimed: lake.]")
        self.assertIn("lake.", str(answer["warnings"]))
        together = self.plan(words, {"lines": "s001-s003", "tighten": .5})
        self.assertEqual(len(together["shots"]), 1)
        self.assertEqual(together["shots"][0]["text"].count("[untimed:"), 2)

    def test_unknown_words_on_either_side_of_a_full_stop_stay_on_their_own_lines(self):
        words = talk("We chose five. Only Dr. Lee disagreed.")
        for i in (2, 3, 4):
            words[i].update(start=None, end=None)
        reading = read_speech(analysis(words))
        self.assertEqual([s["text"] for s in reading["sentences"]], ["We chose five.", "Only Dr. Lee disagreed."])
        self.assertEqual(self.plan(words, {"lines": "s002"})["shots"][0]["text"], "[untimed: Only Dr.] Lee disagreed.")

    def test_a_dropped_filler_is_cut_out(self):
        words = talk("We", 0.2, "um", 0.2, "opened in May.")
        r = self.plan(words, {"lines": "s001", "drop": ["w0001"]})
        cuts = self.cuts(r)
        self.assertEqual(len(cuts), 2)
        self.assertLessEqual(cuts[0][2], words[1]["start"] + 0.021)
        self.assertGreaterEqual(cuts[1][1], words[1]["end"] - 0.021)
        self.assertEqual(r["shots"][0]["text"] + "|" + r["shots"][1]["text"], "We|opened in May.")

    def test_a_selection_names_the_conflicting_take_but_keeps_the_chosen_line(self):
        words = talk("We planted the garden in March.", 1, "Wait.", 1, "We planted the garden in May.")
        r = self.plan(words, {"lines": "s003"})
        self.assertEqual(r["shots"][0]["text"], "We planted the garden in May.")
        self.assertTrue(any("s001" in w and "s003" in w and "wording" in w for w in r["warnings"]))
        self.assertFalse(any("wording" in w for w in self.plan(words, {"lines": "s002"})["warnings"]))

    def test_transition_and_fades_stay_on_the_outer_edges(self):
        r = self.plan(self.words, {"lines": "s003"}, {"lines": "s001-s002", "tighten": 0.5, "transition": {"seconds": 0.2}, "picture_fade_out": 0.2})
        self.assertEqual([s["transition_frames"] for s in r["shots"]], [0, 5, 0, 0])
        self.assertEqual([s["picture_fade_frames"] for s in r["shots"]], [[0, 0], [0, 0], [0, 0], [0, 5]])

    def test_a_line_without_a_pause_at_its_edge_warns(self):
        words = talk("We opened in May. It was cold.")
        r = self.plan(words, {"lines": "s001"})
        self.assertTrue(any("s001" in w and "no pause" in w for w in r["warnings"]), r["warnings"])
        self.assertLessEqual(self.cuts(r)[0][2], words[4]["start"] + 0.021)

    def test_mistakes_are_named(self):
        from fc_core import FrameCutError
        for clip, message in (({"lines": "s009"}, "s009"), ({"lines": "s002-s001"}, "order"), ({"lines": "first"}, "s004-s006"),
                              ({"lines": "s001", "in": 0, "out": 1}, "lines"), ({"lines": "s001", "drop": ["w0006"]}, "w0006"),
                              ({"lines": "s001", "tighten": 0.1}, "tighten"), ({"in": 0, "out": 1, "tighten": 1}, "lines"),
                              ({"lines": "s001", "drop": ["w0000", "w0001", "w0002", "w0003"]}, "nothing")):
            with self.assertRaises(FrameCutError) as e:
                self.plan(self.words, clip)
            self.assertIn(message, str(e.exception))


FAKE = """
class S:
    def __init__(self, a, b, t): self.t0, self.t1, self.text = a, b, t
class Model:
    def __init__(self, *a, **k): pass
    def transcribe(self, path, token_timestamps=False, **k):
        if token_timestamps: return [S(0, 300, "Hello."), S(300, 400, "World"), S(400, 730, "again.")]
        return [S(0, 300, "Hello."), S(300, 730, "World again.")]
"""


class Transcribing(unittest.TestCase):
    def test_draft_reuse_follows_the_decoded_sound_model_runtime_language_and_mode(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache, wav, weights = root / 'cache', root / 'decoded.wav', root / 'm.bin'
            # Stand-ins for the worker's Python wrapper, extension and bundled library.
            lib = root / 'lib'
            info = lib / 'pywhispercpp-1.dist-info'
            info.mkdir(parents=True)
            (info / 'METADATA').write_text('Name: pywhispercpp\nVersion: 1\n')
            (info / 'RECORD').write_text('pywhispercpp/model.py,,\n_pywhispercpp.py,,\nlibwhisper.so.1,,\n')
            (lib / 'pywhispercpp').mkdir()
            (lib / 'pywhispercpp/__init__.py').touch()
            (lib / '_pywhispercpp.py').touch()
            (lib / 'numpy.py').write_text('__version__ = "test"')
            native = lib / 'libwhisper.so.1'
            native.write_bytes(b'1')
            (lib / 'pywhispercpp/model.py').write_text(FAKE.replace('**k): pass', '**k): open("calls", "a").write("x")'))
            wav.write_bytes(b'first')
            weights.write_bytes(b'one')

            def run(language='en', mode='words', reuse=True):
                args = [sys.executable, str(ENGINE / 'fc_media.py'), 'asr-worker', str(wav), str(weights), language, mode]
                out = subprocess.check_output([*args, *([str(cache)] if reuse else [])], cwd=root, env=dict(os.environ, PYTHONPATH=str(lib)))
                return json.loads(out)

            first = run()
            self.assertEqual(first, run())
            self.assertEqual((root / 'calls').read_text(), 'x')
            saved, = cache.glob('*.json')
            saved.write_text(saved.read_text().replace('Hello.', 'Other.'))
            self.assertEqual(first, run())
            self.assertEqual(run('pl')['language'], 'pl')
            self.assertFalse(run(mode='words-only')['segments'])
            self.assertFalse(run(mode='segments')['words'])
            for file, new in ((wav, b'other'), (weights, b'two'), (native, b'2')):
                file.write_bytes(new)
                self.assertEqual(run(), first)
            self.assertEqual((root / 'calls').read_text(), 'x' * 8)
            self.assertEqual(run(reuse=False), first)
            self.assertEqual((root / 'calls').read_text(), 'x' * 9)

    def test_word_times_are_fitted_to_the_sound_and_to_the_file(self):
        import os
        from fc_media import ingest, transcribe
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            # tone 0-1 s, silence 1-3 s, tone 3-6 s
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "aevalsrc=if(between(t\\,1\\,3)\\,0\\,0.5*sin(1000*t)):d=6:s=16000", str(root / "a.wav")], check=True)
            (root / "lib/pywhispercpp").mkdir(parents=True)
            (root / "lib/pywhispercpp/__init__.py").write_text("")
            (root / "lib/pywhispercpp/model.py").write_text(FAKE)
            (root / "m.bin").write_bytes(b"x")
            asset = ingest(root, "a.wav", "a")
            old = os.environ.get("PYTHONPATH")
            os.environ["PYTHONPATH"] = str(root / "lib")
            try:
                r = transcribe(root, asset, sys.executable, root / "m.bin", "en", word_times=True)
            finally:
                os.environ.pop("PYTHONPATH") if old is None else os.environ.__setitem__("PYTHONPATH", old)
            self.assertAlmostEqual(r["words"][0]["end"], 1.0, 1)
            self.assertAlmostEqual(r["words"][1]["start"], 3.0, 1)
            self.assertLessEqual(r["words"][-1]["end"], 6.0)
            self.assertLessEqual(r["segments"][-1]["end"], 6.0)


class CommandLine(unittest.TestCase):
    def test_imported_recogniser_words_are_fitted_and_checked_words_are_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "aevalsrc=if(between(t\\,1\\,3)\\,0\\,0.5*sin(1000*t)):d=6:s=16000", str(root / "a.wav")], check=True)
            for name, timing, end in (("asr", "asr_word", 1.0), ("hand", "manual", 3.0)):
                p = root / f"{name}.json"
                (root / f"{name}-t.json").write_text(json.dumps({"timing": timing, "language": "en", "words": rough(("Hello.", 0.0, 3.0), ("World.", 3.0, 5.9))}))
                for args in (("init", p, "--id", name), ("ingest", p, "--asset", "a", "--media", "a.wav", "--base-revision", 1),
                             ("import-transcript", p, "--asset", "a", "--transcript", root / f"{name}-t.json", "--base-revision", 2)):
                    done = subprocess.run([sys.executable, "-B", str(ENGINE / "framecut.py"), *map(str, args)], capture_output=True, text=True)
                    self.assertEqual(done.returncode, 0, done.stderr)
                words = json.loads(p.read_text())["analyses"]["a"]["words"]
                self.assertAlmostEqual(words[0]["end"], end, 1)

    def test_read_and_check_from_the_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=160x90:r=25:d=6", "-f", "lavfi", "-i", "sine=d=6", "-shortest",
                            "-pix_fmt", "yuv420p", str(root / "cam.mp4")], check=True)

            def fc(*args, code=0):
                done = subprocess.run([sys.executable, "-B", str(ENGINE / "framecut.py"), *map(str, args)], capture_output=True, text=True)
                self.assertEqual(done.returncode, code, done.stderr)
                return json.loads(done.stdout if code == 0 else done.stderr)
            p = root / "p.json"
            fc("init", p, "--id", "talk")
            fc("ingest", p, "--asset", "cam", "--media", "cam.mp4", "--base-revision", 1)
            self.assertEqual(fc("read-speech", p, "--asset", "cam", "--out", "s.json", code=2)["error"]["code"], "needs_transcript")
            words = talk("We did not lie to anyone.")
            (root / "t.json").write_text(json.dumps({"timing": "manual", "language": "en", "words": words}))
            fc("import-transcript", p, "--asset", "cam", "--transcript", root / "t.json", "--base-revision", 2)
            r = fc("read-speech", p, "--asset", "cam", "--out", "s.json")
            self.assertEqual((r["lines"], r["sheet"]), (1, "s.txt"))
            self.assertIn("not", (root / "s.txt").read_text(encoding="utf-8"))
            self.assertNotIn('"tighten":', r["next"])
            self.assertIn("check-speech", r["next"])
            self.assertIn('"lines": "s001"', r["next"])
            (root / "spec.json").write_text(json.dumps({"sequence": "main", "fps": 25, "clips": [
                {"asset": "cam", "in": 0, "out": 0.68}, {"asset": "cam", "in": 1.04, "out": 2.08}]}))
            fc("plan-assembly", p, "--spec", root / "spec.json", "--out", "plan.json", "--ops-out", "ops.json")
            fc("apply", p, "--ops", root / "ops.json", "--reason", "cut", "--base-revision", 3)
            r = fc("check-speech", p, "--sequence", "main", "--out", "check.json")
            self.assertEqual(r["findings"][0]["words"], ["not"])
            self.assertTrue((root / "check.json").is_file())


if __name__ == "__main__":
    unittest.main()
