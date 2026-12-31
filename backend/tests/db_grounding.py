import pytest

from tests.stack import stack, upload


@pytest.mark.anyio
async def test_grounding(database):
    async with stack(database) as (_,ai,client,_):
        q = "Worker 的校准周期是多少？"
        wrong = []
        previous = {}
        for question, body, history, expected in [
            (q,"Scheduler 的校准周期为 53 秒。",[],False),
            (q,"Worker 的校准周期为 37 秒。",[],True),
            ("那超时后呢","Scheduler 超时后检查网络。",[q],False),
            ("那超时后呢","Worker 超时后检查网络。",[q],True),
            ("Scheduler 超时后怎么办","Scheduler 超时后检查网络。",[q],True),
            ("PENDING 表示什么？","PENDING 只说明任务没有被成功领取。",[],True),
            ("PENDING表示什么?","记录状态 PENDING。",[],False),
            ("校准周期是多少","校准周期为 37 秒。\n校准周期是 53 秒。",[],False),
        ]:
            item = (await upload(client,body,**previous)).json()["data"]
            previous = dict(documentId=item["id"],expectedRevision=item["revision"])
            result = (await client.post("/api/answers",json=dict(question=question,history=history))).json()["data"]
            print(question,expected,result["status"],result["answer"])
            if (result["status"]=="SUPPORTED") != expected:
                wrong.append(question)
            if result["status"]=="INSUFFICIENT":
                assert not result["citations"]
        assert not wrong and len(ai.chats)==8
