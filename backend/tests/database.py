"""显式运行 python -m tests.database，绝不从应用环境读取数据库配置。"""
import asyncio
import os
import secrets
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest

IMAGE = "pgvector/pgvector:0.8.1-pg17"


def docker(*args, env=None):
    distro = os.getenv("OPSPILOT_TEST_WSL")
    command = (["wsl.exe", "-d", distro, "--", "docker", "-H", "unix:///var/run/docker.sock"]
               if distro else ["docker", "--context", "default"])
    result = subprocess.run([*command, *args], capture_output=True, env=env, timeout=180)
    if result.returncode:
        raise RuntimeError(f"Docker {args[0]} 失败，请检查本地引擎和镜像 {IMAGE}")
    return result.stdout.decode().strip()


@contextmanager
def isolated():
    name = "opspilot_test_" + secrets.token_hex(6)
    key = secrets.token_hex(20)
    env = dict(os.environ, WSLENV="POSTGRES_PASSWORD")
    env["POSTGRES_PASSWORD"] = key
    cid = docker("run", "--rm", "-d", "--name", name, "-p", "127.0.0.1::5432",
                 "--tmpfs", "/var/lib/postgresql/data", "-e", "POSTGRES_PASSWORD",
                 "-e", f"POSTGRES_DB={name}", "-e", "POSTGRES_USER=opspilot", IMAGE, env=env)
    try:
        print("异常退出时仅清理本实例：docker stop", cid, flush=True)
        address = docker("port", cid, "5432/tcp")
        host, port = address.rsplit(":", 1)
        if host != "127.0.0.1" or not port.isdigit():
            raise RuntimeError("非回环数据库")
        config = {"host": host, "port": int(port), "dbname": name, "user": "opspilot", "password": key}
        for _ in range(40):
            try:
                with psycopg.connect(**config, connect_timeout=2) as conn:
                    db, version = conn.execute("SELECT current_database(), current_setting('server_version')").fetchone()
                    if db != name:
                        raise RuntimeError("数据库不匹配")
                    conn.execute("CREATE EXTENSION vector")
                    ext = conn.execute("SELECT extversion FROM pg_extension WHERE extname='vector'").fetchone()
                    if not ext:
                        raise RuntimeError("未发现 vector")
                    print("PostgreSQL", version, "pgvector", ext[0], db)
                break
            except psycopg.OperationalError:
                time.sleep(0.3)
        else:
            raise RuntimeError("本轮临时库未就绪")
        yield config
    finally:
        docker("stop", "-t", "2", cid)


class Fixtures:
    def __init__(self, config):
        self.config = config

    @pytest.fixture
    def database(self):
        return self.config.copy()


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    files = sorted(Path("tests").glob("db_*.py"))
    if not files:
        raise SystemExit("没有数据库测试")
    with isolated() as config:
        raise SystemExit(pytest.main(["-qs", "--tb=short", *map(str, files)], plugins=[Fixtures(config)]))
