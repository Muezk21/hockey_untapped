"""
Hockey Untapped - first computer-vision baseline.

Tracks all visible people in a broadcast video and exports frame-by-frame
bounding boxes. This is a detection/tracking prototype, NOT yet hockey-aware:
it does not identify teams or player names, map coordinates to the rink,
track the puck, or grade positioning.

Install:
    py -m pip install ultralytics opencv-python

Run:
    py cv_tracking/track_players.py "path/to/game.mp4"

Optional:
    py cv_tracking/track_players.py "path/to/game.mp4" --model yolo11s.pt --conf 0.20

Outputs are written beside the input video in a folder named <video>_tracking:
    player_tracks.csv
    tracking_preview.mp4
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import cv2
from ultralytics import YOLO


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Track all visible players/people in a hockey broadcast video."
    )
    parser.add_argument("video", type=Path, help="Input video file")
    parser.add_argument(
        "--model",
        default="yolo11n.pt",
        help="Ultralytics detection model (default: yolo11n.pt)",
    )
    parser.add_argument(
        "--tracker",
        default="bytetrack.yaml",
        help="Ultralytics tracker config (default: bytetrack.yaml)",
    )
    parser.add_argument(
        "--conf",
        type=float,
        default=0.20,
        help="Detection confidence threshold (default: 0.20)",
    )
    parser.add_argument(
        "--device",
        default=None,
        help="Optional inference device, e.g. cpu or 0",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    video_path = args.video.expanduser().resolve()

    if not video_path.is_file():
        raise SystemExit(f"Video not found: {video_path}")

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise SystemExit(f"Could not open video: {video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)

    if width <= 0 or height <= 0:
        cap.release()
        raise SystemExit("Video has invalid frame dimensions.")

    output_dir = video_path.parent / f"{video_path.stem}_tracking"
    output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = output_dir / "player_tracks.csv"
    preview_path = output_dir / "tracking_preview.mp4"

    writer = cv2.VideoWriter(
        str(preview_path),
        cv2.VideoWriter_fourcc(*"mp4v"),
        fps if fps > 0 else 30.0,
        (width, height),
    )
    if not writer.isOpened():
        cap.release()
        raise SystemExit(f"Could not create preview video: {preview_path}")

    model = YOLO(args.model)
    frame_index = 0
    rows_written = 0

    fieldnames = [
        "frame",
        "video_seconds",
        "track_id",
        "confidence",
        "x1_px",
        "y1_px",
        "x2_px",
        "y2_px",
        "center_x_px",
        "center_y_px",
        "center_x_norm",
        "center_y_norm",
        "box_width_px",
        "box_height_px",
        "frame_width_px",
        "frame_height_px",
        "fps",
    ]

    try:
        with csv_path.open("w", newline="", encoding="utf-8") as csv_file:
            csv_writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
            csv_writer.writeheader()

            while True:
                ok, frame = cap.read()
                if not ok:
                    break

                results = model.track(
                    frame,
                    persist=True,
                    tracker=args.tracker,
                    classes=[0],  # COCO "person"; first baseline for visible skaters
                    conf=args.conf,
                    device=args.device,
                    verbose=False,
                )
                result = results[0]
                annotated = result.plot()

                boxes = result.boxes
                if boxes is not None and len(boxes) > 0:
                    xyxy_values = boxes.xyxy.cpu().tolist()
                    conf_values = boxes.conf.cpu().tolist()
                    if boxes.id is not None:
                        id_values = boxes.id.int().cpu().tolist()
                    else:
                        id_values = [None] * len(xyxy_values)

                    for coords, confidence, track_id in zip(
                        xyxy_values, conf_values, id_values
                    ):
                        x1, y1, x2, y2 = [float(v) for v in coords]
                        cx = (x1 + x2) / 2.0
                        cy = (y1 + y2) / 2.0
                        csv_writer.writerow(
                            {
                                "frame": frame_index,
                                "video_seconds": (
                                    frame_index / fps if fps > 0 else ""
                                ),
                                "track_id": track_id if track_id is not None else "",
                                "confidence": confidence,
                                "x1_px": x1,
                                "y1_px": y1,
                                "x2_px": x2,
                                "y2_px": y2,
                                "center_x_px": cx,
                                "center_y_px": cy,
                                "center_x_norm": cx / width,
                                "center_y_norm": cy / height,
                                "box_width_px": x2 - x1,
                                "box_height_px": y2 - y1,
                                "frame_width_px": width,
                                "frame_height_px": height,
                                "fps": fps,
                            }
                        )
                        rows_written += 1

                writer.write(annotated)
                frame_index += 1

                if frame_index % 300 == 0:
                    print(f"Processed {frame_index}/{frame_count or '?'} frames...")

    finally:
        cap.release()
        writer.release()

    print(f"Processed frames: {frame_index}")
    print(f"Track rows written: {rows_written}")
    print(f"CSV: {csv_path}")
    print(f"Preview: {preview_path}")
    print(
        "Next step: inspect identity switches and missed players before adding "
        "rink calibration or defensive-positioning calculations."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
