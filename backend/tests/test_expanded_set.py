import json

import pytest
from langchain_core.messages import AIMessage
from app.knowledge.answers import answer
from app.diagnosis.report import Citation
from app.retrieval.ranking import bm25, build_bm25
from tests.test_chat import chat_stub
from evals.expanded_set import GROUPS, REFUSALS, OLD, NEW, dataset
from evals.retrieval import resolve, corpus


def test_frozen_sources():
    assert len(GROUPS)==6 and all(len(v)==4 for v in GROUPS.values())
    assert len({q.text for group in GROUPS.values() for q in group}) == 24
    for limit in (120,600):
        chunks = dataset(limit)
        assert chunks[:-1] == corpus(limit)
        assert all(q.anchor in NEW and q.anchor not in OLD for q in GROUPS["修订"])
        for group in GROUPS.values():
            for q in group:
                assert bool(resolve(chunks,q)) == (q.text not in REFUSALS)
                assert all(q.text not in body for _,_,body in chunks)


@pytest.mark.anyio
async def test_refusal_probe():
    chunks = dataset(600)
    index = build_bm25({i:f"{s} {b}" for i,(_,s,b) in enumerate(chunks)})
    for q in GROUPS["无答案"]:
        i = bm25(index,q.text)[0][0]
        key, section, body = chunks[i]
        doc = Citation(id="D1",documentId="1",revision=1,chunkId=str(i),sourceKey=key,
                       sectionPath=section,excerpt=body)
        # 故意只抄首句，不传拒答标签。统计校验器仍放行的无关句。
        reply = dict(answer=body.split("。")[0]+"。",citations=["D1"])
        model = chat_stub(return_value=AIMessage(content=json.dumps(reply)))
        data = await answer(q.text,[doc],model)
        print(q.text, data["status"])
        assert data["status"]=="INSUFFICIENT" and data["citations"]==[]
        model.ainvoke.assert_awaited_once()
