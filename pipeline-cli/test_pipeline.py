"""Automated unit and integration tests for the 100% cloud avatar-pipeline scripts."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import common  # noqa: E402


def _load_module(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS_DIR / filename)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


audit_mod = _load_module("audit_mod", "02_auditar_videos.py")
extract_mod = _load_module("extract_mod", "03_extrair_audio.py")
transcribe_mod = _load_module("transcribe_mod", "04_transcrever_nuvem.py")
llm_mod = _load_module("llm_mod", "05_gerar_manual_e_roteiro.py")
tts_mod = _load_module("tts_mod", "06_sintetizar_voz_nuvem.py")
daily_mod = _load_module("daily_mod", "07_gerar_lote_diario.py")
gemini_tts_mod = _load_module("gemini_tts_mod", "08_gemini_tts_voz.py")


class TestCommonHelpers(unittest.TestCase):
    def test_parse_fraction_handles_ntsc_and_invalid(self) -> None:
        self.assertEqual(common.parse_fraction("30000/1001"), 29.97)
        self.assertEqual(common.parse_fraction("60/1"), 60.0)
        self.assertIsNone(common.parse_fraction("0/0"))
        self.assertIsNone(common.parse_fraction(None))

    def test_parse_ebur128_and_silence(self) -> None:
        ebur = "Summary:\n  I: -14.1 LUFS\n  LRA: 2.5 LU\n  Peak: -1.0 dBFS\n"
        stats = common.parse_ebur128_summary(ebur)
        self.assertEqual(stats.integrated_lufs, -14.1)
        self.assertEqual(stats.loudness_range_lu, 2.5)
        self.assertEqual(stats.true_peak_dbfs, -1.0)
        self.assertEqual(common.parse_silence_duration("silence_duration: 1.5\nsilence_duration: 2.0"), 3.5)

    def test_load_env_file_parses_without_mutating_environ(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text("# comment\nGROQ_API_KEY='gsk_test_123'\nEMPTY=\n", encoding="utf-8")
            parsed = common.load_env_file(env_path)
            self.assertEqual(parsed["GROQ_API_KEY"], "gsk_test_123")
            self.assertEqual(parsed["EMPTY"], "")

    def test_encode_multipart_form_contains_fields_and_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "clip.mp3"
            sample.write_bytes(b"ID3fakebytes")
            body, ctype = common.encode_multipart_form(
                fields=[("model", "whisper-large-v3"), ("language", "pt")],
                files=[("file", sample)],
            )
            self.assertIn("multipart/form-data; boundary=", ctype)
            self.assertIn(b"whisper-large-v3", body)
            self.assertIn(b"ID3fakebytes", body)


class TestCloudTranscriptionAndLlm(unittest.TestCase):
    def test_normalize_gemini_response_extracts_verbatim_text(self) -> None:
        payload = {
            "candidates": [
                {"content": {"parts": [{"text": "Cara, olha só... na prática funciona assim."}]}}
            ]
        }
        text, segments = transcribe_mod.normalize_provider_response("gemini", payload)
        self.assertEqual(segments, [])
        self.assertIn("olha só...", text)

    def test_normalize_groq_response_inserts_phonetic_ellipsis(self) -> None:
        payload = {
            "segments": [
                {"start": 0.0, "end": 2.0, "text": "Olha só, na prática funciona assim."},
                {"start": 3.1, "end": 5.0, "text": "Você reduz a conta já no primeiro mês."},
            ]
        }
        text, segments = transcribe_mod.normalize_provider_response("groq", payload)
        self.assertEqual(len(segments), 2)
        self.assertIn("funciona assim...", text)

    def test_normalize_elevenlabs_scribe_groups_words(self) -> None:
        payload = {
            "text": "Olha só beleza",
            "words": [
                {"type": "word", "text": "Olha", "start": 0.0, "end": 0.3},
                {"type": "word", "text": "só", "start": 0.35, "end": 0.6},
                {"type": "word", "text": "beleza", "start": 2.0, "end": 2.4},
            ],
        }
        text, segments = transcribe_mod.normalize_provider_response("elevenlabs", payload)
        self.assertEqual(len(segments), 2)
        self.assertIn("Olha só...", text)

    def test_cloud_llm_gemini_and_tts_call_mocked_http(self) -> None:
        with mock.patch.object(llm_mod, "require_env_var", return_value="fake-key"):
            with mock.patch.object(
                llm_mod,
                "http_post_json",
                return_value={"candidates": [{"content": {"parts": [{"text": "Roteiro teste..."}]}}]},
            ):
                out = llm_mod.call_cloud_llm(
                    provider="gemini",
                    model="gemini-2.5-pro",
                    system_prompt="sys",
                    user_prompt="usr",
                )
                self.assertEqual(out, "Roteiro teste...")

        with mock.patch.object(tts_mod, "http_post_bytes", return_value=b"MP3DATA") as mocked:
            audio = tts_mod.synthesize_elevenlabs("Olá...", voice_id="v123", api_key="k123")
            self.assertEqual(audio, b"MP3DATA")
            mocked.assert_called_once()


    def test_gemini_tts_decodes_raw_pcm_to_valid_wav(self) -> None:
        import base64

        pcm = b"\x00\x00" * 2400
        resp = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "inlineData": {
                                    "mimeType": "audio/L16;codec=pcm;rate=24000",
                                    "data": base64.b64encode(pcm).decode("ascii"),
                                }
                            }
                        ]
                    }
                }
            ]
        }
        wav_bytes, ext = gemini_tts_mod.decode_gemini_audio_response(resp)
        self.assertEqual(ext, ".wav")
        self.assertEqual(wav_bytes[:4], b"RIFF")
        self.assertGreater(len(wav_bytes), len(pcm))


class TestDailyBatchGenerator(unittest.TestCase):
    def test_build_intent_slots_and_slugify(self) -> None:
        slots = daily_mod.build_intent_slots(10)
        self.assertEqual(len(slots), 10)
        self.assertEqual(slots.count("tecnico"), 4)
        self.assertEqual(slots.count("historia"), 3)
        self.assertEqual(slots.count("cta"), 3)
        self.assertEqual(daily_mod.slugify("Dimensionamento 380V — Carregador Rápido!"), "dimensionamento-380v-carregador-rapido")

    def test_extract_json_array_handles_fences(self) -> None:
        raw = '```json\n[{"numero": 1, "titulo": "Teste"}]\n```'
        parsed = daily_mod.extract_json_array(raw)
        self.assertEqual(parsed[0]["titulo"], "Teste")

    def test_check_script_quality_catches_cliches_and_markdown(self) -> None:
        bad = "**Gancho:** No cenário atual [sorri] é fundamental ressaltar isso."
        warnings = daily_mod.check_script_quality(bad, target_seconds=45)
        self.assertTrue(any("Clichê" in w for w in warnings))
        self.assertTrue(any("Markdown" in w for w in warnings))
        self.assertTrue(any("colchetes" in w for w in warnings))


class TestAuditHeuristics(unittest.TestCase):
    def test_flags_narrow_lra_and_no_silence(self) -> None:
        audio_flag, visual_flag, notes = audit_mod.evaluate_flags(
            width=1080,
            height=1920,
            audio_sample_rate=44100,
            loudness=common.LoudnessStats(-14.1, 2.2, -1.0),
            silence_ratio=0.0,
        )
        self.assertEqual(audio_flag, "REVISAR (ouvir)")
        self.assertEqual(visual_flag, "1080p+ (checar cortes)")
        self.assertTrue(any("LRA" in n or "dinâmica" in n for n in notes))


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"),
    "ffmpeg e ffprobe são necessários para o teste de integração leve",
)
class TestLightweightMediaPipeline(unittest.TestCase):
    def test_fast_audit_and_audio_extract_on_synthetic_video(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_dir = root / "raw" / "ClienteTeste"
            raw_dir.mkdir(parents=True)
            sample_mp4 = raw_dir / "2026-12-07_demo.mp4"

            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=blue:s=1080x1920:r=30:d=3",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:sample_rate=44100:duration=3",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    str(sample_mp4),
                ],
                check=True,
            )

            md_out = root / "report.md"
            json_out = root / "report.json"
            rc = audit_mod.main([
                "--input-dir",
                str(root / "raw"),
                "--output-md",
                str(md_out),
                "--output-json",
                str(json_out),
                "--audio-stats",
            ])
            self.assertEqual(rc, 0)
            data = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertEqual(len(data), 1)
            self.assertEqual(data[0]["width"], 1080)
            self.assertIsNotNone(data[0]["loudness"]["integrated_lufs"])

            audio_dir = root / "audio"
            rc_ext = extract_mod.main([
                "--input-dir",
                str(root / "raw"),
                "--output-dir",
                str(audio_dir),
                "--format",
                "mp3",
            ])
            self.assertEqual(rc_ext, 0)
            self.assertEqual(len(list(audio_dir.glob("*.mp3"))), 1)


if __name__ == "__main__":
    unittest.main()
