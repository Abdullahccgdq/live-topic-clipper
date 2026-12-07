"""Pure tests: no media encoding, downloads, model loading, or temporary deletion."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import asr
import media
from common import ClipError, json_hash


def video_info(audio: bool = True, rotation: float = -90) -> dict:
    streams = [{"codec_type": "video", "codec_name": "prores", "width": 1920,
                "height": 1080, "pix_fmt": "yuv422p10le", "avg_frame_rate": "25/1",
                "color_transfer": "arib-std-b67", "color_primaries": "bt2020",
                "color_space": "bt2020nc", "side_data_list": [{"rotation": rotation}]}]
    if audio:
        streams.append({"codec_type": "audio", "codec_name": "pcm_s24le",
                        "sample_rate": "48000", "channels": 2, "sample_fmt": "s32"})
    return {"format": {"duration": "30", "start_time": "0"}, "streams": streams}


class MediaUnitTests(unittest.TestCase):
    def test_generic_metadata_and_equivalent_rotation(self):
        before, after = video_info(), video_info(rotation=270)
        result = media._validate_metadata(before, after)
        self.assertEqual(result["video"]["codec_name"], "prores")
        self.assertEqual(result["audio"]["codec_name"], "pcm_s24le")

    def test_video_only_is_supported(self):
        result = media._validate_metadata(video_info(False), video_info(False))
        self.assertIsNone(result["audio"])

    def test_color_and_audio_changes_fail(self):
        for key, value in (("color_transfer", "bt709"), ("pix_fmt", "yuv420p")):
            after = video_info()
            after["streams"][0][key] = value
            with self.assertRaises(ClipError):
                media._validate_metadata(video_info(), after)
        with self.assertRaises(ClipError):
            media._validate_metadata(video_info(), video_info(False))

    def test_padding_shrinks_before_and_after_exclusions(self):
        settings = media._effective_settings({})
        exclusions = [{"start": 0.0, "end": 4.8}, {"start": 10.2, "end": 20.0}]
        start, end, lower = media._padding(5.0, 10.0, 30.0, exclusions, settings, 0.04)
        self.assertAlmostEqual(start, 4.88)
        self.assertAlmostEqual(end, 10.12)
        self.assertAlmostEqual(lower, 4.88)
        self.assertFalse(media._intersects(start, end, exclusions))

    def test_core_exclusion_and_no_safe_padding_fail(self):
        settings = media._effective_settings({})
        with self.assertRaises(ClipError):
            media._padding(5, 10, 30, [{"start": 6, "end": 7}], settings, 0.04)
        with self.assertRaises(ClipError):
            media._padding(5, 10, 30, [{"start": 4, "end": 4.99}], settings, 0.04)

    def test_no_keyframe_respects_bounded_expansion(self):
        settings = media._effective_settings({"keyframe_lookback_seconds": 5})
        with patch.object(media, "_packets", return_value=[]) as packets:
            with self.assertRaises(ClipError):
                media._choose_keyframe(Path("source.mov"), video_info(), "ffprobe", Path("logs"),
                                       "clip", 15, 15.7, 0, settings, 0.08)
        self.assertEqual(packets.call_count, 3)  # lookbacks 2,4,5; never a full scan
        self.assertGreaterEqual(packets.call_args.args[-2], 10)

    def test_keyframe_with_forbidden_dts_is_rejected(self):
        packets = [{"pts_time": "5", "dts_time": "4.7", "flags": "K_", "data_hash": "SHA256:abc"}]
        with patch.object(media, "_packets", return_value=packets):
            with self.assertRaises(ClipError):
                media._choose_keyframe(Path("source.mov"), video_info(), "ffprobe", Path("logs"),
                                       "clip", 5, 5.5, 4.8, media._effective_settings({}), 0.08)

    def test_keyframe_uses_container_origin(self):
        info = video_info()
        info["format"]["start_time"] = "100"
        packets = [{"pts_time": "105", "dts_time": "104.96", "flags": "K_", "data_hash": "SHA256:abc"}]
        with patch.object(media, "_packets", return_value=packets) as probe:
            seek, _ = media._choose_keyframe(Path("source.mov"), info, "ffprobe", Path("logs"),
                                            "clip", 5.2, 5.5, 0, media._effective_settings({}), 0.08)
        self.assertEqual(seek, 5)
        self.assertGreaterEqual(probe.call_args.args[-2], 100)

    def test_invalid_export_knobs_fail(self):
        for settings in ({"decode_seconds": 0}, {"head_margin_seconds": -1},
                         {"max_start_pre_roll_seconds": float("nan")}):
            with self.assertRaises(ClipError):
                media._effective_settings(settings)

    def test_incomplete_receipt_never_reused(self):
        with self.assertRaises(ClipError):
            media._check_receipt({"completed": False}, "signature", Path("clip.mov"))


class AsrCacheUnitTests(unittest.TestCase):
    def test_chunk_ranges_keep_original_timeline(self):
        ranges = asr.chunk_ranges(1201, 600, 5)
        self.assertEqual(ranges[1], {"index": 1, "start": 600, "end": 1200,
                                     "read_start": 595, "read_end": 1201})
        self.assertEqual(ranges[2]["end"], 1201)

    def test_midpoint_merge_preserves_words_and_exact_repeats_only(self):
        segment = {"start": 3.0, "end": 5.0, "text": "hello",
                   "words": [{"start": 3, "end": 4, "text": "hello", "probability": 0.9}]}
        parts = [({"start": 0, "end": 10}, [segment, dict(segment, start=3.2, end=4.8),
                    {"start": 7, "end": 9, "text": "hello again"}]),
                 ({"start": 10, "end": 20}, [{"start": 9, "end": 12, "text": "cross-boundary"}])]
        merged, removed = asr.merge_segments(parts)
        self.assertEqual(removed, 1)
        self.assertEqual(len(merged), 3)
        self.assertEqual(merged[0]["words"], segment["words"])
        self.assertEqual([s["id"] for s in merged], ["S000001", "S000002", "S000003"])

    def test_chunk_checksum_and_identity_are_both_required(self):
        identity = {"source": "synthetic", "settings": {"beam": 5}}
        bounds = {"index": 0, "start": 0, "end": 10, "read_start": 0, "read_end": 10}
        segments = [{"start": 1, "end": 2, "text": "real evidence"}]
        part = {"schema_version": 1, "cache_key": json_hash(identity), "identity": identity,
                "bounds": bounds, "completed": True, "segments": segments,
                "segments_sha256": json_hash(segments)}
        self.assertEqual(asr._validate_chunk(part, identity, bounds, Path("chunk.json")), segments)
        altered = deepcopy(part)
        altered["segments"][0]["text"] = "altered"
        with self.assertRaises(ClipError):
            asr._validate_chunk(altered, identity, bounds, Path("chunk.json"))
        with self.assertRaises(ClipError):
            asr._validate_chunk(part, {"source": "different"}, bounds, Path("chunk.json"))

    def test_fake_or_out_of_range_word_timings_fail(self):
        with self.assertRaises(ClipError):
            asr._validate_segments([{"start": 1, "end": 2, "text": "word",
                                     "words": [{"start": 0, "end": 3, "text": "word"}]}],
                                   0, 10, "test")


if __name__ == "__main__":
    unittest.main()
