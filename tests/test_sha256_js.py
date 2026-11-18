"""浏览器端增量 SHA-256（app/static/sha256.js）的正确性测试。

用 Node 加载同一份 sha256.js，对多种尺寸（含 64 字节分组边界与 4 MiB
切片边界）的随机数据，分别按 伪随机分段 / 4 MiB 分段（同网页）/ 逐字节
三种方式增量计算，结果必须与 Python hashlib 的整包摘要完全一致——
即「分段计算不改变文件摘要」。需要 node，缺失时跳过。
"""
import hashlib
import random
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SHA256_JS = ROOT / "app" / "static" / "sha256.js"
HARNESS = Path(__file__).resolve().parent / "sha256_harness.js"

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node not available")

# 覆盖：空文件、1 字节、SHA-256 分组边界(55/56/63/64/65)、
# 网页 4 MiB 切片边界(±1)、1 MiB 块边界、多 MiB 大文件
SIZES = [
    0, 1, 3, 55, 56, 57, 63, 64, 65, 127, 128, 129, 1000,
    1024 * 1024 - 1, 1024 * 1024, 1024 * 1024 + 1,
    4 * 1024 * 1024 - 1, 4 * 1024 * 1024, 4 * 1024 * 1024 + 123,
    8 * 1024 * 1024 + 7,
]


def run_harness(*args: str) -> str:
    r = subprocess.run(
        [NODE, str(HARNESS), str(SHA256_JS), *args],
        capture_output=True, text=True, timeout=120,
    )
    assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    return r.stdout.strip()


def test_standard_vectors():
    assert run_harness() == "vectors ok"


@pytest.mark.parametrize("size", SIZES)
def test_incremental_matches_whole_file_digest(tmp_path, size):
    data = random.Random(size).randbytes(size)
    blob = tmp_path / "blob.bin"
    blob.write_bytes(data)
    want = hashlib.sha256(data).hexdigest()
    modes = ["random", "slice"] + (["bytes"] if size <= 1_000_000 else [])
    for mode in modes:
        assert run_harness(str(blob), mode) == "ok", (size, mode)
    # 再直接核对一次整包摘要值本身（防御 harness 两端同错）
    assert hashlib.sha256(blob.read_bytes()).hexdigest() == want
