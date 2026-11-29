"""测量 SSE 经过 Nginx 的到达时间分布：对照组(缓冲) vs 实验组(关缓冲)。"""
import time

import httpx

BASE = "http://127.0.0.1:18080"


def measure(path: str, label: str):
    t0 = time.perf_counter()
    arrivals = []
    with httpx.stream("GET", BASE + path, timeout=30) as r:
        for chunk in r.iter_bytes():
            if chunk:
                arrivals.append(time.perf_counter() - t0)
    total = arrivals[-1] if arrivals else 0
    # 粗略按 0.2s 分桶，统计"有数据到达"的时间点数量
    buckets = len({round(a / 0.2) for a in arrivals}) if arrivals else 0
    print(f"{label:10} 块数={len(arrivals):3d}  总时长={total:.2f}s  到达时间点≈{buckets}")
    if arrivals:
        print(f"           首块={arrivals[0]:.2f}s 末块={arrivals[-1]:.2f}s 间隔样本={[round(arrivals[i + 1] - arrivals[i], 2) for i in range(min(4, len(arrivals) - 1))]}")


if __name__ == "__main__":
    measure("/buffered/", "缓冲(默认)")
    measure("/stream/", "关缓冲")
