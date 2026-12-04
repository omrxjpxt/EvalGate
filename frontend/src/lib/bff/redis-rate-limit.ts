import net from "node:net";
import tls from "node:tls";

export interface RateLimitResult {
  allowed: boolean;
  remaining: number;
  retryAfterSec: number;
}

function encodeRespCommand(args: Array<string | number>): Buffer {
  const parts: string[] = [`*${args.length}\r\n`];
  for (const arg of args) {
    const str = String(arg);
    parts.push(`$${Buffer.byteLength(str)}\r\n${str}\r\n`);
  }
  return Buffer.from(parts.join(""), "utf8");
}

function connectSocket(redisUrl: string): Promise<{
  send: (args: Array<string | number>) => Promise<string | number>;
  close: () => void;
}> {
  const parsed = new URL(redisUrl);
  const host = parsed.hostname || "127.0.0.1";
  const port = Number(parsed.port || 6379);
  const useTls = parsed.protocol === "rediss:";

  return new Promise((resolve, reject) => {
    const sock: net.Socket = useTls
      ? tls.connect({ host, port, servername: host })
      : net.createConnection({ host, port });

    let buffer = Buffer.alloc(0);
    let settled = false;
    let pendingResolve: ((val: string | number) => void) | null = null;
    let pendingReject: ((err: Error) => void) | null = null;

    const failAll = (err: Error) => {
      if (!settled) {
        settled = true;
        reject(err);
      }
      if (pendingReject) {
        const rej = pendingReject;
        pendingResolve = null;
        pendingReject = null;
        rej(err);
      }
      sock.destroy();
    };

    sock.setTimeout(1500);
    sock.on("timeout", () => failAll(new Error("Redis socket timed out")));
    sock.on("error", (err) => failAll(err));

    const tryConsumeReply = () => {
      if (!pendingResolve) return;
      const str = buffer.toString("utf8");
      const crlf = str.indexOf("\r\n");
      if (crlf === -1) return;

      const prefix = str[0];
      const line = str.slice(1, crlf);
      let val: string | number;
      let consumedBytes = Buffer.byteLength(str.slice(0, crlf + 2), "utf8");

      if (prefix === "+") {
        val = line;
      } else if (prefix === ":") {
        val = Number.parseInt(line, 10);
      } else if (prefix === "-") {
        buffer = buffer.subarray(consumedBytes);
        const rej = pendingReject!;
        pendingResolve = null;
        pendingReject = null;
        rej(new Error(`Redis error: ${line}`));
        return;
      } else if (prefix === "$") {
        const bulkLen = Number.parseInt(line, 10);
        if (bulkLen === -1) {
          val = "";
        } else {
          const headerBytes = consumedBytes;
          const totalNeeded = headerBytes + bulkLen + 2;
          if (buffer.length < totalNeeded) return;
          val = buffer.subarray(headerBytes, headerBytes + bulkLen).toString("utf8");
          consumedBytes = totalNeeded;
        }
      } else {
        failAll(new Error(`Unexpected Redis RESP frame: ${str.slice(0, 16)}`));
        return;
      }

      buffer = buffer.subarray(consumedBytes);
      const res = pendingResolve;
      pendingResolve = null;
      pendingReject = null;
      res(val);
    };

    sock.on("data", (chunk: Buffer) => {
      buffer = Buffer.concat([buffer, chunk]);
      tryConsumeReply();
    });

    const onReady = () => {
      if (settled) return;
      settled = true;
      resolve({
        send: (args: Array<string | number>) =>
          new Promise((res, rej) => {
            pendingResolve = res;
            pendingReject = rej;
            sock.write(encodeRespCommand(args));
          }),
        close: () => {
          if (!sock.destroyed) {
            sock.end();
            sock.destroy();
          }
        },
      });
    };

    if (useTls) {
      sock.once("secureConnect", onReady);
    } else {
      sock.once("connect", onReady);
    }
  });
}

/** Fixed-slot per-IP rate limiter backed by Redis INCR + EXPIRE. */
export async function checkRateLimit({
  redisUrl,
  ip,
  bucket,
  maxRequests,
  windowSec,
}: {
  redisUrl: string;
  ip: string;
  bucket: string;
  maxRequests: number;
  windowSec: number;
}): Promise<RateLimitResult> {
  const parsed = new URL(redisUrl);
  const username = parsed.username ? decodeURIComponent(parsed.username) : "";
  const password = parsed.password ? decodeURIComponent(parsed.password) : "";
  const dbIndex =
    parsed.pathname && parsed.pathname !== "/"
      ? Number.parseInt(parsed.pathname.slice(1), 10)
      : 0;

  const nowSec = Math.floor(Date.now() / 1000);
  const slot = Math.floor(nowSec / windowSec);
  const retryAfterSec = Math.max(1, windowSec - (nowSec % windowSec));
  const key = `rl:evalgate:${bucket}:${ip}:${slot}`;

  const client = await connectSocket(redisUrl);
  try {
    if (password) {
      if (username) {
        await client.send(["AUTH", username, password]);
      } else {
        await client.send(["AUTH", password]);
      }
    }
    if (Number.isFinite(dbIndex) && dbIndex > 0) {
      await client.send(["SELECT", dbIndex]);
    }

    const rawCount = await client.send(["INCR", key]);
    const count = typeof rawCount === "number" ? rawCount : Number(rawCount);
    if (count === 1) {
      await client.send(["EXPIRE", key, windowSec + 5]);
    } else {
      const ttl = await client.send(["TTL", key]);
      if (typeof ttl === "number" && ttl < 0) {
        await client.send(["EXPIRE", key, windowSec + 5]);
      }
    }

    return {
      allowed: count <= maxRequests,
      remaining: Math.max(0, maxRequests - count),
      retryAfterSec,
    };
  } finally {
    client.close();
  }
}
