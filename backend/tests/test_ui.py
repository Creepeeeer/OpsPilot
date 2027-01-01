import os
import subprocess
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.main import app
from evals import ui
from evals.demo import create_demo
from tests.test_demo import BODY, URL


def project(tmp_path):
    root = tmp_path / "网页 测试"
    root.mkdir()
    for name in ("package.json", "package-lock.json", "index.html", "vite.config.ts", "tsconfig.json"):
        (root / name).write_text("test")
    return root


def build(root):
    dist = root / "dist"
    (dist / "assets").mkdir(parents=True, exist_ok=True)
    (dist / "assets/main.js").write_text("ok")
    (dist / "assets/main.css").write_text("body{}")
    (dist / "mark.svg").write_text("<svg/>")
    (dist / "index.html").write_text('<script src="/assets/main.js"></script><link href="/assets/main.css">')


def test_static_scope_and_api(tmp_path, monkeypatch):
    root = project(tmp_path)
    build(root)
    (root / "dist/.env").write_text("PRIVATE")
    monkeypatch.setattr(ui, "prepare_ui", lambda: ui.assets(root))
    demo = create_demo()
    ui.mount_ui(demo)
    with TestClient(app) as normal, TestClient(demo) as client:
        assert normal.get("/").status_code == 404
        for path in ("/", "/mark.svg", "/assets/main.js", "/assets/main.css", "/docs", "/openapi.json",
                     "/api/demo", "/api/status"):
            assert client.get(path).status_code == 200
        for path in ("/api", "/api/no-such-path", "/.env", "/src/App.vue", "/assets/%2e%2e/.env",
                     "/evals/replay.py", "/README.md", "/assets/main.js.map"):
            assert client.get(path).status_code == 404
        assert "event: final" in client.post(URL + "/stream", json=BODY).text


def test_missing_stale_and_reuse(tmp_path, monkeypatch):
    root = project(tmp_path)
    monkeypatch.setattr(ui.shutil, "which", lambda _: "npm")
    calls = []

    def run(argv, cwd, check):
        assert cwd == root and check
        calls.append(argv[1])
        if argv[1] == "ci":
            vite = root / "node_modules/vite/bin/vite.js"
            vite.parent.mkdir(parents=True)
            vite.touch()
            (root / "node_modules/.package-lock.json").touch()
        else:
            build(root)

    monkeypatch.setattr(ui.subprocess, "run", run)
    files = ui.prepare_ui(root)
    assert calls == ["ci", "run"]
    assert ui.prepare_ui(root) == files and len(calls) == 2
    os.utime(files["/"], (1, 1))
    assert ui.prepare_ui(root) == files and calls == ["ci", "run", "run"]
    os.utime(files["/"], (1, 1))
    monkeypatch.setattr(ui.subprocess, "run", Mock(side_effect=subprocess.CalledProcessError(1, "npm")))
    with pytest.raises(subprocess.CalledProcessError):
        ui.prepare_ui(root)


def test_failed_build_never_serves_old_ui(monkeypatch):
    monkeypatch.setattr(ui, "prepare_ui", Mock(side_effect=FileNotFoundError))
    demo = create_demo()
    with pytest.raises(SystemExit, match="npm ci"):
        ui.mount_ui(demo)
    assert TestClient(demo).get("/").status_code == 404


def test_prebuilt_needs_only_dist(tmp_path, monkeypatch):
    monkeypatch.setattr(ui, "FRONTEND", tmp_path)
    demo = create_demo()
    with pytest.raises(SystemExit):
        ui.mount_ui(demo, prebuilt=True)
    build(tmp_path)
    ui.mount_ui(demo, prebuilt=True)
    with TestClient(demo) as client:
        assert client.get("/assets/main.js").text == "ok"
        assert client.get("/src/App.vue").status_code == 404
