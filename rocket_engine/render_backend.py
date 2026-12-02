# -*- coding: utf-8 -*-
"""render_backend.py - 无 WebGL 时的软件三维预览。

用 NumPy 做正交投影 + painter 排序，用 Pillow 的 C 实现填充三角形，
生成 PNG 供前端作为静态图预览。只在 OpenGL/WebGL 不可用时被调用，
结果按网格代数缓存，不进入设计主流程。
"""
from __future__ import annotations

import math
import time

import numpy as np


def _shade(normals: np.ndarray, base: np.ndarray, light: np.ndarray) -> np.ndarray:
    intensity = 0.28 + 0.72 * np.abs(normals @ light)
    rgb = base[None, :] * intensity[:, None]
    return np.clip(rgb, 0, 255).astype(np.uint8)


def render_mesh_png(mesh, path, size: int = 960, yaw_deg: float = 35.0,
                    pitch_deg: float = 20.0) -> dict:
    """把 trimesh 网格渲染成 PNG；返回面数、可见面数与耗时。"""
    from PIL import Image, ImageDraw

    try:
        vertices = np.asarray(mesh.vertices, dtype=float)
        faces = np.asarray(mesh.faces, dtype=np.int64)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"网格不可用：{exc}") from exc
    if vertices.size == 0 or faces.size == 0:
        raise ValueError("网格为空，无法生成软件预览")

    started = time.perf_counter()
    center = (vertices.min(axis=0) + vertices.max(axis=0)) * 0.5
    points = vertices - center
    extent = float(np.max(points.max(axis=0) - points.min(axis=0)))
    points = points / (extent if extent > 0 else 1.0)

    yaw = math.radians(yaw_deg)
    pitch = math.radians(pitch_deg)
    cos_y, sin_y = math.cos(yaw), math.sin(yaw)
    cos_p, sin_p = math.cos(pitch), math.sin(pitch)

    x = cos_y * points[:, 0] - sin_y * points[:, 1]
    y = sin_y * points[:, 0] + cos_y * points[:, 1]
    z = points[:, 2]
    screen_x = x
    screen_y = z * cos_p - y * sin_p
    depth = z * sin_p + y * cos_p

    tri = points[faces]
    normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    valid = lengths > 1e-12
    normals[valid] /= lengths[valid, None]
    normals[~valid] = (0.0, 0.0, 1.0)

    pad = 0.08
    span_x = float(screen_x.max() - screen_x.min()) or 1.0
    span_y = float(screen_y.max() - screen_y.min()) or 1.0
    span = max(span_x, span_y)
    scale = (size * (1.0 - 2.0 * pad)) / span
    offset_x = size * 0.5 - (screen_x.max() + screen_x.min()) * 0.5 * scale
    offset_y = size * 0.5 + (screen_y.max() + screen_y.min()) * 0.5 * scale

    px = screen_x * scale + offset_x
    py = offset_y - screen_y * scale

    light = np.array([0.35, -0.55, 0.76], dtype=float)
    light /= np.linalg.norm(light)
    colors = _shade(normals, np.array([184.0, 166.0, 223.0]), light)

    face_depth = depth[faces].mean(axis=1)
    order = np.argsort(face_depth)
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    drawn = 0
    for index in order:
        face = faces[index]
        points_2d = [
            (float(px[face[0]]), float(py[face[0]])),
            (float(px[face[1]]), float(py[face[1]])),
            (float(px[face[2]]), float(py[face[2]])),
        ]
        color = tuple(int(value) for value in colors[index]) + (255,)
        draw.polygon(points_2d, fill=color)
        drawn += 1

    image.save(str(path), format="PNG", optimize=True)
    return {
        "faces": int(len(faces)),
        "drawn": drawn,
        "size": int(size),
        "seconds": round(time.perf_counter() - started, 3),
        "path": str(path),
    }
