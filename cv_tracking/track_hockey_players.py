"""
Hockey Untapped - hockey-specific player detector/tracker test.

Uses the pretrained Hockey-Vision player model. Unlike the generic COCO
"person" detector, it predicts team skaters, goalies, and referees.
This is a short-sample benchmark; it does not modify the existing baseline.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import cv2
from ultralytics import YOLO


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Test a hockey-specific detector on a short broadcast-video sample."
    )
    parser.add_argument("video", type=Path)
    parser.add_argument(
        "--model",
        type=Path,
        default=Path(__file__).parent / "models" / "new_player_model.pt",
        help="Hockey-Vision new_player_model.pt weights",
    )
    parser.add_argument("--tracker", default=str(Path(__file__).with_name("bytetrack_hockey.yaml")))
    parser.add_argument("--conf", type=float, default=0.25)
    parser.add_argument("--device", default=None)
    parser.add_argument("--start-seconds", type=float, default=210.0)
    parser.add_argument("--duration-seconds", type=float, default=15.0)
    parser.add_argument("--imgsz", type=int, default=960)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    video = args.video.expanduser().resolve()
    weights = args.model.expanduser().resolve()
    if not video.is_file():
        raise SystemExit(f"Video not found: {video}")
    if not weights.is_file():
        raise SystemExit(
            f"Model weights not found: {weights}\n"
            "Download them with: hf download AlexRHaigh/Hockey-Vision "
            "new_player_model.pt --local-dir cv_tracking/models"
        )
    if args.start_seconds < 0 or args.duration_seconds <= 0:
        raise SystemExit("Start time must be >= 0 and duration must be > 0.")

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise SystemExit(f"Could not open video: {video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    if total_frames <= 0 or width <= 0 or height <= 0:
        cap.release()
        raise SystemExit("Video metadata is invalid.")

    start_frame = min(total_frames - 1, int(args.start_seconds * fps))
    frame_limit = max(1, int(args.duration_seconds * fps))
    cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)

    out_dir = video.parent / f"{video.stem}_hockey_model_{int(args.start_seconds)}s"
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "hockey_player_tracks.csv"
    preview_path = out_dir / "hockey_tracking_preview.mp4"
    snapshot_path = out_dir / "preview_sample.jpg"

    writer = cv2.VideoWriter(
        str(preview_path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height)
    )
    if not writer.isOpened():
        cap.release()
        raise SystemExit(f"Could not create preview: {preview_path}")

    model = YOLO(str(weights))
    names = model.names
    name_map = names if isinstance(names, dict) else dict(enumerate(names))
    allowed_classes = [
        int(class_id) for class_id, class_name in name_map.items()
        if "puck" not in str(class_name).lower()
    ]
    print("Model classes:", ", ".join(f"{i}={name_map[i]}" for i in allowed_classes))
    print(f"Processing {args.duration_seconds:.1f}s from {args.start_seconds:.1f}s "
          f"({frame_limit} frames maximum).")

    fieldnames = [
        "frame", "video_seconds", "track_id", "class_id", "class_name",
        "confidence", "x1_px", "y1_px", "x2_px", "y2_px",
        "foot_x_px", "foot_y_px", "frame_width_px", "frame_height_px", "fps",
    ]
    rows = 0
    snapshot_saved = False
    try:
        with csv_path.open("w", newline="", encoding="utf-8") as f:
            writer_csv = csv.DictWriter(f, fieldnames=fieldnames)
            writer_csv.writeheader()
            for local_frame in range(frame_limit):
                ok, frame = cap.read()
                if not ok:
                    break
                results = model.track(
                    frame,
                    persist=True,
                    tracker=args.tracker,
                    classes=allowed_classes or None,
                    conf=args.conf,
                    imgsz=args.imgsz,
                    device=args.device,
                    verbose=False,
                )
                result = results[0]
                annotated = frame.copy()
                boxes = result.boxes
                count = 0
                if boxes is not None and len(boxes):
                    xyxy = boxes.xyxy.cpu().tolist()
                    confs = boxes.conf.cpu().tolist()
                    cls_ids = boxes.cls.int().cpu().tolist()
                    track_ids = (
                        boxes.id.int().cpu().tolist()
                        if boxes.id is not None else [None] * len(xyxy)
                    )
                    for box, score, cls_id, track_id in zip(xyxy, confs, cls_ids, track_ids):
                        x1, y1, x2, y2 = map(float, box)
                        class_name = str(name_map.get(int(cls_id), f"class_{cls_id}"))
                        lower = class_name.lower()
                        if "ref" in lower or "official" in lower:
                            color = (0, 215, 255)
                            role = "referee"
                        elif "goalie" in lower or "goalkeeper" in lower:
                            color = (255, 180, 0)
                            role = "goalie"
                        else:
                            color = (80, 220, 80)
                            role = "skater"
                        cv2.rectangle(
                            annotated, (int(x1), int(y1)), (int(x2), int(y2)), color, 2
                        )
                        label = f"{class_name} | id:{track_id if track_id is not None else '-'} {score:.2f}"
                        cv2.putText(
                            annotated, label, (int(x1), max(22, int(y1) - 7)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2, cv2.LINE_AA
                        )
                        frame_number = start_frame + local_frame
                        writer_csv.writerow({
                            "frame": frame_number,
                            "video_seconds": frame_number / fps,
                            "track_id": "" if track_id is None else track_id,
                            "class_id": cls_id,
                            "class_name": class_name,
                            "confidence": score,
                            "x1_px": x1, "y1_px": y1, "x2_px": x2, "y2_px": y2,
                            "foot_x_px": (x1 + x2) / 2.0, "foot_y_px": y2,
                            "frame_width_px": width, "frame_height_px": height, "fps": fps,
                        })
                        rows += 1
                        count += 1
                cv2.putText(
                    annotated, f"Hockey model detections: {count}",
                    (18, height - 22), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                    (255, 255, 255), 2, cv2.LINE_AA
                )
                writer.write(annotated)
                if not snapshot_saved and local_frame >= frame_limit // 2:
                    cv2.imwrite(str(snapshot_path), annotated)
                    snapshot_saved = True
                if (local_frame + 1) % 150 == 0:
                    print(f"Processed {local_frame + 1}/{frame_limit} sample frames...")
    finally:
        cap.release()
        writer.release()

    print(f"Processed sample frames: {min(frame_limit, local_frame + 1)}")
    print(f"Detection rows: {rows}")
    print(f"Preview: {preview_path}")
    if snapshot_saved:
        print(f"Screenshot: {snapshot_path}")
    print(f"CSV: {csv_path}")
    print("Referees are labelled separately; player IDs are temporary track IDs, not verified identities.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
