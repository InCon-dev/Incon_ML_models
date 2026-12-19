"""Render motion exported by generate_motion.py using locally licensed SMPL-X."""

import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path

import numpy as np
import torch

ROOT = Path(__file__).resolve().parent


def load_pose_inputs(path, limit):
    source = ROOT / "vendor/SignSparK/tools/visualize.py"
    spec = importlib.util.spec_from_file_location("signspark_visualize", source)
    helpers = importlib.util.module_from_spec(spec)
    previous_platform = os.environ.get("PYOPENGL_PLATFORM")
    spec.loader.exec_module(helpers)
    if sys.platform == "darwin" and previous_platform is None:
        os.environ.pop("PYOPENGL_PLATFORM", None)

    with np.load(path, allow_pickle=False) as data:
        body, hand, face = (torch.from_numpy(data[k]).float() for k in ("body", "hand", "face"))
        metadata = json.loads(str(data["metadata"]))
    frames = body.shape[-1]
    expected = ((1, 60, frames), (2, 90, frames), (1, 56, frames))
    if tuple(body.shape) != expected[0] or tuple(hand.shape) != expected[1] or tuple(face.shape) != expected[2]:
        raise ValueError("Expected body [1,60,T], hand [2,90,T], face [1,56,T]")
    if any(not torch.isfinite(value).all() for value in (body, hand, face)):
        raise ValueError("Motion features must be finite")
    if limit:
        frames = min(frames, limit)
    inputs = helpers.build_smplx_input(
        body[0, :, :frames].T, hand[0, :, :frames].T, hand[1, :, :frames].T,
        face[0, :, :frames].T, flip_left_hand=True,
    )
    return inputs, metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT / "outputs/experimental-motion.npz")
    parser.add_argument("--model-folder", type=Path, default=ROOT / "models")
    parser.add_argument("--out", type=Path, default=ROOT / "outputs/avatar-preview.mp4")
    parser.add_argument("--fps", type=int, default=20)
    parser.add_argument("--size", type=int, default=768)
    parser.add_argument("--max-frames", type=int, default=0)
    args = parser.parse_args()
    if args.fps < 1 or args.size < 128 or args.max_frames < 0:
        parser.error("Use positive fps, size >=128 and max-frames >=0")
    if args.out.suffix.lower() != ".mp4":
        parser.error("--out must use the .mp4 extension")
    asset = args.model_folder / "smplx/SMPLX_NEUTRAL.npz"
    if not asset.is_file():
        raise SystemExit(f"Required licensed model file is missing: {asset}")

    inputs, metadata = load_pose_inputs(args.input, args.max_frames)
    import smplx
    import cv2
    import pyrender
    import trimesh

    frames = inputs["body_pose"].shape[0]
    model = smplx.create(str(args.model_folder), model_type="smplx", gender="neutral",
                         ext="npz", use_pca=False, flat_hand_mean=True,
                         num_betas=10, num_expression_coeffs=50, batch_size=frames).eval()
    with torch.inference_mode():
        vertices = model(**inputs).vertices.cpu().numpy()

    low, high = vertices.min(axis=(0, 1)), vertices.max(axis=(0, 1))
    centre = (low + high) / 2
    distance = float(max(high[0] - low[0], high[1] - low[1]) / (2 * np.tan(np.pi / 6)) * 1.2)
    camera_pose = np.eye(4)
    camera_pose[:3, 3] = centre + [0, 0, distance]
    scene = pyrender.Scene(bg_color=[245, 245, 245, 255], ambient_light=[0.35] * 3)
    scene.add(pyrender.PerspectiveCamera(yfov=np.pi / 3), pose=camera_pose)
    for offset in (-0.6, 0.6):
        light_pose = camera_pose.copy()
        light_pose[0, 3] += offset
        scene.add(pyrender.DirectionalLight(color=np.ones(3), intensity=2.2), pose=light_pose)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.out.with_name(args.out.stem + ".part.mp4")
    renderer = pyrender.OffscreenRenderer(args.size, args.size)
    writer = cv2.VideoWriter(str(temporary), cv2.VideoWriter_fourcc(*"mp4v"), args.fps, (args.size, args.size))
    mesh_node = None
    try:
        if not writer.isOpened():
            raise RuntimeError("The MP4 video encoder could not be opened")
        for index, frame_vertices in enumerate(vertices):
            if mesh_node is not None:
                scene.remove_node(mesh_node)
            mesh = trimesh.Trimesh(frame_vertices, model.faces, process=False)
            mesh_node = scene.add(pyrender.Mesh.from_trimesh(mesh, smooth=True))
            colour, _ = renderer.render(scene)
            writer.write(cv2.cvtColor(colour, cv2.COLOR_RGB2BGR))
            if index == 0:
                preview = cv2.cvtColor(colour, cv2.COLOR_RGB2BGR)
    finally:
        writer.release()
        renderer.delete()
    temporary.replace(args.out)
    if not cv2.imwrite(str(args.out.with_suffix(".png")), preview):
        raise RuntimeError("The preview image could not be written")
    metadata.update(avatar_rendered=True, rendered_frames=frames, fps=args.fps,
                    model_file=str(asset), source_motion=str(args.input),
                    attribution="SMPL-X Body animation courtesy of the Max Planck Institute for Intelligent Systems.")
    args.out.with_suffix(".json").write_text(json.dumps(metadata, indent=2) + "\n")
    print(f"Rendered {frames} frames to {args.out}", flush=True)


if __name__ == "__main__":
    main()
