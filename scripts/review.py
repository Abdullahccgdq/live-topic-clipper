"""Review packets and fail-closed evidence/coverage gates; standard library only."""
from __future__ import annotations

from copy import deepcopy
import math

from common import ClipError, json_hash
from inputs import TIMELINE_ALIASES, _normalise_segments


def _number(value, label):
    try:
        valid = not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
    except OverflowError:
        valid = False
    if not valid:
        raise ClipError(f"{label} must be finite numeric seconds, not a boolean/string")
    return float(value)


def _duration(value):
    value = _number(value, "Source duration")
    if value <= 0:
        raise ClipError("Source duration must be positive")
    return value


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ClipError(f"{label} must be nonempty text")
    return value


def _run_id(value):
    return _text(value, "run_id")


def _topics_index(topics):
    if not isinstance(topics, list):
        raise ClipError("Topics must be a canonical topic list")
    result = {}
    for topic in topics:
        if not isinstance(topic, dict):
            raise ClipError("Each topic must be an object")
        identifier = _text(topic.get("id"), "Topic id")
        if identifier != identifier.strip() or identifier in result:
            raise ClipError(f"Topic ids must be unique, trimmed strings: {identifier}")
        _text(topic.get("title"), f"Topic {identifier} title")
        if type(topic.get("blocked", False)) is not bool:
            raise ClipError(f"Topic {identifier} blocked must be a canonical boolean")
        if not isinstance(topic.get("category", ""), str):
            raise ClipError(f"Topic {identifier} category must be text")
        result[identifier] = topic
    return result


def _segments_index(transcript, duration):
    if not isinstance(transcript, dict) or not isinstance(transcript.get("segments"), list):
        raise ClipError("A canonical transcript with segments:[] is required")
    if "schema_version" in transcript and (type(transcript["schema_version"]) is not int or transcript["schema_version"] != 1):
        raise ClipError("Transcript schema_version must be 1")
    if "timeline" in transcript and (not isinstance(transcript["timeline"], str) or transcript["timeline"] not in TIMELINE_ALIASES):
        raise ClipError("Transcript must use the original video seconds timeline")
    segments, removed = _normalise_segments(transcript["segments"], duration)
    original_ids = [segment.get("id") if isinstance(segment, dict) else None for segment in transcript["segments"]]
    ids = [segment["id"] for segment in segments]
    if removed or not all(isinstance(value, str) and value.strip() and value == value.strip() for value in original_ids):
        raise ClipError("Review requires canonical transcript ids and deduplicated segments; load_transcript first")
    if len(set(original_ids)) != len(original_ids) or set(ids) != set(original_ids):
        raise ClipError("Review transcript ids must be unique; load_transcript first")
    return segments, {segment["id"]: segment for segment in segments}


def _interval(value, duration, label, *, reason=False):
    if not isinstance(value, dict):
        raise ClipError(f"{label} must be an object with start/end")
    start, end = _number(value.get("start"), f"{label} start"), _number(value.get("end"), f"{label} end")
    if not 0 <= start < end <= duration:
        raise ClipError(f"{label} must satisfy 0 <= start < end <= source duration")
    entry = {"start": start, "end": end}
    if reason:
        entry["reason"] = _text(value.get("reason"), f"{label} reason")
    return entry


def _merge_intervals(intervals, *, reasons=False):
    merged = []
    for interval in sorted(intervals, key=lambda value: (value["start"], value["end"])):
        if not merged or interval["start"] > merged[-1]["end"]:
            entry = {"start": interval["start"], "end": interval["end"]}
            if reasons:
                entry["_reasons"] = [interval["reason"]]
            merged.append(entry)
        else:
            merged[-1]["end"] = max(merged[-1]["end"], interval["end"])
            if reasons and interval["reason"] not in merged[-1]["_reasons"]:
                merged[-1]["_reasons"].append(interval["reason"])
    if reasons:
        for interval in merged:
            interval["reason"] = "; ".join(interval.pop("_reasons"))
    return merged


def _covered(start, end, coverage):
    return any(interval["start"] <= start and end <= interval["end"] for interval in coverage)


def _overlaps(first, second):
    return first["start"] < second["end"] and second["start"] < first["end"]


def _sort_key(item):
    return item["start"], item["end"], item["topic_id"], item["title"]


def make_packets(transcript, topics, duration, window_seconds, context_seconds, run_id):
    """Partition the entire axis, retaining whole context-intersecting segments.

    Silent windows are deliberately emitted. Context never changes a packet's
    review scope, and segment times remain relative to the original source.
    """
    duration, run_id = _duration(duration), _run_id(run_id)
    window = _number(window_seconds, "window_seconds")
    context = _number(context_seconds, "context_seconds")
    if window <= 0 or context < 0:
        raise ClipError("window_seconds must be positive and context_seconds nonnegative")
    _topics_index(topics)
    segments, _ = _segments_index(transcript, duration)
    count = math.ceil(duration / window)
    packets = []
    for index in range(count):
        start, end = index * window, min(duration, (index + 1) * window)
        context_start, context_end = max(0.0, start - context), min(duration, end + context)
        packets.append({"schema_version": 1, "run_id": run_id, "packet_id": f"W{index + 1:03d}",
                        "scope": {"start": start, "end": end, "context_start": context_start,
                                  "context_end": context_end},
                        "topics": deepcopy(topics),
                        "segments": [deepcopy(segment) for segment in segments
                                     if segment["start"] < context_end and segment["end"] > context_start]})
    return packets


def validate_review(review_dict, topics, transcript, duration, run_id, require_full=True):
    """Validate human/agent review decisions and return an exportable plan.

    Evidence verifies identity and temporal intersection, not semantic accuracy.
    Absent decisions remain unresolved and never become not_observed
    automatically. Every item's exclusions block every export core.
    """
    duration, run_id = _duration(duration), _run_id(run_id)
    if type(require_full) is not bool:
        raise ClipError("require_full must be a boolean")
    topic_index = _topics_index(topics)
    _, segment_index = _segments_index(transcript, duration)
    if not isinstance(review_dict, dict):
        raise ClipError("Review must be an object")
    if type(review_dict.get("schema_version")) is not int or review_dict["schema_version"] != 1:
        raise ClipError("Review schema_version must be 1")
    if review_dict.get("run_id") != run_id:
        raise ClipError("Review run_id does not match the current run")
    for field in ("coverage", "items", "not_observed_topic_ids"):
        if not isinstance(review_dict.get(field), list):
            raise ClipError(f"Review {field} must be a list")
    coverage = _merge_intervals([_interval(value, duration, "Review coverage") for value in review_dict["coverage"]])
    complete = len(coverage) == 1 and coverage[0]["start"] == 0 and coverage[0]["end"] == duration
    if require_full and not complete:
        raise ClipError("Review coverage is incomplete; the entire source timeline must be reviewed")
    exclusions, items = [], []
    for index, item in enumerate(review_dict["items"], 1):
        label = f"Review item {index}"
        bounds = _interval(item, duration, label)
        topic_id = item.get("topic_id")
        if not isinstance(topic_id, str) or topic_id not in topic_index:
            raise ClipError(f"{label} has an unknown topic_id")
        status = item.get("status")
        if not isinstance(status, str) or status not in {"ready", "held", "partial"}:
            raise ClipError(f"{label} status must be ready, held or partial")
        _text(item.get("title"), f"{label} title")
        _text(item.get("reason"), f"{label} reason")
        if not _covered(bounds["start"], bounds["end"], coverage):
            raise ClipError(f"{label} is outside reviewed coverage or crosses an uncovered gap")
        if topic_index[topic_id].get("blocked", False) and status in {"ready", "partial"}:
            raise ClipError(f"Blocked topic {topic_id} cannot be ready/partial")
        evidence = item.get("evidence_ids")
        if not isinstance(evidence, list) or not evidence:
            raise ClipError(f"{label}, including held, needs real evidence_ids")
        seen_evidence = set()
        for evidence_id in evidence:
            if not isinstance(evidence_id, str) or evidence_id not in segment_index:
                raise ClipError(f"{label} cites an unknown evidence id: {evidence_id}")
            if evidence_id in seen_evidence:
                raise ClipError(f"{label} repeats evidence id {evidence_id}")
            seen_evidence.add(evidence_id)
            if not _overlaps(bounds, segment_index[evidence_id]):
                raise ClipError(f"{label} evidence {evidence_id} does not intersect the item interval")
        item_exclusions = item.get("exclusions")
        if not isinstance(item_exclusions, list):
            raise ClipError(f"{label} exclusions must be a list")
        exclusions.extend(_interval(value, duration, f"{label} exclusion", reason=True) for value in item_exclusions)
        try:
            json_hash(item)
        except (ValueError, TypeError, OverflowError) as exc:
            raise ClipError(f"{label} must contain finite JSON-compatible values") from exc
        entry = deepcopy(item)
        entry.update(bounds)
        entry["category"] = topic_index[topic_id].get("category", "")
        items.append(entry)
    items.sort(key=_sort_key)
    by_topic = {}
    for item in items:
        previous = by_topic.get(item["topic_id"])
        if previous is not None and _overlaps(previous, item):
            raise ClipError(f"Overlapping cores for topic {item['topic_id']}; parent review must resolve the boundary")
        by_topic[item["topic_id"]] = item
    exclusions = _merge_intervals(exclusions, reasons=True)
    clips, held = [], []
    for item in items:
        if item["status"] == "held":
            held.append(item)
        else:
            if any(_overlaps(item, excluded) for excluded in exclusions):
                raise ClipError(f"Export core for topic {item['topic_id']} intersects a global exclusion")
            item["clip_id"] = f"C{len(clips) + 1:03d}"
            clips.append(item)
    not_observed, seen_not_observed = [], set()
    item_topics = {item["topic_id"] for item in items}
    for topic_id in review_dict["not_observed_topic_ids"]:
        if not isinstance(topic_id, str) or topic_id not in topic_index:
            raise ClipError("not_observed_topic_ids contains an unknown topic")
        if topic_id in seen_not_observed:
            raise ClipError(f"Duplicate not_observed topic: {topic_id}")
        if topic_id in item_topics:
            raise ClipError(f"Topic {topic_id} has items and cannot also be not_observed")
        seen_not_observed.add(topic_id)
    if seen_not_observed and not complete:
        raise ClipError("not_observed conclusions require complete source timeline coverage")
    not_observed = [topic_id for topic_id in topic_index if topic_id in seen_not_observed]
    unresolved = [topic_id for topic_id in topic_index
                  if topic_id not in item_topics and topic_id not in seen_not_observed]
    return {"schema_version": 1, "run_id": run_id, "source_duration": duration,
            "coverage": coverage, "coverage_complete": complete, "clips": clips, "held": held,
            "exclusions": exclusions, "not_observed_topic_ids": not_observed,
            "unresolved_topic_ids": unresolved}


def combine_reviews(parts, topics, transcript, duration, run_id):
    """Combine validated leaf reviews; never reconcile conflicting boundaries."""
    if not isinstance(parts, list) or not parts:
        raise ClipError("At least one review part is required")
    coverage, items, not_observed = [], [], []
    for part in parts:
        plan = validate_review(part, topics, transcript, duration, run_id, require_full=False)
        coverage.extend(plan["coverage"])
        for item in part["items"]:
            if not any(item == existing for existing in items):
                items.append(deepcopy(item))
        for topic_id in part["not_observed_topic_ids"]:
            if topic_id not in not_observed:
                not_observed.append(topic_id)
    combined = {"schema_version": 1, "run_id": run_id, "coverage": _merge_intervals(coverage),
                "items": sorted(items, key=_sort_key), "not_observed_topic_ids": not_observed}
    # Final validation catches cross-part exclusions, same-topic overlaps,
    # conflicting absent decisions, and any remaining timeline coverage gap.
    validate_review(combined, topics, transcript, duration, run_id, require_full=True)
    return combined
