"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";

export function LoginForm({
  configured,
  required,
}: {
  configured: boolean;
  required: boolean;
}) {
  const router = useRouter();
  const [passphrase, setPassphrase] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!passphrase || submitting || !configured) return;

    setSubmitting(true);
    setError(null);
    try {
      const res = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ passphrase }),
      });
      const data = (await res.json().catch(() => null)) as {
        error?: { message?: string };
      } | null;

      if (!res.ok) {
        setError(data?.error?.message ?? "Unable to sign in.");
        setSubmitting(false);
        return;
      }

      setPassphrase("");
      router.replace("/");
      router.refresh();
    } catch {
      setError("Network error while signing in.");
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-[82vh] flex items-center justify-center px-4 py-12">
      <form
        onSubmit={handleSubmit}
        className="card w-full max-w-[420px] p-8 space-y-5"
        aria-labelledby="login-heading"
      >
        <div className="space-y-1.5">
          <div className="logo text-[16px]">EvalGate</div>
          <h1
            id="login-heading"
            className="text-[28px] leading-[1.12] tracking-[-0.03em] font-extrabold text-[var(--ink)] pt-1"
          >
            Operator sign in
          </h1>
          <p className="text-[13.5px] text-[var(--mut)] leading-[1.45]">
            {required
              ? "Enter your workspace passphrase to access evaluation runs and policies."
              : "Local dev mode does not require sign in, or enter your passphrase to start a session."}
          </p>
        </div>

        {!configured ? (
          <div className="px-4 py-3 rounded-[12px] bg-[var(--wnb)] text-[13px] font-medium text-[var(--wn)]">
            <code>EVALGATE_DASHBOARD_SECRET</code> is not configured on the
            server.
          </div>
        ) : null}

        {error ? (
          <div
            role="alert"
            className="px-4 py-2.5 rounded-[12px] bg-[var(--badb)] text-[13px] font-medium text-[var(--bad)]"
          >
            {error}
          </div>
        ) : null}

        <div className="space-y-1.5">
          <label
            htmlFor="operator-passphrase"
            className="block text-[13px] font-semibold text-[var(--ink)]"
          >
            Passphrase
          </label>
          <input
            id="operator-passphrase"
            type="password"
            autoComplete="current-password"
            required
            disabled={!configured || submitting}
            value={passphrase}
            onChange={(e) => setPassphrase(e.target.value)}
            placeholder="Enter operator passphrase"
            className="w-full h-11 px-4 rounded-[12px] border border-[var(--ln)] bg-[var(--cd)] text-[14px] text-[var(--ink)] placeholder:text-[var(--mut)] transition-colors disabled:opacity-50"
          />
        </div>

        <button
          type="submit"
          disabled={!configured || !passphrase || submitting}
          className="cta w-full py-3"
        >
          {submitting ? "Signing in…" : "Continue"}
        </button>
      </form>
    </div>
  );
}
