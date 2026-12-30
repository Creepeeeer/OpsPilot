import pytest

from tests.database import isolated
from tests.vectors import Vectors


@pytest.mark.anyio
async def test_vectors():
    vectors = Vectors(fault="second")
    assert await vectors(["a","b"]) == await Vectors()(["a","b"])
    with pytest.raises(OSError):
        await vectors(["x"])
    assert vectors.batches == [2, 1]


def test_wrong_binding_stops_only_created_container(monkeypatch):
    calls = []
    def docker(*args, **kwargs):
        calls.append(args)
        return "owned" if args[0] == "run" else "0.0.0.0:5432"
    monkeypatch.setattr("tests.database.docker", docker)
    with pytest.raises(RuntimeError, match="回环"), isolated():
        pytest.fail()
    assert calls[-1] == ("stop", "-t", "2", "owned")
