"""店铺处理分段计时；只记执行耗时，不参与业务判断。"""
from contextlib import contextmanager
from time import perf_counter


@contextmanager
def measure(timings, phase):
    started = perf_counter()
    try:
        yield
    finally:
        if timings is not None:
            timings[phase] = timings.get(phase, 0) + max(0, round((perf_counter() - started) * 1000))
