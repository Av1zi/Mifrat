import ivory from "../assets/vendors/ivory.webp";
import ksp from "../assets/vendors/ksp.webp";
import onepc from "../assets/vendors/onepc.webp";
import tms from "../assets/vendors/tms.webp";
import yahav from "../assets/vendors/yahav.webp";
import { vendorLabel } from "../i18n";
import { html, type Html } from "./html";

const KNOWN = new Set(["tms", "onepc", "ivory", "yahav", "ksp", "plonter"]);

/** CSS key for a vendor's colour tokens (--v-<key>); "1pc" is an alias. */
export function vendorKey(vendor: string): string {
  const id = vendor.toLowerCase() === "1pc" ? "onepc" : vendor.toLowerCase();
  return KNOWN.has(id) ? id : "other";
}

const LOGOS: Record<string, string> = { tms, onepc, ivory, yahav, ksp };

export function vendorDot(vendor: string): Html {
  return html`<span class="vdot vdot--${vendorKey(vendor)}" aria-hidden="true"></span>`;
}

/** Coloured dot + vendor name. */
export function vendorTag(vendor: string): Html {
  return html`<span class="vtag">${vendorDot(vendor)}<span>${vendorLabel(vendor)}</span></span>`;
}

/** The store's logo on a white tile, or its initials when we have no logo. Decorative: always pair it with the name. */
export function vendorLogo(vendor: string): Html {
  const key = vendorKey(vendor);
  const src = LOGOS[key];
  return html`<span class="vlogo" aria-hidden="true">${src ? html`<img src="${src}" alt="">` : vendorLabel(vendor).slice(0, 3).toUpperCase()}</span>`;
}

/** One dot per vendor that sells the part (list rows). */
export function vendorDots(vendors: string[]): Html {
  return html`<span class="vdots" title="${vendors.map(vendorLabel).join(", ")}">${vendors.map(vendorDot)}<span class="vdots__n">${vendors.length}</span></span>`;
}
