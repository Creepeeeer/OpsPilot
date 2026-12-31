"""固定候选和真实 BM25 两层评测。只有统计阶段读取期望。"""
import asyncio
import json
from collections import Counter

from langchain_core.messages import AIMessage

from app.diagnosis.chat import ProtocolError
from app.diagnosis.report import Citation
from app.knowledge.answers import Draft, Question, RULE_VERSION, answer, check_claims, sentences
from app.retrieval.ranking import bm25, build_bm25, tokenize
from evals.expanded_set import GROUPS, dataset
from evals.layers import position, select
from evals.pairs import PAIRS, TEXTS
from evals.retrieval import resolve


class Selector:
    """只按问题与已见原句的共同词数选一句，平分取最先出现的句子。"""
    async def ainvoke(self,messages):
        payload = json.loads(messages[1].content)
        words = set(tokenize(payload["question"]))
        choices = [(s,d["id"]) for d in payload["documents"] for s in sentences(d["excerpt"])]
        quote,key = max(choices,key=lambda pair:len(words.intersection(tokenize(pair[0]))))
        self.chosen = next((int(d["chunkId"]),quote) for d in payload["documents"] if d["id"]==key)
        return AIMessage(content=json.dumps({"answer":quote,"citations":[key]}))


def summarize(rows):
    counts = Counter(code for _, code in rows)
    pos = sum(ok for ok,_ in rows)

    def ratio(key,n):
        return f"{counts[key]}/{n}" if n else "不可计算"

    return dict(false_accept=ratio("误放",len(rows)-pos),false_reject=ratio("误拒",pos),
                correct=ratio("正确支持",pos),wrong=ratio("错引",pos),
                protocol=counts["协议错误"],skipped=counts["跳过"])


def evidence(chunks, revisions, ids):
    return [Citation(id=f"D{n}",documentId=chunks[i][0],chunkId=str(i),revision=revisions[i],
                     sourceKey=chunks[i][0],sectionPath=chunks[i][1],excerpt=chunks[i][2])
            for n,i in enumerate(ids,1)]


def fixed(chunks,revisions):
    counts = Counter()
    for i, (yes,no,reason,h1,h2,bad) in enumerate(PAIRS):
        docs = evidence(chunks,revisions,[i,(i+1)%len(chunks)])
        for kind,text,history,quote,key in [
            ("正例",yes,h1,docs[0].excerpt,"D1"),("负例",no,h2,docs[0].excerpt,"D1"),
            ("无关",yes,h1,docs[1].excerpt,"D2"),("矛盾",yes,h1,bad,"D1"),
        ]:
            query = Question(question=text,history=[history] if history else [])
            failure = check_claims(text,Draft(answer=quote,citations=[key]),{d.id:d for d in docs},query.subject)
            counts[kind] += int(not failure)
            print(f"N{i+1:02}",kind,failure or "SUPPORTED",reason if kind=="负例" else "")
    print("固定放行数 /12",dict(counts))


async def evaluate(label,chunks,revisions,cases):
    index = build_bm25({i:f"{s} {b}" for i,(_,s,b) in enumerate(chunks)})
    rows, misses = [],Counter()
    for name,q,targets,anchor in cases:
        ordered = [i for i,_ in bm25(index,q.query)[:20]]
        selected = select(chunks,ordered,False)[2]
        docs = evidence(chunks,revisions,selected)
        try:
            selector = Selector()
            result = await answer(q.question, docs, selector,subject=q.subject)
            status = result["status"]
            if not targets:
                code = "误放" if status=="SUPPORTED" else "正确拒答"
            elif status=="INSUFFICIENT":
                code = "误拒"
            else:
                doc, = result["citations"]
                code = "正确支持" if int(doc.chunk_id) in targets and anchor in result["answer"] else "错引"
            if targets:
                if not targets.intersection(selected):
                    misses["目标未召回"] += 1
                else:
                    chosen = selector.chosen
                    if chosen[0] not in targets or anchor not in chosen[1]:
                        misses["选错"] += 1
        except ProtocolError:
            status = code = "协议错误"
        rows.append((bool(targets),code))
        print(name,"排名",position(ordered,targets),"可见",selected,status,code)
    print("汇总",label,summarize(rows),"未召回",misses["目标未召回"],"选错",misses["选错"])


async def main():
    print("规则",RULE_VERSION,"600 字符，最多 5 块 400 字符")
    chunks = dataset(600)
    old = [q for group in GROUPS.values() for q in group]
    await evaluate("P49",chunks,[2 if key=="revision" else 1 for key,_,_ in chunks],
                   [(f"O{i:02}",Question(question=q.text),resolve(chunks,q),q.anchor) for i,q in enumerate(old,1)])
    chunks = [(name,name,text) for name,_,text in TEXTS]
    revisions = [v for _,v,_ in TEXTS]
    fixed(chunks,revisions)
    cases = []
    for i,(yes,no,_,h1,h2,_) in enumerate(PAIRS):
        for side,text,h in [("+",yes,h1),("-",no,h2)]:
            cases.append((f"N{i+1:02}{side}",Question(question=text,history=[h] if h else []),
                          {i} if side=="+" else set(),chunks[i][2]))
    await evaluate("P54",chunks,revisions,cases)


if __name__ == "__main__":
    asyncio.run(main())
