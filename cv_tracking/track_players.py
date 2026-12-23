"""
Hockey Untapped - hockey broadcast player detection/tracking baseline.

This version adds a manually drawn rink ROI (region of interest), bottom-of-box
ice-surface filtering, and basic oversized-box rejection. The ROI is stored in
normalized coordinates so it works at different video resolutions.

First run:
    py cv_tracking/track_players.py "game.mp4" --draw-roi

Then rerun (the saved ROI is auto-loaded):
    py cv_tracking/track_players.py "game.mp4"

A fixed ROI is suitable only while the broadcast framing remains similar. Redraw
it for a different camera view; camera-motion-aware rink segmentation is a
later improvement. Track IDs remain temporary and are not player identities.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
from ultralytics import YOLO


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Detect and track people on the visible hockey ice surface."
    )
    parser.add_argument("video", type=Path, help="Input video file")
    parser.add_argument("--model", default="yolo11n.pt", help="Ultralytics model")
    parser.add_argument(
        "--tracker",
        default=str(Path(__file__).with_name("bytetrack_hockey.yaml")),
        help="Tracker YAML (default: Hockey Untapped ByteTrack settings)",
    )
    parser.add_argument("--conf", type=float, default=0.10, help="Detection confidence")
    parser.add_argument("--device", default=None, help="Optional device, e.g. cpu or 0")
    parser.add_argument(
        "--draw-roi",
        action="store_true",
        help="Choose a representative frame, then draw and save the visible-ice polygon",
    )
    parser.add_argument(
        "--roi",
        type=Path,
        default=None,
        help="Optional ROI JSON; defaults to <video>_tracking/rink_roi.json",
    )
    parser.add_argument(
        "--max-box-width",
        type=float,
        default=0.25,
        help="Reject boxes wider than this fraction of frame width",
    )
    parser.add_argument(
        "--max-box-height",
        type=float,
        default=0.95,
        help="Reject boxes taller than this fraction of frame height",
    )
    parser.add_argument(
        "--max-box-area",
        type=float,
        default=0.12,
        help="Reject boxes larger than this fraction of frame area",
    )
    return parser.parse_args()


def draw_rink_roi(frame: np.ndarray) -> list[list[float]]:
    """Let the user click a polygon around visible ice; return normalized points."""
    height, width = frame.shape[:2]
    max_w, max_h = 1280, 760
    scale = min(max_w / width, max_h / height, 1.0)
    display = cv2.resize(frame, (int(width * scale), int(height * scale)))
    points: list[tuple[int, int]] = []
    window = "Draw rink ROI"

    def render() -> np.ndarray:
        canvas = display.copy()
        if len(points) > 0:
            shown = [(int(x * scale), int(y * scale)) for x, y in points]
            for p in shown:
                cv2.circle(canvas, p, 6, (0, 255, 255), -1)
            if len(shown) > 1:
                cv2.polylines(
                    canvas, [np.array(shown, dtype=np.int32)], False, (0, 255, 255), 2
                )
            if len(shown) >= 3:
                cv2.polylines(
                    canvas, [np.array(shown, dtype=np.int32)], True, (0, 200, 0), 2
                )
        instructions = [
            "Click around the ICE boundary (not the boards/stands).",
            "Enter = finish | Backspace = undo | R = reset | Esc = cancel",
        ]
        for i, line in enumerate(instructions):
            cv2.putText(
                canvas, line, (12, 25 + i * 26),
                cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 0, 0), 4, cv2.LINE_AA
            )
            cv2.putText(
                canvas, line, (12, 25 + i * 26),
                cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 255, 255), 1, cv2.LINE_AA
            )
        return canvas

    def on_mouse(event: int, x: int, y: int, flags: int, userdata: object) -> None:
        if event == cv2.EVENT_LBUTTONDOWN:
            points.append((int(x / scale), int(y / scale)))

    cv2.namedWindow(window, cv2.WINDOW_AUTOSIZE)
    cv2.setMouseCallback(window, on_mouse)
    while True:
        cv2.imshow(window, render())
        key = cv2.waitKey(30) & 0xFF
        if key in (10, 13):
            if len(points) >= 3:
                break
        elif key in (8, 127):
            if points:
                points.pop()
        elif key in (ord("r"), ord("R")):
            points.clear()
        elif key == 27:
            cv2.destroyWindow(window)
            raise SystemExit("ROI drawing cancelled.")
    cv2.destroyWindow(window)
    return [[x / width, y / height] for x, y in points]


def choose_roi_frame(cap: cv2.VideoCapture, frame_count: int, fps: float) -> tuple[int, np.ndarray]:
    """Scrub the video and choose a frame that shows the current ice/camera view."""
    if frame_count <= 0:
        raise SystemExit("Cannot select an ROI frame: video frame count is unavailable.")
    window = "Choose ROI frame - scrub, then press Enter"
    max_w, max_h = 1280, 760
    selected = max(0, min(frame_count - 1, int(frame_count * 0.10)))
    state = {"frame": None, "index": selected}

    cv2.namedWindow(window, cv2.WINDOW_AUTOSIZE)
    cv2.createTrackbar("Frame", window, selected, frame_count - 1, lambda value: state.update(index=value))

    while True:
        index = cv2.getTrackbarPos("Frame", window)
        if state["frame"] is None or index != state["index"]:
            cap.set(cv2.CAP_PROP_POS_FRAMES, index)
            ok, frame = cap.read()
            if not ok:
                continue
            state["frame"] = frame
            state["index"] = index

        frame = state["frame"]
        height, width = frame.shape[:2]
        scale = min(max_w / width, max_h / height, 1.0)
        preview = cv2.resize(frame, (int(width * scale), int(height * scale)))
        seconds = index / fps if fps > 0 else 0
        message = f"Frame {index}/{frame_count - 1} | {seconds:.1f}s | scrub to a clear ice view; Enter selects"
        cv2.putText(preview, message, (12, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (0, 0, 0), 4, cv2.LINE_AA)
        cv2.putText(preview, message, (12, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (255, 255, 255), 1, cv2.LINE_AA)
        cv2.imshow(window, preview)
        key = cv2.waitKey(30) & 0xFF
        if key in (10, 13):
            chosen = state["frame"].copy()
            chosen_index = state["index"]
            cv2.destroyWindow(window)
            return chosen_index, chosen
        if key == 27:
            cv2.destroyWindow(window)
            raise SystemExit("ROI frame selection cancelled.")


def load_or_draw_roi(
    frame: np.ndarray, roi_path: Path, draw: bool
) -> Optional[np.ndarray]:
    if draw or not roi_path.exists():
        normalized = draw_rink_roi(frame)
        roi_path.parent.mkdir(parents=True, exist_ok=True)
        roi_path.write_text(
            json.dumps({"coordinate_system": "normalized_0_to_1", "polygon": normalized}, indent=2),
            encoding="utf-8",
        )
        print(f"Saved rink ROI: {roi_path}")
    else:
        payload = json.loads(roi_path.read_text(encoding="utf-8"))
        normalized = payload.get("polygon")
        if not isinstance(normalized, list) or len(normalized) < 3:
            raise SystemExit(f"Invalid rink polygon in {roi_path}. Run again with --draw-roi.")
    height, width = frame.shape[:2]
    return np.array(
        [[int(round(x * width)), int(round(y * height))] for x, y in normalized],
        dtype=np.int32,
    )


def inside_rink(box: list[float], polygon: Optional[np.ndarray]) -> bool:
    if polygon is None:
        return True
    x1, y1, x2, y2 = box
    # The bottom-centre approximates the skater's skate/ice contact point.
    foot_x = (x1 + x2) / 2.0
    foot_y = y2
    return cv2.pointPolygonTest(polygon, (float(foot_x), float(foot_y)), False) >= 0


def main() -> int:
    args = parse_args()
    video_path = args.video.expanduser().resolve()
    if not video_path.is_file():
        raise SystemExit(f"Video not found: {video_path}")

    output_dir = video_path.parent / f"{video_path.stem}_tracking"
    output_dir.mkdir(parents=True, exist_ok=True)
    roi_path = args.roi.expanduser().resolve() if args.roi else output_dir / "rink_roi.json"

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise SystemExit(f"Could not open video: {video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    if width <= 0 or height <= 0 or frame_count <= 0:
        cap.release()
        raise SystemExit("Video has invalid dimensions or no readable frames.")

    if args.draw_roi or not roi_path.exists():
        roi_frame_index, roi_frame = choose_roi_frame(cap, frame_count, fps)
        polygon = load_or_draw_roi(roi_frame, roi_path, True)
        print(f"ROI drawn using frame {roi_frame_index} ({roi_frame_index / fps if fps > 0 else 0:.1f}s).")
    else:
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        ok, first_frame = cap.read()
        if not ok:
            cap.release()
            raise SystemExit("Could not read the first frame.")
        polygon = load_or_draw_roi(first_frame, roi_path, False)

    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)

    csv_path = output_dir / "player_tracks.csv"
    preview_path = output_dir / "tracking_preview.mp4"
    writer = cv2.VideoWriter(
        str(preview_path), cv2.VideoWriter_fourcc(*"mp4v"),
        fps if fps > 0 else 30.0, (width, height)
    )
    if not writer.isOpened():
        cap.release()
        raise SystemExit(f"Could not create preview video: {preview_path}")

    model = YOLO(args.model)
    frame_index = 0
    rows_written = 0
    fieldnames = [
        "frame", "video_seconds", "track_id", "confidence",
        "x1_px", "y1_px", "x2_px", "y2_px",
        "center_x_px", "center_y_px", "center_x_norm", "center_y_norm",
        "box_width_px", "box_height_px", "frame_width_px", "frame_height_px", "fps",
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
                    frame, persist=True, tracker=args.tracker, classes=[0],
                    conf=args.conf, device=args.device, verbose=False
                )
                result = results[0]
                annotated = frame.copy()
                if polygon is not None:
                    overlay = annotated.copy()
                    cv2.fillPoly(overlay, [polygon], (40, 120, 40))
                    annotated = cv2.addWeighted(overlay, 0.10, annotated, 0.90, 0)
                    cv2.polylines(annotated, [polygon], True, (0, 220, 0), 3)

                boxes = result.boxes
                kept = 0
                if boxes is not None and len(boxes) > 0:
                    coords_list = boxes.xyxy.cpu().tolist()
                    conf_list = boxes.conf.cpu().tolist()
                    ids = boxes.id.int().cpu().tolist() if boxes.id is not None else [None] * len(coords_list)

                    for coords, confidence, track_id in zip(coords_list, conf_list, ids):
                        x1, y1, x2, y2 = [float(v) for v in coords]
                        box_w, box_h = x2 - x1, y2 - y1
                        box_area = box_w * box_h
                        if box_w <= 0 or box_h <= 0:
                            continue
                        if box_w / width > args.max_box_width:
                            continue
                        if box_h / height > args.max_box_height:
                            continue
                        if box_area / (width * height) > args.max_box_area:
                            continue
                        if not inside_rink([x1, y1, x2, y2], polygon):
                            continue

                        cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
                        color = (255, 80, 0)
                        cv2.rectangle(annotated, (int(x1), int(y1)), (int(x2), int(y2)), color, 2)
                        label = f"id:{track_id if track_id is not None else '-'} person {confidence:.2f}"
                        cv2.putText(
                            annotated, label, (int(x1), max(22, int(y1) - 7)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.65, color, 2, cv2.LINE_AA
                        )
                        csv_writer.writerow({
                            "frame": frame_index,
                            "video_seconds": frame_index / fps if fps > 0 else "",
                            "track_id": track_id if track_id is not None else "",
                            "confidence": confidence,
                            "x1_px": x1, "y1_px": y1, "x2_px": x2, "y2_px": y2,
                            "center_x_px": cx, "center_y_px": cy,
                            "center_x_norm": cx / width, "center_y_norm": cy / height,
                            "box_width_px": box_w, "box_height_px": box_h,
                            "frame_width_px": width, "frame_height_px": height, "fps": fps,
                        })
                        rows_written += 1
                        kept += 1

                cv2.putText(
                    annotated, f"Rink-filtered detections: {kept}",
                    (20, height - 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 220, 0), 2, cv2.LINE_AA
                )
                writer.write(annotated)
                frame_index += 1
                if frame_index % 300 == 0:
                    print(f"Processed {frame_index}/{frame_count or '?'} frames...")

    finally:
        cap.release()
        writer.release()

    print(f"Processed frames: {frame_index}")
    print(f"Filtered track rows written: {rows_written}")
    print(f"CSV: {csv_path}")
    print(f"Preview: {preview_path}")
    print(f"ROI: {roi_path}")
    print("Note: ROI filtering removes off-ice detections from output; it does not classify referees.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
