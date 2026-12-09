import unittest

from app.enrollment_speech import PROMPTS, close_enough, speech_issue, word_scores

NAME = "Dwi Demo"
NIM = "0123456789"


class EnrollmentSpeechTests(unittest.TestCase):
    def check(self, slot, text):
        return speech_issue(slot, text)

    def test_exact_prompts_and_normalization(self):
        for slot, template in PROMPTS.items():
            text = template.format(name=NAME, nim=NIM)
            with self.subTest(slot=slot):
                self.assertIsNone(self.check(slot, text))
                self.assertIsNone(self.check(slot, f"\n {text.upper().replace(' ', '  \t').replace(',', '—')} !!"))

    def test_k01_accepts_unique_multiword_names_and_nim_transcription_variants(self):
        for name in ("Zyraqh", "Ziraq", "Made Ziraq Winata", "Made Zy-Raq Winata"):
            for nim in ("123456789", "0123456780", "012 345 enam tujuh", "nol satu tiga tiga", "nomornya terdengar samar"):
                with self.subTest(name=name, nim=nim):
                    self.assertIsNone(self.check("K01", f"Nama saya {name}, nomor induk mahasiswa saya {nim}."))

    def test_k01_tolerates_one_inner_word_error_in_second_phrase(self):
        self.assertIsNone(self.check("K01", "Nama saya Zyraqh, nomor indok mahasiswa saya 019."))
        self.assertIsNone(self.check("K01", "Nama saya Zyraqh, nomor induk mahasisiwa saya satu sembilan."))
        self.assertEqual(self.check("K01", "Nama saya Zyraqh, nomor indok mahasisiwa saya 019."), "SPEECH_TEXT_MISMATCH")

    def test_k01_requires_nonempty_fill_on_both_sides_of_second_phrase(self):
        for transcript in (
            "Nama saya, nomor induk mahasiswa saya.",
            "Nama saya, nomor induk mahasiswa saya 019.",
            "Nama saya Zyraqh, nomor induk mahasiswa saya —",
            "Nama saya; nama saya; nomor induk mahasiswa saya; nomor induk mahasiswa saya.",
        ):
            with self.subTest(transcript=transcript):
                self.assertEqual(self.check("K01", transcript), "SPEECH_TEXT_MISMATCH")

    def test_k01_rejects_missing_or_reversed_phrases(self):
        for transcript in (
            "Zyraqh, nomor induk mahasiswa saya 019.",
            "Nama saya Zyraqh 019.",
            "Nama saya Zyraqh, NIM saya 019.",
            "Nomor induk mahasiswa saya 019, nama saya Zyraqh.",
        ):
            with self.subTest(transcript=transcript):
                self.assertEqual(self.check("K01", transcript), "SPEECH_TEXT_MISMATCH")

    def test_boundary_and_ordered_coverage(self):
        expected = ["satu", "dua", "tiga", "empat", "lima"]
        inserted = ["eh", *expected]
        self.assertEqual(word_scores(expected, inserted), (0.2, 1.0))
        self.assertTrue(close_enough(expected, inserted))
        self.assertEqual(word_scores(expected, expected[:-1]), (0.2, 0.8))
        self.assertFalse(close_enough(expected, expected[:-1]))
        self.assertFalse(close_enough(expected, ["eh", "hm", *expected]))
        course = PROMPTS["K02"]
        self.assertIsNone(self.check("K02", "eh " + course.replace("mengikuti", "ikut")))
        self.assertEqual(self.check("K02", course.replace("mengikuti", "ikut").replace("kelas", "ruang")), "SPEECH_TEXT_MISMATCH")
        self.assertEqual(self.check("K02", course.replace("Learning", "Vision")), "SPEECH_TEXT_MISMATCH")

    def test_unrelated_empty_partial_and_gibberish_are_rejected(self):
        for slot in PROMPTS:
            self.assertEqual(self.check(slot, "  , \n ."), "SPEECH_EMPTY")
            self.assertIsNotNone(self.check(slot, "wub zib bla glar"))
            self.assertIsNotNone(self.check(slot, "Hari ini saya pergi ke pasar bersama teman"))
        self.assertEqual(self.check("K02", "mata kuliah Deep Learning hari ini"), "SPEECH_TEXT_MISMATCH")
        self.assertEqual(self.check("K02", "Saya hari ini mengikuti Deep Learning di mata kuliah kelas dan hadir"), "SPEECH_TEXT_MISMATCH")

    def test_count_requires_exact_order_and_accepts_word_and_numeral_variants(self):
        self.assertIsNone(self.check("K03", "1 dua, 3, 4, 5, 6, 7, 8, sembilan, 10"))
        for text in ("1 2 3 4 5", "1 2 4 3 5 6 7 8 9 10", "1 2 3 4 5 6 7 8 9 10 11", "12345678910"):
            self.assertEqual(self.check("K03", text), "SPEECH_NUMBERS_MISMATCH")
