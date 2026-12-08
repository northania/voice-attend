import hashlib
import io
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import numpy as np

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
            spec = replace(stt.MODELS["small"], sha256=sha)
            with patch.object(stt, "urlopen") as connect:
                with self.assertRaisesRegex(ValueError, "subperintah download"):
                    stt.load_transcriber(weights, "cpu", spec)
                connect.assert_not_called()
                weights.write_bytes(b"existing")
                connect.return_value = io.BytesIO(b"not the expected model")
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    stt.download_weights(weights, spec)
                self.assertEqual(weights.read_bytes(), b"existing")
                self.assertEqual(list(Path(root).iterdir()), [weights])

                connect.return_value = io.BytesIO(valid)
                stt.download_weights(weights, spec)
                self.assertEqual(weights.read_bytes(), valid)
                stt.download_weights(weights, spec)
                self.assertEqual(connect.call_count, 2)

    def test_verified_local_model_loads_once_without_answer_prompt(self):
        with tempfile.TemporaryDirectory() as root:
            weights = Path(root) / "medium.pt"
            weights.write_bytes(b"test")
            spec = replace(stt.MODELS["medium"], sha256=stt.checksum(weights))
            torch = Mock()
            torch.inference_mode.return_value = MagicMock()
            whisper = Mock()
            model = whisper.load_model.return_value.eval.return_value
            read_only = np.frombuffer(np.array([0.0, 0.25, -0.5], dtype=np.float32).tobytes(), dtype=np.float32)
            strided = np.arange(6, dtype=np.float64)[::2]
            sources = iter((read_only, strided))

            def check_whisper_input(data, **options):
                source = next(sources)
                self.assertEqual(data.dtype, np.float32)
                self.assertTrue(data.flags.c_contiguous)
                self.assertTrue(data.flags.writeable)
                self.assertFalse(np.shares_memory(source, data))
                np.testing.assert_array_equal(data, source)
                self.assertEqual(options, {
                    "language": "id", "task": "transcribe", "temperature": 0.0, "fp16": False,
                    "condition_on_previous_text": False, "verbose": None,
                })
                data[0] = -1
                return {"text": " 012345 "}

            model.transcribe.side_effect = check_whisper_input
            with (
                patch.object(stt, "version", return_value=stt.WHISPER_VERSION),
                patch.dict("sys.modules", {"torch": torch, "whisper": whisper}),
            ):
                transcribe = stt.load_transcriber(weights, "cpu", spec)
                self.assertFalse(read_only.flags.writeable)
                self.assertFalse(strided.flags.c_contiguous)
                self.assertEqual(transcribe(read_only), "012345")
                self.assertEqual(transcribe(strided), "012345")
            whisper.load_model.assert_called_once_with(str(weights), device="cpu")
            self.assertEqual(model.transcribe.call_count, 2)
            np.testing.assert_array_equal(read_only, [0.0, 0.25, -0.5])
            np.testing.assert_array_equal(strided, [0, 2, 4])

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
            self.assertEqual(report["recordings_processed"], 3)
            self.assertEqual(report["extraction"]["original"]["exact_matches"], 2)
            self.assertEqual(report["extraction"]["original"]["exact_code_rate"], 0.5)
            self.assertEqual(report["challenge"]["original"], {
                "true_accepts": 1, "true_rejects": 1, "false_accepts": 1, "false_rejects": 0,
            })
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

    def test_no_code_and_derived_cases_are_separate_from_extraction(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            for name in ("match", "speech", "hallucinated", "old"):
                (folder / f"{name}.wav").write_bytes(b"fixture")
            manifest = folder / "cases.csv"
            manifest.write_text(
                "audio_path,spoken_code,expected_code,case_type\n"
                "match.wav,012345,012346,derived\n"
                "match.wav,012345,012345,original\n"
                "speech.wav,,908207,original\n"
                "hallucinated.wav,,908207,original\n"
                "old.wav,000111,000111,regression\n"
                "missing.wav,583062,583063,derived\n"
                "missing.wav,583062,583062,original\n",
                encoding="utf-8",
            )
            examples = stt.read_manifest(manifest)
            self.assertIsNone(examples[2].spoken_code)
            with patch.object(stt, "decode_pcm", return_value=object()):
                transcribe = Mock(side_effect=["012345", "Saya hadir", "908207", "00111"])
                report = stt.evaluate(examples, transcribe)
            self.assertEqual(transcribe.call_count, 4)
            self.assertEqual(report["extraction"]["original"], {
                "digit_recordings": 2, "exact_matches": 1, "exact_code_rate": 0.5,
                "no_code_recordings": 2, "no_code_rejected": 1, "no_code_extracted": 1,
            })
            self.assertEqual(report["extraction"]["regression"]["exact_matches"], 0)
            self.assertEqual(report["challenge"]["original"]["false_accepts"], 1)
            self.assertEqual(report["challenge"]["original"]["true_rejects"], 1)
            self.assertEqual(report["challenge"]["derived"]["true_rejects"], 1)
            self.assertEqual(report["challenge"]["regression"]["false_rejects"], 1)
            self.assertEqual(report["derived_skipped"], 1)
            self.assertEqual(report["errors"], 1)
            self.assertIsNotNone(report["latency"]["original"]["asr"]["p95_ms"])

    def test_derived_requires_original_ground_truth_and_one_digit_difference(self):
        with tempfile.TemporaryDirectory() as root:
            manifest = Path(root) / "cases.csv"
            for invalid in ("clip.wav,012354,012345", "clip.wav,012345,012345",
                            "clip.wav,012345,999999", "other.wav,012345,012346", "clip.wav,,012346"):
                with self.subTest(invalid=invalid):
                    manifest.write_text(
                        "audio_path,spoken_code,expected_code,case_type\n"
                        "clip.wav,012345,012345,original\n"
                        + invalid + ",derived\n",
                        encoding="utf-8",
                    )
                    with self.assertRaisesRegex(ValueError, "Kasus turunan"):
                        stt.read_manifest(manifest)

    def test_details_cli_reuses_original_transcript_and_keeps_stdout_aggregate_only(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root).resolve()
            audio = folder / "sample.wav"
            audio.write_bytes(b"fixture")
            manifest = folder / "cases.csv"
            manifest.write_text(
                "audio_path,spoken_code,expected_code,case_type\n"
                "sample.wav,012345,012346,derived\n"
                "sample.wav,012345,012345,original\n"
                "missing.wav,583062,583063,derived\n"
                "missing.wav,583062,583062,original\n",
                encoding="utf-8",
            )
            path = folder / "details.json"
            samples = object()
            transcribe = Mock(return_value="Kode: 012.345")
            stdout = io.StringIO()
            with (
                patch.object(stt, "load_transcriber", return_value=transcribe) as load,
                patch.object(stt, "decode_pcm", return_value=samples),
                patch.object(stt.sys, "stdout", stdout),
            ):
                self.assertEqual(stt.main([
                    "--model", "medium", "--cache-dir", str(folder),
                    "evaluate", str(manifest), "--details-output", str(path),
                ]), 1)
                self.assertEqual(stt.main([
                    "--model", "medium", "--cache-dir", str(folder),
                    "evaluate", str(manifest), "--details-output", str(path),
                ]), 1)
            load.assert_called_once_with(folder / "medium.pt", "cpu", stt.MODELS["medium"], beam_size=None)
            transcribe.assert_called_once_with(samples)
            rows = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual([row["case"] for row in rows], [1, 2, 3, 4])
            self.assertEqual(rows[0], {
                "case": 1, "case_type": "derived", "spoken_code": "012345", "expected_code": "012346",
                "transcript": "Kode: 012.345", "extracted_code": "012345", "extraction_match": True,
                "challenge_decision": "rejected", "technical_error": None,
            })
            self.assertEqual(rows[1]["transcript"], rows[0]["transcript"])
            self.assertEqual(rows[1]["extracted_code"], rows[0]["extracted_code"])
            self.assertEqual(rows[1]["challenge_decision"], "accepted")
            for row in rows[2:]:
                self.assertEqual(row["technical_error"], "FileNotFoundError")
                for key in ("transcript", "extracted_code", "challenge_decision", "extraction_match"):
                    self.assertIsNone(row[key])
            output = stdout.getvalue()
            self.assertNotIn("012345", output)
            self.assertNotIn("Kode: 012.345", output)
            self.assertEqual(json.loads(output)["errors"], 1)
            self.assertEqual(json.loads(output)["model"], "medium")

    def test_details_rejects_checkout_path_and_existing_file_without_overwriting(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            existing = folder / "details.json"
            existing.write_text("keep", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "sudah ada"):
                stt.details_path(existing)
            with self.assertRaisesRegex(ValueError, "sudah ada"):
                stt.write_details(existing, [])
            self.assertEqual(existing.read_text(encoding="utf-8"), "keep")

            inside = Path(stt.__file__).resolve().parents[2] / "never-created.json"
            with self.assertRaisesRegex(ValueError, "di luar checkout"):
                stt.details_path(inside)


    def test_cli_selects_pinned_model_and_separate_default_cache(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            with (
                patch.object(stt, "DEFAULT_CACHE", folder),
                patch.object(stt, "download_weights") as download,
                patch.object(stt.sys, "stdout", new_callable=io.StringIO) as stdout,
            ):
                reports = []
                for args in (["download"], ["--model", "medium", "download"]):
                    self.assertEqual(stt.main(args), 0)
                    reports.append(json.loads(stdout.getvalue()))
                    stdout.seek(0)
                    stdout.truncate()
            for index, name in enumerate(("small", "medium")):
                spec = stt.MODELS[name]
                self.assertEqual(download.call_args_list[index].args, (folder / f"whisper-{name}" / spec.filename, spec))
                self.assertEqual(reports[index]["model"], name)
                self.assertEqual(reports[index]["weights_sha256"], spec.sha256)
                self.assertEqual(reports[index]["pipeline"], f"whisper-{name}-id-mono16k-six-digits-v2")

    def test_medium_rejects_small_checkpoint_without_fetching(self):
        with tempfile.TemporaryDirectory() as root:
            weights = Path(root) / "medium.pt"
            weights.write_bytes(b"fixture representing small")
            small = replace(stt.MODELS["small"], sha256=stt.checksum(weights))
            medium = stt.MODELS["medium"]
            self.assertNotEqual(small.sha256, medium.sha256)
            with patch.object(stt, "urlopen") as connect:
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    stt.load_transcriber(weights, "cpu", medium)
                connect.assert_not_called()

    def test_cli_small_beam5_changes_only_beam_size_from_baseline(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            weights = folder / "small.pt"
            weights.write_bytes(b"fixture")
            spec = replace(stt.MODELS["small"], sha256=stt.checksum(weights))
            audio = folder / "clip.wav"
            audio.write_bytes(b"audio fixture")
            torch = Mock()
            torch.inference_mode.return_value = MagicMock()
            whisper = Mock()
            model = whisper.load_model.return_value.eval.return_value
            model.transcribe.return_value = {"text": "012345"}

            with (
                patch.dict(stt.MODELS, {"small": spec}),
                patch.object(stt, "version", return_value=stt.WHISPER_VERSION),
                patch.dict("sys.modules", {"torch": torch, "whisper": whisper}),
                patch.object(stt, "decode_pcm", return_value=np.zeros(2, dtype=np.float32)),
            ):
                for profile, beam in (("greedy", None), ("beam5", 5)):
                    with self.subTest(profile=profile), patch.object(stt.sys, "stdout", new_callable=io.StringIO) as stdout:
                        self.assertEqual(stt.main([
                            "--model", "small", "--cache-dir", root, "--decoding", profile,
                            "transcribe", str(audio),
                        ]), 0)
                        report = json.loads(stdout.getvalue())
                        self.assertEqual(report["decoding_profile"], profile)
                        self.assertEqual(report["beam_size"], beam)
                        self.assertEqual(report["code"], "012345")

            baseline, candidate = [call.kwargs for call in model.transcribe.call_args_list]
            self.assertEqual(baseline, {
                "language": "id", "task": "transcribe", "temperature": 0.0, "fp16": False,
                "condition_on_previous_text": False, "verbose": None,
            })
            self.assertEqual(candidate, {**baseline, "beam_size": 5})

    def test_cli_does_not_offer_beam5_for_medium(self):
        with (
            patch.object(stt, "load_transcriber") as load,
            patch.object(stt.sys, "stderr", new_callable=io.StringIO),
            self.assertRaises(SystemExit) as error,
        ):
            stt.main(["--model", "medium", "--decoding", "beam5", "evaluate", "manifest.csv"])
        self.assertEqual(error.exception.code, 2)
        load.assert_not_called()
