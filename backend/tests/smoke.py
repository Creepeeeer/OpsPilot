"""检查指定回环端口上的离线演示，不读取业务配置。"""
import re
import sys

import httpx

from tests.test_demo import BODY, URL
from tests.test_stream import parse


def smoke(port: int):
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=10) as client:
        demo = client.get("/api/demo").raise_for_status().json()["data"]
        assert (demo["mode"], demo["model"]) == ("REPLAY", "OFFLINE_STUB")
        client.get("/api/status").raise_for_status()
        html = client.get("/").raise_for_status().text
        for suffix in ("js", "css"):
            path, = re.findall(rf'(?:src|href)="(/assets/[\w.-]+\.{suffix})"', html)
            assert client.get(path).raise_for_status().content
        assert client.get("/mark.svg").raise_for_status().content
        assert client.get("/.env").status_code == 404
        hits = client.post("/api/demo/retrieval", json={"query": "judge_task"}).json()
        assert hits["data"]["results"]
        print("REPLAY · status, UI, manual OK")
        for case, status, attempts in [("R01", "SUPPORTED", 2), ("R02", "SUPPORTED", 3),
                                       ("R03", "INSUFFICIENT", 1)]:
            events = parse(client.post(URL+"/stream", json=BODY | {"caseId": case}))
            assert events[0][0] == "progress" and events[-1][0] == "final"
            report = events[-1][1]["data"]
            assert report["caseId"] == case and report["status"] == status
            assert report["usage"]["toolAttempts"] == attempts
            print(case, status, attempts, report["stopReason"])


if __name__ == "__main__":
    smoke(int(sys.argv[1]))
