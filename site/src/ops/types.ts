// Shapes of data/ops/*.json (scraper/ops/report.py, SCHEMA_VERSION 1).
// Shared by the admin page and the Worker's alert cron.

export const OPS_SCHEMA = 1;

export interface OpsVendor {
  id: string;
  label: string;
  host: "home" | "cloud";
  active: boolean;
  min_rows: number;
  due_utc: string;
  dropped: string | null;
  /** Owner-reviewed collection pause; absent in older reports. Not dropped. */
  paused?: string | null;
}

export interface OpsCrawl {
  vendor: string;
  file_day: string;
  start: string;
  end: string;
  rows: number;
  keys: number;
  crawls_in_file: number;
  misfiled: boolean;
  outside_window: boolean;
  suspect: string | null;
  baseline: boolean;
  onboarding: boolean;
  new: number;
  missing: number;
  gone: number;
  returned: number;
  price_changes: number;
}

export interface OpsCatalogVendor {
  listings: number;
  stale: number;
  last_seen: string | null;
}

export interface OpsCategoryDetail {
  products: number;
  /** Products each vendor offers in this category. */
  by_vendor: Record<string, number>;
  /** Products sold by 1, 2, 3+ vendors. */
  sellers: { "1": number; "2": number; "3+": number };
  in_stock: number;
  min_price: number | null;
  max_price: number | null;
}

export interface OpsCatalog {
  generated_at: string | null;
  products: number;
  listings: number;
  skipped_vendors: string[];
  review_queue: number | null;
  vendors: Record<string, OpsCatalogVendor>;
  categories: Record<string, number>;
  /** Added in the Nov 13 report; absent in older status files. */
  category_detail?: Record<string, OpsCategoryDetail>;
  qa: Record<string, number>;
  qa_summary?: {
    open_product_fields: number;
    audit_only_spec_comparisons?: number;
    reopened_reviews: number;
    legacy_unverified: number;
    sampled_open_by_kind: Record<string, number>;
    trends?: {
      previous_generated_at: string | null;
      families: {
        category: string;
        field: string;
        applicable: number;
        audited: number;
        counts: Partial<Record<string, number | null>>;
        per_1000: Partial<Record<string, number | null>>;
      }[];
    };
    audit?: {
      published_decisions: number;
      wrong_published: number | null;
      automatic_closures: number;
      false_closures: number | null;
      identity_pairs: number;
      incorrect_merges: number | null;
      missed_merges: number | null;
    };
    critical?: { key: string; title: string; detail: string }[];
  } | null;
  spec_counts: Record<string, number>;
  /** Optional channels are distinct from regular listing health. */
  eilat?: Record<
    string,
    {
      state: string;
      last_seen: string | null;
        measurements?: {
          listing_count?: number;
          attempted_count?: number;
          checked_count?: number;
          priced_count?: number;
          fresh_price_count?: number;
          detail_matches?: number;
          [key: string]: string | number | undefined;
        };
      /** Still scheduled/awaited; the daily report warns while it is paused. */
      paused?: string;
      /** Retired channel: dated reason kept, but no daily warning. */
      dropped?: string;
    }
  >;
}

export interface OpsStatus {
  schema: number;
  generated_at: string;
  window_days: number;
  vendors: OpsVendor[];
  first_snapshot: Record<string, string>;
  crawls: Record<string, OpsCrawl[]>;
  catalog: OpsCatalog;
}

/** data/ops/checks.json (scripts/run_checks.py, its own SCHEMA_VERSION 1). */
export const CHECKS_SCHEMA = 1;

export interface OpsCheck {
  name: string;
  /** code / integrity block the publish; quality only warns. */
  level: "code" | "integrity" | "quality";
  title: string;
  status: "pass" | "warn" | "fail";
  exit: number;
  seconds: number;
  /** When this result started (ISO), carried across runs; null on a pass. */
  since: string | null;
  /** Scrape nights the result has been open, this one included. */
  nights: number;
  /** Last lines of the check's output (empty on a pass). */
  detail: string;
  /** Counts retained independently of the check log's output limit. */
  reasons?: {
    reason: string;
    count: number | null;
    /** Previous report's count for this reason, when python could compare. */
    previous_count?: number;
    budget?: number;
    /** Trend against the previous report. Older reports omit it. */
    trend?: "new" | "persistent" | "changed" | "resolved" | "clear" | "unverified" | "baseline";
    since: string | null;
    nights: number;
  }[];
}

export interface OpsChecks {
  schema: number;
  generated_at: string;
  night: string;
  suite: string;
  escalate_nights: number;
  blocked: boolean;
  checks: OpsCheck[];
}

export type OpsEventType =
  | "new"
  | "gone"
  | "returned"
  | "price"
  | "new_product"
  | "vendor_added"
  | "vendor_lost"
  | "product_gone";

export interface OpsEvent {
  at: string;
  type: OpsEventType;
  vendor?: string;
  key?: string;
  title?: string;
  url?: string;
  price?: number | null;
  old?: number;
  pid?: string;
  product?: string;
  category?: string;
  vendors?: string[];
  last_seen?: string;
  gone_days?: number;
}

export interface OpsAbsent {
  key: string;
  vendor: string;
  state: "missing" | "gone";
  title: string;
  url: string;
  price: number | null;
  last_seen: string;
  since: string;
  pid: string | null;
  product: string;
  category: string;
  product_live: boolean;
}

export interface OpsChanges {
  schema: number;
  generated_at: string;
  event_days: number;
  events: OpsEvent[];
  dropped: Record<string, number>;
  absent: OpsAbsent[];
}
