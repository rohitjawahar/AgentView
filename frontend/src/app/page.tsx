export default function HomePage() {
  const apiUrl = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

  return (
    <main className="mx-auto flex min-h-screen max-w-5xl flex-col justify-center px-6 py-16">
      <div className="mb-8 inline-flex w-fit items-center gap-2 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 text-xs font-medium text-emerald-300">
        <span className="h-2 w-2 rounded-full bg-emerald-400" />
        AgentView Scaffold Ready
      </div>

      <h1 className="text-4xl font-semibold tracking-tight text-white sm:text-5xl">
        See your website the way AI agents do.
      </h1>

      <p className="mt-4 max-w-2xl text-base leading-relaxed text-slate-300">
        Audit desktop and mobile pages for vision-agent blockers (modals,
        low-contrast CTAs, unreadable text) and generate ready-to-ship{" "}
        <code className="rounded bg-slate-800 px-1.5 py-0.5 text-sm text-sky-300">
          /llms.txt
        </code>
        , Markdown mirrors, and{" "}
        <code className="rounded bg-slate-800 px-1.5 py-0.5 text-sm text-sky-300">
          Product
        </code>{" "}
        JSON-LD artifacts.
      </p>

      <div className="mt-10 grid gap-4 sm:grid-cols-3">
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5">
          <p className="text-xs font-medium uppercase tracking-wider text-slate-400">
            Visual Legibility
          </p>
          <p className="mt-2 text-sm text-slate-300">
            Detects P0/P1/P2 visual blockers with bounding-box overlays via
            Playwright, OpenCV, and EasyOCR.
          </p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5">
          <p className="text-xs font-medium uppercase tracking-wider text-slate-400">
            Product Fact Extraction
          </p>
          <p className="mt-2 text-sm text-slate-300">
            Scores structured metadata completeness and highlights missing
            attributes for LLM retrieval pipelines.
          </p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5">
          <p className="text-xs font-medium uppercase tracking-wider text-slate-400">
            Backend API
          </p>
          <p className="mt-2 text-sm text-slate-300">
            Configured endpoint:{" "}
            <code className="break-all text-xs text-sky-300">
              {apiUrl}/api/health
            </code>
          </p>
        </div>
      </div>
    </main>
  );
}
