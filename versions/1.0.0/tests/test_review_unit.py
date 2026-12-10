"""Pure unittest coverage; synthetic fixtures stay under a new .validation run.

No cleanup/deletion, media tools, model inference, downloads or optional package
installation. XLSX-specific behaviour is tested through a simulated workbook.
"""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

PACKAGE = Path(__file__).resolve().parents[1]
SCRIPTS = PACKAGE / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import inputs
import review
from common import ClipError, json_hash


class InputFixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = PACKAGE / ".validation" / ("review-unit-" + uuid.uuid4().hex)
        cls.root.mkdir(parents=True, exist_ok=False)
        cls.serial = 0

    def fixture(self, suffix, content, *, bom=False):
        type(self).serial += 1
        path = self.root / f"fixture-{self.serial:04d}{suffix}"
        with path.open("x", encoding="utf-8-sig" if bom else "utf-8", newline="") as stream:
            stream.write(content)
        return path

    def json_fixture(self, data):
        return self.fixture(".json", json.dumps(data, ensure_ascii=False, allow_nan=False))

    def transcript(self, data, duration=100):
        return inputs.load_transcript(self.json_fixture(data), duration)


class TopicInputTests(InputFixtures):
    def test_json_chinese_aliases_and_normalised_fields(self):
        path = self.json_fixture({"topics": [{"编号": "A01", "话题": " 场景 ", "观点": "内容",
                                             "分类": "干货", "备注": "核对", "分数": "8.5", "不剪": "是"}]})
        self.assertEqual(inputs.load_topics(path), [{"id": "A01", "title": "场景", "content": "内容",
                                                    "category": "干货", "notes": "核对", "score": 8.5, "blocked": True}])

    def test_missing_ids_and_optional_fields(self):
        topics = inputs.load_topics(self.json_fixture([{"title": "One"}, {"标题": "Two"}]))
        self.assertEqual([topic["id"] for topic in topics], ["T001", "T002"])
        self.assertIsNone(topics[0]["score"])
        self.assertEqual(topics[0]["content"], "")
        self.assertIs(topics[0]["blocked"], False)

    def test_bom_csv_quotes_and_multiline(self):
        path = self.fixture(".csv", '话题ID,标题,内容,评分,禁用\r\nX1,"标题,含逗号","第一行\n第二行",9,否\r\n', bom=True)
        topic = inputs.load_topics(path)[0]
        self.assertEqual(topic["id"], "X1")
        self.assertEqual(topic["content"], "第一行\n第二行")
        self.assertEqual(topic["score"], 9)
        self.assertFalse(topic["blocked"])

    def test_blocked_values_are_explicit(self):
        for value in (True, 1, "true", "YES", "是", "不剪"):
            with self.subTest(value=value):
                topic = inputs.load_topics(self.json_fixture([{"title": "A", "blocked": value}]))[0]
                self.assertIs(topic["blocked"], True)
        for value in (False, 0, "false", "NO", "否", "", None):
            with self.subTest(value=value):
                topic = inputs.load_topics(self.json_fixture([{"title": "A", "blocked": value}]))[0]
                self.assertIs(topic["blocked"], False)
        for value in (2, -1, "maybe", "disabled?", [], {}, 1.0):
            with self.subTest(value=value), self.assertRaises(ClipError):
                inputs.load_topics(self.json_fixture([{"title": "A", "blocked": value}]))

    def test_duplicate_explicit_or_generated_ids_fail(self):
        for rows in ([{"id": "A", "title": "One"}, {"id": "A", "title": "Two"}],
                     [{"title": "One"}, {"id": "T001", "title": "Two"}]):
            with self.subTest(rows=rows), self.assertRaises(ClipError):
                inputs.load_topics(self.json_fixture(rows))

    def test_nonempty_title_and_table_header_required(self):
        for row in ({"title": " "}, {"content": "No title"}, {"title": []}):
            with self.subTest(row=row), self.assertRaises(ClipError):
                inputs.load_topics(self.json_fixture([row]))
        with self.assertRaises(ClipError):
            inputs.load_topics(self.fixture(".csv", "id,content\n1,body\n"))

    def test_scores_must_be_finite_non_boolean(self):
        for value in (True, "NaN", "Infinity", "unknown", {}):
            with self.subTest(value=value), self.assertRaises(ClipError):
                inputs.load_topics(self.json_fixture([{"title": "A", "score": value}]))

    def test_conflicting_aliases_and_duplicate_table_columns_fail(self):
        with self.assertRaises(ClipError):
            inputs.load_topics(self.json_fixture([{"title": "A", "标题": "B"}]))
        with self.assertRaises(ClipError):
            inputs.load_topics(self.fixture(".csv", "title,标题\nA,B\n"))

    def test_csv_skips_blank_rows_but_rejects_extra_values(self):
        rows = inputs.load_topics(self.fixture(".csv", "title,notes\nA,note\n,\n\nB,\n"))
        self.assertEqual([row["title"] for row in rows], ["A", "B"])
        with self.assertRaises(ClipError):
            inputs.load_topics(self.fixture(".csv", "title\nA,extra\n"))

    def test_missing_unknown_and_malformed_inputs_fail(self):
        for path in (self.root / "not-created.json", self.fixture(".txt", "text"),
                     self.fixture(".json", "{"), self.json_fixture({"wrong": []}),
                     self.json_fixture(["not an object"])):
            with self.subTest(path=path), self.assertRaises(ClipError):
                inputs.load_topics(path)
        self.assertEqual(inputs.load_topics(self.json_fixture([])), [])

    @staticmethod
    def fake_workbook(rows):
        cells = [[SimpleNamespace(value=value, data_type="f" if isinstance(value, str) and value.startswith("=") else "s")
                  for value in row] for row in rows]
        book = SimpleNamespace(active=SimpleNamespace(iter_rows=lambda: iter(cells)), closed=False)
        book.close = lambda: setattr(book, "closed", True)
        return book

    def test_xlsx_optional_reader_and_literal_values(self):
        workbook = self.fake_workbook([["标题", "编号", "禁用"], ["标题A", 1, 0]])
        calls = []
        module = ModuleType("openpyxl")
        def load_workbook(path, **kwargs):
            calls.append(kwargs)
            return workbook
        module.load_workbook = load_workbook
        with patch.dict(sys.modules, {"openpyxl": module}):
            topic = inputs.load_topics(self.fixture(".xlsx", "simulated workbook"))[0]
        self.assertEqual(topic["id"], "1")
        self.assertFalse(topic["blocked"])
        self.assertEqual(calls, [{"read_only": True, "data_only": False, "keep_links": False}])
        self.assertTrue(workbook.closed)

    def test_xlsx_recognised_field_formulas_fail_and_workbook_closes(self):
        for column in ("标题", "编号", "禁用", "评分", "内容"):
            workbook = self.fake_workbook([["title", column] if column != "标题" else ["标题"],
                                           ["A", "=1+1"] if column != "标题" else ["=1+1"]])
            module = ModuleType("openpyxl")
            module.load_workbook = lambda *args, **kwargs: workbook
            with self.subTest(column=column), patch.dict(sys.modules, {"openpyxl": module}), self.assertRaises(ClipError):
                inputs.load_topics(self.fixture(".xlsx", "simulated workbook"))
            self.assertTrue(workbook.closed)

    def test_xlsx_missing_dependency_has_no_installer(self):
        with patch.dict(sys.modules, {"openpyxl": None}), self.assertRaisesRegex(ClipError, "No installation attempted"):
            inputs.load_topics(self.fixture(".xlsx", "simulated workbook"))


class TranscriptInputTests(InputFixtures):
    def test_json_preserves_valid_ids_real_words_and_probabilities(self):
        words = [{"start": 2.1, "end": 2.8, "text": "词", "probability": 0.9}]
        segments = [{"id": "LATE", "start": 2, "end": 3, "text": "后", "words": words,
                     "avg_logprob": -0.3, "no_speech_prob": 0.05},
                    {"id": "EARLY", "start": 0, "end": 1, "text": "前"}]
        path = self.json_fixture({"segments": segments})
        result = inputs.load_transcript(path, 10)
        self.assertEqual([segment["id"] for segment in result["segments"]], ["EARLY", "LATE"])
        self.assertEqual(result["segments"][1]["words"], words)
        self.assertEqual(result["segments"][1]["avg_logprob"], -0.3)
        self.assertNotIn("words", result["segments"][0])
        self.assertEqual(result["source"], str(path.resolve()))
        self.assertEqual(result["timeline"], inputs.TIMELINE)

    def test_invalid_missing_or_duplicate_ids_renumber_every_segment(self):
        for ids in (("valid", None), ("same", "same"), (1, "valid"), (" padded ", "valid"), ([], "valid")):
            segments = [{"id": ids[0], "start": 2, "end": 3, "text": "late"},
                        {"id": ids[1], "start": 0, "end": 1, "text": "early"}]
            with self.subTest(ids=ids):
                result = self.transcript(segments)
                self.assertEqual([segment["id"] for segment in result["segments"]], ["S000001", "S000002"])

    def test_dedup_is_exact_text_and_interval_only(self):
        segments = [{"start": 1, "end": 3, "text": "same"},
                    {"start": 1, "end": 3, "text": "same"},
                    {"start": 1.1, "end": 2.9, "text": "same"},
                    {"start": 1, "end": 3, "text": " same "},
                    {"start": 10, "end": 11, "text": "same"}]
        result = self.transcript(segments)
        self.assertEqual(result["removed_exact_duplicates"], 1)
        self.assertEqual(len(result["segments"]), 4)

    def test_checksum_is_checked_before_sorting_or_dedup(self):
        segments = [{"start": 2, "end": 3, "text": "late"}, {"start": 0, "end": 1, "text": "early"}]
        result = self.transcript({"segments": segments, "segments_sha256": json_hash(segments)})
        self.assertEqual(result["segments"][0]["text"], "early")
        altered = deepcopy(segments)
        altered[0]["text"] = "tampered"
        with self.assertRaisesRegex(ClipError, "segments_sha256"):
            self.transcript({"segments": altered, "segments_sha256": json_hash(segments)})

    def test_srt_bom_multiline_and_original_seconds(self):
        path = self.fixture(".srt", "1\r\n00:00:05,100 --> 00:00:06,500\r\n第一行\r\n第二行\r\n\r\n2\r\n00:00:10.000 --> 00:00:11.000\r\n下一句\r\n", bom=True)
        result = inputs.load_transcript(path, 20)
        first = result["segments"][0]
        self.assertEqual((first["start"], first["end"]), (5.1, 6.5))
        self.assertEqual(first["text"], "第一行\n第二行")
        self.assertEqual(first["id"], "S000001")
        self.assertNotIn("words", first)

    def test_malformed_srt_never_silently_skips_cues(self):
        for text in ("1\n00:99:00,000 --> 00:00:02,000\nwrong", "not timestamps\ntext",
                     "1\n00:00:01,000 --> 00:00:02,000", "1\n00:00:03,000 --> 00:00:02,000\nbackwards"):
            with self.subTest(text=text), self.assertRaises(ClipError):
                inputs.load_transcript(self.fixture(".srt", text), 100)

    def test_finite_numeric_non_boolean_timestamps(self):
        for start, end in ((True, 2), (0, False), ("0", 2), (-0.01, 1), (2, 2), (3, 2), (0, 100.026)):
            with self.subTest(start=start, end=end), self.assertRaises(ClipError):
                self.transcript([{"start": start, "end": end, "text": "text"}])
        for literal in ("NaN", "Infinity", "1e999"):
            path = self.fixture(".json", '[{"start":0,"end":' + literal + ',"text":"text"}]')
            with self.subTest(literal=literal), self.assertRaises(ClipError):
                inputs.load_transcript(path, 100)
        self.assertEqual(self.transcript([{"start": 99, "end": 100.025, "text": "tail"}])["segments"][0]["end"], 100.025)

    def test_invalid_duration_and_text_fail(self):
        path = self.json_fixture([])
        for duration in (True, 0, -1, "100", float("nan"), float("inf")):
            with self.subTest(duration=duration), self.assertRaises(ClipError):
                inputs.load_transcript(path, duration)
        for text in ("", " ", None, 1):
            with self.subTest(text=text), self.assertRaises(ClipError):
                self.transcript([{"start": 0, "end": 1, "text": text}])

    def test_word_bounds_types_and_probabilities_fail_closed(self):
        good = {"start": 1.1, "end": 1.8, "text": "word", "probability": 0.9}
        bad_words = [dict(good, start=True), dict(good, start=0), dict(good, end=3),
                     dict(good, end=1), dict(good, text=""), dict(good, probability=1.1),
                     dict(good, prob=True), {"text": "missing times"}]
        for word in bad_words:
            with self.subTest(word=word), self.assertRaises(ClipError):
                self.transcript([{"start": 1, "end": 2, "text": "word", "words": [word]}])
        for words in (None, {}, [None]):
            with self.subTest(words=words), self.assertRaises(ClipError):
                self.transcript([{"start": 1, "end": 2, "text": "word", "words": words}])

    def test_word_alias_is_preserved_without_fabricated_times(self):
        word = {"start": 1.2, "end": 1.2, "word": "词", "prob": 0.8}
        segment = self.transcript([{"start": 1, "end": 2, "text": "词", "words": [word]}])["segments"][0]
        self.assertEqual(segment["words"][0], dict(word, text="词"))

    def test_segment_probabilities_are_finite_and_in_range(self):
        for key, value in (("avg_logprob", True), ("no_speech_prob", -0.1), ("no_speech_prob", 1.1), ("prob", "0.7")):
            with self.subTest(key=key, value=value), self.assertRaises(ClipError):
                self.transcript([dict(start=0, end=1, text="text", **{key: value})])

    def test_canonical_and_legacy_timeline_aliases_only(self):
        for timeline in (inputs.TIMELINE, "seconds from video start"):
            with self.subTest(timeline=timeline):
                result = self.transcript({"timeline": timeline, "segments": []})
                self.assertEqual(result["timeline"], inputs.TIMELINE)
        for timeline in ("wallclock", "milliseconds", "seconds from audio start", [], None):
            with self.subTest(timeline=timeline), self.assertRaises(ClipError):
                self.transcript({"timeline": timeline, "segments": []})

    def test_empty_transcripts_are_valid_and_unsupported_files_fail(self):
        self.assertEqual(self.transcript([])["segments"], [])
        self.assertEqual(inputs.load_transcript(self.fixture(".srt", ""), 10)["segments"], [])
        for data in ({"wrong": []}, {"segments": [] , "schema_version": True}, [None]):
            with self.subTest(data=data), self.assertRaises(ClipError):
                self.transcript(data)
        with self.assertRaises(ClipError):
            inputs.load_transcript(self.fixture(".vtt", "WEBVTT"), 10)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.topics = [{"id": identifier, "title": title, "content": "", "category": category,
                        "notes": "", "score": None, "blocked": blocked}
                       for identifier, title, category, blocked in (("T1", "One", "A", False),
                                                                   ("T2", "Two", "B", False),
                                                                   ("T3", "Three", "", True),
                                                                   ("T4", "Four", "", False))]
        self.transcript = {"schema_version": 1, "timeline": inputs.TIMELINE,
                           "segments": [{"id": "S1", "start": 2, "end": 6, "text": "one"},
                                        {"id": "S2", "start": 9, "end": 12, "text": "boundary",
                                         "words": [{"start": 9, "end": 10, "text": "boundary", "probability": 0.8}]},
                                        {"id": "S3", "start": 17, "end": 20, "text": "three"},
                                        {"id": "S4", "start": 27, "end": 30, "text": "four"}]}

    @staticmethod
    def item(topic_id="T1", start=2, end=6, evidence="S1", status="ready", **extra):
        result = {"topic_id": topic_id, "start": start, "end": end, "title": "Clip", "status": status,
                  "reason": "Observed in cited transcript", "evidence_ids": [evidence], "exclusions": []}
        result.update(extra)
        return result

    @staticmethod
    def data(items=None, coverage=None, not_observed=None):
        return {"schema_version": 1, "run_id": "run-test", "coverage": [{"start": 0, "end": 40}] if coverage is None else coverage,
                "items": [] if items is None else items,
                "not_observed_topic_ids": [] if not_observed is None else not_observed}

    def validate(self, data, full=True):
        return review.validate_review(data, self.topics, self.transcript, 40, "run-test", require_full=full)

    def combine(self, parts):
        return review.combine_reviews(parts, self.topics, self.transcript, 40, "run-test")

    def test_packets_keep_full_cross_boundary_segments_and_source_times(self):
        packets = review.make_packets(self.transcript, self.topics, 40, 10, 1, "run-test")
        self.assertEqual([packet["packet_id"] for packet in packets], ["W001", "W002", "W003", "W004"])
        self.assertEqual(packets[1]["scope"], {"start": 10, "end": 20, "context_start": 9, "context_end": 21})
        for packet in packets[:2]:
            segment = next(segment for segment in packet["segments"] if segment["id"] == "S2")
            self.assertEqual((segment["start"], segment["end"]), (9, 12))
            self.assertEqual(segment["words"], self.transcript["segments"][1]["words"])
        packets[0]["topics"][0]["title"] = "changed copy"
        packets[0]["segments"][0]["text"] = "changed copy"
        self.assertEqual(self.topics[0]["title"], "One")
        self.assertEqual(self.transcript["segments"][0]["text"], "one")

    def test_packets_include_silent_windows_and_final_short_scope(self):
        transcript = {"segments": []}
        packets = review.make_packets(transcript, self.topics, 25, 10, 0, "run-test")
        self.assertEqual(len(packets), 3)
        self.assertTrue(all(packet["segments"] == [] for packet in packets))
        self.assertEqual(packets[-1]["scope"], {"start": 20, "end": 25, "context_start": 20, "context_end": 25})

    def test_invalid_packet_settings_or_noncanonical_ids_fail(self):
        for window, context in ((0, 1), (-1, 1), (True, 1), (10, -1), (10, float("nan"))):
            with self.subTest(window=window, context=context), self.assertRaises(ClipError):
                review.make_packets(self.transcript, self.topics, 40, window, context, "run-test")
        transcript = deepcopy(self.transcript)
        transcript["segments"][0]["id"] = None
        with self.assertRaises(ClipError):
            review.make_packets(transcript, self.topics, 40, 10, 1, "run-test")

    def test_plan_sorts_clips_assigns_ids_and_preserves_original_fields(self):
        data = self.data([self.item("T2", 17, 20, "S3", title="Later", custom="keep"), self.item(title="Earlier")])
        before = deepcopy(data)
        plan = self.validate(data)
        self.assertEqual([clip["clip_id"] for clip in plan["clips"]], ["C001", "C002"])
        self.assertEqual([clip["category"] for clip in plan["clips"]], ["A", "B"])
        self.assertEqual(plan["clips"][1]["custom"], "keep")
        self.assertEqual(data, before)
        self.assertEqual(plan["source_duration"], 40)
        self.assertTrue(plan["coverage_complete"])

    def test_held_and_partial_states_remain_distinct_from_missing_topics(self):
        data = self.data([self.item(status="partial"), self.item("T3", 17, 20, "S3", status="held")], not_observed=["T2"])
        plan = self.validate(data)
        self.assertEqual([clip["status"] for clip in plan["clips"]], ["partial"])
        self.assertEqual([item["topic_id"] for item in plan["held"]], ["T3"])
        self.assertEqual(plan["unresolved_topic_ids"], ["T4"])
        self.assertEqual(plan["not_observed_topic_ids"], ["T2"])

    def test_coverage_union_merges_intersections_and_touching_edges(self):
        plan = self.validate(self.data(coverage=[{"start": 20, "end": 40}, {"start": 0, "end": 10}, {"start": 9, "end": 20}]))
        self.assertEqual(plan["coverage"], [{"start": 0, "end": 40}])
        self.assertEqual(plan["unresolved_topic_ids"], ["T1", "T2", "T3", "T4"])
        self.assertEqual(plan["not_observed_topic_ids"], [])

    def test_incomplete_global_coverage_fails_but_leaf_is_allowed(self):
        data = self.data([self.item()], coverage=[{"start": 0, "end": 10}])
        with self.assertRaisesRegex(ClipError, "coverage"):
            self.validate(data)
        self.assertFalse(self.validate(data, full=False)["coverage_complete"])
        gap = self.data(coverage=[{"start": 0, "end": 20}, {"start": 20.000001, "end": 40}])
        with self.assertRaises(ClipError):
            self.validate(gap)

    def test_item_must_be_completely_inside_covered_union(self):
        data = self.data([self.item(start=5, end=12, evidence="S2")], coverage=[{"start": 0, "end": 10}, {"start": 11, "end": 40}])
        with self.assertRaisesRegex(ClipError, "uncovered gap"):
            self.validate(data, full=False)

    def test_item_times_must_be_finite_source_seconds(self):
        for start, end in ((True, 6), (2, "6"), (-1, 6), (2, 41), (6, 6), (float("nan"), 6), (2, float("inf"))):
            with self.subTest(start=start, end=end), self.assertRaises(ClipError):
                self.validate(self.data([self.item(start=start, end=end)]))

    def test_held_also_requires_title_reason_and_real_intersecting_evidence(self):
        for extra in ({"title": " "}, {"reason": ""}, {"evidence_ids": []}, {"evidence_ids": ["unknown"]},
                      {"evidence_ids": ["S3"]}, {"evidence_ids": ["S1", "S1"]}):
            with self.subTest(extra=extra), self.assertRaises(ClipError):
                self.validate(self.data([self.item(status="held", **extra)]))

    def test_every_evidence_id_must_intersect_core_not_just_one(self):
        with self.assertRaisesRegex(ClipError, "does not intersect"):
            self.validate(self.data([self.item(evidence_ids=["S1", "S3"])]))
        with self.assertRaises(ClipError):
            self.validate(self.data([self.item(start=6, end=7)]))  # touching is not an overlap

    def test_blocked_topics_cannot_be_ready_or_partial(self):
        for status in ("ready", "partial"):
            with self.subTest(status=status), self.assertRaisesRegex(ClipError, "Blocked"):
                self.validate(self.data([self.item("T3", status=status)]))
        self.assertEqual(len(self.validate(self.data([self.item("T3", status="held")]))["held"]), 1)

    def test_exclusions_from_held_items_block_other_export_cores(self):
        held = self.item("T3", 17, 20, "S3", status="held", exclusions=[{"start": 3, "end": 4, "reason": "forbidden"}])
        with self.assertRaisesRegex(ClipError, "global exclusion"):
            self.validate(self.data([self.item(), held]))

    def test_exclusion_union_keeps_reasons_and_allows_touching_core_edges(self):
        items = [self.item(), self.item("T3", 17, 20, "S3", status="held", exclusions=[
            {"start": 6, "end": 8, "reason": "one"}, {"start": 7, "end": 9, "reason": "two"},
            {"start": 9, "end": 10, "reason": "three"}])]
        plan = self.validate(self.data(items))
        self.assertEqual(plan["exclusions"], [{"start": 6, "end": 10, "reason": "one; two; three"}])
        self.assertEqual(len(plan["clips"]), 1)

    def test_invalid_exclusion_interval_or_reason_fails(self):
        for exclusion in ({"start": 1, "end": 2}, {"start": -1, "end": 2, "reason": "x"},
                          {"start": 2, "end": 41, "reason": "x"}, {"start": 2, "end": True, "reason": "x"}):
            with self.subTest(exclusion=exclusion), self.assertRaises(ClipError):
                self.validate(self.data([self.item(status="held", exclusions=[exclusion])]))

    def test_same_topic_overlaps_rejected_for_every_status(self):
        for status in ("ready", "held", "partial"):
            with self.subTest(status=status), self.assertRaisesRegex(ClipError, "Overlapping cores"):
                self.validate(self.data([self.item(), self.item(start=4, end=7, status=status)]))
        self.assertEqual(len(self.validate(self.data([self.item(start=2, end=4), self.item(start=4, end=6)]))["clips"]), 2)

    def test_cross_topic_overlaps_are_permitted(self):
        self.assertEqual(len(self.validate(self.data([self.item(), self.item("T2")]))["clips"]), 2)

    def test_not_observed_requires_full_coverage_and_cannot_conflict_with_items(self):
        with self.assertRaisesRegex(ClipError, "not_observed"):
            self.validate(self.data(coverage=[{"start": 0, "end": 20}], not_observed=["T1"]), full=False)
        for values in (["T1"], ["unknown"], ["T2", "T2"]):
            with self.subTest(values=values), self.assertRaises(ClipError):
                self.validate(self.data([self.item()], not_observed=values))

    def test_schema_run_and_required_lists_are_checked(self):
        for field, value in (("schema_version", True), ("schema_version", 2), ("run_id", "other"),
                             ("coverage", {}), ("items", None), ("not_observed_topic_ids", "T1")):
            data = self.data()
            data[field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ClipError):
                self.validate(data)
        with self.assertRaises(ClipError):
            self.validate(self.data([self.item("unknown")]))
        with self.assertRaises(ClipError):
            self.validate(self.data([self.item(status="auto-found")]))

    def test_silent_transcript_can_have_full_review_without_fabricated_decisions(self):
        plan = review.validate_review(self.data(), self.topics, {"segments": []}, 40, "run-test")
        self.assertEqual(plan["clips"], [])
        self.assertEqual(plan["not_observed_topic_ids"], [])
        self.assertEqual(len(plan["unresolved_topic_ids"]), 4)

    def test_combine_leaves_validates_final_full_coverage(self):
        parts = [self.data([self.item()], coverage=[{"start": 0, "end": 20}]),
                 self.data([self.item("T2", 27, 30, "S4")], coverage=[{"start": 20, "end": 40}])]
        before = deepcopy(parts)
        combined = self.combine(parts)
        plan = self.validate(combined)
        self.assertEqual(len(plan["clips"]), 2)
        self.assertEqual(combined["coverage"], [{"start": 0, "end": 40}])
        self.assertEqual(combined["not_observed_topic_ids"], [])
        self.assertEqual(parts, before)

    def test_combine_deduplicates_only_fully_identical_items(self):
        item = self.item(start=9, end=12, evidence="S2")
        parts = [self.data([item], coverage=[{"start": 0, "end": 20}]),
                 self.data([deepcopy(item)], coverage=[{"start": 9, "end": 40}])]
        self.assertEqual(len(self.combine(parts)["items"]), 1)
        parts[1]["items"][0]["reason"] = "Different boundary judgement"
        with self.assertRaisesRegex(ClipError, "Overlapping cores"):
            self.combine(parts)

    def test_combine_never_stitches_overlapping_topic_boundaries(self):
        parts = [self.data([self.item(start=9, end=11, evidence="S2", status="held")], coverage=[{"start": 0, "end": 20}]),
                 self.data([self.item(start=10, end=12, evidence="S2", status="held")], coverage=[{"start": 10, "end": 40}])]
        with self.assertRaisesRegex(ClipError, "parent review"):
            self.combine(parts)

    def test_combine_applies_cross_part_global_exclusions(self):
        parts = [self.data([self.item()], coverage=[{"start": 0, "end": 20}]),
                 self.data([self.item("T3", 27, 30, "S4", status="held", exclusions=[{"start": 3, "end": 4, "reason": "held forbidden"}])],
                           coverage=[{"start": 20, "end": 40}])]
        with self.assertRaisesRegex(ClipError, "global exclusion"):
            self.combine(parts)

    def test_combine_rejects_gaps_wrong_run_and_local_absence_claims(self):
        for parts in ([], [self.data(coverage=[{"start": 0, "end": 20}])],
                      [self.data(coverage=[{"start": 0, "end": 20}], not_observed=["T1"])],
                      [dict(self.data(), run_id="wrong")]):
            with self.subTest(parts=parts), self.assertRaises(ClipError):
                self.combine(parts)


if __name__ == "__main__":
    unittest.main()
