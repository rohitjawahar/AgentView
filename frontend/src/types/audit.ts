export type Viewport = "desktop" | "mobile";
export type IssueSeverity = "P0" | "P1" | "P2";

export type VisualIssue = {
  severity: IssueSeverity;
  category: string;
  description: string;
  bbox: number[];
};

export type AgentArtifacts = {
  llms_txt: string;
  markdown_mirror: string;
  json_ld_product: string;
};

export type AuditResponse = {
  overall_score: number;
  visual_score: number;
  comprehension_score: number;
  original_image_base64: string;
  annotated_image_base64: string;
  issues: VisualIssue[];
  artifacts: AgentArtifacts;
};
