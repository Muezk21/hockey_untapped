"""Rebuild mapped rink coordinates from an existing calibration JSON.

Use this after editing rink_points_ft in rink_calibration.json. The tool
recomputes the homography from the saved image/rink landmark pairs, updates
the calibration JSON, and remaps the original player-tracks CSV.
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
        description="Recompute a rink homography from an edited calibration JSON."
    )
    parser.add_argument("calibration_json", type=Path, help="Existing rink_calibration.json")
    parser.add_argument("tracks_csv", type=Path, help="Original hockey_player_tracks.csv")
    parser.add_argument("--output-dir", type=Path, default=None,
                        help="Output folder (default: alongside the calibration JSON)")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    calibration_path = args.calibration_json.expanduser().resolve()
    tracks_path = args.tracks_csv.expanduser().resolve()
    if not calibration_path.is_file():
        raise SystemExit(f"Calibration JSON not found: {calibration_path}")
    if not tracks_path.is_file():
        raise SystemExit(f"Tracks CSV not found: {tracks_path}")

    calibration = json.loads(calibration_path.read_text(encoding="utf-8"))
    image_points = np.asarray(calibration.get("image_points_px", []), dtype=np.float32)
    rink_points = np.asarray(calibration.get("rink_points_ft", []), dtype=np.float32)
    if image_points.ndim != 2 or image_points.shape[1:] != (2,):
        raise SystemExit("image_points_px must contain [x, y] pairs.")
    if rink_points.ndim != 2 or rink_points.shape[1:] != (2,):
        raise SystemExit("rink_points_ft must contain [x, y] pairs.")
    if len(image_points) < 4 or len(image_points) != len(rink_points):
        raise SystemExit("Need at least 4 image/rink landmark pairs with matching counts.")
    if not np.isfinite(image_points).all() or not np.isfinite(rink_points).all():
        raise SystemExit("Calibration landmarks contain non-finite values.")
    if np.any(np.abs(rink_points[:, 0]) > 100) or np.any(np.abs(rink_points[:, 1]) > 42.5):
        raise SystemExit("Rink coordinates exceed standard rink bounds.")

    homography, _ = cv2.findHomography(image_points, rink_points, method=0)
    if homography is None or not np.isfinite(homography).all():
        raise SystemExit("Could not calculate a valid homography from these landmarks.")

    projected = cv2.perspectiveTransform(image_points.reshape(-1, 1, 2), homography).reshape(-1, 2)
    errors = np.linalg.norm(projected - rink_points, axis=1)
    mean_error = float(np.mean(errors))
    max_error = float(np.max(errors))

    calibration["homography_image_to_rink"] = homography.tolist()
    calibration["mean_landmark_reprojection_error_ft"] = mean_error
    calibration["max_landmark_reprojection_error_ft"] = max_error
    calibration_path.write_text(json.dumps(calibration, indent=2), encoding="utf-8")

    with tracks_path.open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or not {"foot_x_px", "foot_y_px"}.issubset(reader.fieldnames):
            raise SystemExit("Input CSV must contain foot_x_px and foot_y_px columns.")
        fields = list(reader.fieldnames)
        rows = list(reader)

    for field in ("rink_x_ft", "rink_y_ft", "calibration_frame_seconds",
                  "calibration_mean_error_ft"):
        if field not in fields:
            fields.append(field)

    frame_seconds = float(calibration.get("calibration_frame_seconds", 0.0))
    out_dir = args.output_dir.expanduser().resolve() if args.output_dir else calibration_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    mapped_path = out_dir / "hockey_player_tracks_rink_coordinates.csv"

    with mapped_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            try:
                point = np.asarray(
                    [[[float(row["foot_x_px"]), float(row["foot_y_px"])]]],
                    dtype=np.float32,
                )
                mapped = cv2.perspectiveTransform(point, homography)[0, 0]
                row["rink_x_ft"] = f"{mapped[0]:.3f}"
                row["rink_y_ft"] = f"{mapped[1]:.3f}"
            except (TypeError, ValueError, KeyError):
                row["rink_x_ft"] = ""
                row["rink_y_ft"] = ""
            row["calibration_frame_seconds"] = f"{frame_seconds:.3f}"
            row["calibration_mean_error_ft"] = f"{mean_error:.3f}"
            writer.writerow(row)

    print("Rink mapping rebuilt from the edited landmark coordinates.")
    print(f"Landmarks: {len(image_points)}")
    print(f"Mean landmark reprojection error: {mean_error:.2f} ft")
    print(f"Maximum landmark reprojection error: {max_error:.2f} ft")
    print(f"Updated calibration JSON: {calibration_path}")
    print(f"Mapped tracks CSV: {mapped_path}")
    print("Reminder: this calibration is valid only for the same camera view, zoom, and framing.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
