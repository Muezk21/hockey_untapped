"""Summarize Hockey-Vision/ByteTrack continuity from hockey_player_tracks.csv.

This is a diagnostic, not player re-identification: a track ID is only a
temporary tracker ID. Run it on a short sample before attempting rink mapping.
"""
from __future__ import annotations

import argparse
import csv
import statistics
from collections import Counter, defaultdict
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze hockey player track continuity.")
    parser.add_argument("csv_file", type=Path, help="hockey_player_tracks.csv from track_hockey_players.py")
    args = parser.parse_args()
    source = args.csv_file.expanduser().resolve()
    if not source.is_file():
        raise SystemExit(f"CSV not found: {source}")

    tracks = defaultdict(list)
    frame_counts = Counter()
    class_counts = Counter()
    no_id = 0
    fps_values = []
    total_rows = 0

    with source.open("r", newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            total_rows += 1
            frame = int(float(row["frame"]))
            frame_counts[frame] += 1
            class_name = row.get("class_name", "unknown") or "unknown"
            class_counts[class_name] += 1
            if row.get("fps"):
                fps_values.append(float(row["fps"]))
            track_id = (row.get("track_id") or "").strip()
            if not track_id:
                no_id += 1
                continue
            tracks[track_id].append((frame, class_name))

    if not total_rows:
        raise SystemExit("The CSV contains no detection rows.")
    fps = statistics.median(fps_values) if fps_values else 30.0

    summaries = []
    for track_id, observations in tracks.items():
        frames = sorted({item[0] for item in observations})
        classes = Counter(item[1] for item in observations)
        first, last = frames[0], frames[-1]
        span = last - first + 1
        visible = len(frames)
        summaries.append({
            "track_id": track_id,
            "class_name": classes.most_common(1)[0][0],
            "visible_frames": visible,
            "span_frames": span,
            "visible_seconds": round(visible / fps, 2),
            "span_seconds": round(span / fps, 2),
            "continuity_pct": round(100 * visible / span, 1),
            "largest_gap_frames": max(
                (b - a - 1 for a, b in zip(frames, frames[1:])), default=0
            ),
            "class_labels_seen": "|".join(sorted(classes)),
        })

    summaries.sort(key=lambda item: (-item["visible_frames"], item["track_id"]))
    output = source.with_name("track_continuity_summary.csv")
    fields = [
        "track_id", "class_name", "visible_frames", "span_frames",
        "visible_seconds", "span_seconds", "continuity_pct",
        "largest_gap_frames", "class_labels_seen",
    ]
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(summaries)

    durations = [item["visible_seconds"] for item in summaries]
    short = sum(item["visible_seconds"] < 0.5 for item in summaries)
    long = sum(item["visible_seconds"] >= 3.0 for item in summaries)
    print(f"Input: {source}")
    print(f"Detection rows: {total_rows}")
    print(f"Frames with detections: {len(frame_counts)}")
    print(f"Tracked IDs: {len(summaries)}")
    print(f"Detections without an ID: {no_id}")
    print(f"Class detection rows: {dict(class_counts)}")
    if durations:
        print(f"Track visible duration (seconds): median={statistics.median(durations):.2f}, "
              f"max={max(durations):.2f}")
        print(f"Tracks visible <0.5s: {short}")
        print(f"Tracks visible >=3.0s: {long}")
        print("Longest tracks:")
        for item in summaries[:10]:
            print(f"  ID {item['track_id']:>4} | {item['class_name']:<16} "
                  f"{item['visible_seconds']:>5.2f}s visible | "
                  f"{item['continuity_pct']:>5.1f}% continuity | "
                  f"largest gap {item['largest_gap_frames']} frames")
    print(f"Detailed report: {output}")
    print("Note: long tracks are not proof of correct real-player identity.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
