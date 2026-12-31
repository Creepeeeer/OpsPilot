"""启动本轮临时数据库、兼容协议替身与普通应用，浏览器仅访问临时端口。"""
import asyncio
import os
import secrets
import shutil
import subprocess
import sys

from evals.ui import FRONTEND, mount_ui
from tests.database import isolated
from tests.stack import stack


async def run(database):
    async with stack(database, trace=True) as (app, ai, client, config):
        mount_ui(app)
        marker = secrets.token_hex(10)

        @app.get("/test-instance")
        async def identity():
            return {"marker": marker}

        npm = shutil.which("npm.cmd" if os.name=="nt" else "npm")
        env = dict(os.environ, OPSPILOT_TEST_KB_PORT=str(client.base_url.port), OPSPILOT_MARKER=marker)
        return await asyncio.to_thread(subprocess.call, [npm, "run", "test:e2e"], cwd=FRONTEND, env=env)


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    with isolated() as db:
        raise SystemExit(asyncio.run(run(db)))
