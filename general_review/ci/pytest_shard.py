"""CI 双分片：在 pytest 收集后按文件拆分，保留各模块原有的执行顺序和夹具作用域。"""

from hashlib import sha256


def pytest_addoption(parser):
    parser.addoption("--ci-shard", required=True, choices=("main-1", "main-2", "terminal-1", "terminal-2"))


def _first_shard(suite, path):
    if suite == "terminal":
        # 此模块反复启动真实 CLI，单文件耗时接近整个终端作业的一半。
        return path == "tests/test_cli_experience_process.py"
    # 不使用进程间不稳定的 hash()，保证两台 runner 和各 xdist worker 的划分一致。
    return sha256(path.encode()).digest()[0] % 2 == 0


def pytest_collection_modifyitems(config, items):
    suite, shard = config.getoption("--ci-shard").split("-")
    selected, deselected = [], []
    for item in items:
        path = item.nodeid.partition("::")[0]
        if _first_shard(suite, path) == (shard == "1"):
            selected.append(item)
        else:
            deselected.append(item)
    items[:] = selected
    config.hook.pytest_deselected(items=deselected)
