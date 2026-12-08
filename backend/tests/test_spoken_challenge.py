import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from app import spoken_challenge as stt


class NormalizationTests(unittest.TestCase):
    def test_accepts_one_run_and_keeps_leading_zero(self):
        samples = {
            "012345": "012345",
            "Saya hadir. Kode saya: nol, satu, DUA, tiga, empat, lima.": "012345",
            "kosong kosong 11 dua 2": "001122",
            "1-1-1-1-1-1": "111111",
            "Kode: «012, 345».": "012345",
            "tujuh delapan sembilan enam lima empat": "789654",
        }
        for transcript, expected in samples.items():
            with self.subTest(transcript=transcript):
                self.assertEqual(stt.extract_code(transcript), expected)

    def test_rejects_wrong_length_separate_runs_and_unsupported_numbers(self):
        for transcript in (
            "", "Saya hadir.", "nol satu dua tiga empat", "0 1 2 3 4 5 6",
            "012345 dan 7", "7 atau 012345", "012345 atau 654321",
            "012 lalu 345", "012+345", "kode012345", "０１２３４５",
            "satu dua tiga empat lima enam belas",
        ):
            with self.subTest(transcript=transcript):
                self.assertIsNone(stt.extract_code(transcript))

    def test_requires_exact_match(self):
        code = stt.extract_code("kosong satu dua tiga empat lima")
        self.assertTrue(stt.matches_code(code, "012345"))
        self.assertFalse(stt.matches_code(code, "012346"))
        self.assertFalse(stt.matches_code(None, "012345"))
        with self.assertRaises(ValueError):
            stt.matches_code(code, "12345")


class ExperimentTests(unittest.TestCase):
    def test_download_is_explicit_and_bad_hash_does_not_replace_file(self):
        with tempfile.TemporaryDirectory() as root:
            weights = Path(root) / "small.pt"
            valid = b"weights"
            sha = hashlib.sha256(valid).hexdigest()
            with patch.object(stt, "WEIGHTS_SHA256", sha), patch.object(stt, "urlopen") as connect:
                with self.assertRaisesRegex(ValueError, "subperintah download"):
                    stt.load_transcriber(weights, "cpu")
                connect.assert_not_called()
                weights.write_bytes(b"existing")
                connect.return_value = io.BytesIO(b"not the expected model")
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    stt.download_weights(weights)
                self.assertEqual(weights.read_bytes(), b"existing")
                self.assertEqual(list(Path(root).iterdir()), [weights])

                connect.return_value = io.BytesIO(valid)
                stt.download_weights(weights)
                self.assertEqual(weights.read_bytes(), valid)
                stt.download_weights(weights)
                self.assertEqual(connect.call_count, 2)

    def test_verified_local_model_loads_once_without_answer_prompt(self):
        with tempfile.TemporaryDirectory() as root:
            weights = Path(root) / "small.pt"
            weights.write_bytes(b"test")
            torch = Mock()
            torch.inference_mode.return_value = MagicMock()
            whisper = Mock()
            model = whisper.load_model.return_value.eval.return_value
            model.transcribe.return_value = {"text": " 012345 "}
            with (
                patch.object(stt, "WEIGHTS_SHA256", stt.checksum(weights)),
                patch.object(stt, "version", return_value=stt.WHISPER_VERSION),
                patch.dict("sys.modules", {"torch": torch, "whisper": whisper}),
            ):
                transcribe = stt.load_transcriber(weights, "cpu")
                samples = object()
                self.assertEqual(transcribe(samples), "012345")
                self.assertEqual(transcribe(samples), "012345")
            whisper.load_model.assert_called_once_with(str(weights), device="cpu")
            self.assertEqual(model.transcribe.call_count, 2)
            model.transcribe.assert_called_with(
                samples, language="id", task="transcribe", temperature=0.0,
                fp16=False, condition_on_previous_text=False, verbose=None,
            )

    def test_manifest_keeps_codes_and_evaluation_does_not_send_them_to_asr(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            for name in ("exact.wav", "mismatch.wav", "unsafe.wav"):
                (folder / name).write_bytes(b"fixture")
            manifest = folder / "cases.csv"
            manifest.write_text(
                "audio_path,spoken_code,expected_code\n"
                "exact.wav,012345,012345\n"
                "mismatch.wav,012346,012345\n"
                "unsafe.wav,012346,012345\n"
                "missing.wav,012345,012345\n",
                encoding="utf-8",
            )
            examples = stt.read_manifest(manifest)
            self.assertEqual(examples[0], stt.Example(folder / "exact.wav", "012345", "012345"))
            transcribe = Mock(side_effect=["012345", "012346", "012345"])
            samples = object()
            with patch.object(stt, "decode_pcm", return_value=samples):
                report = stt.evaluate(examples, transcribe)
            self.assertEqual([call.args for call in transcribe.call_args_list], [(samples,)] * 3)
            self.assertEqual(report["processed"], 3)
            self.assertEqual(report["exact_matches"], 2)
            self.assertEqual(report["exact_code_rate"], 0.5)
            self.assertEqual((report["true_accepts"], report["true_rejects"], report["false_accepts"]), (1, 1, 1))
            self.assertEqual(report["errors"], 1)
            self.assertEqual(report["error_cases"], [{"case": 4, "error": "FileNotFoundError"}])
            self.assertNotIn("012345", json.dumps(report))
            self.assertNotIn(root, json.dumps(report))

    def test_manifest_rejects_invalid_code_and_extra_fields(self):
        with tempfile.TemporaryDirectory() as root:
            manifest = Path(root) / "cases.csv"
            for row in ("clip.wav,12345,012345", "clip.wav,012345,012345,extra", "clip.wav,012345"):
                manifest.write_text("audio_path,spoken_code,expected_code\n" + row + "\n", encoding="utf-8")
                with self.assertRaises(ValueError):
                    stt.read_manifest(manifest)
