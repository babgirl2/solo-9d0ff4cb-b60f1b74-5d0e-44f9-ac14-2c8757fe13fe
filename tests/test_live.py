"""Live multi-process tests: two uvicorn processes share one data dir.

Covers: concurrent chunk uploads (incl. duplicate and conflicting content),
concurrent finalize from both processes, kill/restart mid-upload, and that
published packages remain downloadable after restarts.

Also covers oversize-upload rejection at the HTTP level with raw sockets:
the server must reject as soon as the 1 MiB limit is crossed, without
reading the whole request body.

Run:  .venv/bin/python -m pytest tests/test_live.py -v
"""
import hashlib
import os
import random
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
CHUNK = 1024 * 1024


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Server:
    def __init__(self, data_dir: Path, log_dir: Path):
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        env = dict(os.environ, DATA_DIR=str(data_dir), PYTHONPATH=str(ROOT))
        self.log = open(log_dir / f"server-{self.port}.log", "wb")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app",
             "--host", "127.0.0.1", "--port", str(self.port)],
            env=env, cwd=str(ROOT), stdout=self.log, stderr=subprocess.STDOUT,
        )

    def wait_ready(self, timeout=30.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"server on {self.port} exited early")
            try:
                if httpx.get(self.base + "/api/health", timeout=1).status_code == 200:
                    return
            except Exception:
                pass
            time.sleep(0.2)
        raise TimeoutError(f"server on {self.port} not ready")

    def kill(self):
        self.proc.kill()
        self.proc.wait()
        self.log.close()

    def stop(self):
        self.proc.terminate()
        self.proc.wait(timeout=10)
        self.log.close()


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def create_task(client: httpx.Client, base: str, data: bytes) -> str:
    r = client.post(f"{base}/api/tasks", json={
        "filename": "diag.tar.gz", "size": len(data), "sha256": sha256(data)})
    assert r.status_code == 201, r.text
    return r.json()["task_id"]


def put_chunk(client: httpx.Client, base: str, tid: str, i: int, payload: bytes):
    return client.put(f"{base}/api/tasks/{tid}/chunks/{i}", content=payload)


def test_two_processes_concurrent_upload_and_finalize(tmp_path):
    data_dir = tmp_path / "data"
    s1, s2 = Server(data_dir, tmp_path), Server(data_dir, tmp_path)
    try:
        s1.wait_ready()
        s2.wait_ready()
        data = random.Random(7).randbytes(5 * CHUNK + 999)  # 6 chunks
        chunks = [data[i:i + CHUNK] for i in range(0, len(data), CHUNK)]

        with httpx.Client(timeout=30) as client:
            tid = create_task(client, s1.base, data)

            # 两个进程并发上传：正常分块 + 同内容重复分块
            jobs = []
            for i, c in enumerate(chunks):
                jobs.append((s1.base if i % 2 == 0 else s2.base, i, c))
            # 同内容重传（打到另一个进程）
            for i in range(3):
                jobs.append((s2.base if i % 2 == 0 else s1.base, i, chunks[i]))

            def send(job):
                base, i, payload = job
                return put_chunk(client, base, tid, i, payload)

            with ThreadPoolExecutor(max_workers=9) as ex:
                results = list(ex.map(send, jobs))
            assert all(r.status_code == 200 for r in results), \
                [r.text for r in results]

            st = client.get(f"{s2.base}/api/tasks/{tid}").json()
            assert st["received_count"] == 6 and st["missing_chunks"] == []

            # 异内容重传：拒绝且保留原块
            evil = bytearray(chunks[0])
            evil[0] ^= 0xFF
            r = put_chunk(client, s2.base, tid, 0, bytes(evil))
            assert r.status_code == 409

            # 两个进程并发提交同一任务
            with ThreadPoolExecutor(max_workers=2) as ex:
                futs = [ex.submit(client.post, f"{b}/api/tasks/{tid}/finalize")
                        for b in (s1.base, s2.base)]
                finals = [f.result() for f in futs]
            assert all(r.status_code == 200 for r in finals), \
                [r.text for r in finals]
            assert all(r.json()["state"] == "published" for r in finals)

            # 两个进程下载到的成品一致且正确；磁盘上只有一份成品
            for base in (s1.base, s2.base):
                dl = client.get(f"{base}/api/tasks/{tid}/download")
                assert dl.status_code == 200 and dl.content == data
            published = list((data_dir / "published").iterdir())
            assert len(published) == 1
            assert published[0].read_bytes() == data
    finally:
        s1.stop()
        s2.stop()


def test_kill_restart_mid_upload_and_published_survives(tmp_path):
    data_dir = tmp_path / "data"
    data = random.Random(11).randbytes(3 * CHUNK + 1)  # 4 chunks
    chunks = [data[i:i + CHUNK] for i in range(0, len(data), CHUNK)]

    s1 = Server(data_dir, tmp_path)
    s1.wait_ready()
    with httpx.Client(timeout=30) as client:
        tid = create_task(client, s1.base, data)
        assert put_chunk(client, s1.base, tid, 0, chunks[0]).status_code == 200
        assert put_chunk(client, s1.base, tid, 1, chunks[1]).status_code == 200
    s1.kill()  # 模拟进程崩溃（kill -9）

    s2 = Server(data_dir, tmp_path)
    try:
        s2.wait_ready()
        with httpx.Client(timeout=30) as client:
            st = client.get(f"{s2.base}/api/tasks/{tid}").json()
            assert st["received_chunks"] == [0, 1]  # 已收分块保留
            assert put_chunk(client, s2.base, tid, 2, chunks[2]).status_code == 200
            assert put_chunk(client, s2.base, tid, 3, chunks[3]).status_code == 200
            r = client.post(f"{s2.base}/api/tasks/{tid}/finalize")
            assert r.status_code == 200 and r.json()["state"] == "published"
    finally:
        s2.kill()  # 发布后再崩溃

    s3 = Server(data_dir, tmp_path)
    try:
        s3.wait_ready()
        with httpx.Client(timeout=30) as client:
            dl = client.get(f"{s3.base}/api/tasks/{tid}/download")
            assert dl.status_code == 200 and dl.content == data  # 已发布仍可下载
    finally:
        s3.stop()


def test_concurrent_duplicate_same_chunk_across_processes(tmp_path):
    """Same chunk, same content, raced from two processes: all 200, one record."""
    data_dir = tmp_path / "data"
    s1, s2 = Server(data_dir, tmp_path), Server(data_dir, tmp_path)
    try:
        s1.wait_ready()
        s2.wait_ready()
        data = random.Random(3).randbytes(CHUNK)
        with httpx.Client(timeout=30) as client:
            tid = create_task(client, s1.base, data)
            with ThreadPoolExecutor(max_workers=2) as ex:
                r1 = ex.submit(put_chunk, client, s1.base, tid, 0, data)
                r2 = ex.submit(put_chunk, client, s2.base, tid, 0, data)
                results = [r1.result(), r2.result()]
            assert all(r.status_code == 200 for r in results)
            st = client.get(f"{s1.base}/api/tasks/{tid}").json()
            assert st["received_chunks"] == [0]
            assert client.post(f"{s2.base}/api/tasks/{tid}/finalize").json()[
                "state"] == "published"
            assert client.get(f"{s1.base}/api/tasks/{tid}/download").content == data
    finally:
        s1.stop()
        s2.stop()


def _recv_response_head(sock: socket.socket, timeout: float = 10.0) -> bytes:
    """Read until end of HTTP response headers."""
    sock.settimeout(timeout)
    data = b""
    while b"\r\n\r\n" not in data:
        part = sock.recv(4096)
        assert part, "server closed connection without responding"
        data += part
    return data


def test_chunked_oversize_rejected_as_soon_as_limit_crossed(tmp_path):
    """无 Content-Length 的 chunked 超限上传：越界即拒。

    客户端逐段发送且故意不发送结束块、不关闭连接；服务端必须在收满
    1 MiB 后的下一段就返回 400，而不是读完整个请求。
    """
    data_dir = tmp_path / "data"
    s1 = Server(data_dir, tmp_path)
    try:
        s1.wait_ready()
        data = random.Random(5).randbytes(CHUNK)
        with httpx.Client(timeout=30) as client:
            tid = create_task(client, s1.base, data)

        sock = socket.create_connection(("127.0.0.1", s1.port), timeout=10)
        try:
            head = (
                f"PUT /api/tasks/{tid}/chunks/0 HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{s1.port}\r\n"
                "Content-Type: application/octet-stream\r\n"
                "Transfer-Encoding: chunked\r\n"
                "\r\n"
            )
            sock.sendall(head.encode())
            piece = b"z" * (256 * 1024)  # 每段 256 KiB
            frame = f"{len(piece):x}\r\n".encode() + piece + b"\r\n"
            sent = 0
            resp = b""
            for _ in range(32):  # 最多 8 MiB；正常应在 ~1.25 MiB 时被拒
                sock.sendall(frame)
                sent += len(piece)
                sock.settimeout(2.0)
                try:
                    part = sock.recv(4096)
                except socket.timeout:
                    continue  # 尚无响应，继续发送
                if part:
                    resp = part
                    break
                pytest.fail("server closed connection without responding")
            assert resp, "server never responded to an oversize chunked body"
            while b"\r\n\r\n" not in resp:
                resp += sock.recv(4096)
            assert resp.startswith(b"HTTP/1.1 400"), resp[:200]
            # 关键断言：请求体远未发完（更未发结束块）就被拒绝
            assert sent <= 2 * CHUNK, f"server read {sent} bytes before rejecting"
        finally:
            sock.close()

        with httpx.Client(timeout=30) as client:
            st = client.get(f"{s1.base}/api/tasks/{tid}").json()
            assert st["received_chunks"] == []  # 未登记分块
            # 正常上传不受影响
            assert put_chunk(client, s1.base, tid, 0, data).status_code == 200
        assert list((data_dir / "tmp").iterdir()) == []  # 无临时文件残留
    finally:
        s1.stop()


def test_oversize_content_length_rejected_without_reading_body(tmp_path):
    """Content-Length 已超限：一个字节都不发，服务端立即 400。"""
    data_dir = tmp_path / "data"
    s1 = Server(data_dir, tmp_path)
    try:
        s1.wait_ready()
        data = random.Random(6).randbytes(CHUNK)
        with httpx.Client(timeout=30) as client:
            tid = create_task(client, s1.base, data)

        sock = socket.create_connection(("127.0.0.1", s1.port), timeout=10)
        try:
            head = (
                f"PUT /api/tasks/{tid}/chunks/0 HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{s1.port}\r\n"
                "Content-Type: application/octet-stream\r\n"
                f"Content-Length: {CHUNK + 1}\r\n"  # 超 1 MiB，但不发任何正文
                "\r\n"
            )
            sock.sendall(head.encode())
            resp = _recv_response_head(sock, timeout=10.0)
            assert resp.startswith(b"HTTP/1.1 400"), resp[:200]
        finally:
            sock.close()

        with httpx.Client(timeout=30) as client:
            st = client.get(f"{s1.base}/api/tasks/{tid}").json()
            assert st["received_chunks"] == []
            assert put_chunk(client, s1.base, tid, 0, data).status_code == 200
        assert list((data_dir / "tmp").iterdir()) == []
    finally:
        s1.stop()
