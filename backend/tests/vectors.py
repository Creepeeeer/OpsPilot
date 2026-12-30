from hashlib import shake_256


class Vectors:
    """固定合成方向只用于验证排序和事务，不代表语义。"""
    def __init__(self, model="synthetic", dimension=3, fault=None):
        self.model = model
        self.dimension = dimension
        self.fault = fault
        self.batches = []

    async def __call__(self, texts):
        self.batches.append(len(texts))
        if self.fault == "second" and len(self.batches) == 2:
            raise OSError("模拟第二批故障")
        rows = [[float(b + 1) for b in shake_256(t.encode()).digest(self.dimension)] for t in texts]
        if self.fault == "short":
            return rows[:-1]
        if self.fault == "dimension":
            rows[0].append(1)
        if self.fault == "nan":
            rows[0][0] = float("nan")
        return rows
