import type { ProjectMeta } from "./types";

export const FALLBACK_PROJECT_META: ProjectMeta = {
  org: "acme",
  name: "codebase-ai",
  fullName: "acme/codebase-ai",
  suiteName: "codebase-ai-core",
  suiteVersion: "v2.4",
  defaultBranch: "main",
  baselineSha: null,
};

export const CITATION_SCHEMA_V2 = `{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "CitationPayload.v2",
  "type": "object",
  "required": ["answer", "citations", "confidence"],
  "additionalProperties": false,
  "properties": {
    "answer": { "type": "string", "minLength": 12 },
    "confidence": { "type": "number", "minimum": 0, "maximum": 1 },
    "citations": {
      "type": "array",
      "minItems": 1,
      "items": {
        "type": "object",
        "required": ["file_path", "symbol_kind", "line_range"],
        "additionalProperties": false,
        "properties": {
          "file_path": { "type": "string" },
          "symbol_kind": { "enum": ["function", "class", "method", "type"] },
          "line_range": {
            "type": "array",
            "prefixItems": [{ "type": "integer" }, { "type": "integer" }],
            "minItems": 2,
            "maxItems": 2
          }
        }
      }
    }
  }
}`;

export const REFACTOR_PLAN_SCHEMA = `{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "RefactorPlan.v1",
  "type": "object",
  "required": ["summary", "affected_files", "risk_level", "steps"],
  "additionalProperties": false,
  "properties": {
    "summary": { "type": "string" },
    "risk_level": { "enum": ["low", "medium", "high"] },
    "affected_files": {
      "type": "array",
      "minItems": 1,
      "items": { "type": "string" }
    },
    "steps": {
      "type": "array",
      "minItems": 1,
      "items": { "type": "string" }
    }
  }
}`;

export const SECURITY_AUDIT_SCHEMA = `{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "SecurityAuditFinding.v1",
  "type": "object",
  "required": ["vulnerable", "cwe", "remediation", "evidence_file"],
  "properties": {
    "vulnerable": { "type": "boolean" },
    "cwe": { "type": "string" },
    "evidence_file": { "type": "string" },
    "remediation": { "type": "string" }
  }
}`;
