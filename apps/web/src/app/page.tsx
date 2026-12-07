"use client";

import { useCallback, useEffect, useState } from "react";

type HealthResponse = {
  status: string;
  service: string;
  env: string;
  timestamp: string;
};

type ReadyResponse = HealthResponse & {
  checks: {
    postgres: string;
    redis: string;
  };
};

const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export default function HomePage() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [ready, setReady] = useState<ReadyResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(true);

  const checkHealth = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [healthRes, readyRes] = await Promise.all([
        fetch(`${API_BASE}/health`, { cache: "no-store" }),
        fetch(`${API_BASE}/health/ready`, { cache: "no-store" }),
      ]);

      if (!healthRes.ok) {
        throw new Error(`HTTP ${healthRes.status}`);
      }

      const healthJson = (await healthRes.json()) as HealthResponse;
      setHealth(healthJson);

      const readyJson = (await readyRes.json()) as ReadyResponse;
      setReady(readyJson);
    } catch (err) {
      setHealth(null);
      setReady(null);
      setError(err instanceof Error ? err.message : "Unknown error");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void checkHealth();
  }, [checkHealth]);

  return (
    <main style={{ maxWidth: 720, margin: "64px auto", padding: "0 24px" }}>
      <h1 style={{ fontSize: 28, marginBottom: 8 }}>ai-fullstack</h1>
      <p style={{ color: "#94a3b8", marginBottom: 24 }}>
        Day 2 联调状态页 · API 地址：<code>{API_BASE}</code>
      </p>

      <section
        style={{
          padding: 20,
          borderRadius: 12,
          backgroundColor: "#1e293b",
          border: "1px solid #334155",
        }}
      >
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            marginBottom: 12,
          }}
        >
          <strong>后端与基础设施就绪状态</strong>
          <button
            type="button"
            onClick={() => void checkHealth()}
            style={{
              padding: "6px 12px",
              borderRadius: 6,
              border: "1px solid #475569",
              backgroundColor: "#0f172a",
              color: "#e2e8f0",
              cursor: "pointer",
            }}
          >
            {loading ? "检查中..." : "重新检测"}
          </button>
        </div>

        {error ? (
          <p style={{ color: "#f87171", margin: 0 }}>
            连接失败：{error}（请确认 FastAPI 已在 {API_BASE} 启动）
          </p>
        ) : health ? (
          <div style={{ display: "grid", gap: 12 }}>
            {ready ? (
              <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
                {(["postgres", "redis"] as const).map((dep) => {
                  const val = ready.checks[dep];
                  const ok = val === "ok";
                  return (
                    <span
                      key={dep}
                      style={{
                        padding: "4px 10px",
                        borderRadius: 999,
                        fontSize: 13,
                        backgroundColor: "#0f172a",
                        border: `1px solid ${ok ? "#22c55e" : "#ef4444"}`,
                        color: ok ? "#4ade80" : "#f87171",
                      }}
                    >
                      {dep}: {val}
                    </span>
                  );
                })}
              </div>
            ) : null}
            <pre
              style={{
                margin: 0,
                padding: 12,
                borderRadius: 8,
                backgroundColor: "#0f172a",
                color: ready?.status === "degraded" ? "#fbbf24" : "#4ade80",
                overflowX: "auto",
              }}
            >
              {JSON.stringify(ready ?? health, null, 2)}
            </pre>
          </div>
        ) : (
          <p style={{ color: "#94a3b8", margin: 0 }}>正在请求后端...</p>
        )}
      </section>
    </main>
  );
}
