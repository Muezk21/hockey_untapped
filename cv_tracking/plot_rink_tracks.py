"""Render mapped Hockey-Vision tracks on a top-down rink with short movement trails.

Input is hockey_player_tracks_rink_coordinates.csv from calibrate_rink.py.
Track IDs are temporary within the source tracking run; they are not player identities.
"""
from __future__ import annotations

import argparse
import csv
import statistics
from collections import defaultdict, deque
from pathlib import Path

import cv2
import numpy as np

WIDTH, HEIGHT = 1200, 620
LEFT, RIGHT, TOP, BOTTOM = 90, 1110, 90, 525
RINK_LENGTH, RINK_WIDTH = 200.0, 85.0
COLORS = {
    "team_a_player": (235, 170, 40),
    "team_b_player": (190, 70, 220),
    "referee": (0, 220, 255),
    "goalie_a": (0, 145, 255),
    "goalie_b": (80, 220, 80),
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create an animated top-down rink view from calibrated player tracks."
    )
    parser.add_argument("mapped_csv", type=Path, help="hockey_player_tracks_rink_coordinates.csv")
    parser.add_argument("--output-dir", type=Path, default=None,
                        help="Output folder (default: alongside the mapped CSV)")
    parser.add_argument("--trail-seconds", type=float, default=2.0,
                        help="How many seconds of movement trail to show (default: 2)")
    parser.add_argument("--start-seconds", type=float, default=None,
                        help="Optional first video timestamp to include")
    parser.add_argument("--duration-seconds", type=float, default=None,
                        help="Optional duration to render")
    parser.add_argument("--output-fps", type=float, default=None,
                        help="Output video FPS (default: inferred from CSV)")
    return parser.parse_args()


def rink_xy(x: float, y: float) -> tuple[int, int]:
    px = LEFT + (x + 100.0) / RINK_LENGTH * (RIGHT - LEFT)
    py = TOP + (42.5 - y) / RINK_WIDTH * (BOTTOM - TOP)
    return round(px), round(py)


def draw_rink() -> np.ndarray:
    image = np.full((HEIGHT, WIDTH, 3), (32, 34, 38), dtype=np.uint8)
    ice = (222, 235, 239)
    red = (190, 65, 55)
    blue = (190, 105, 35)
    dark = (75, 85, 90)
    cv2.rectangle(image, (LEFT, TOP), (RIGHT, BOTTOM), ice, -1)
    cv2.rectangle(image, (LEFT, TOP), (RIGHT, BOTTOM), dark, 3)

    for x, color, thickness in [
        (-89, red, 3), (-25, blue, 5), (0, red, 3), (25, blue, 5), (89, red, 3)
    ]:
        cv2.line(image, rink_xy(x, 42.5), rink_xy(x, -42.5), color, thickness)

    center = rink_xy(0, 0)
    radius = round(15.0 / RINK_LENGTH * (RIGHT - LEFT))
    cv2.circle(image, center, radius, blue, 2)
    cv2.circle(image, center, 5, red, -1)
    for x in (-69, 69):
        for y in (-22, 22):
            point = rink_xy(x, y)
            cv2.circle(image, point, radius, red, 2)
            cv2.circle(image, point, 5, red, -1)
    for x in (-22, 22):
        for y in (-22, 22):
            cv2.circle(image, rink_xy(x, y), 4, red, -1)

    cv2.putText(image, "TEAM A", (LEFT, 55), cv2.FONT_HERSHEY_SIMPLEX, 0.65,
                (235, 170, 40), 2, cv2.LINE_AA)
    cv2.putText(image, "TEAM B", (RIGHT - 110, 55), cv2.FONT_HERSHEY_SIMPLEX, 0.65,
                (190, 70, 220), 2, cv2.LINE_AA)
    cv2.putText(image, "Hockey Untapped | mapped player tracks", (LEFT, HEIGHT - 38),
                cv2.FONT_HERSHEY_SIMPLEX, 0.65, (235, 235, 235), 2, cv2.LINE_AA)
    return image


def main() -> int:
    args = parse_args()
    source = args.mapped_csv.expanduser().resolve()
    if not source.is_file():
        raise SystemExit(f"Mapped CSV not found: {source}")
    if args.trail_seconds <= 0:
        raise SystemExit("--trail-seconds must be greater than zero")

    rows_by_frame: dict[int, list[dict]] = defaultdict(list)
    fps_values: list[float] = []
    with source.open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        required = {"frame", "video_seconds", "track_id", "class_name", "rink_x_ft", "rink_y_ft"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            missing = sorted(required - set(reader.fieldnames or []))
            raise SystemExit(f"Mapped CSV is missing required columns: {', '.join(missing)}")
        for row in reader:
            try:
                seconds = float(row["video_seconds"])
                if args.start_seconds is not None and seconds < args.start_seconds:
                    continue
                if args.start_seconds is not None and args.duration_seconds is not None:
                    if seconds >= args.start_seconds + args.duration_seconds:
                        continue
                x, y = float(row["rink_x_ft"]), float(row["rink_y_ft"])
                frame = int(float(row["frame"]))
                if not (-110 <= x <= 110 and -50 <= y <= 50):
                    continue
                if row.get("fps"):
                    fps_values.append(float(row["fps"]))
                row["_seconds"], row["_x"], row["_y"] = seconds, x, y
                rows_by_frame[frame].append(row)
            except (TypeError, ValueError):
                continue

    if not rows_by_frame:
        raise SystemExit("No valid mapped detections in the selected time range.")
    frames = sorted(rows_by_frame)
    output_fps = args.output_fps or (statistics.median(fps_values) if fps_values else 30.0)
    output_fps = max(1.0, min(output_fps, 60.0))
    out_dir = args.output_dir.expanduser().resolve() if args.output_dir else source.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    video_path = out_dir / "rink_tracking_visualization.mp4"
    still_path = out_dir / "rink_tracking_visualization.png"
    writer = cv2.VideoWriter(
        str(video_path), cv2.VideoWriter_fourcc(*"mp4v"), output_fps, (WIDTH, HEIGHT)
    )
    if not writer.isOpened():
        raise SystemExit("Could not create MP4. Check that this OpenCV build supports mp4v.")

    history: dict[str, deque] = defaultdict(deque)
    base = draw_rink()
    first_image = None
    try:
        for frame_number in frames:
            detections = rows_by_frame[frame_number]
            now = max(row["_seconds"] for row in detections)
            image = base.copy()
            for row in detections:
                track_id = (row.get("track_id") or "").strip()
                if track_id:
                    key = f"{row['class_name']}:{track_id}"
                    history[key].append((row["_seconds"], row["_x"], row["_y"]))
            for key, points in list(history.items()):
                while points and points[0][0] < now - args.trail_seconds:
                    points.popleft()
                if not points:
                    del history[key]

            for key, points in history.items():
                class_name = key.split(":", 1)[0]
                color = COLORS.get(class_name, (90, 90, 90))
                coords = [rink_xy(x, y) for _, x, y in points]
                if len(coords) >= 2:
                    cv2.polylines(image, [np.asarray(coords, dtype=np.int32)], False,
                                  color, 2, cv2.LINE_AA)

            for row in detections:
                class_name = row["class_name"]
                color = COLORS.get(class_name, (90, 90, 90))
                point = rink_xy(row["_x"], row["_y"])
                radius = 8 if class_name.endswith("player") else 10
                cv2.circle(image, point, radius, color, -1, cv2.LINE_AA)
                cv2.circle(image, point, radius, (35, 35, 35), 1, cv2.LINE_AA)
                track_id = (row.get("track_id") or "").strip()
                if track_id:
                    cv2.putText(image, track_id, (point[0] + 9, point[1] - 8),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.42, (25, 25, 25), 1, cv2.LINE_AA)

            label = f"Video time: {now:.2f}s | frame {frame_number}"
            cv2.putText(image, label, (LEFT, 28), cv2.FONT_HERSHEY_SIMPLEX,
                        0.65, (245, 245, 245), 2, cv2.LINE_AA)
            if first_image is None:
                first_image = image.copy()
            writer.write(image)
    finally:
        writer.release()

    if first_image is not None:
        cv2.imwrite(str(still_path), first_image)
    print(f"Frames rendered: {len(frames)}")
    print(f"Output video: {video_path}")
    print(f"First-frame image: {still_path}")
    print("Legend: Team A=blue, Team B=magenta, referees=yellow, goalies=orange/green.")
    print("Track labels are temporary tracker IDs, not verified player identities.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
