"""仅复制到演示镜像。对外可见范围由 Compose 的宿主回环映射限制。"""
import uvicorn

from evals.demo import create_demo
from evals.ui import mount_ui


if __name__ == "__main__":
    app = create_demo()
    mount_ui(app, prebuilt=True)
    uvicorn.run(app, host="0.0.0.0", port=8091)
