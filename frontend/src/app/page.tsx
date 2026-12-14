"use client";

import { useEffect, useRef, useState } from "react";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { CodeBlock } from "@astryxdesign/core/CodeBlock";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack, StackItem, VStack } from "@astryxdesign/core/Stack";
import {
  Table,
  pixel,
  proportional,
  type TableColumn,
} from "@astryxdesign/core/Table";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { FlickeringGrid } from "@/components/ui/flickering-grid";
import { NumberTicker } from "@/components/ui/number-ticker";
import { Ripple } from "@/components/ui/ripple";
import { TypingAnimation } from "@/components/ui/typing-animation";
import type {
  AuditResponse,
  IssueSeverity,
  Viewport,
  VisualIssue,
} from "@/types/audit";

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

const EXAMPLE_URLS = [
  "https://stripe.com/en-ca",
  "https://linear.app",
  "https://vercel.com",
];

type AuditTab = "vision" | "artifacts";
type SeverityFilter = "ALL" | IssueSeverity;
type IndexedIssue = VisualIssue & { id: string };

type StreamProgressEvent = {
  stage?: string;
  percent?: number;
  message?: string;
  scroll_y?: number;
  frame_base64?: string;
};

type SegmentedOption<T extends string> = {
  value: T;
  label: string;
  dotClass?: string;
};

const SEVERITY_BADGE: Record<IssueSeverity, "error" | "warning" | "info"> = {
  P0: "error",
  P1: "warning",
  P2: "info",
};

const CATEGORY_LABELS: Record<string, string> = {
  low_contrast: "Low Contrast",
  tiny_click_target: "Small Click Target",
  visual_occlusion: "Blocked by Overlay",
  unlabeled_icon_button: "Unlabeled Button",
  agent_blocked: "Bot / WAF Block",
};

const RECOMMENDED_FIXES: Record<string, string> = {
  low_contrast:
    "Darken text or add a solid/scrim background to reach at least 4.5:1 WCAG contrast.",
  tiny_click_target:
    "Increase button/link padding so the clickable area is at least 32×32px.",
  visual_occlusion:
    "Move or auto-dismiss the sticky banner/modal so it doesn't overlap interactive controls.",
  unlabeled_icon_button:
    "Add a clear aria-label or visible text so AI agents know what this control does.",
  agent_blocked:
    "Allowlist verified AI crawlers or serve a clean /llms.txt and Markdown mirror.",
};

const GAUGE_RADIUS = 26;
const GAUGE_CIRCUMFERENCE = 2 * Math.PI * GAUGE_RADIUS;

function formatIssueDescription(description: string): string {
  return description
    .replace(/'<a>'/g, "'unnamed link'")
    .replace(/'([^']+)'/g, (_, quoted: string) => {
      const deduped = quoted.trim().replace(/\b(.+?)(?:\s+\1)+\b/gi, "$1");
      const truncated =
        deduped.length > 60 ? `${deduped.slice(0, 60).trimEnd()}...` : deduped;
      return `'${truncated}'`;
    });
}

function scoreMeta(score: number | null): {
  variant: "neutral" | "success" | "warning" | "error";
  label: string;
  stroke: string;
  topAccentClass: string;
} {
  if (score === null) {
    return {
      variant: "neutral",
      label: "Pending",
      stroke: "#475569",
      topAccentClass: "from-transparent via-slate-500/40 to-transparent",
    };
  }
  if (score >= 80) {
    return {
      variant: "success",
      label: "Agent-Ready",
      stroke: "#34d399",
      topAccentClass: "from-transparent via-emerald-400/90 to-transparent",
    };
  }
  if (score >= 50) {
    return {
      variant: "warning",
      label: "Needs Attention",
      stroke: "#fbbf24",
      topAccentClass: "from-transparent via-amber-400/90 to-transparent",
    };
  }
  return {
    variant: "error",
    label: "Critical Blockers",
    stroke: "#fb7185",
    topAccentClass: "from-transparent via-rose-400/90 to-transparent",
  };
}

function downloadFile(filename: string, content: string, mimeType: string) {
  const url = URL.createObjectURL(new Blob([content], { type: mimeType }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

function DarkSegmentedControl<T extends string>({
  ariaLabel,
  value,
  options,
  onChange,
  disabled = false,
}: {
  ariaLabel: string;
  value: T;
  options: SegmentedOption<T>[];
  onChange: (next: T) => void;
  disabled?: boolean;
}) {
  return (
    <HStack
      as="div"
      role="radiogroup"
      aria-label={ariaLabel}
      gap={1}
      className="inline-flex items-center rounded-lg border border-white/10 bg-zinc-900/90 p-1"
    >
      {options.map((opt) => {
        const isActive = opt.value === value;
        return (
          <button
            key={opt.value}
            type="button"
            role="radio"
            aria-checked={isActive}
            disabled={disabled}
            onClick={() => onChange(opt.value)}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-all disabled:pointer-events-none disabled:opacity-50 ${
              isActive
                ? "bg-slate-800 text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.14)]"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            {opt.dotClass && (
              <span
                aria-hidden="true"
                className={`h-1.5 w-1.5 rounded-full ${opt.dotClass}`}
              />
            )}
            {opt.label}
          </button>
        );
      })}
    </HStack>
  );
}

function ScoreGaugeRing({
  score,
  stroke,
  label,
}: {
  score: number | null;
  stroke: string;
  label: string;
}) {
  const pct = score === null ? 0 : Math.max(0, Math.min(100, score));
  const offset = GAUGE_CIRCUMFERENCE * (1 - pct / 100);

  return (
    <svg
      width={64}
      height={64}
      viewBox="0 0 64 64"
      role="img"
      aria-label={`${label}: ${score === null ? "Pending" : `${score} out of 100`}`}
      className="shrink-0"
    >
      <circle
        cx={32}
        cy={32}
        r={GAUGE_RADIUS}
        fill="none"
        stroke="rgba(255, 255, 255, 0.08)"
        strokeWidth={5}
      />
      <circle
        cx={32}
        cy={32}
        r={GAUGE_RADIUS}
        fill="none"
        stroke={stroke}
        strokeWidth={5}
        strokeLinecap="round"
        strokeDasharray={GAUGE_CIRCUMFERENCE}
        strokeDashoffset={offset}
        transform="rotate(-90 32 32)"
        className="transition-[stroke-dashoffset,stroke] duration-700 ease-out"
      />
      <text
        x="32"
        y="36"
        textAnchor="middle"
        className="fill-slate-100 text-xs font-semibold tabular-nums"
      >
        {score === null ? "—" : `${score}%`}
      </text>
    </svg>
  );
}

function AgentViewWordmark() {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      width={180}
      height={44}
      viewBox="6 6 196 44"
      fill="none"
      aria-hidden="true"
      className="shrink-0"
    >
      <path
        d="M28 8L46 48H38.5L34.5 38.5H21.5L17.5 48H10L28 8ZM23.8 32.5H32.2L28 21.5L23.8 32.5Z"
        fill="#F8FAFC"
      />
      <rect
        x="13"
        y="20"
        width="13.5"
        height="9"
        rx="2.5"
        fill="#0B151E"
        stroke="#38BDF8"
        strokeWidth="2"
      />
      <rect
        x="29.5"
        y="20"
        width="13.5"
        height="9"
        rx="2.5"
        fill="#0B151E"
        stroke="#38BDF8"
        strokeWidth="2"
      />
      <line x1="26.5" y1="24" x2="29.5" y2="24" stroke="#38BDF8" strokeWidth="2" />
      <line
        x1="16"
        y1="22.5"
        x2="21"
        y2="22.5"
        stroke="#BAE6FD"
        strokeWidth="1.2"
        strokeLinecap="round"
      />
      <line
        x1="32.5"
        y1="22.5"
        x2="37.5"
        y2="22.5"
        stroke="#BAE6FD"
        strokeWidth="1.2"
        strokeLinecap="round"
      />
      <text
        x="52"
        y="42"
        fill="#E2E8F0"
        fontFamily="system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
        fontSize="27"
        fontWeight="700"
        letterSpacing="-0.8"
      >
        gent<tspan fill="#38BDF8">View</tspan>
      </text>
    </svg>
  );
}

function StartupSplash({ phase }: { phase: "visible" | "fading" }) {
  return (
    <div
      aria-hidden="true"
      className={`fixed inset-0 z-50 flex flex-col items-center justify-center gap-3 bg-[#070a0f] transition-all duration-[400ms] ease-out ${
        phase === "fading"
          ? "pointer-events-none scale-[1.02] opacity-0 blur-sm"
          : "scale-100 opacity-100 blur-0"
      }`}
    >
      <svg
        xmlns="http://www.w3.org/2000/svg"
        width={290}
        height={78}
        viewBox="0 0 210 56"
        fill="none"
      >
        <defs>
          <clipPath id="lensClip">
            <rect x="13" y="20" width="13.5" height="9" rx="2.5" />
            <rect x="29.5" y="20" width="13.5" height="9" rx="2.5" />
          </clipPath>
        </defs>

        <path
          className="splash-core"
          d="M28 8L46 48H38.5L34.5 38.5H21.5L17.5 48H10L28 8ZM23.8 32.5H32.2L28 21.5L23.8 32.5Z"
          fill="#F8FAFC"
        />

        <g className="splash-shades">
          <rect
            x="13"
            y="20"
            width="13.5"
            height="9"
            rx="2.5"
            fill="#0B151E"
            stroke="#38BDF8"
            strokeWidth="2"
          />
          <rect
            x="29.5"
            y="20"
            width="13.5"
            height="9"
            rx="2.5"
            fill="#0B151E"
            stroke="#38BDF8"
            strokeWidth="2"
          />
          <line x1="26.5" y1="24" x2="29.5" y2="24" stroke="#38BDF8" strokeWidth="2" />
          <line
            x1="16"
            y1="22.5"
            x2="21"
            y2="22.5"
            stroke="#BAE6FD"
            strokeWidth="1.2"
            strokeLinecap="round"
          />
          <line
            x1="32.5"
            y1="22.5"
            x2="37.5"
            y2="22.5"
            stroke="#BAE6FD"
            strokeWidth="1.2"
            strokeLinecap="round"
          />
          <g clipPath="url(#lensClip)">
            <line
              className="splash-lens-scan"
              x1="12"
              y1="21"
              x2="44"
              y2="21"
              stroke="#BAE6FD"
              strokeWidth="1.6"
              strokeLinecap="round"
            />
          </g>
        </g>

        <text
          className="splash-wordmark"
          x="52"
          y="42"
          fill="#E2E8F0"
          fontFamily="system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
          fontSize="27"
          fontWeight="700"
          letterSpacing="-0.8"
        >
          gent<tspan fill="#38BDF8">View</tspan>
        </text>
      </svg>

      <span className="splash-wordmark font-mono text-xs uppercase tracking-[0.28em] text-slate-400">
        AI AGENT AUDITOR
      </span>
    </div>
  );
}

const ISSUE_COLUMNS: TableColumn<IndexedIssue>[] = [
  {
    key: "severity",
    header: "Severity",
    width: pixel(96),
    renderCell: (row) => (
      <Badge label={row.severity} variant={SEVERITY_BADGE[row.severity]} />
    ),
  },
  {
    key: "category",
    header: "Category",
    width: pixel(170),
    renderCell: (row) => (
      <Text weight="medium">
        {CATEGORY_LABELS[row.category] ?? row.category.replace(/_/g, " ")}
      </Text>
    ),
  },
  {
    key: "description",
    header: "Agent Impact",
    width: proportional(1.2),
    renderCell: (row) => (
      <VStack gap={0.5}>
        <Text>{formatIssueDescription(row.description)}</Text>
        {row.bbox.length >= 4 && (
          <Text type="supporting" color="secondary" size="sm" hasTabularNumbers>
            Position: x={row.bbox[0]}, y={row.bbox[1]} ({row.bbox[2]}×
            {row.bbox[3]}px)
          </Text>
        )}
      </VStack>
    ),
  },
  {
    key: "recommended_fix",
    header: "Recommended Fix",
    width: proportional(1),
    renderCell: (row) => (
      <Text color="secondary">
        {RECOMMENDED_FIXES[row.category] ??
          "Inspect and adjust this element for reliable AI agent interaction."}
      </Text>
    ),
  },
];

export default function HomePage() {
  const eventSourceRef = useRef<EventSource | null>(null);
  const liveViewportRef = useRef<HTMLDivElement | null>(null);

  const [urlInput, setUrlInput] = useState("");
  const [isUrlFocused, setIsUrlFocused] = useState(false);
  const [viewport, setViewport] = useState<Viewport>("desktop");
  const [activeTab, setActiveTab] = useState<AuditTab>("vision");
  const [severityFilter, setSeverityFilter] = useState<SeverityFilter>("ALL");
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const [isLoading, setIsLoading] = useState(false);
  const [progressPercent, setProgressPercent] = useState(0);
  const [progressMessage, setProgressMessage] = useState("");
  const [liveFrameBase64, setLiveFrameBase64] = useState<string | null>(null);
  const [frameSeq, setFrameSeq] = useState(0);
  const [isLiveViewExpanded, setIsLiveViewExpanded] = useState(true);
  const [areScreenshotsExpanded, setAreScreenshotsExpanded] = useState(true);

  const [splashPhase, setSplashPhase] = useState<"visible" | "fading" | "hidden">("visible");

  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [auditResult, setAuditResult] = useState<AuditResponse | null>(null);
  const [auditedUrl, setAuditedUrl] = useState<string | null>(null);

  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setSplashPhase("hidden");
      return;
    }
    const fadeTimer = window.setTimeout(() => setSplashPhase("fading"), 1400);
    const hideTimer = window.setTimeout(() => setSplashPhase("hidden"), 1800);
    return () => {
      window.clearTimeout(fadeTimer);
      window.clearTimeout(hideTimer);
    };
  }, []);

  useEffect(() => {
    return () => {
      eventSourceRef.current?.close();
    };
  }, []);

  useEffect(() => {
    if (frameSeq > 0 && liveViewportRef.current) {
      liveViewportRef.current.scrollTo({
        top: liveViewportRef.current.scrollHeight,
        behavior: "smooth",
      });
    }
  }, [frameSeq]);

  const indexedIssues: IndexedIssue[] = (auditResult?.issues ?? []).map(
    (issue, idx) => ({ ...issue, id: `${issue.severity}-${issue.category}-${idx}` })
  );
  const counts = {
    P0: indexedIssues.filter((i) => i.severity === "P0").length,
    P1: indexedIssues.filter((i) => i.severity === "P1").length,
    P2: indexedIssues.filter((i) => i.severity === "P2").length,
  };
  const filteredIssues =
    severityFilter === "ALL"
      ? indexedIssues
      : indexedIssues.filter((i) => i.severity === severityFilter);

  const blockedIssue = indexedIssues.find((i) => i.category === "agent_blocked");

  const handleCopy = async (key: string, content: string) => {
    try {
      await navigator.clipboard.writeText(content);
      setCopiedKey(key);
      window.setTimeout(
        () => setCopiedKey((cur) => (cur === key ? null : cur)),
        1800
      );
    } catch {
      setCopiedKey(null);
    }
  };

  const handleRunAudit = () => {
    const trimmed = urlInput.trim();
    if (!trimmed) {
      setErrorMessage("Please enter a valid public HTTP(S) URL to audit.");
      return;
    }

    const normalizedUrl = /^https?:\/\//i.test(trimmed)
      ? trimmed
      : `https://${trimmed}`;

    eventSourceRef.current?.close();
    setIsLoading(true);
    setErrorMessage(null);
    setProgressPercent(5);
    setProgressMessage("Connecting to AgentView live audit stream...");
    setLiveFrameBase64(null);
    setFrameSeq(0);
    setIsLiveViewExpanded(true);

    const streamUrl = `${API_BASE_URL}/api/audit/stream?url=${encodeURIComponent(
      normalizedUrl
    )}&viewport=${encodeURIComponent(viewport)}`;
    const es = new EventSource(streamUrl);
    eventSourceRef.current = es;

    es.addEventListener("progress", (event) => {
      try {
        const data = JSON.parse(
          (event as MessageEvent).data
        ) as StreamProgressEvent;
        if (typeof data.percent === "number") {
          setProgressPercent(data.percent);
        }
        if (data.message) {
          setProgressMessage(data.message);
        }
        if (data.frame_base64) {
          setLiveFrameBase64(data.frame_base64);
          setFrameSeq((seq) => seq + 1);
        }
      } catch {
        // Ignore malformed progress chunks
      }
    });

    es.addEventListener("complete", (event) => {
      try {
        const data = JSON.parse((event as MessageEvent).data) as AuditResponse;
        setAuditResult(data);
        setAuditedUrl(normalizedUrl);
        setSeverityFilter("ALL");
        setProgressPercent(100);
        setProgressMessage("Audit complete.");
      } catch {
        setErrorMessage("Received an invalid audit response from the server.");
      } finally {
        es.close();
        eventSourceRef.current = null;
        setIsLoading(false);
      }
    });

    es.addEventListener("error", (event) => {
      const rawData = (event as MessageEvent).data;
      let detail = "Unable to connect to the AgentView live audit stream.";
      if (typeof rawData === "string" && rawData) {
        try {
          const parsed = JSON.parse(rawData) as { detail?: string };
          if (parsed.detail) detail = parsed.detail;
        } catch {
          detail = rawData;
        }
      }
      es.close();
      eventSourceRef.current = null;
      setErrorMessage(detail);
      setIsLoading(false);
    });
  };

  const viewportOptions: SegmentedOption<Viewport>[] = [
    { value: "desktop", label: "Desktop" },
    { value: "mobile", label: "Mobile" },
  ];

  const severityOptions: SegmentedOption<SeverityFilter>[] = [
    { value: "ALL", label: `All (${indexedIssues.length})` },
    { value: "P0", label: `P0 (${counts.P0})`, dotClass: "bg-rose-400" },
    { value: "P1", label: `P1 (${counts.P1})`, dotClass: "bg-amber-400" },
    { value: "P2", label: `P2 (${counts.P2})`, dotClass: "bg-sky-400" },
  ];

  const kpis = [
    {
      title: "Overall Agent-Readiness Score",
      subtitle: "50% Visual Navigation + 50% Product Comprehension",
      score: auditResult?.overall_score ?? null,
    },
    {
      title: "Visual Navigation Score",
      subtitle: "Contrast, click target sizing, modal occlusion, and OCR labeling",
      score: auditResult?.visual_score ?? null,
    },
    {
      title: "Product Comprehension Score",
      subtitle: "/llms.txt validity, JSON-LD Product/Offer, headings, and pricing facts",
      score: auditResult?.comprehension_score ?? null,
    },
  ];

  const artifactItems = auditResult
    ? [
        {
          key: "llms",
          title: "Spec-Compliant /llms.txt",
          filename: "llms.txt",
          description:
            "Place at your site root (/llms.txt) to give LLMs and AI agents a structured index of your product and docs.",
          language: "markdown",
          mimeType: "text/plain;charset=utf-8",
          content: auditResult.artifacts.llms_txt,
        },
        {
          key: "markdown",
          title: "Clean Markdown Mirror",
          filename: "page-mirror.md",
          description:
            "Distraction-free Markdown representation of extracted product value prop, features, and pricing.",
          language: "markdown",
          mimeType: "text/markdown;charset=utf-8",
          content: auditResult.artifacts.markdown_mirror,
        },
        {
          key: "jsonld",
          title: "JSON-LD Product / SoftwareApplication Schema",
          filename: "product-schema.json",
          description:
            "Embed inside <script type='application/ld+json'> so agentic crawlers extract structured offers without hallucination.",
          language: "json",
          mimeType: "application/ld+json;charset=utf-8",
          content: auditResult.artifacts.json_ld_product,
        },
      ]
    : [];

  return (
    <>
      {splashPhase !== "hidden" && <StartupSplash phase={splashPhase} />}

      {/* Dynamic Ambient Background (z-[1] sits above dark body canvas, behind z-[2] UI) */}
      <div
        aria-hidden="true"
        className="pointer-events-none fixed inset-0 z-[1] h-screen w-screen overflow-hidden"
      >
        {!isLoading ? (
          <FlickeringGrid
            className="h-full w-full"
            squareSize={4}
            gridGap={6}
            color="#94a3b8"
            maxOpacity={0.14}
            flickerChance={0.25}
          />
        ) : (
          <Ripple
            mainCircleSize={220}
            mainCircleOpacity={0.28}
            numCircles={7}
          />
        )}
      </div>

      <main className="relative z-[2] min-h-screen bg-transparent px-6 py-8">
        <VStack gap={6} maxWidth={1280} width="100%" className="mx-auto">
        {/* Hero Backdrop behind Header + URL Bar */}
        <VStack gap={5} className="agentview-hero-backdrop">
          <VStack gap={1}>
            <HStack align="center" gap={3}>
              <h1 className="sr-only">AgentView</h1>
              <AgentViewWordmark />
              <Badge label="AI Agent Auditor" variant="info" />
            </HStack>
            <Text color="secondary">
              Diagnose vision-agent navigation blockers and generate spec-compliant
              /llms.txt, Markdown mirrors, and schema.org Product JSON-LD.
            </Text>
          </VStack>

          <VStack
            gap={3}
            className="rounded-xl border border-white/10 bg-[#0d1219]/90 p-5 backdrop-blur-md"
          >
            <HStack align="end" wrap="wrap" gap={3}>
                <StackItem size="fill">
                  <div
                    className="relative w-full"
                    onFocusCapture={() => setIsUrlFocused(true)}
                    onBlurCapture={() => setIsUrlFocused(false)}
                  >
                    <TextInput
                      type="url"
                      label="Target Page URL"
                      placeholder={
                        isUrlFocused ? "https://example.com/product" : ""
                      }
                      value={urlInput}
                      onChange={setUrlInput}
                      onEnter={handleRunAudit}
                      hasClear
                      isDisabled={isLoading}
                      width="100%"
                    />
                    {!isUrlFocused && !urlInput && (
                      <div
                        aria-hidden="true"
                        className="pointer-events-none absolute inset-x-3 bottom-0 flex h-[38px] items-center overflow-hidden"
                      >
                        <TypingAnimation
                          words={EXAMPLE_URLS}
                          loop
                          startOnView={false}
                          typeSpeed={65}
                          deleteSpeed={35}
                          pauseDelay={1600}
                          className="text-sm leading-none tracking-normal text-slate-400"
                        />
                      </div>
                    )}
                  </div>
                </StackItem>

                <VStack gap={1}>
                  <Text type="label" color="secondary">
                    Viewport
                  </Text>
                  <DarkSegmentedControl
                    ariaLabel="Target viewport"
                    value={viewport}
                    options={viewportOptions}
                    onChange={setViewport}
                    disabled={isLoading}
                  />
                </VStack>

                <button
                  type="button"
                  className="uiverse-audit-btn"
                  disabled={isLoading}
                  aria-disabled={isLoading}
                  onClick={handleRunAudit}
                >
                  {isLoading ? "Auditing..." : "Run Agent Audit"}
                </button>
              </HStack>

              {isLoading && (
                <VStack gap={3}>
                  {/* Horizon Pulse Loader + NumberTicker */}
                  <VStack
                    as="div"
                    role="status"
                    aria-live="polite"
                    className="lumen-loader__panel"
                  >
                    <HStack align="center" gap={3} width="100%" justify="between">
                      <HStack align="center" gap={2}>
                        <span aria-hidden="true" className="lumen-loader__dot" />
                        <span className="font-mono text-xs uppercase tracking-wider text-slate-200">
                          {progressMessage || `Scanning ${viewport} viewport...`}
                        </span>
                      </HStack>
                      <span className="inline-flex items-center font-mono text-xs font-medium tabular-nums text-slate-300">
                        <NumberTicker
                          value={progressPercent}
                          className="font-mono text-xs font-medium !text-slate-300"
                        />
                        %
                      </span>
                    </HStack>
                  </VStack>

                  <VStack
                    gap={2}
                    className="rounded-xl border border-white/10 bg-[#0d1219]/95 p-4 backdrop-blur-md"
                  >
                    <HStack justify="between" align="center" gap={2}>
                      <HStack align="center" gap={2}>
                        <Badge label="LIVE" variant="info" />
                        <Text type="label">Agent Browser View (Live)</Text>
                      </HStack>
                      <Button
                        label={isLiveViewExpanded ? "Collapse" : "Expand"}
                        variant="ghost"
                        size="sm"
                        onClick={() => setIsLiveViewExpanded((v) => !v)}
                      />
                    </HStack>

                    {isLiveViewExpanded && (
                      <div
                        ref={liveViewportRef}
                        className="max-h-[360px] overflow-y-auto scroll-smooth rounded border border-white/10 bg-[#0d1219]/95 backdrop-blur-md"
                      >
                        {liveFrameBase64 ? (
                          <img
                            key={frameSeq}
                            src={`data:image/jpeg;base64,${liveFrameBase64}`}
                            alt="Live agent browser scan frame"
                            className="live-frame-glide w-full object-contain"
                          />
                        ) : (
                          <EmptyState
                            title="Waiting for first browser frame..."
                            isCompact
                          />
                        )}
                      </div>
                    )}
                  </VStack>
                </VStack>
              )}

              {errorMessage && (
                <Banner
                  status="error"
                  title="Audit failed"
                  description={errorMessage}
                  isDismissable
                  onDismiss={() => setErrorMessage(null)}
                />
              )}
          </VStack>
        </VStack>

        {/* 3 Dark-Graphite KPI Score Cards with Circular Gauge Rings */}
        <Grid columns={{ minWidth: 260, max: 3 }} gap={4}>
          {kpis.map(({ title, subtitle, score }) => {
            const { variant, label, stroke, topAccentClass } = scoreMeta(score);
            return (
              <VStack
                key={title}
                gap={3}
                className="relative overflow-hidden rounded-xl border border-white/10 bg-[#0d1219]/85 p-5 backdrop-blur-sm transition-all hover:-translate-y-0.5 hover:border-slate-500/50"
              >
                <span
                  aria-hidden="true"
                  className={`pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r ${topAccentClass}`}
                />

                <HStack justify="between" align="center" gap={2}>
                  <Text type="label" color="secondary">
                    {title}
                  </Text>
                  <Badge label={label} variant={variant} />
                </HStack>

                <HStack align="center" justify="between" gap={4}>
                  <HStack align="end" gap={1}>
                    <Heading level={2} type="display-2">
                      {score === null ? "—" : score}
                    </Heading>
                    <Text type="supporting" color="secondary">
                      / 100
                    </Text>
                  </HStack>

                  <ScoreGaugeRing score={score} stroke={stroke} label={title} />
                </HStack>

                <Text type="supporting" color="secondary">
                  {subtitle}
                </Text>
              </VStack>
            );
          })}
        </Grid>

        {!auditResult ? (
          <VStack className="rounded-xl border border-white/10 bg-[#0d1219]/90 p-8 backdrop-blur-md">
            <EmptyState
              title="Ready to audit a page"
              description="Enter any public URL above, select Desktop (1440×900) or Mobile (390×844), and click Run Agent Audit to watch the live scan and generate AI-ready artifacts."
              actions={
                <button
                  type="button"
                  className="uiverse-audit-btn"
                  disabled={isLoading}
                  aria-disabled={isLoading}
                  onClick={handleRunAudit}
                >
                  {isLoading ? "Auditing..." : "Run Agent Audit"}
                </button>
              }
            />
          </VStack>
        ) : (
          <VStack gap={4}>
            {blockedIssue && (
              <Banner
                status="error"
                title="Automated / AI Agent Access Blocked (P0)"
                description={blockedIssue.description}
              />
            )}

            <HStack justify="between" align="center" wrap="wrap" gap={2}>
              <TabList
                value={activeTab}
                onChange={(val) => setActiveTab(val as AuditTab)}
                hasDivider
              >
                <Tab
                  value="vision"
                  label="Agent Vision"
                  endContent={
                    <Badge
                      label={indexedIssues.length}
                      variant={
                        counts.P0 > 0
                          ? "error"
                          : indexedIssues.length > 0
                            ? "warning"
                            : "success"
                      }
                    />
                  }
                />
                <Tab value="artifacts" label="Agent-Ready Artifacts" />
              </TabList>

              {auditedUrl && (
                <Text type="supporting" color="secondary">
                  Audited: {auditedUrl} ({viewport})
                </Text>
              )}
            </HStack>

            {activeTab === "vision" && (
              <VStack gap={5}>
                <HStack justify="between" align="center" wrap="wrap" gap={2}>
                  <Text type="label" color="secondary">
                    Full-Page Visual Comparison (capped at 3600px, scrollable)
                  </Text>
                  <Button
                    label={
                      areScreenshotsExpanded
                        ? "Collapse Screenshots"
                        : "Expand Screenshots"
                    }
                    variant="secondary"
                    size="sm"
                    onClick={() => setAreScreenshotsExpanded((v) => !v)}
                  />
                </HStack>

                {areScreenshotsExpanded && (
                  <Grid columns={{ minWidth: 340, max: 2 }} gap={4}>
                    <VStack
                      gap={3}
                      className="rounded-xl border border-white/10 bg-[#0d1219]/95 p-5 backdrop-blur-md"
                    >
                      <HStack justify="between" align="center">
                        <Heading level={3}>Original Screenshot</Heading>
                        <Badge
                          label={viewport === "desktop" ? "1440px" : "390px"}
                          variant="neutral"
                        />
                      </HStack>
                      {auditResult.original_image_base64 ? (
                        <VStack className="max-h-[480px] overflow-y-auto rounded border border-white/10">
                          <img
                            src={`data:image/png;base64,${auditResult.original_image_base64}`}
                            alt="Original captured page screenshot"
                            className="w-full object-contain"
                          />
                        </VStack>
                      ) : (
                        <EmptyState
                          title="Original screenshot unavailable"
                          isCompact
                        />
                      )}
                    </VStack>

                    <VStack
                      gap={3}
                      className="rounded-xl border border-white/10 bg-[#0d1219]/95 p-5 backdrop-blur-md"
                    >
                      <HStack justify="between" align="center" wrap="wrap" gap={2}>
                        <Heading level={3}>CV-Annotated Agent View</Heading>
                        <HStack gap={1}>
                          <Badge label={`P0: ${counts.P0}`} variant="error" />
                          <Badge label={`P1: ${counts.P1}`} variant="warning" />
                          <Badge label={`P2: ${counts.P2}`} variant="info" />
                        </HStack>
                      </HStack>
                      <VStack className="max-h-[480px] overflow-y-auto rounded border border-white/10">
                        <img
                          src={`data:image/png;base64,${auditResult.annotated_image_base64}`}
                          alt="Computer-vision annotated screenshot showing agent issues"
                          className="w-full object-contain"
                        />
                      </VStack>
                    </VStack>
                  </Grid>
                )}

                <VStack
                  gap={4}
                  className="rounded-xl border border-white/10 bg-[#0d1219]/95 p-6 backdrop-blur-md"
                >
                  <HStack justify="between" align="center" wrap="wrap" gap={3}>
                    <VStack gap={0.5}>
                      <Heading level={2}>Detected Visual Issues</Heading>
                      <Text type="supporting" color="secondary">
                        Prioritized navigation blockers detected across DOM geometry,
                        WCAG contrast, OCR legibility, and WAF/bot access checks.
                      </Text>
                    </VStack>

                    <DarkSegmentedControl
                      ariaLabel="Filter issues by severity"
                      value={severityFilter}
                      options={severityOptions}
                      onChange={setSeverityFilter}
                    />
                  </HStack>

                  <Table
                    data={filteredIssues}
                    columns={ISSUE_COLUMNS}
                    idKey="id"
                    hasHover
                    emptyState={
                      <EmptyState
                        title={
                          indexedIssues.length === 0
                            ? "No visual agent blockers detected"
                            : `No ${severityFilter} issues found`
                        }
                        description={
                          indexedIssues.length === 0
                            ? "All audited controls passed contrast, tap-target, occlusion, and OCR label checks."
                            : "Switch the severity filter above to inspect other detected issues."
                        }
                        isCompact
                      />
                    }
                  />
                </VStack>
              </VStack>
            )}

            {activeTab === "artifacts" && (
              <VStack gap={4}>
                {artifactItems.map((item) => (
                  <VStack
                    key={item.key}
                    gap={3}
                    className="rounded-xl border border-white/10 bg-[#0d1219]/95 p-5 backdrop-blur-md"
                  >
                    <HStack justify="between" align="center" wrap="wrap" gap={3}>
                      <VStack gap={1}>
                        <Heading level={3}>{item.title}</Heading>
                        <Text type="supporting" color="secondary">
                          {item.description}
                        </Text>
                      </VStack>
                      <HStack gap={2}>
                        <Button
                          label={copiedKey === item.key ? "Copied!" : "Copy"}
                          variant="secondary"
                          size="sm"
                          onClick={() => handleCopy(item.key, item.content)}
                        />
                        <Button
                          label={`Download ${item.filename}`}
                          variant="primary"
                          size="sm"
                          onClick={() =>
                            downloadFile(item.filename, item.content, item.mimeType)
                          }
                        />
                      </HStack>
                    </HStack>
                    <CodeBlock
                      title={item.filename}
                      code={item.content}
                      language={item.language}
                      width="100%"
                      hasLineNumbers
                      hasCopyButton={false}
                      maxHeight={380}
                    />
                  </VStack>
                ))}
              </VStack>
            )}
          </VStack>
        )}
        </VStack>
      </main>
    </>
  );
}
