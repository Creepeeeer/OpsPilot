"""显式演示入口的前端构建与静态资源白名单。"""

import os
import re
import shutil
import subprocess
from pathlib import Path

from fastapi import FastAPI, Response

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
REPAIR = "请在 frontend 运行 npm ci 和 npm run build，再重新启动演示。"


def checked(path: Path) -> Path:
    if path.resolve() != path:
        raise ValueError("不允许链接到其他构建位置")
    return path


def assets(root: Path) -> dict[str, Path]:
    dist = checked(root / "dist")
    index = checked(dist / "index.html")
    html = index.read_text(encoding="utf-8")
    files = {"/": index, "/mark.svg": checked(dist / "mark.svg")}
    # 只提供入口实际引用的 Vite 脚本与样式，禁止把构建目录当作通用文件服务器。
    for suffix in ("js", "css"):
        paths = re.findall(rf'(?:src|href)="(/assets/[\w.-]+\.{suffix})"', html)
        if not paths:
            raise ValueError("缺少页面资源")
        for url in paths:
            files[url] = checked(dist / url[1:])
    if any(not path.is_file() or not path.stat().st_size for path in files.values()):
        raise FileNotFoundError
    return files


def prepare_ui(root: Path = FRONTEND) -> dict[str, Path]:
    root = checked(root)
    dist = checked(root / "dist")
    checked(dist / "assets")
    lock = root / "package-lock.json"
    sources = [root / name for name in ("index.html", "vite.config.ts", "package.json", "tsconfig.json")]
    sources += [path for folder in ("src", "public") for path in (root / folder).rglob("*") if path.is_file()]
    latest = max(p.stat().st_mtime_ns for p in [lock, *sources])
    try:
        files = assets(root)
        if files["/"].stat().st_mtime_ns >= latest:
            return files
    except (FileNotFoundError, ValueError):
        pass

    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        raise RuntimeError("未找到 npm")
    installed = root / "node_modules" / ".package-lock.json"
    vite = root / "node_modules" / "vite" / "bin" / "vite.js"
    if (not vite.is_file() or not installed.exists()
            or installed.stat().st_mtime_ns < lock.stat().st_mtime_ns):
        subprocess.run([npm, "ci", "--no-audit", "--no-fund"], cwd=root, check=True)
    subprocess.run([npm, "run", "build"], cwd=root, check=True)
    files = assets(root)
    if files["/"].stat().st_mtime_ns < latest:
        raise ValueError("构建早于源码，请检查文件时间")
    return files


def mount_ui(app: FastAPI, *, prebuilt: bool = False) -> None:
    try:
        files = assets(FRONTEND) if prebuilt else prepare_ui()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"前端构建不可用。{REPAIR}") from exc

    def route(path: Path):
        # 小型静态页面在启动时固定为同一份快照，运行期间重新构建不会混入新版本。
        content = path.read_bytes()
        mime = {".html": "text/html", ".svg": "image/svg+xml", ".js": "text/javascript", ".css": "text/css"}

        async def serve():
            return Response(content, media_type=mime[path.suffix], headers={"Cache-Control": "no-store"})

        return serve

    for url, path in files.items():
        app.add_api_route(url, route(path), methods=["GET"], include_in_schema=False)
