import pytest
from fastapi.testclient import TestClient

from app.knowledge.store import Knowledge, Problem, prepare, validate_vectors
from app.diagnosis.chat import DependencyUnavailable
from app.main import create_app


@pytest.mark.parametrize("data", [b"", b" ", b"\xff", b"\0"])
def test_invalid_content(data):
    with pytest.raises(Problem):
        prepare(data, "doc", True)


@pytest.mark.parametrize("rows", [[], [[]], [[0,0]], [[True,1]], [[float('inf'),1]], [[float("nan"),1]]])
def test_bad_vectors(rows):
    with pytest.raises((Problem, DependencyUnavailable)):
        validate_vectors(rows, 1, 2)


def test_http_upload_limits():
    demo = create_app()
    with TestClient(demo) as client:
        assert client.get("/api/documents").status_code == 503
        demo.state.knowledge = Knowledge(None)
        for key, title, filename, raw, status in [
            ("x","t","x.md",b"a"*1048577,413), ("x","t","x.zip",b"a",415),
            ("../x","t","a.md",b"a",400), ("x"," ","a.md",b"a",400),
            ("x","t","a.md",b"\0",400)]:
            resp = client.post("/api/documents",data={"sourceKey":key,"title":title},files={"file":(filename,raw)})
            assert resp.status_code == status and resp.json()["data"] is None
