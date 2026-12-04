"use client";

export function BackendUnavailableCard({
  title = "Unable to load live EvalGate data",
  message,
}: {
  title?: string;
  message: string;
}) {
  return (
    <div className="wrap">
      <div className="card max-w-[600px] mx-auto mt-10 p-8 space-y-4">
        <span className="pill FAIL">BACKEND UNAVAILABLE</span>
        <h2 className="text-[24px] leading-[1.2]">{title}</h2>
        <p className="m leading-[1.5]">{message}</p>
        <div className="pt-2">
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="cta"
          >
            Retry connection
          </button>
        </div>
      </div>
    </div>
  );
}
