import { t } from "../i18n";
import { setPageTitle } from "../titles";
import type { Lang } from "../types";
import { legalContact, renderLegalPage } from "./legal";

export function renderAccessibility(container: HTMLElement, lang: Lang): void {
  const he = lang === "he";
  const title = t(lang, "accessibilityTitle");
  setPageTitle(lang, title);

  const body = he
    ? `
      <p>באתר יש קישור לדילוג לתוכן הראשי, ממשק בעברית ובאנגלית, תצוגה בהירה וכהה ופריסה למסכים קטנים.</p>
      <h2>דיווח על בעיית נגישות</h2>
      <p>אם נתקלתם בקושי להשתמש באתר או שאתם צריכים את המידע בפורמט אחר, כתבו למפעיל האתר בכתובת ${legalContact}. אם אפשר, צרפו את כתובת העמוד ותארו מה ניסיתם לעשות ואיפה נתקלתם בקושי.</p>`
    : `
      <p>The site has a skip-to-content link, Hebrew and English interfaces, light and dark modes, and layouts for small screens.</p>
      <h2>Report an accessibility issue</h2>
      <p>If you have trouble using the site or need the information in another format, email the site operator at ${legalContact}. If you can, include the page address, what you were trying to do, and where you ran into trouble.</p>`;

  renderLegalPage(container, lang, title, he ? "נגישות באתר מפרט" : "Accessibility on Mifrat", body);
}
