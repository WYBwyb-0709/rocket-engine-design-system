# -*- coding: utf-8 -*-
"""加速后端（accel.py）与接口测试。

本机没有 NVIDIA GPU / CUDA 运行时，因此这里只验证：
* 默认 CPU、严格类型设置与持久化；
* GPU 枚举不抛异常、缓存返回值不可被调用方污染；
* 请求 CUDA 时按真实环境回退 CPU 并给出结构化原因；
* matmul 不再无条件把 float64/int64 降成 float32；
* selftest 返回真实 CPU 计时与契约字段（不伪造 GPU 数据）；
* 配置损坏时备份 .bak 并通过 config_error 暴露；
* HTTP 接口契约与软件预览 404 行为。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

import accel
import design

pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

import server  # noqa: E402


@pytest.fixture()
def store(tmp_path, monkeypatch):
    path = Path(tmp_path) / "accel.json"
    monkeypatch.setattr(accel, "STORE", path)
    return path


@pytest.fixture()
def no_gpu(monkeypatch):
    monkeypatch.setattr(accel, "enumerate_gpus", lambda force=False: {
        "devices": [], "runtimes": {}, "errors": ["未检测到 NVIDIA GPU"],
    })


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    original_store = accel.STORE
    accel.STORE = Path(tmp_path_factory.mktemp("accel")) / "accel.json"
    try:
        yield TestClient(server.app)
    finally:
        accel.STORE = original_store


def test_default_is_cpu(store):
    assert not store.exists()
    settings = accel.load_settings()
    assert settings == {"backend": "cpu", "device": 0,
                        "device_uuid": None, "multi_gpu": False}
    status = accel.status(gl_available=True)
    assert status["resolved"]["compute"] == "cpu"
    assert status["resolved"]["render"] == "software"
    assert status["config_error"] is None


def test_save_and_load_strict_types(store, no_gpu):
    saved = accel.save_settings({"backend": "cuda", "device": "1", "multi_gpu": "true"})
    assert saved["backend"] == "cuda"
    assert saved["device"] == 1
    assert saved["multi_gpu"] is True
    assert accel.load_settings()["backend"] == "cuda"
    assert accel.save_settings({"backend": "bogus"})["backend"] == "cpu"

    with pytest.raises(ValueError):
        accel.save_settings({"backend": "cuda", "device": -3})
    with pytest.raises(ValueError):
        accel.save_settings({"backend": "cuda", "device": "3.9"})
    with pytest.raises(ValueError):
        accel.save_settings({"backend": "cuda", "multi_gpu": "maybe"})


def test_enumerate_gpus_shape_and_cache_isolation():
    info = accel.enumerate_gpus(force=True)
    assert isinstance(info["devices"], list)
    assert isinstance(info["runtimes"], dict)
    for key in ("cupy", "torch", "torch_cuda", "nvidia_smi"):
        assert key in info["runtimes"]
    for device in info["devices"]:
        assert {"index", "name", "memory_total_mb", "memory_free_mb", "compute_cap"} <= set(device)

    info["devices"].append({"index": 999})
    again = accel.enumerate_gpus()
    assert all(item["index"] != 999 for item in again["devices"])


def test_cpu_and_opengl_resolve_do_not_crash(store, no_gpu):
    cpu = accel.resolve({"backend": "cpu"}, {"devices": [], "runtimes": {}})
    assert cpu["compute"] == "cpu"
    assert cpu["multi_gpu"] is False

    opengl = accel.resolve({"backend": "opengl"}, {"devices": [], "runtimes": {}},
                           gl_available=False)
    assert opengl["render"] == "software"
    assert opengl["compute"] == "cpu"
    assert any("WebGL" in text for text in opengl["reason_texts"])


def test_vram_threshold_scales_with_size():
    assert accel._required_vram_mb(64) == accel.MIN_FREE_MEMORY_MB
    assert accel._required_vram_mb(2048) > accel._required_vram_mb(512)


def test_cuda_request_falls_back_with_structured_reason(store, no_gpu):
    accel.save_settings({"backend": "cuda", "device": 0})
    status = accel.status(gl_available=True)
    resolved = status["resolved"]
    assert resolved["requested"] == "cuda"
    assert resolved["compute"] == "cpu"
    assert resolved["reasons"]
    for reason in resolved["reasons"]:
        assert {"code", "severity", "message"} <= set(reason)
    assert resolved["reason_texts"] == [item["message"] for item in resolved["reasons"]]
    assert resolved["label"].startswith(("CPU", "CUDA", "OpenGL"))
    assert resolved["wired"] is False
    assert resolved["compute_scope"] == "benchmark-only"


def test_matmul_preserves_dtype(store, no_gpu):
    accel.save_settings({"backend": "cpu"})
    f64 = accel.matmul(np.eye(3, dtype=np.float64), np.eye(3, dtype=np.float64) * 2.0)
    assert f64.dtype == np.float64
    np.testing.assert_allclose(f64, np.eye(3) * 2.0, rtol=1e-12)

    ints = accel.matmul(np.array([[1, 2], [3, 4]], dtype=np.int64),
                        np.array([[1, 0], [0, 1]], dtype=np.int64))
    assert ints.dtype == np.int64
    np.testing.assert_array_equal(ints, [[1, 2], [3, 4]])


def test_matmul_cpu_matches_numpy(store, no_gpu):
    accel.save_settings({"backend": "cpu"})
    rng = np.random.default_rng(7)
    a = rng.standard_normal((16, 16), dtype=np.float32)
    b = rng.standard_normal((16, 16), dtype=np.float32)
    result = accel.matmul(a, b)
    assert result.shape == (16, 16)
    np.testing.assert_allclose(result, a @ b, rtol=1e-5)


def test_selftest_reports_real_cpu_timing(store, no_gpu):
    accel.save_settings({"backend": "cpu"})
    result = accel.selftest(size=256)
    assert result["ok"] is True
    assert result["accelerated"] is False
    assert result["effective"] == "cpu"
    assert result["cpu_ms"] > 0
    assert result["size"] == 256
    assert result["runs"] == 3
    assert result["scope"] == "benchmark-only"
    assert isinstance(result["reason_texts"], list)


def test_config_error_exposes_backup(store):
    store.write_text("{not valid json", encoding="utf-8")
    status = accel.status(gl_available=True)
    assert status["config_error"]
    assert store.with_name(store.name + ".bak").exists()
    assert status["settings"] == accel.DEFAULT_SETTINGS


def test_preload_returns_elapsed():
    elapsed = design.preload()
    assert elapsed >= 0.0


def test_api_accel_status_and_settings(client):
    response = client.get("/api/accel/status?gl=0")
    assert response.status_code == 200
    payload = response.json()
    assert {"settings", "devices", "resolved", "runtimes", "config_error"} <= set(payload)
    assert payload["resolved"]["requested"] == "cpu"

    saved = client.post("/api/settings/accel", json={
        "settings": {"backend": "cuda", "device": 0, "multi_gpu": False},
        "gl_available": True,
    })
    assert saved.status_code == 200
    body = saved.json()
    assert body["ok"] is True
    assert body["settings"]["backend"] == "cuda"
    assert body["status"]["resolved"]["requested"] == "cuda"

    restored = client.post("/api/settings/accel", json={"settings": {"backend": "cpu"}})
    assert restored.json()["settings"]["backend"] == "cpu"


def test_api_selftest_cpu(client):
    response = client.post("/api/accel/selftest", json={
        "backend": "cpu", "size": 256, "gl_available": True,
    })
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert data["accelerated"] is False
    assert data["cpu_ms"] > 0


def test_api_selftest_invalid_size(client):
    response = client.post("/api/accel/selftest", json={"backend": "cpu", "size": 12})
    assert response.status_code == 422


def test_api_preview_requires_mesh(client):
    response = client.get("/api/mesh/chamber/preview.png")
    assert response.status_code == 404
    response = client.get("/api/mesh/unknown/preview.png")
    assert response.status_code == 404


def test_bootstrap_accel_is_deferred(client):
    data = client.get("/api/bootstrap").json()
    assert data["accel"]["deferred"] is True
    assert data["accel"]["compute_scope"] == "benchmark-only"
