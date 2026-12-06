import crypto from "node:crypto";
import net from "node:net";
import tls from "node:tls";

export interface RateLimitResult {
  allowed: boolean;
  remaining: number;
  retryAfterSec: number;
}

type RespValue = string | number | null | RespValue[];

class RespError extends Error {}

const MAX_RESP_BULK_BYTES = 1024 * 1024;
const MAX_RESP_ARRAY_LEN = 1024;
const SOCKET_IDLE_TIMEOUT_MS = 1500;
const OVERALL_OP_TIMEOUT_MS = 2500;

const SLIDING_WINDOW_LUA = `
local key = KEYS[1]
local cutoff = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local now_ms = tonumber(ARGV[3])
local member = ARGV[4]
local ttl_ms = tonumber(ARGV[5])
redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local count = redis.call('ZCARD', key)
if count >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  local oldest_ms = tonumber(oldest[2]) or now_ms
  return {0, 0, oldest_ms}
end
redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, ttl_ms)
return {1, limit - count - 1, now_ms}
`.trim();

function encodeRespCommand(args: Array<string | number>): Buffer {
  const chunks: Buffer[] = [Buffer.from(`*${args.length}\r\n`, "utf8")];
  for (const arg of args) {
    const payload = Buffer.from(String(arg), "utf8");
    chunks.push(Buffer.from(`$${payload.length}\r\n`, "utf8"));
    chunks.push(payload);
    chunks.push(Buffer.from("\r\n", "utf8"));
  }
  return Buffer.concat(chunks);
}

function parseRespFrame(
  buf: Buffer,
  offset = 0
): { value: RespValue | RespError; nextOffset: number } | null {
  if (offset >= buf.length) return null;
  const crlf = buf.indexOf("\r\n", offset);
  if (crlf === -1) return null;

  const prefix = String.fromCharCode(buf[offset]);
  const line = buf.subarray(offset + 1, crlf).toString("utf8");

  if (prefix === "+") {
    return { value: line, nextOffset: crlf + 2 };
  }

  if (prefix === "-") {
    return { value: new RespError(`Redis error: ${line}`), nextOffset: crlf + 2 };
  }

  if (prefix === ":") {
    const parsedInt = Number.parseInt(line, 10);
    if (!Number.isFinite(parsedInt)) {
      throw new Error("Invalid Redis integer reply");
    }
    return { value: parsedInt, nextOffset: crlf + 2 };
  }

  if (prefix === "$") {
    const bulkLen = Number.parseInt(line, 10);
    if (!Number.isInteger(bulkLen) || bulkLen < -1 || bulkLen > MAX_RESP_BULK_BYTES) {
      throw new Error("Invalid Redis bulk string length");
    }
    if (bulkLen === -1) {
      return { value: null, nextOffset: crlf + 2 };
    }
    const bodyStart = crlf + 2;
    const bodyEnd = bodyStart + bulkLen;
    if (buf.length < bodyEnd + 2) {
      return null;
    }
    if (buf[bodyEnd] !== 13 || buf[bodyEnd + 1] !== 10) {
      throw new Error("Malformed Redis bulk string terminator");
    }
    return {
      value: buf.subarray(bodyStart, bodyEnd).toString("utf8"),
      nextOffset: bodyEnd + 2,
    };
  }

  if (prefix === "*") {
    const count = Number.parseInt(line, 10);
    if (!Number.isInteger(count) || count < -1 || count > MAX_RESP_ARRAY_LEN) {
      throw new Error("Invalid Redis array length");
    }
    if (count === -1) {
      return { value: null, nextOffset: crlf + 2 };
    }
    const items: RespValue[] = [];
    let cursor = crlf + 2;
    for (let i = 0; i < count; i++) {
      const elem = parseRespFrame(buf, cursor);
      if (!elem) return null;
      if (elem.value instanceof RespError) {
        return { value: elem.value, nextOffset: elem.nextOffset };
      }
      items.push(elem.value);
      cursor = elem.nextOffset;
    }
    return { value: items, nextOffset: cursor };
  }

  throw new Error("Unexpected Redis RESP frame prefix");
}

function connectSocket(redisUrl: string): Promise<{
  send: (args: Array<string | number>) => Promise<RespValue>;
  close: () => void;
}> {
  const parsed = new URL(redisUrl);
  if (parsed.protocol !== "redis:" && parsed.protocol !== "rediss:") {
    return Promise.reject(new Error("Unsupported Redis URL protocol"));
  }

  const host = parsed.hostname || "127.0.0.1";
  const port = parsed.port ? Number.parseInt(parsed.port, 10) : 6379;
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    return Promise.reject(new Error("Invalid Redis port"));
  }
  const useTls = parsed.protocol === "rediss:";

  return new Promise((resolve, reject) => {
    const sock: net.Socket = useTls
      ? tls.connect({ host, port, servername: host })
      : net.createConnection({ host, port });

    let buffer: Buffer = Buffer.alloc(0);
    let settled = false;
    let closed = false;
    const pendingQueue: Array<{
      resolve: (val: RespValue) => void;
      reject: (err: Error) => void;
    }> = [];

    const overallTimer = setTimeout(() => {
      failAll(new Error("Redis operation deadline exceeded"));
    }, OVERALL_OP_TIMEOUT_MS);

    const cleanupTimer = () => {
      clearTimeout(overallTimer);
    };

    const failAll = (err: Error) => {
      cleanupTimer();
      if (!settled) {
        settled = true;
        reject(err);
      }
      while (pendingQueue.length > 0) {
        const next = pendingQueue.shift();
        next?.reject(err);
      }
      if (!sock.destroyed) {
        sock.destroy();
      }
    };

    sock.setTimeout(SOCKET_IDLE_TIMEOUT_MS);
    sock.on("timeout", () => failAll(new Error("Redis socket timed out")));
    sock.on("error", (err) => failAll(err));
    sock.on("end", () => {
      if (pendingQueue.length > 0 || !settled) {
        failAll(new Error("Redis connection closed unexpectedly"));
      }
    });
    sock.on("close", () => {
      closed = true;
      cleanupTimer();
      while (pendingQueue.length > 0) {
        const next = pendingQueue.shift();
        next?.reject(new Error("Redis socket closed"));
      }
    });

    const drainFrames = () => {
      while (pendingQueue.length > 0) {
        let frame: { value: RespValue | RespError; nextOffset: number } | null;
        try {
          frame = parseRespFrame(buffer, 0);
        } catch (err) {
          failAll(err instanceof Error ? err : new Error("Invalid RESP frame"));
          return;
        }
        if (!frame) return;

        buffer = Buffer.from(buffer.subarray(frame.nextOffset));
        const waiter = pendingQueue.shift()!;
        if (frame.value instanceof RespError) {
          waiter.reject(frame.value);
        } else {
          waiter.resolve(frame.value);
        }
      }
    };

    sock.on("data", (chunk: Buffer) => {
      buffer = Buffer.concat([buffer, chunk]);
      drainFrames();
    });

    const onReady = () => {
      if (settled) return;
      settled = true;
      resolve({
        send: (args: Array<string | number>) =>
          new Promise((res, rej) => {
            if (closed || sock.destroyed) {
              rej(new Error("Redis socket already closed"));
              return;
            }
            pendingQueue.push({ resolve: res, reject: rej });
            sock.write(encodeRespCommand(args));
          }),
        close: () => {
          closed = true;
          cleanupTimer();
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

/**
 * Atomic per-IP sliding-window rate limiter backed by Redis ZSET + Lua EVAL.
 */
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
  if (!Number.isInteger(maxRequests) || maxRequests < 1) {
    throw new Error("Invalid maxRequests rate-limit configuration");
  }
  if (!Number.isInteger(windowSec) || windowSec < 1) {
    throw new Error("Invalid windowSec rate-limit configuration");
  }
  if (net.isIP(ip) === 0) {
    throw new Error("Invalid client IP for rate limiting");
  }

  const parsed = new URL(redisUrl);
  const username = parsed.username ? decodeURIComponent(parsed.username) : "";
  const password = parsed.password ? decodeURIComponent(parsed.password) : "";
  const dbIndex =
    parsed.pathname && parsed.pathname !== "/"
      ? Number.parseInt(parsed.pathname.slice(1), 10)
      : 0;

  const safeBucket = bucket.replace(/[^A-Za-z0-9_-]/g, "_");
  const nowMs = Date.now();
  const windowMs = windowSec * 1000;
  const cutoffMs = nowMs - windowMs;
  const member = `${nowMs}:${crypto.randomUUID()}`;
  const key = `rl:evalgate:${safeBucket}:${ip}`;

  const client = await connectSocket(redisUrl);
  try {
    if (password) {
      if (username) {
        await client.send(["AUTH", username, password]);
      } else {
        await client.send(["AUTH", password]);
      }
    }
    if (Number.isInteger(dbIndex) && dbIndex > 0) {
      await client.send(["SELECT", dbIndex]);
    }

    const reply = await client.send([
      "EVAL",
      SLIDING_WINDOW_LUA,
      1,
      key,
      cutoffMs,
      maxRequests,
      nowMs,
      member,
      windowMs + 5000,
    ]);

    if (!Array.isArray(reply) || reply.length < 3) {
      throw new Error("Unexpected Redis rate-limit Lua response");
    }

    const allowed = Number(reply[0]) === 1;
    const remaining = Math.max(0, Number(reply[1]) || 0);
    const oldestMs = Number(reply[2]);
    const elapsedMs = Number.isFinite(oldestMs)
      ? Math.max(0, nowMs - oldestMs)
      : 0;
    const retryAfterSec = allowed
      ? windowSec
      : Math.max(1, Math.ceil(Math.max(1000, windowMs - elapsedMs) / 1000));

    return {
      allowed,
      remaining,
      retryAfterSec,
    };
  } finally {
    client.close();
  }
}
