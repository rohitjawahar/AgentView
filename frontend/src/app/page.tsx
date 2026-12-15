"use client";

import { useEffect, useRef, useState } from "react";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { CodeBlock } from "@astryxdesign/core/CodeBlock";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack, StackItem, VStack } from "@astryxdesign/core/Stack";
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

type SeverityFilter = "ALL" | IssueSeverity;
type ArtifactTab = "llms" | "markdown" | "jsonld";
type IndexedIssue = VisualIssue & { id: string; pinNumber: number | null };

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

const PIN_STYLES: Record<IssueSeverity, string> = {
  P0: "bg-rose-500 text-white border-rose-200",
  P1: "bg-amber-400 text-slate-950 border-amber-100",
  P2: "bg-sky-400 text-slate-950 border-sky-100",
};

const CATEGORY_LABELS: Record<string, string> = {
  low_contrast: "Low Contrast",
  tiny_click_target: "Small Click Target",
  visual_occlusion: "Blocked by Overlay",
  unlabeled_icon_button: "Unlabeled Button",
  agent_blocked: "Bot / WAF Block",
  json_ld_mismatch: "JSON-LD Mismatch",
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
  json_ld_mismatch:
    "Update JSON-LD Product/Offer price, currency, and name to match the visible page heading and pricing.",
};

const SEVERITY_ORDER: Record<IssueSeverity, number> = {
  P0: 0,
  P1: 1,
  P2: 2,
};

const HERO_GAUGE_RADIUS = 36;
const HERO_GAUGE_CIRCUMFERENCE = 2 * Math.PI * HERO_GAUGE_RADIUS;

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

function getCategoryLabel(category: string): string {
  return CATEGORY_LABELS[category] ?? category.replace(/_/g, " ");
}

function getRecommendedFix(category: string): string {
  return (
    RECOMMENDED_FIXES[category] ??
    "Inspect and adjust this element for reliable AI agent interaction."
  );
}

function hasSpatialBbox(bbox: number[]): boolean {
  return (
    bbox.length >= 4 &&
    Number.isFinite(bbox[0]) &&
    Number.isFinite(bbox[1]) &&
    Number.isFinite(bbox[2]) &&
    Number.isFinite(bbox[3]) &&
    bbox[2] > 0 &&
    bbox[3] > 0
  );
}

function sanitizeMarkdownText(value: string): string {
  return value
    .replace(/[\r\n\u2028\u2029]+/g, " ")
    .replace(
      /[\u0000-\u001f\u007f\u061c\u200b-\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]/g,
      ""
    )
    .replace(/\s+/g, " ")
    .trim()
    .replace(/\\/g, "\\\\")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/\[/g, "\\[")
    .replace(/\]/g, "\\]")
    .replace(/`/g, "\\`");
}

function sanitizeTargetUrl(url: string | null): string {
  if (!url) return "unknown";
  const cleaned = url
    .replace(
      /[\u0000-\u001f\u007f\u061c\u200b-\u200f\u2028\u2029\u202a-\u202e\u2060\u2066-\u2069\ufeff\s`<>]/g,
      ""
    )
    .slice(0, 500);
  return cleaned || "unknown";
}

function extractSafeHost(safeUrl: string): string {
  try {
    const parsed = new URL(safeUrl);
    return sanitizeTargetUrl(parsed.host);
  } catch {
    return safeUrl;
  }
}

function normalizeScore(score: number): number {
  return Number.isFinite(score) ? Math.max(0, Math.min(100, Math.round(score))) : 0;
}

function buildFixSpec(url: string | null, issue: IndexedIssue): string {
  const cleanedImpact = formatIssueDescription(issue.description);
  const bboxText = hasSpatialBbox(issue.bbox)
    ? `x=${issue.bbox[0]}, y=${issue.bbox[1]}, width=${issue.bbox[2]}px, height=${issue.bbox[3]}px`
    : "n/a";
  return [
    `URL: ${url ?? "unknown"}`,
    `Severity: ${issue.severity}`,
    `Category: ${getCategoryLabel(issue.category)} (${issue.category})`,
    `Agent Impact: ${cleanedImpact}`,
    `Bounding Box: ${bboxText}`,
    `Recommended Fix: ${getRecommendedFix(issue.category)}`,
  ].join("\n");
}

function buildEngineeringTicket(
  url: string | null,
  viewport: Viewport,
  result: AuditResponse
): string {
  const safeUrl = sanitizeTargetUrl(url);
  const safeHost = extractSafeHost(safeUrl);
  const overallScore = normalizeScore(result.overall_score);
  const visualScore = normalizeScore(result.visual_score);
  const comprehensionScore = normalizeScore(result.comprehension_score);
  const viewportLabel =
    viewport === "mobile" ? "Mobile (390×844)" : "Desktop (1440×900)";

  const sortedIssues = [...result.issues].sort(
    (a, b) =>
      (SEVERITY_ORDER[a.severity] ?? 3) - (SEVERITY_ORDER[b.severity] ?? 3)
  );

  const counts = {
    P0: sortedIssues.filter((i) => i.severity === "P0").length,
    P1: sortedIssues.filter((i) => i.severity === "P1").length,
    P2: sortedIssues.filter((i) => i.severity === "P2").length,
  };
  const categories = new Set(sortedIssues.map((i) => i.category));

  const lines: string[] = [
    `# AgentView Audit: Improve AI Agent Readiness (\`${safeHost}\`)`,
    "",
    `- **Target URL:** \`${safeUrl}\``,
    `- **Viewport:** ${viewportLabel}`,
    `- **Findings:** ${counts.P0} P0 · ${counts.P1} P1 · ${counts.P2} P2`,
    "",
    "## Readiness Scores",
    "",
    "| Metric | Score | Status |",
    "| --- | --- | --- |",
    `| **Overall** | ${overallScore}/100 | ${scoreMeta(overallScore).label} |`,
    `| **Visual Navigation** | ${visualScore}/100 | ${scoreMeta(visualScore).label} |`,
    `| **Product Comprehension** | ${comprehensionScore}/100 | ${scoreMeta(comprehensionScore).label} |`,
    "",
    "## Prioritized Findings",
    "",
  ];

  if (sortedIssues.length === 0) {
    lines.push(
      "No visual navigation or structured-data blockers were detected on this scan.",
      ""
    );
  } else {
    sortedIssues.forEach((issue, idx) => {
      const severityTag: IssueSeverity =
        issue.severity === "P0" ||
        issue.severity === "P1" ||
        issue.severity === "P2"
          ? issue.severity
          : "P2";
      const safeCategory =
        sanitizeMarkdownText(getCategoryLabel(issue.category)) || "Issue";
      const safeImpact =
        sanitizeMarkdownText(formatIssueDescription(issue.description)) ||
        "See audit screenshot for details.";
      const safeFix = sanitizeMarkdownText(getRecommendedFix(issue.category));

      lines.push(`### ${idx + 1}. [${severityTag}] ${safeCategory}`);
      lines.push(`- **Agent Impact:** ${safeImpact}`);
      if (hasSpatialBbox(issue.bbox)) {
        const [x, y, w, h] = issue.bbox.map((n) => Math.round(n));
        lines.push(`- **Coordinates:** \`x=${x}, y=${y}, ${w}x${h}px\``);
      }
      lines.push(`- **Recommended Fix:** ${safeFix}`);
      lines.push("");
    });
  }

  const criteria: string[] = [];
  if (counts.P0 > 0) {
    criteria.push(
      `- [ ] Resolve all ${counts.P0} P0 critical blocker${counts.P0 > 1 ? "s" : ""} obstructing AI agent navigation or content access.`
    );
  }
  if (counts.P1 > 0) {
    criteria.push(
      `- [ ] Resolve all ${counts.P1} P1 high-priority issue${counts.P1 > 1 ? "s" : ""} affecting agent comprehension or control usability.`
    );
  }
  if (counts.P2 > 0) {
    criteria.push(
      `- [ ] Address remaining ${counts.P2} P2 visual friction item${counts.P2 > 1 ? "s" : ""} where feasible.`
    );
  }
  if (categories.has("agent_blocked")) {
    criteria.push(
      "- [ ] Allowlist verified AI crawlers or expose an unobstructed `/llms.txt` and Markdown mirror without bot/WAF challenges."
    );
  }
  if (categories.has("json_ld_mismatch")) {
    criteria.push(
      "- [ ] Sync schema.org JSON-LD Product/Offer name, price, and currency with the visible page heading and pricing."
    );
  }
  if (categories.has("visual_occlusion")) {
    criteria.push(
      "- [ ] Ensure sticky banners, cookie prompts, and modals do not overlap interactive buttons, links, or form controls."
    );
  }
  if (categories.has("low_contrast")) {
    criteria.push(
      "- [ ] Raise flagged text and control contrast to at least 4.5:1 WCAG AA."
    );
  }
  if (categories.has("tiny_click_target")) {
    criteria.push(
      "- [ ] Increase flagged interactive click/tap targets to at least 32×32px."
    );
  }
  if (categories.has("unlabeled_icon_button")) {
    criteria.push(
      "- [ ] Add accessible names (`aria-label`, `aria-labelledby`, associated `<label>`, or visible text) to all flagged interactive controls."
    );
  }
  if (visualScore < 80) {
    criteria.push(
      `- [ ] Raise Visual Navigation score from ${visualScore}/100 to >= 80/100.`
    );
  }
  if (comprehensionScore < 80) {
    criteria.push(
      `- [ ] Deploy \`/llms.txt\`, Markdown mirror, and valid Product JSON-LD to raise Product Comprehension score from ${comprehensionScore}/100 to >= 80/100.`
    );
  }
  criteria.push(
    overallScore >= 80 && counts.P0 === 0
      ? `- [ ] Re-run AgentView audit on \`${safeUrl}\` (${viewportLabel}) and confirm Overall score remains >= 80/100 with zero P0 blockers.`
      : `- [ ] Re-run AgentView audit on \`${safeUrl}\` (${viewportLabel}) and confirm Overall score reaches >= 80/100 with zero P0 blockers.`
  );

  lines.push("## Acceptance Criteria", "", ...criteria);
  return lines.join("\n");
}

function scoreMeta(score: number | null): {
  variant: "neutral" | "success" | "warning" | "error";
  label: string;
  stroke: string;
  barClass: string;
  textClass: string;
  topAccentClass: string;
} {
  if (score === null) {
    return {
      variant: "neutral",
      label: "Pending",
      stroke: "#475569",
      barClass: "bg-slate-600",
      textClass: "text-slate-400",
      topAccentClass: "from-transparent via-slate-500/40 to-transparent",
    };
  }
  if (score >= 80) {
    return {
      variant: "success",
      label: "Agent-Ready",
      stroke: "#34d399",
      barClass: "bg-emerald-400",
      textClass: "text-emerald-400",
      topAccentClass: "from-transparent via-emerald-400/90 to-transparent",
    };
  }
  if (score >= 50) {
    return {
      variant: "warning",
      label: "Needs Attention",
      stroke: "#fbbf24",
      barClass: "bg-amber-400",
      textClass: "text-amber-400",
      topAccentClass: "from-transparent via-amber-400/90 to-transparent",
    };
  }
  return {
    variant: "error",
    label: "Critical Blockers",
    stroke: "#fb7185",
    barClass: "bg-rose-400",
    textClass: "text-rose-400",
    topAccentClass: "from-transparent via-rose-400/90 to-transparent",
  };
}

function buildExecutiveVerdict(
  result: AuditResponse,
  counts: { P0: number; P1: number; P2: number },
  blockedIssue: IndexedIssue | undefined
): { tone: "emerald" | "amber" | "rose"; message: string } {
  if (blockedIssue) {
    return {
      tone: "rose",
      message:
        "AI browser agents are blocked by a WAF or bot challenge — automated visitors cannot render content or extract product facts.",
    };
  }

  const totalIssues = result.issues.length;
  const compReadable =
    result.comprehension_score >= 70
      ? "Product facts and pricing are mostly readable"
      : "Structured product & pricing metadata is incomplete";

  if (counts.P0 > 0) {
    return {
      tone: "rose",
      message: `${counts.P0} critical P0 visual blocker${counts.P0 > 1 ? "s" : ""} obstructing primary controls — ${compReadable.toLowerCase()} (${result.comprehension_score}/100).`,
    };
  }

  if (result.overall_score >= 80) {
    const frictionSummary =
      totalIssues === 0
        ? "zero visual blockers detected"
        : `${totalIssues} minor visual friction item${totalIssues > 1 ? "s" : ""} detected`;
    return {
      tone: "emerald",
      message: `${compReadable} (${result.comprehension_score}/100) with ${frictionSummary} — ready for vision-based AI agents.`,
    };
  }

  return {
    tone: "amber",
    message: `${compReadable} (${result.comprehension_score}/100), with ${totalIssues} visual navigation friction item${totalIssues === 1 ? "" : "s"} to tighten before agent traffic scales.`,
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

function HeroScoreGauge({
  score,
  stroke,
}: {
  score: number | null;
  stroke: string;
}) {
  const pct = score === null ? 0 : Math.max(0, Math.min(100, score));
  const offset = HERO_GAUGE_CIRCUMFERENCE * (1 - pct / 100);

  return (
    <svg
      width={88}
      height={88}
      viewBox="0 0 88 88"
      role="img"
      aria-label={`Overall Agent-Readiness Score: ${
        score === null ? "Pending" : `${score} out of 100`
      }`}
      className="shrink-0"
    >
      <circle
        cx={44}
        cy={44}
        r={HERO_GAUGE_RADIUS}
        fill="none"
        stroke="rgba(255, 255, 255, 0.08)"
        strokeWidth={6}
      />
      <circle
        cx={44}
        cy={44}
        r={HERO_GAUGE_RADIUS}
        fill="none"
        stroke={stroke}
        strokeWidth={6}
        strokeLinecap="round"
        strokeDasharray={HERO_GAUGE_CIRCUMFERENCE}
        strokeDashoffset={offset}
        transform="rotate(-90 44 44)"
        className="transition-[stroke-dashoffset,stroke] duration-700 ease-out"
      />
      <text
        x="44"
        y="49"
        textAnchor="middle"
        className="fill-slate-100 text-base font-semibold tabular-nums"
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
      width={225}
      height={60}
      viewBox="6 4 196 52"
      fill="none"
      aria-hidden="true"
      className="h-14 w-auto shrink-0"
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

export default function HomePage() {
  const eventSourceRef = useRef<EventSource | null>(null);
  const liveViewportRef = useRef<HTMLDivElement | null>(null);
  const issueCardRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const copyTimerRef = useRef<number | null>(null);

  const [urlInput, setUrlInput] = useState("");
  const [isUrlFocused, setIsUrlFocused] = useState(false);
  const [viewport, setViewport] = useState<Viewport>("desktop");
  const [severityFilter, setSeverityFilter] = useState<SeverityFilter>("ALL");
  const [artifactTab, setArtifactTab] = useState<ArtifactTab>("llms");
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const [isLoading, setIsLoading] = useState(false);
  const [progressPercent, setProgressPercent] = useState(0);
  const [progressMessage, setProgressMessage] = useState("");
  const [liveFrameBase64, setLiveFrameBase64] = useState<string | null>(null);
  const [frameSeq, setFrameSeq] = useState(0);
  const [isLiveViewExpanded, setIsLiveViewExpanded] = useState(true);
  const [areScreenshotsExpanded, setAreScreenshotsExpanded] = useState(true);

  const [imgDims, setImgDims] = useState({ width: 0, height: 0 });
  const [activeIssueId, setActiveIssueId] = useState<string | null>(null);

  const [splashPhase, setSplashPhase] = useState<
    "visible" | "fading" | "hidden"
  >("visible");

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
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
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

  let nextPinNumber = 1;
  const indexedIssues: IndexedIssue[] = (auditResult?.issues ?? []).map(
    (issue, idx) => {
      const pinNumber =
        nextPinNumber <= 8 && hasSpatialBbox(issue.bbox)
          ? nextPinNumber++
          : null;
      return {
        ...issue,
        id: `${issue.severity}-${issue.category}-${idx}`,
        pinNumber,
      };
    }
  );
  const pinnedIssues = indexedIssues.filter((i) => i.pinNumber !== null);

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

  const handleCopy = async (key: string, content: string, resetMs = 1800) => {
    try {
      await navigator.clipboard.writeText(content);
      setCopiedKey(key);
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
      copyTimerRef.current = window.setTimeout(() => {
        setCopiedKey((cur) => (cur === key ? null : cur));
        copyTimerRef.current = null;
      }, resetMs);
    } catch {
      setCopiedKey(null);
    }
  };

  const handleSelectPin = (issue: IndexedIssue) => {
    setActiveIssueId(issue.id);
    if (severityFilter !== "ALL" && severityFilter !== issue.severity) {
      setSeverityFilter("ALL");
    }
    window.requestAnimationFrame(() => {
      issueCardRefs.current[issue.id]?.scrollIntoView({
        behavior: "smooth",
        block: "center",
      });
    });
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
        setArtifactTab("llms");
        setImgDims({ width: 0, height: 0 });
        setActiveIssueId(null);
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

  const artifactTabOptions: SegmentedOption<ArtifactTab>[] = [
    { value: "llms", label: "llms.txt" },
    { value: "markdown", label: "Markdown Mirror" },
    { value: "jsonld", label: "JSON-LD Schema" },
  ];

  const activeArtifact = auditResult
    ? {
        llms: {
          key: "llms",
          filename: "llms.txt",
          description:
            "Place at your site root (/llms.txt) to give LLMs and AI agents a structured index of your product and docs.",
          language: "markdown",
          mimeType: "text/plain;charset=utf-8",
          content: auditResult.artifacts.llms_txt,
        },
        markdown: {
          key: "markdown",
          filename: "page-mirror.md",
          description:
            "Distraction-free Markdown representation of extracted product value prop, features, and pricing.",
          language: "markdown",
          mimeType: "text/markdown;charset=utf-8",
          content: auditResult.artifacts.markdown_mirror,
        },
        jsonld: {
          key: "jsonld",
          filename: "product-schema.json",
          description:
            "Embed inside <script type='application/ld+json'> so agentic crawlers extract structured offers without hallucination.",
          language: "json",
          mimeType: "application/ld+json;charset=utf-8",
          content: auditResult.artifacts.json_ld_product,
        },
      }[artifactTab]
    : null;

  const overallMeta = scoreMeta(auditResult?.overall_score ?? null);
  const subScores = [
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

  const verdict =
    auditResult && !isLoading
      ? buildExecutiveVerdict(auditResult, counts, blockedIssue)
      : null;

  const verdictClasses = {
    emerald: "border-emerald-400/25 bg-emerald-500/10 text-emerald-100",
    amber: "border-amber-400/25 bg-amber-500/10 text-amber-100",
    rose: "border-rose-400/30 bg-rose-500/10 text-rose-100",
  };
  const verdictDotClasses = {
    emerald: "bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.85)]",
    amber: "bg-amber-400 shadow-[0_0_8px_rgba(251,191,36,0.85)]",
    rose: "bg-rose-400 shadow-[0_0_8px_rgba(251,113,133,0.85)]",
  };

  return (
    <>
      {splashPhase !== "hidden" && <StartupSplash phase={splashPhase} />}

      {/* Dynamic Ambient Background (Quiet Results Mode dims grid when results are displayed) */}
      <div
        aria-hidden="true"
        className="pointer-events-none fixed inset-0 z-[1] h-screen w-screen overflow-hidden"
      >
        {!isLoading ? (
          <div
            className={`h-full w-full transition-opacity duration-500 ${
              auditResult ? "opacity-30" : "opacity-100"
            }`}
          >
            <FlickeringGrid
              className="h-full w-full"
              squareSize={4}
              gridGap={6}
              color="#94a3b8"
              maxOpacity={0.14}
              flickerChance={0.25}
            />
          </div>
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
            <VStack gap={2}>
              <h1 className="sr-only">AgentView</h1>
              <AgentViewWordmark />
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

          {/* 1. Plain-English Executive Verdict Banner */}
          {verdict && (
            <div
              role="status"
              className={`flex flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-3 backdrop-blur-md ${verdictClasses[verdict.tone]}`}
            >
              <div className="flex items-center gap-3">
                <span
                  aria-hidden="true"
                  className={`h-2 w-2 shrink-0 rounded-full ${verdictDotClasses[verdict.tone]}`}
                />
                <span className="text-sm font-medium leading-snug">
                  {verdict.message}
                </span>
              </div>
              {auditedUrl && (
                <span className="font-mono text-xs text-slate-300/80">
                  {auditedUrl} · {viewport}
                </span>
              )}
            </div>
          )}

          {/* 2. Asymmetric Score Hierarchy (Hero Overall Gauge + Stacked Sub-Score Bars) */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            {/* Left Card: Hero Overall Agent-Readiness Score */}
            <VStack
              gap={4}
              className="relative overflow-hidden rounded-xl border border-white/10 bg-[#0d1219]/90 p-6 backdrop-blur-md transition-all hover:border-slate-500/50 lg:col-span-5"
            >
              <span
                aria-hidden="true"
                className={`pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r ${overallMeta.topAccentClass}`}
              />
              <HStack justify="between" align="center" gap={2}>
                <Text type="label" color="secondary">
                  Overall Agent-Readiness Score
                </Text>
                <Badge label={overallMeta.label} variant={overallMeta.variant} />
              </HStack>

              <HStack align="center" justify="between" gap={4}>
                <HStack align="end" gap={1}>
                  <Heading level={2} type="display-1">
                    {auditResult ? auditResult.overall_score : "—"}
                  </Heading>
                  <Text type="supporting" color="secondary">
                    / 100
                  </Text>
                </HStack>
                <HeroScoreGauge
                  score={auditResult?.overall_score ?? null}
                  stroke={overallMeta.stroke}
                />
              </HStack>

              <Text type="supporting" color="secondary">
                50% Visual Navigation + 50% Product Comprehension
              </Text>
            </VStack>

            {/* Right Card: Stacked Visual Navigation & Product Comprehension Bars */}
            <VStack
              gap={5}
              justify="center"
              className="rounded-xl border border-white/10 bg-[#0d1219]/90 p-6 backdrop-blur-md transition-all hover:border-slate-500/50 lg:col-span-7"
            >
              {subScores.map(({ title, subtitle, score }) => {
                const meta = scoreMeta(score);
                const pct = score === null ? 0 : Math.max(0, Math.min(100, score));
                return (
                  <VStack key={title} gap={2}>
                    <HStack justify="between" align="center" gap={2}>
                      <VStack gap={0.5}>
                        <Text weight="medium">{title}</Text>
                        <Text type="supporting" color="secondary" size="sm">
                          {subtitle}
                        </Text>
                      </VStack>
                      <HStack align="center" gap={2}>
                        <span
                          className={`font-mono text-lg font-semibold tabular-nums ${meta.textClass}`}
                        >
                          {score === null ? "—" : score}
                        </span>
                        <span className="font-mono text-xs text-slate-500">
                          / 100
                        </span>
                      </HStack>
                    </HStack>

                    <div
                      role="progressbar"
                      aria-label={title}
                      aria-valuemin={0}
                      aria-valuemax={100}
                      aria-valuenow={pct}
                      className="h-2.5 w-full overflow-hidden rounded-full bg-white/10"
                    >
                      <div
                        className={`h-full rounded-full transition-[width] duration-700 ease-out ${meta.barClass}`}
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                  </VStack>
                );
              })}
            </VStack>
          </div>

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
            <VStack gap={6}>
              {/* 3. Side-by-Side Original & CV-Annotated Agent View + Spatial Pins */}
              <VStack gap={3}>
                <HStack justify="between" align="center" wrap="wrap" gap={2}>
                  <Text type="label" color="secondary">
                    Visual Comparison (capped at 3600px, scrollable) — click any numbered pin to jump to its fix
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
                  <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                    {/* Left Card: Original Screenshot */}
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
                        <div className="max-h-[480px] overflow-y-auto rounded-lg border border-white/10 bg-[#070a0f]">
                          <img
                            src={`data:image/png;base64,${auditResult.original_image_base64}`}
                            alt="Original captured page screenshot"
                            className="block w-full"
                          />
                        </div>
                      ) : (
                        <EmptyState
                          title="Original screenshot unavailable"
                          isCompact
                        />
                      )}
                    </VStack>

                    {/* Right Card: CV-Annotated Agent View + Numbered Spatial Pins (1-8) */}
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
                      <div className="max-h-[480px] overflow-y-auto rounded-lg border border-white/10 bg-[#070a0f]">
                        <div className="relative w-full">
                          <img
                            src={`data:image/png;base64,${auditResult.annotated_image_base64}`}
                            alt="Computer-vision annotated screenshot showing agent issues"
                            onLoad={(e) => {
                              const img = e.currentTarget;
                              setImgDims({
                                width: img.naturalWidth,
                                height: img.naturalHeight,
                              });
                            }}
                            className="block w-full"
                          />

                          {imgDims.width > 0 &&
                            imgDims.height > 0 &&
                            pinnedIssues.map((issue) => {
                              const [x, y, w, h] = issue.bbox;
                              const leftPct = Math.max(
                                2,
                                Math.min(98, ((x + w / 2) / imgDims.width) * 100)
                              );
                              const topPct = Math.max(
                                2,
                                Math.min(98, ((y + h / 2) / imgDims.height) * 100)
                              );
                              const isActive = activeIssueId === issue.id;
                              return (
                                <button
                                  key={issue.id}
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    handleSelectPin(issue);
                                  }}
                                  onMouseEnter={() => setActiveIssueId(issue.id)}
                                  title={`#${issue.pinNumber} [${issue.severity}] ${getCategoryLabel(issue.category)}`}
                                  aria-label={`Inspect issue #${issue.pinNumber}: ${getCategoryLabel(issue.category)}`}
                                  style={{
                                    left: `${leftPct}%`,
                                    top: `${topPct}%`,
                                  }}
                                  className={`absolute flex h-6 w-6 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border text-[11px] font-bold shadow-lg transition-transform ${
                                    PIN_STYLES[issue.severity]
                                  } ${
                                    isActive
                                      ? "z-30 scale-125 ring-4 ring-white/40"
                                      : "z-20 hover:scale-110"
                                  }`}
                                >
                                  {issue.pinNumber}
                                </button>
                              );
                            })}
                        </div>
                      </div>
                    </VStack>
                  </div>
                )}
              </VStack>

              {/* 4. Scannable Issue Cards with 1-Click "Copy Fix" */}
              <VStack
                gap={4}
                className="rounded-xl border border-white/10 bg-[#0d1219]/95 p-6 backdrop-blur-md"
              >
                <HStack justify="between" align="center" wrap="wrap" gap={3}>
                  <VStack gap={0.5}>
                    <Heading level={2}>Detected Visual Issues</Heading>
                    <Text type="supporting" color="secondary" size="sm">
                      Hover or click any issue to highlight its Spatial Pin above, or copy a
                      structured fix spec directly into a ticket.
                    </Text>
                  </VStack>

                  <DarkSegmentedControl
                    ariaLabel="Filter issues by severity"
                    value={severityFilter}
                    options={severityOptions}
                    onChange={setSeverityFilter}
                  />
                </HStack>

                {filteredIssues.length === 0 ? (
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
                ) : (
                  <div className="flex flex-col gap-3">
                    {filteredIssues.map((issue) => {
                      const isActive = activeIssueId === issue.id;
                      const copyId = `fix-${issue.id}`;
                      return (
                        <div
                          key={issue.id}
                          ref={(el) => {
                            issueCardRefs.current[issue.id] = el;
                          }}
                          onMouseEnter={() => setActiveIssueId(issue.id)}
                          onClick={() => setActiveIssueId(issue.id)}
                          className={`rounded-xl border p-4 transition-all ${
                            isActive
                              ? "border-sky-400/50 bg-slate-900/90 shadow-[0_0_0_1px_rgba(56,189,248,0.2)]"
                              : "border-white/10 bg-[#0b1017]/90 hover:border-white/20"
                          }`}
                        >
                          <div className="flex flex-wrap items-start justify-between gap-3">
                            <div className="flex min-w-0 flex-1 flex-col gap-1.5">
                              <div className="flex flex-wrap items-center gap-2">
                                {issue.pinNumber !== null && (
                                  <span
                                    className={`inline-flex h-5 w-5 items-center justify-center rounded-full border text-[11px] font-bold ${PIN_STYLES[issue.severity]}`}
                                  >
                                    {issue.pinNumber}
                                  </span>
                                )}
                                <Badge
                                  label={issue.severity}
                                  variant={SEVERITY_BADGE[issue.severity]}
                                />
                                <Text weight="semibold">
                                  {getCategoryLabel(issue.category)}
                                </Text>
                                {hasSpatialBbox(issue.bbox) && (
                                  <span className="font-mono text-xs tabular-nums text-slate-500">
                                    x={issue.bbox[0]}, y={issue.bbox[1]} (
                                    {issue.bbox[2]}×{issue.bbox[3]}px)
                                  </span>
                                )}
                              </div>

                              <Text size="sm">
                                {formatIssueDescription(issue.description)}
                              </Text>

                              <p className="text-xs leading-relaxed text-sky-300/90">
                                <span className="font-semibold text-slate-300">
                                  Fix:{" "}
                                </span>
                                {getRecommendedFix(issue.category)}
                              </p>
                            </div>

                            <Button
                              label={copiedKey === copyId ? "Copied!" : "Copy Fix"}
                              variant="secondary"
                              size="sm"
                              onClick={(e) => {
                                e.stopPropagation();
                                handleCopy(
                                  copyId,
                                  buildFixSpec(auditedUrl, issue)
                                );
                              }}
                            />
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </VStack>

              {/* 5. Unified Tabbed "Deploy Bundle" Card */}
              {activeArtifact && (
                <VStack
                  gap={4}
                  className="rounded-xl border border-white/10 bg-[#0d1219]/95 p-6 backdrop-blur-md"
                >
                  <HStack justify="between" align="center" wrap="wrap" gap={3}>
                    <VStack gap={0.5}>
                      <Heading level={2}>Deploy Bundle</Heading>
                      <Text type="supporting" color="secondary" size="sm">
                        {activeArtifact.description}
                      </Text>
                    </VStack>

                    <HStack gap={2} wrap="wrap">
                      <Button
                        label={
                          copiedKey === "engineering-ticket"
                            ? "Ticket Copied!"
                            : "Copy Engineering Ticket"
                        }
                        variant="secondary"
                        size="sm"
                        onClick={() =>
                          handleCopy(
                            "engineering-ticket",
                            buildEngineeringTicket(
                              auditedUrl,
                              viewport,
                              auditResult
                            ),
                            2000
                          )
                        }
                      />
                      <Button
                        label={
                          copiedKey === `artifact-${activeArtifact.key}`
                            ? "Copied!"
                            : "Copy"
                        }
                        variant="secondary"
                        size="sm"
                        onClick={() =>
                          handleCopy(
                            `artifact-${activeArtifact.key}`,
                            activeArtifact.content
                          )
                        }
                      />
                      <Button
                        label={`Download ${activeArtifact.filename}`}
                        variant="primary"
                        size="sm"
                        onClick={() =>
                          downloadFile(
                            activeArtifact.filename,
                            activeArtifact.content,
                            activeArtifact.mimeType
                          )
                        }
                      />
                    </HStack>
                  </HStack>

                  <DarkSegmentedControl
                    ariaLabel="Select deploy artifact"
                    value={artifactTab}
                    options={artifactTabOptions}
                    onChange={setArtifactTab}
                  />

                  <CodeBlock
                    title={activeArtifact.filename}
                    code={activeArtifact.content}
                    language={activeArtifact.language}
                    width="100%"
                    hasLineNumbers
                    hasCopyButton={false}
                    maxHeight={400}
                  />
                </VStack>
              )}
            </VStack>
          )}
        </VStack>
      </main>
    </>
  );
}
