/**
 * What a visitor's report holds. Shared by the form (ui/reportDialog.ts), the
 * Worker that stores it (report-worker.ts) and the admin's Reports tab.
 */

export interface SpecReportInput {
  kind: "spec";
  product: string;
  category: string;
  /** A schema field name, or one of OTHER_FIELDS. */
  field: string;
  /** What the page showed for the field, "" when it was not listed. */
  shown: string;
  /** The value the visitor says is right. */
  fix: string;
  source: string;
  note: string;
}

export interface BugReportInput {
  kind: "bug";
  note: string;
  /** Path and query of the page the visitor was on. */
  page: string;
  /** Browser, window size and display settings, as the form tells the visitor. */
  device: string;
}

export type ReportInput = SpecReportInput | BugReportInput;

export type StoredReport = ReportInput & {
  id: string;
  /** ISO time the report arrived. */
  at: string;
  /** ISO time it was marked handled in the admin console. */
  done?: string;
};

/** Longest text kept per field. The form's inputs stop at the same lengths. */
export const REPORT_LIMITS = {
  product: 200,
  category: 40,
  field: 60,
  shown: 300,
  fix: 200,
  source: 500,
  note: 1000,
  page: 300,
  device: 400,
} as const;

/** Things on a product page that are not spec fields. */
export const OTHER_FIELDS = ["_price", "_name", "_image", "_other"] as const;
export type OtherField = (typeof OTHER_FIELDS)[number];
