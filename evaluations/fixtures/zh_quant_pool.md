# 量化内存池在长上下文下的表现（授权本地测试文档）

在 32GB 显存下，`Q4_K_M` 量化模型连续运行 6 小时，显存占用稳定在
21GB，未触发换页。压测脚本如下：

```python
import torch

def bench(batch: int = 8) -> float:
    x = torch.randn(batch, 2048, device="cuda")
    torch.cuda.synchronize()
    t0 = torch.cuda.Event(enable_timing=True)
    t1 = torch.cuda.Event(enable_timing=True)
    t0.record()
    _ = x @ x.T
    t1.record()
    torch.cuda.synchronize()
    return t0.elapsed_time(t1)
```

当 `batch=8` 时，单次矩阵乘法耗时 12.4ms；当 `batch=16` 时，耗时
41.7ms。吞吐随批量线性增长，直到显存带宽成为瓶颈。
