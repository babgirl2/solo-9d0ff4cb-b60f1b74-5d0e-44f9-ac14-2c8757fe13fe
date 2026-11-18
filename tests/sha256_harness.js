// Node 测试夹具：校验 app/static/sha256.js 的增量结果与整包 SHA-256 一致。
// 用法: node sha256_harness.js <sha256.js 路径> [文件 模式]
//   无文件参数：跑内置标准向量；有文件：按指定模式分段后与 node:crypto 对比。
//   模式: random（伪随机分段）| slice（4 MiB 分段，同网页）| bytes（逐字节）
"use strict";
const fs = require("fs");
const crypto = require("crypto");

const SHA256 = require(process.argv[2]);

function check(got, want, label) {
  if (got !== want) {
    console.error(`FAIL ${label}: got ${got} want ${want}`);
    process.exit(1);
  }
}

// 标准向量（整包与逐字节两种喂法都要一致）
const vectors = [
  ["", "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"],
  ["abc", "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"],
  [
    "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq",
    "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1",
  ],
  [
    "abcdefghbcdefghicdefghijdefghijkefghijklfghijklmghijklmn" +
      "hijklmnoijklmnopjklmnopqklmnopqrlmnopqrsmnopqrstnopqrstu",
    "cf5b16a778af8380036ce59e7b0492370b249b11e8f07a51afac45037afee9d1",
  ],
];
for (const [msg, want] of vectors) {
  const data = Buffer.from(msg, "utf8");
  check(new SHA256().update(data).digestHex(), want, `vector "${msg.slice(0, 16)}"`);
  const h = new SHA256();
  for (const b of data) h.update(Buffer.from([b]));
  check(h.digestHex(), want, `vector bytewise "${msg.slice(0, 16)}"`);
}

const file = process.argv[3];
if (file) {
  const mode = process.argv[4] || "random";
  const data = fs.readFileSync(file);
  const h = new SHA256();
  let off = 0;
  if (mode === "slice") {
    const SLICE = 4 * 1024 * 1024; // 与网页 hashFile 一致
    while (off < data.length) {
      h.update(data.subarray(off, Math.min(off + SLICE, data.length)));
      off += SLICE;
    }
  } else if (mode === "bytes") {
    while (off < data.length) {
      h.update(data.subarray(off, off + 1));
      off += 1;
    }
  } else {
    // 确定性伪随机分段（1..200000 字节），覆盖跨 64 字节分组的各种切法
    let s = 12345;
    const rnd = () => (s = (s * 1103515245 + 12345) >>> 0) / 0xffffffff;
    while (off < data.length) {
      const n = 1 + Math.floor(rnd() * 200000);
      h.update(data.subarray(off, Math.min(off + n, data.length)));
      off += n;
    }
  }
  const want = crypto.createHash("sha256").update(data).digest("hex");
  const got = h.digestHex();
  check(got, want, `file ${file} mode ${mode}`);
  console.log("ok");
} else {
  console.log("vectors ok");
}
