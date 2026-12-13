export type Viewport = "desktop" | "mobile";

export type IssueSeverity = "P0" | "P1" | "P2";

export interface AuditRequest {
  url: string;
  viewport: Viewport;
}

export interface VisualIssue {
  severity: IssueSeverity;
  category: string;
  description: string;
  bbox: number[];
}

export interface AgentArtifacts {
  llms_txt: string;
  markdown_mirror: string;
  json_ld_product: string;
}

export interface AuditResponse {
  overall_score: number;
  visual_score: number;
  comprehension_score: number;
  original_image_base64: string;
  annotated_image_base64: string;
  issues: VisualIssue[];
  artifacts: AgentArtifacts;
}
