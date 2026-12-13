"use client";

import { useMemo, useState } from "react";
import { AppShell } from "@astryxdesign/core/AppShell";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { CodeBlock } from "@astryxdesign/core/CodeBlock";
import { Divider } from "@astryxdesign/core/Divider";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import {
  SegmentedControl,
  SegmentedControlItem,
} from "@astryxdesign/core/SegmentedControl";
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
import { useColorMode } from "@/components/AstryxThemeProvider";
import type {
  AuditResponse,
  IssueSeverity,
  Viewport,
} from "@/types/audit";

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

type AuditTab = "vision" | "artifacts";
type SeverityFilter = "ALL" | IssueSeverity;

type IndexedIssue = {
  id: string;
  severity: IssueSeverity;
  category: string;
  description: string;
  bbox: number[];
};

function scoreVariant(score: number): "success" | "warning" | "error" {
  if (score >= 80) return "success";
  if (score >= 50) return "warning";
  return "error";
}

function scoreLabel(score: number): string {
  if (score >= 80) return "Agent-Ready";
  if (score >= 50) return "Needs Attention";
  return "Critical Blockers";
}

function severityBadgeVariant(
  severity: IssueSeverity
): "error" | "warning" | "info" {
  if (severity === "P0") return "error";
  if (severity === "P1") return "warning";
  return "info";
}

function downloadTextFile(filename: string, content: string, mimeType: string) {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

interface ScoreKpiCardProps {
  title: string;
  subtitle: string;
  score: number | null;
}

function ScoreKpiCard({ title, subtitle, score }: ScoreKpiCardProps) {
  const variant = score === null ? "neutral" : scoreVariant(score);
  const badgeText = score === null ? "Pending" : scoreLabel(score);

  return (
    <Card padding={4} elevation="low">
      <VStack gap={3}>
        <HStack justify="between" align="center" gap={2}>
          <Text type="label" color="secondary">
            {title}
          </Text>
          <Badge label={badgeText} variant={variant} />
        </HStack>

        <HStack align="end" gap={1}>
          <Heading level={2} type="display-2">
            {score === null ? "—" : score}
          </Heading>
          <Text type="supporting" color="secondary">
            / 100
          </Text>
        </HStack>

        <ProgressBar
          label={title}
          isLabelHidden
          value={score ?? 0}
          max={100}
          variant={variant}
        />

        <Text type="supporting" color="secondary">
          {subtitle}
        </Text>
      </VStack>
    </Card>
  );
}

interface ArtifactCardProps {
  title: string;
  filename: string;
  description: string;
  language: string;
  mimeType: string;
  content: string;
}

function ArtifactCard({
  title,
  filename,
  description,
  language,
  mimeType,
  content,
}: ArtifactCardProps) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(content);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };

  const handleDownload = () => {
    downloadTextFile(filename, content, mimeType);
  };

  return (
    <Card padding={4} elevation="low">
      <VStack gap={3}>
        <HStack justify="between" align="center" wrap="wrap" gap={3}>
          <VStack gap={1}>
            <Heading level={3}>{title}</Heading>
            <Text type="supporting" color="secondary">
              {description}
            </Text>
          </VStack>

          <HStack gap={2}>
            <Button
              label={copied ? "Copied!" : "Copy"}
              variant="secondary"
              size="sm"
              onClick={handleCopy}
            />
            <Button
              label={`Download ${filename}`}
              variant="primary"
              size="sm"
              onClick={handleDownload}
            />
          </HStack>
        </HStack>

        <CodeBlock
          title={filename}
          code={content}
          language={language}
          width="100%"
          hasLineNumbers
          hasCopyButton
          maxHeight={380}
        />
      </VStack>
    </Card>
  );
}

export function AgentViewDashboard() {
  const { mode, toggleMode } = useColorMode();

  const [urlInput, setUrlInput] = useState("https://example.com");
  const [viewport, setViewport] = useState<Viewport>("desktop");
  const [activeTab, setActiveTab] = useState<AuditTab>("vision");
  const [severityFilter, setSeverityFilter] = useState<SeverityFilter>("ALL");

  const [isLoading, setIsLoading] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [auditResult, setAuditResult] = useState<AuditResponse | null>(null);
  const [auditedUrl, setAuditedUrl] = useState<string | null>(null);

  const indexedIssues: IndexedIssue[] = useMemo(() => {
    if (!auditResult) return [];
    return auditResult.issues.map((issue, idx) => ({
      ...issue,
      id: `${issue.severity}-${issue.category}-${idx}`,
    }));
  }, [auditResult]);

  const severityCounts = useMemo(() => {
    const counts = { P0: 0, P1: 0, P2: 0 };
    for (const issue of indexedIssues) {
      counts[issue.severity] += 1;
    }
    return counts;
  }, [indexedIssues]);

  const filteredIssues = useMemo(() => {
    if (severityFilter === "ALL") return indexedIssues;
    return indexedIssues.filter((issue) => issue.severity === severityFilter);
  }, [indexedIssues, severityFilter]);

  const handleRunAudit = async () => {
    const trimmed = urlInput.trim();
    if (!trimmed) {
      setErrorMessage("Please enter a valid public HTTP(S) URL to audit.");
      return;
    }

    const normalizedUrl = /^https?:\/\//i.test(trimmed)
      ? trimmed
      : `https://${trimmed}`;

    setIsLoading(true);
    setErrorMessage(null);

    try {
      const response = await fetch(`${API_BASE_URL}/api/audit`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url: normalizedUrl,
          viewport,
        }),
      });

      if (!response.ok) {
        let detail = `Audit request failed with status ${response.status}.`;
        try {
          const errPayload = (await response.json()) as { detail?: string };
          if (errPayload.detail) {
            detail = errPayload.detail;
          }
        } catch {
          // Keep default status error message
        }
        throw new Error(detail);
      }

      const data = (await response.json()) as AuditResponse;
      setAuditResult(data);
      setAuditedUrl(normalizedUrl);
      setSeverityFilter("ALL");
    } catch (err) {
      const msg =
        err instanceof Error
          ? err.message
          : "Unable to connect to the AgentView backend API.";
      setErrorMessage(msg);
    } finally {
      setIsLoading(false);
    }
  };

  const issueColumns: TableColumn<IndexedIssue>[] = [
    {
      key: "severity",
      header: "Severity",
      width: pixel(104),
      renderCell: (row: IndexedIssue) => (
        <Badge
          label={row.severity}
          variant={severityBadgeVariant(row.severity)}
        />
      ),
    },
    {
      key: "category",
      header: "Category",
      width: pixel(210),
      renderCell: (row: IndexedIssue) => (
        <Text type="code" size="sm">
          {row.category}
        </Text>
      ),
    },
    {
      key: "description",
      header: "Agent Impact",
      width: proportional(1),
      renderCell: (row: IndexedIssue) => <Text>{row.description}</Text>,
    },
    {
      key: "bbox",
      header: "Bounding Box [x, y, w, h]",
      width: pixel(190),
      renderCell: (row: IndexedIssue) => (
        <Text type="code" size="sm" hasTabularNumbers>
          [{row.bbox.join(", ")}]
        </Text>
      ),
    },
  ];

  return (
    <AppShell height="auto" contentPadding={6}>
      <VStack gap={6} maxWidth={1280} width="100%" className="mx-auto">
        {/* Header */}
        <HStack justify="between" align="center" wrap="wrap" gap={4}>
          <VStack gap={1}>
            <HStack align="center" gap={2}>
              <Heading level={1}>AgentView</Heading>
              <Badge label="AI Agent Auditor" variant="info" />
            </HStack>
            <Text color="secondary">
              Diagnose vision-agent navigation blockers and generate spec-compliant
              /llms.txt, Markdown mirrors, and schema.org Product JSON-LD.
            </Text>
          </VStack>

          <HStack align="center" gap={2}>
            <Button
              label={mode === "light" ? "Dark Mode" : "Light Mode"}
              variant="secondary"
              size="sm"
              onClick={toggleMode}
            />
          </HStack>
        </HStack>

        {/* Audit Controls Bar */}
        <Card padding={4} elevation="low">
          <VStack gap={3}>
            <HStack align="end" wrap="wrap" gap={3}>
              <StackItem size="fill">
                <TextInput
                  type="url"
                  label="Target Page URL"
                  placeholder="https://example.com/product"
                  value={urlInput}
                  onChange={(val) => setUrlInput(val)}
                  onEnter={handleRunAudit}
                  hasClear
                  isDisabled={isLoading}
                  width="100%"
                />
              </StackItem>

              <VStack gap={1}>
                <Text type="label" color="secondary">
                  Viewport
                </Text>
                <SegmentedControl
                  label="Target viewport"
                  value={viewport}
                  onChange={(val) => setViewport(val as Viewport)}
                  isDisabled={isLoading}
                >
                  <SegmentedControlItem value="desktop" label="Desktop" />
                  <SegmentedControlItem value="mobile" label="Mobile" />
                </SegmentedControl>
              </VStack>

              <Button
                label={isLoading ? "Auditing..." : "Run Agent Audit"}
                variant="primary"
                isLoading={isLoading}
                onClick={handleRunAudit}
              />
            </HStack>

            {isLoading && (
              <VStack gap={1}>
                <ProgressBar
                  label="Running Playwright render, OpenCV/EasyOCR vision checks, and metadata extraction"
                  isIndeterminate
                  variant="accent"
                />
                <Text type="supporting" color="secondary">
                  Capturing {viewport} viewport screenshot, running visual legibility
                  checks, and generating structured artifacts...
                </Text>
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
        </Card>

        {/* Top KPI Row */}
        <Grid columns={{ minWidth: 260, max: 3 }} gap={4}>
          <ScoreKpiCard
            title="Overall Agent-Readiness Score"
            subtitle="50% Visual Navigation + 50% Product Comprehension"
            score={auditResult ? auditResult.overall_score : null}
          />
          <ScoreKpiCard
            title="Visual Navigation Score"
            subtitle="Contrast, click target sizing, modal occlusion, and OCR labeling"
            score={auditResult ? auditResult.visual_score : null}
          />
          <ScoreKpiCard
            title="Product Comprehension Score"
            subtitle="/llms.txt validity, JSON-LD Product/Offer, headings, and pricing facts"
            score={auditResult ? auditResult.comprehension_score : null}
          />
        </Grid>

        {/* Results Area */}
        {!auditResult ? (
          <Card padding={6} elevation="none">
            <EmptyState
              title="Ready to audit a page"
              description="Enter any public URL above, select Desktop (1440×900) or Mobile (390×844), and click Run Agent Audit to inspect visual blockers and generate AI-ready artifacts."
              actions={
                <Button
                  label="Run Agent Audit"
                  variant="primary"
                  onClick={handleRunAudit}
                  isLoading={isLoading}
                />
              }
            />
          </Card>
        ) : (
          <VStack gap={4}>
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
                        severityCounts.P0 > 0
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
                {/* Side-by-side Original vs CV-Annotated Screenshots */}
                <Grid columns={{ minWidth: 340, max: 2 }} gap={4}>
                  <Card padding={4} elevation="low">
                    <VStack gap={3}>
                      <HStack justify="between" align="center">
                        <Heading level={3}>Original Screenshot</Heading>
                        <Badge
                          label={viewport === "desktop" ? "1440×900" : "390×844"}
                          variant="neutral"
                        />
                      </HStack>
                      {auditResult.original_image_base64 ? (
                        <img
                          src={`data:image/png;base64,${auditResult.original_image_base64}`}
                          alt="Original captured page screenshot"
                          className="w-full rounded border object-contain"
                        />
                      ) : (
                        <EmptyState
                          title="Original screenshot unavailable"
                          isCompact
                        />
                      )}
                    </VStack>
                  </Card>

                  <Card padding={4} elevation="low">
                    <VStack gap={3}>
                      <HStack justify="between" align="center" wrap="wrap" gap={2}>
                        <Heading level={3}>CV-Annotated Agent View</Heading>
                        <HStack gap={1}>
                          <Badge label={`P0: ${severityCounts.P0}`} variant="error" />
                          <Badge label={`P1: ${severityCounts.P1}`} variant="warning" />
                          <Badge label={`P2: ${severityCounts.P2}`} variant="info" />
                        </HStack>
                      </HStack>
                      <img
                        src={`data:image/png;base64,${auditResult.annotated_image_base64}`}
                        alt="Computer-vision annotated screenshot showing agent issues"
                        className="w-full rounded border object-contain"
                      />
                    </VStack>
                  </Card>
                </Grid>

                <Divider />

                {/* Filterable P0 / P1 / P2 Issue Table */}
                <VStack gap={3}>
                  <HStack justify="between" align="center" wrap="wrap" gap={3}>
                    <VStack gap={0.5}>
                      <Heading level={2}>Detected Visual Issues</Heading>
                      <Text type="supporting" color="secondary">
                        Prioritized navigation blockers detected across DOM geometry,
                        WCAG contrast, and OCR legibility.
                      </Text>
                    </VStack>

                    <SegmentedControl
                      label="Filter issues by severity"
                      value={severityFilter}
                      onChange={(val) =>
                        setSeverityFilter(val as SeverityFilter)
                      }
                      size="sm"
                    >
                      <SegmentedControlItem
                        value="ALL"
                        label={`All (${indexedIssues.length})`}
                      />
                      <SegmentedControlItem
                        value="P0"
                        label={`P0 (${severityCounts.P0})`}
                      />
                      <SegmentedControlItem
                        value="P1"
                        label={`P1 (${severityCounts.P1})`}
                      />
                      <SegmentedControlItem
                        value="P2"
                        label={`P2 (${severityCounts.P2})`}
                      />
                    </SegmentedControl>
                  </HStack>

                  <Table
                    data={filteredIssues}
                    columns={issueColumns}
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
                <ArtifactCard
                  title="Spec-Compliant /llms.txt"
                  filename="llms.txt"
                  description="Place at your site root (/llms.txt) to give LLMs and AI agents a structured index of your product and docs."
                  language="markdown"
                  mimeType="text/plain;charset=utf-8"
                  content={auditResult.artifacts.llms_txt}
                />

                <ArtifactCard
                  title="Clean Markdown Mirror"
                  filename="page-mirror.md"
                  description="Distraction-free Markdown representation of extracted product value prop, features, and pricing."
                  language="markdown"
                  mimeType="text/markdown;charset=utf-8"
                  content={auditResult.artifacts.markdown_mirror}
                />

                <ArtifactCard
                  title="JSON-LD Product / SoftwareApplication Schema"
                  filename="product-schema.json"
                  description="Embed inside <script type='application/ld+json'> so agentic crawlers extract structured offers without hallucination."
                  language="json"
                  mimeType="application/ld+json;charset=utf-8"
                  content={auditResult.artifacts.json_ld_product}
                />
              </VStack>
            )}
          </VStack>
        )}
      </VStack>
    </AppShell>
  );
}
