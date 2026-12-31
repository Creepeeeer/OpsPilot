"""人工编写的合成回归题。旧清单与计分参数冻结在 c42c341，不视为盲测。"""
import asyncio

from app.knowledge.chunking import chunk_document
from evals.retrieval import CONSUME, DISPATCH, DISPLAY, EXECUTE, Question, corpus
from evals.strategies import experiment

GROUPS = {
    "术语": [
        Question("judge 和 task 两列是做什么的", "合成干扰材料 / 报表投递","统计评分人数","synthetic"),
        Question("task_judge 有没有领取记录","合成干扰材料 / 投递环节统计","不含任务领取记录","synthetic"),
        Question("RabbitMQ 收到的载荷字段",DISPATCH,"任务 ID"),
        Question("Redis 变化传到哪个页面",DISPLAY,"提交页面"),
    ],
    "口语": [
        Question("这条没接走会一直挂着吗",DISPATCH,"直到 Worker 领取"),
        Question("那个镜像下不来咋办","合成干扰材料 / 沙箱镜像","缓存过期","synthetic"),
        Question("登录掉线先查啥","合成干扰材料 / 令牌恢复","授权时间","synthetic"),
        Question("报表发不出去先看啥","合成干扰材料 / 报表投递","邮箱容量","synthetic"),
    ],
    "否定数值": [
        Question("消费者为 0 一定意味着进程崩溃吗",CONSUME,"不足以证明"),
        Question("日志没采集就能认定关闭吗",DISPATCH,"不等于投递器关闭"),
        Question("排行榜落后 3 秒能否证明失败",DISPLAY,"不能证明评测失败"),
        Question("租约信息缺失能否保证 60 秒恢复",EXECUTE,"不能承诺恢复时间"),
    ],
    "相邻": [
        Question("执行与恢复环节的业务代码错误应与什么区分",EXECUTE,"基础设施故障"),
        Question("页面显示的排行榜走的也是 SSE 吗",DISPLAY,"独立的轮询"),
        Question("消费环节 unacked 较多要连续看什么",CONSUME,"积压趋势"),
        Question("投递环节任务入库了却没日志还有哪种可能",DISPATCH,"尚未采集"),
    ],
    "修订": [
        Question("Worker 的新校准周期","合成设备","53 秒","revision"),
        Question("校准失败后的检查对象","合成设备","时钟源","revision"),
        Question("采样窗口有几分钟","合成设备","8 分钟","revision"),
        Question("维护开关现在是否启用","合成设备","已关闭","revision"),
    ],
}
REFUSALS = {
    "Worker 的机器 IP":"只有流程说明，没有部署地址",
    "排行榜缓存的精确 TTL":"只说明短期缓存",
    "谁负责处理归档报警":"未列责任人",
    "校准设备的采购单价":"未列采购数据",
}
GROUPS["无答案"] = [Question(q) for q in REFUSALS]
# 仅索引当前快照，标签、旧版和问题都不进入清单。
OLD = "# 合成设备\nWorker 校准周期 37 秒。校准失败检查网络。采样窗口 2 分钟。维护开关已开启。"
NEW = "# 合成设备\nWorker 校准周期 53 秒。校准失败检查时钟源。采样窗口 8 分钟。维护开关已关闭。"


def dataset(limit):
    return corpus(limit) + [("revision", c.section_path, c.body)
                            for c in chunk_document(NEW,"revision",max_chars=limit)]


async def main():
    questions = []
    for group, items in GROUPS.items():
        for q in items:
            print(group, q.text, q.source, q.section, q.anchor or REFUSALS[q.text])
            questions.append(q)
    for limit in [120,600]:
        print("分块",limit)
        await experiment(dataset(limit),questions,neighbours=True)
    print("跳过真实向量、精排与聊天误答率，无授权模型。")


if __name__ == "__main__":
    asyncio.run(main())
