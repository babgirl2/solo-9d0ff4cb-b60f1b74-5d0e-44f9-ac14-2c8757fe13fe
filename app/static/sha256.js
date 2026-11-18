/* 增量式 SHA-256：逐段 update()，不必把整份文件读入内存。
 * 与 crypto.subtle.digest("SHA-256", wholeFile) 的结果逐字节一致。
 * 浏览器中暴露全局 SHA256；Node 中通过 module.exports 导出（供测试）。
 */
(function (root, factory) {
  "use strict";
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.SHA256 = factory();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  var K = new Uint32Array([
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1,
    0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
    0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
    0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
    0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
    0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
    0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
    0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
    0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2
  ]);

  function SHA256() {
    this._h = new Uint32Array(8);
    this._buf = new Uint8Array(64); // 未满一个分组的暂存
    this._bufLen = 0;
    this._total = 0; // 已输入字节数（Number，2^53 内精确）
    this._w = new Uint32Array(64);
    this.reset();
  }

  SHA256.prototype.reset = function () {
    var h = this._h;
    h[0] = 0x6a09e667; h[1] = 0xbb67ae85; h[2] = 0x3c6ef372; h[3] = 0xa54ff53a;
    h[4] = 0x510e527f; h[5] = 0x9b05688c; h[6] = 0x1f83d9ab; h[7] = 0x5be0cd19;
    this._bufLen = 0;
    this._total = 0;
    return this;
  };

  SHA256.prototype._compress = function (block, offset) {
    var w = this._w, h = this._h, i, j;
    for (i = 0; i < 16; i++) {
      j = offset + i * 4;
      w[i] = (block[j] << 24) | (block[j + 1] << 16) |
             (block[j + 2] << 8) | block[j + 3];
    }
    for (i = 16; i < 64; i++) {
      var x = w[i - 15], y = w[i - 2];
      var s0 = ((x >>> 7) | (x << 25)) ^ ((x >>> 18) | (x << 14)) ^ (x >>> 3);
      var s1 = ((y >>> 17) | (y << 15)) ^ ((y >>> 19) | (y << 13)) ^ (y >>> 10);
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) | 0;
    }
    var a = h[0], b = h[1], c = h[2], d = h[3],
        e = h[4], f = h[5], g = h[6], hh = h[7];
    for (i = 0; i < 64; i++) {
      var S1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^
               ((e >>> 25) | (e << 7));
      var ch = (e & f) ^ (~e & g);
      var t1 = (hh + S1 + ch + K[i] + w[i]) | 0;
      var S0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^
               ((a >>> 22) | (a << 10));
      var maj = (a & b) ^ (a & c) ^ (b & c);
      var t2 = (S0 + maj) | 0;
      hh = g; g = f; f = e; e = (d + t1) | 0;
      d = c; c = b; b = a; a = (t1 + t2) | 0;
    }
    h[0] = (h[0] + a) | 0; h[1] = (h[1] + b) | 0;
    h[2] = (h[2] + c) | 0; h[3] = (h[3] + d) | 0;
    h[4] = (h[4] + e) | 0; h[5] = (h[5] + f) | 0;
    h[6] = (h[6] + g) | 0; h[7] = (h[7] + hh) | 0;
  };

  /* data: Uint8Array（可多次调用，长度任意） */
  SHA256.prototype.update = function (data) {
    this._total += data.length;
    var pos = 0;
    if (this._bufLen > 0) {
      var take = Math.min(64 - this._bufLen, data.length);
      this._buf.set(data.subarray(0, take), this._bufLen);
      this._bufLen += take;
      pos = take;
      if (this._bufLen === 64) {
        this._compress(this._buf, 0);
        this._bufLen = 0;
      }
    }
    while (pos + 64 <= data.length) {
      this._compress(data, pos);
      pos += 64;
    }
    if (pos < data.length) {
      this._buf.set(data.subarray(pos), 0);
      this._bufLen = data.length - pos;
    }
    return this;
  };

  /* 结束并返回 64 位小写十六进制摘要；调用后本对象不可再继续 update */
  SHA256.prototype.digestHex = function () {
    var buf = this._buf, n = this._bufLen;
    buf[n++] = 0x80;
    if (n > 56) {
      while (n < 64) buf[n++] = 0;
      this._compress(buf, 0);
      n = 0;
    }
    while (n < 56) buf[n++] = 0;
    // 64 位大端比特长度：total * 8 拆成高/低 32 位
    var lo = (this._total * 8) >>> 0;
    var hi = Math.floor(this._total / 0x20000000) >>> 0;
    buf[56] = hi >>> 24; buf[57] = hi >>> 16; buf[58] = hi >>> 8; buf[59] = hi;
    buf[60] = lo >>> 24; buf[61] = lo >>> 16; buf[62] = lo >>> 8; buf[63] = lo;
    this._compress(buf, 0);
    var out = "", h = this._h;
    for (var i = 0; i < 8; i++) {
      out += (h[i] >>> 0).toString(16).padStart(8, "0");
    }
    return out;
  };

  return SHA256;
});
