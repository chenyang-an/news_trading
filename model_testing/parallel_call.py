from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed

from tqdm import tqdm


def run_parallel(func, tasks, max_workers: int = 4, use_threads: bool = True, desc: str = "Processing"):
    executor_cls = ThreadPoolExecutor if use_threads else ProcessPoolExecutor
    results = []
    with executor_cls(max_workers=max_workers) as executor:
        future_to_index = {
            executor.submit(func, *(task if isinstance(task, (tuple, list)) else [task])): idx
            for idx, task in enumerate(tasks)
        }
        for future in tqdm(as_completed(future_to_index), total=len(tasks), desc=desc):
            try:
                results.append(future.result())
            except Exception:
                results.append(None)
    return results
