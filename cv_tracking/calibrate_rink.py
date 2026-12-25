"""Calibrate broadcast-image coordinates to a standard hockey rink plane.

Workflow:
  1. Extract a frame from a short video sample.
  2. Click at least four visible rink landmarks in the OpenCV window.
  3. Enter each clicked landmark's rink coordinates in feet in the console.
  4. The script estimates a homography and maps player footpoints into rink feet.

Coordinate convention: rink center is (0, 0), X runs along the 200 ft rink
length, and Y runs across the 85 ft rink width. This is a planar approximation.
A calibration is valid only while the broadcast camera view remains fixed:
recalibrate after a pan, zoom, tilt, or camera cut.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import cv2
import numpy as np


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Click rink landmarks to map tracked player footpoints to rink coordinates."
    )
    parser.add_argument("video", type=Path, help="Source video used for the tracking sample")
    parser.add_argument("tracks_csv", type=Path, help="hockey_player_tracks.csv")
    parser.add_argument("--frame-seconds", type=float, default=122.0,
                        help="Video time used to choose the calibration frame (default: 122)")
    parser.add_argument("--output-dir", type=Path, default=None,
                        help="Output directory (default: alongside the tracks CSV)")
    return parser.parse_args()


def click_landmarks(frame: np.ndarray) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    display = frame.copy()
    window = "Rink calibration - click landmarks, then press ENTER; ESC cancels"

    def on_mouse(event, x, y, flags, userdata):
        nonlocal display
        if event == cv2.EVENT_LBUTTONDOWN:
            points.append((float(x), float(y)))
            display = frame.copy()
            for index, (px, py) in enumerate(points, start=1):
                cv2.circle(display, (int(px), int(py)), 7, (0, 0, 255), -1)
                cv2.putText(display, str(index), (int(px) + 9, int(py) - 9),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2, cv2.LINE_AA)
            cv2.imshow(window, display)

    cv2.namedWindow(window, cv2.WINDOW_NORMAL)
    cv2.setMouseCallback(window, on_mouse)
    cv2.imshow(window, display)
    print("\nClick clearly identifiable rink landmarks in the image.")
    print("Use line/faceoff-circle intersections, faceoff dots, or rink-line/board intersections.")
    print("Avoid player bodies, shadows, and points whose rink location you cannot identify.")
    print("Click at least 4 points spread across the visible rink, then press ENTER.")
    while True:
        key = cv2.waitKey(30) & 0xFF
        if key in (13, 10):
            break
        if key == 27:
            cv2.destroyWindow(window)
            raise SystemExit("Calibration cancelled.")
    cv2.destroyWindow(window)
    return points


def main() -> int:
    args = parse_args()
    video = args.video.expanduser().resolve()
    tracks_csv = args.tracks_csv.expanduser().resolve()
    if not video.is_file():
        raise SystemExit(f"Video not found: {video}")
    if not tracks_csv.is_file():
        raise SystemExit(f"Tracks CSV not found: {tracks_csv}")
    if args.frame_seconds < 0:
        raise SystemExit("--frame-seconds must be >= 0")

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise SystemExit(f"Could not open video: {video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    cap.set(cv2.CAP_PROP_POS_MSEC, args.frame_seconds * 1000.0)
    ok, frame = cap.read()
    cap.release()
    if not ok:
        raise SystemExit(f"Could not read a frame at {args.frame_seconds:.2f}s")

    image_points = click_landmarks(frame)
    if len(image_points) < 4:
        raise SystemExit(f"Need at least 4 landmarks; you selected {len(image_points)}.")

    rink_points: list[tuple[float, float]] = []
    for index, (px, py) in enumerate(image_points, start=1):
        print(f"Landmark {index}: image pixel ({px:.0f}, {py:.0f})")
        while True:
            raw = input("  Enter rink coordinates as X,Y in feet (example: -89,22): ").strip()
            try:
                x_str, y_str = raw.split(",", 1)
                x, y = float(x_str.strip()), float(y_str.strip())
                if abs(x) > 100 or abs(y) > 42.5:
                    print("  Outside standard rink bounds. X must be -100..100; Y -42.5..42.5.")
                    continue
                rink_points.append((x, y))
                break
            except ValueError:
                print("  Use two numbers separated by a comma, e.g. 0,0")

    src = np.asarray(image_points, dtype=np.float32)
    dst = np.asarray(rink_points, dtype=np.float32)
    homography, inlier_mask = cv2.findHomography(src, dst, method=0)
    if homography is None:
        raise SystemExit("Could not calculate a homography. Choose better-spread landmarks.")

    projected = cv2.perspectiveTransform(src.reshape(-1, 1, 2), homography).reshape(-1, 2)
    errors = np.linalg.norm(projected - dst, axis=1)
    mean_error = float(np.mean(errors))
    max_error = float(np.max(errors))
    if not np.isfinite(homography).all():
        raise SystemExit("Calibration produced invalid values.")

    out_dir = (args.output_dir.expanduser().resolve() if args.output_dir
               else tracks_csv.parent)
    out_dir.mkdir(parents=True, exist_ok=True)
    calibration_path = out_dir / "rink_calibration.json"
    overlay_path = out_dir / "rink_calibration_preview.jpg"
    mapped_path = out_dir / "hockey_player_tracks_rink_coordinates.csv"

    calibration = {
        "source_video": str(video),
        "source_tracks_csv": str(tracks_csv),
        "calibration_frame_seconds": args.frame_seconds,
        "coordinate_system": {
            "origin": "rink center",
            "x_axis": "rink length, feet; positive toward one end",
            "y_axis": "rink width, feet",
            "rink_length_ft": 200,
            "rink_width_ft": 85,
        },
        "image_points_px": image_points,
        "rink_points_ft": rink_points,
        "homography_image_to_rink": homography.tolist(),
        "mean_landmark_reprojection_error_ft": mean_error,
        "max_landmark_reprojection_error_ft": max_error,
        "warning": "Valid only for the same camera view, zoom, and framing as the calibration frame.",
    }
    calibration_path.write_text(json.dumps(calibration, indent=2), encoding="utf-8")

    preview = frame.copy()
    for index, (px, py) in enumerate(image_points, start=1):
        cv2.circle(preview, (int(px), int(py)), 8, (0, 0, 255), -1)
        cv2.putText(preview, f"{index}: {rink_points[index-1]} ft",
                    (int(px) + 10, int(py) - 10), cv2.FONT_HERSHEY_SIMPLEX,
                    0.55, (0, 0, 255), 2, cv2.LINE_AA)
    cv2.imwrite(str(overlay_path), preview)

    with tracks_csv.open("r", newline="", encoding="utf-8-sig") as source_file:
        reader = csv.DictReader(source_file)
        if not reader.fieldnames or not {"foot_x_px", "foot_y_px"}.issubset(reader.fieldnames):
            raise SystemExit("Input CSV must contain foot_x_px and foot_y_px columns.")
        output_fields = list(reader.fieldnames)
        for field in ("rink_x_ft", "rink_y_ft", "calibration_frame_seconds",
                      "calibration_mean_error_ft"):
            if field not in output_fields:
                output_fields.append(field)
        rows = list(reader)

    with mapped_path.open("w", newline="", encoding="utf-8") as output_file:
        writer = csv.DictWriter(output_file, fieldnames=output_fields)
        writer.writeheader()
        for row in rows:
            try:
                point = np.asarray([[[float(row["foot_x_px"]), float(row["foot_y_px"])]]],
                                   dtype=np.float32)
                mapped = cv2.perspectiveTransform(point, homography)[0, 0]
                row["rink_x_ft"] = f"{mapped[0]:.3f}"
                row["rink_y_ft"] = f"{mapped[1]:.3f}"
                row["calibration_frame_seconds"] = f"{args.frame_seconds:.3f}"
                row["calibration_mean_error_ft"] = f"{mean_error:.3f}"
            except (TypeError, ValueError, KeyError):
                row["rink_x_ft"] = ""
                row["rink_y_ft"] = ""
                row["calibration_frame_seconds"] = f"{args.frame_seconds:.3f}"
                row["calibration_mean_error_ft"] = f"{mean_error:.3f}"
            writer.writerow(row)

    print("\nCalibration complete.")
    print(f"Landmarks: {len(image_points)}")
    print(f"Mean landmark reprojection error: {mean_error:.2f} ft")
    print(f"Maximum landmark reprojection error: {max_error:.2f} ft")
    print(f"Calibration JSON: {calibration_path}")
    print(f"Landmark preview: {overlay_path}")
    print(f"Mapped tracks CSV: {mapped_path}")
    print("\nIMPORTANT: This homography does not compensate for camera movement.")
    print("Only use mapped coordinates during the same fixed camera view. Recalibrate after a pan, zoom, tilt, or cut.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
