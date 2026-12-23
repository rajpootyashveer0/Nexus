export interface RateLimitResult {
  allowed: boolean;
  limit: number;
  remaining: number;
  resetSeconds: number;
}

export interface RateLimiter {
  check(key: string, limit: number): Promise<RateLimitResult>;
}

export interface RedisLike {
  incr(key: string): Promise<number>;
  expire(key: string, seconds: number): Promise<number>;
  ttl(key: string): Promise<number>;
}

export class RedisRateLimiter implements RateLimiter {
  constructor(private readonly redis: RedisLike) {}

  async check(key: string, limit: number): Promise<RateLimitResult> {
    const windowKey = `rl:${key}`;
    const count = await this.redis.incr(windowKey);
    if (count === 1) {
      await this.redis.expire(windowKey, 60);
    }
    const ttl = await this.redis.ttl(windowKey);
    const resetSeconds = ttl > 0 ? ttl : 60;
    return {
      allowed: count <= limit,
      limit,
      remaining: Math.max(0, limit - count),
      resetSeconds,
    };
  }
}

export class InMemoryRateLimiter implements RateLimiter {
  private readonly buckets = new Map<string, { count: number; expiresAt: number }>();

  async check(key: string, limit: number): Promise<RateLimitResult> {
    const now = Date.now();
    const existing = this.buckets.get(key);
    if (!existing || existing.expiresAt <= now) {
      this.buckets.set(key, { count: 1, expiresAt: now + 60_000 });
      return {
        allowed: 1 <= limit,
        limit,
        remaining: Math.max(0, limit - 1),
        resetSeconds: 60,
      };
    }
    existing.count += 1;
    const resetSeconds = Math.max(1, Math.ceil((existing.expiresAt - now) / 1000));
    return {
      allowed: existing.count <= limit,
      limit,
      remaining: Math.max(0, limit - existing.count),
      resetSeconds,
    };
  }
}

