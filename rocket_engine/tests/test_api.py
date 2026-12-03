# -*- coding: utf-8 -*-
"""Web API 冒烟测试。

只覆盖协议与轻量任务，不运行完整几何，避免与既有几何用例争内存。
需要 httpx（FastAPI TestClient 的依赖）；未安装时整组跳过。
"""
from __future__ import annotations

import threading
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

import server  # noqa: E402


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    """把自定义材料存储指向临时目录，避免污染用户主目录。"""
    original_store = server.MATERIAL_STORE
    original_custom = dict(server.CUSTOM_MATERIALS)
    server.MATERIAL_STORE = Path(tmp_path_factory.mktemp("api")) / "materials.json"
    try:
        yield TestClient(server.app)
    finally:
        server.MATERIAL_STORE = original_store
        for key in list(server.CUSTOM_MATERIALS):
            if key not in original_custom:
                server.MATERIALS.pop(key, None)
        server.CUSTOM_MATERIALS.clear()
        server.CUSTOM_MATERIALS.update(original_custom)


def wait_for_job(client: TestClient, job_id: str, timeout: float = 120.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        snapshot = client.get(f"/api/jobs/{job_id}").json()
        if snapshot["status"] != "running":
            return snapshot
        time.sleep(0.06)
    raise AssertionError(f"任务 {job_id} 超时未完成")


@pytest.fixture(autouse=True)
def _drain_active_job(client):
    """确保上一个用例的任务已收尾，避免 409 串扰。"""
    deadline = time.time() + 10.0
    while time.time() < deadline:
        with server.STATE_LOCK:
            active = server.ACTIVE_JOB
            if active is None or active.status != "running":
                break
            job_id = active.id
        client.post(f"/api/jobs/{job_id}/cancel")
        time.sleep(0.05)
    yield


def test_health_and_bootstrap(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["ok"] is True
    assert health.json()["version"] == server.APP_VERSION
    assert health.json()["platform"] == sys.platform
    assert "cloud" in health.json()

    boot = client.get("/api/bootstrap").json()
    for key in ("presets", "defaults", "materials", "limits", "fuels", "oxidizers"):
        assert key in boot
    assert boot["defaults"]["thrust"] == "100"
    assert "Inconel718_HT" in boot["materials"]
    assert boot["limits"]["min_wall_mm"] == pytest.approx(8.0)
    assert boot["limits"]["min_channel_mm"] == pytest.approx(2.5)


def test_engine_cycle_and_theme_settings(client, tmp_path, monkeypatch):
    values = server.normalize_values({"engine_cycle": "分级燃烧", "burn_time": "90"})
    assert values["engine_cycle"] == "分级燃烧"
    assert values["burn_time"] == "90"

    boot = client.get("/api/bootstrap").json()
    assert boot["engine_cycles"] == ["自动", "燃气发生器", "分级燃烧", "膨胀循环"]

    monkeypatch.setattr(server, "THEME_STORE", tmp_path / "theme.json")
    default = client.get("/api/settings/theme").json()
    assert default["theme"] == server.DEFAULT_THEME

    response = client.post("/api/settings/theme",
                           json={"theme": {"hue": 999, "sat": -5, "light": 20}})
    assert response.status_code == 200
    assert response.json()["theme"] == {"hue": 360.0, "sat": 0.0, "light": 30.0}
    assert (tmp_path / "theme.json").exists()

    reloaded = client.get("/api/settings/theme").json()["theme"]
    assert reloaded == {"hue": 360.0, "sat": 0.0, "light": 30.0}


def test_estimate_job_contract(client):
    response = client.post("/api/estimate", json={"values": server.DEFAULT_VALUES})
    assert response.status_code == 200
    job_id = response.json()["job_id"]

    snapshot = wait_for_job(client, job_id)
    assert snapshot["status"] == "done", snapshot.get("error")
    assert snapshot["progress"] == pytest.approx(100.0)
    assert snapshot["logs"]

    result = snapshot["result"]
    assert result["chamber"]["Isp"] > 100.0
    assert result["chamber"]["Pc"] == pytest.approx(6e6)
    cooling = result["cooling"]
    assert cooling["N"] > 0
    assert 0.0 < cooling["dp_kPa"] < 1.0e5, "压降应为 kPa 量级"
    assert cooling["T_wall_est"] > 300.0
    assert "warnings" in result

    # 估算也会记住参数，重启界面后可恢复上次输入
    state = client.get("/api/state").json()
    assert state["ui_state"]["thrust"] == server.DEFAULT_VALUES["thrust"]


def test_friendly_error_messages(client, monkeypatch):
    assert "内存不足" in server.friendly_error(MemoryError())
    assert "几何依赖" in server.friendly_error(
        ModuleNotFoundError("No module named 'manifold3d'"))
    assert server.friendly_error(ValueError("推力必须大于 0")) == "推力必须大于 0"

    def broken(job, values):
        raise MemoryError()

    monkeypatch.setattr(server, "worker_estimate", broken)
    response = client.post("/api/estimate", json={"values": server.DEFAULT_VALUES})
    snapshot = wait_for_job(client, response.json()["job_id"])
    assert snapshot["status"] == "error"
    assert "内存不足" in (snapshot["error"] or "")


def test_sensitivity_job(client):
    response = client.post("/api/sensitivity", json={"values": server.DEFAULT_VALUES})
    assert response.status_code == 200
    snapshot = wait_for_job(client, response.json()["job_id"])
    assert snapshot["status"] == "done", snapshot.get("error")
    results = snapshot["result"]["results"]
    assert set(results) == {"Pc", "mr"}
    for item in results.values():
        assert isinstance(item["sensitivity"], float)
        assert item["base_Isp"] > 0.0


def test_scan_job_and_csv(client):
    payload = {
        "values": server.DEFAULT_VALUES,
        "pc_min": 4.0,
        "pc_max": 6.0,
        "mr_min": 3.0,
        "mr_max": 3.4,
        "steps": 2,
    }
    response = client.post("/api/scan", json=payload)
    assert response.status_code == 200
    snapshot = wait_for_job(client, response.json()["job_id"], timeout=180.0)
    assert snapshot["status"] == "done", snapshot.get("error")
    result = snapshot["result"]
    assert result["count"] == 4
    assert result["best"] is not None
    assert len(result["points"]) == 4

    csv = client.get("/api/scan.csv")
    assert csv.status_code == 200
    # 导出使用 utf-8-sig（Excel 兼容），读取时去掉 BOM
    lines = csv.text.lstrip("\ufeff").strip().splitlines()
    assert lines[0].startswith("Pc_MPa,mr,Isp_s")
    assert len(lines) == 5


def test_custom_material(client):
    response = client.post("/api/material/custom", json={
        "composition": {"Ni": 50.0, "Cr": 40.0, "Fe": 10.0},
        "density": 8100.0,
        "yield_mpa": 620.0,
        "thermal_cond": 14.5,
    })
    assert response.status_code == 200
    payload = response.json()
    key = payload["key"]
    try:
        assert payload["density"] == pytest.approx(8100.0)
        assert payload["yield_mpa"] == pytest.approx(620.0)
        assert key in payload["materials"]
        assert payload["materials"][key]["custom"] is True
        boot = client.get("/api/bootstrap").json()
        assert key in boot["materials"]
    finally:
        server.MATERIALS.pop(key, None)
        server.CUSTOM_MATERIALS.pop(key, None)


def test_invalid_custom_material(client):
    response = client.post("/api/material/custom", json={
        "composition": {}, "density": 0, "yield_mpa": 0, "thermal_cond": 0,
    })
    assert response.status_code == 400


def test_single_job_queue(client, monkeypatch):
    def slow_worker(job, values):
        job.update(5, "测试占位")
        for _ in range(300):
            if job.cancel.is_set():
                raise RuntimeError("任务已取消")
            time.sleep(0.01)
        raise RuntimeError("测试占位超时")

    monkeypatch.setattr(server, "worker_estimate", slow_worker)
    first = client.post("/api/estimate", json={"values": server.DEFAULT_VALUES})
    assert first.status_code == 200
    job_id = first.json()["job_id"]

    second = client.post("/api/estimate", json={"values": server.DEFAULT_VALUES})
    assert second.status_code == 409

    client.post(f"/api/jobs/{job_id}/cancel")
    snapshot = wait_for_job(client, job_id, timeout=20.0)
    assert snapshot["status"] == "cancelled"


def test_analysis_requires_design(client):
    response = client.post("/api/curves", json={"values": server.DEFAULT_VALUES})
    assert response.status_code == 200
    snapshot = wait_for_job(client, response.json()["job_id"])
    assert snapshot["status"] == "error"
    assert "请先完成设计" in (snapshot["error"] or "")

    assert client.get("/api/report?format=txt").status_code == 400
    assert client.get("/api/project/save").status_code == 400


def test_token_guard_bearer(client, monkeypatch):
    monkeypatch.setattr(server, "TOKEN", "cloud-secret")
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/bootstrap").status_code == 403
    allowed = client.get("/api/bootstrap",
                         headers={"Authorization": "Bearer cloud-secret"})
    assert allowed.status_code == 200


def test_job_long_poll(client):
    response = client.post("/api/estimate", json={"values": server.DEFAULT_VALUES})
    job_id = response.json()["job_id"]
    deadline = time.time() + 120.0
    snapshot = {"status": "running"}
    while snapshot["status"] == "running" and time.time() < deadline:
        snapshot = client.get(f"/api/jobs/{job_id}/wait?timeout=20").json()
    assert snapshot["status"] == "done", snapshot.get("error")
    assert snapshot["progress"] == pytest.approx(100.0)
