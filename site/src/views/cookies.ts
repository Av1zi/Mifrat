import { t } from "../i18n";
import { privacyHash } from "../state";
import { setPageTitle } from "../titles";
import type { Lang } from "../types";
import { renderLegalPage } from "./legal";

export function renderCookies(container: HTMLElement, lang: Lang): void {
  const he = lang === "he";
  const title = t(lang, "cookiesTitle");
  setPageTitle(lang, title);

  const body = he
    ? `
      <h2>אחסון מקומי בדפדפן</h2>
      <p>מפרט משתמש באחסון המקומי של הדפדפן כדי לזכור העדפות ועבודה בין ביקורים.</p>
      <ul>
        <li><code>mifrat:lang</code> שפה</li>
        <li><code>mifrat:currency</code> מטבע</li>
        <li><code>mifrat:region</code> תצוגת מחירים רגילה או אילת</li>
        <li><code>mifrat:build</code> טיוטת בנייה</li>
        <li><code>mifrat:part-names</code> שמות החלקים שבבנייה, למקרה שחלק יורד מהקטלוג</li>
        <li><code>mifrat:theme</code> מצב בהיר או כהה</li>
        <li><code>mifrat:view</code> תצוגת רשימה</li>
        <li><code>mifrat:notice</code> הודעת חנויות שהסתרתם</li>
        <li><code>mifrat:compare</code> מוצרים שסומנו להשוואה</li>
        <li><code>mifrat:saved</code> מוצרים שמורים</li>
        <li><code>mifrat:builds</code> רשימות חלקים שמורות</li>
        <li><code>mifrat:fx:ils-usd</code> שער חליפין לשימוש חוזר עד סוף יום העדכון לפי UTC</li>
        <li><code>mifrat:visit</code> תאריך היום האחרון שבו הדפדפן נספר בסטטיסטיקה האנונימית</li>
        <li><code>mifrat:activity</code> המוצרים וקישורי המפרט שכבר נספרו ביום האחרון שבו ביקרתם, ומועד הדיווח האחרון, כדי שלא ייספרו פעמיים</li>
      </ul>
      <p>אפשר לנקות את נתוני האתר דרך הגדרות הדפדפן. הניקוי מסיר העדפות, טיוטות, סימוני השוואה ורשימות שמורות במכשיר.</p>

      <h2>עוגיות תשתית</h2>
      <p>ממשק האתר אינו מגדיר עוגיות ואינו כולל סקריפטים למעקב פרסומי או כלי מדידה של צד שלישי. הסטטיסטיקה האנונימית שלנו אינה משתמשת בעוגיות. Cloudflare, ספקית האירוח והאבטחה, עשויה להציב עוגיות אבטחה כמו <code>__cf_bm</code> כאשר מופעלת הגנה מפני בוטים. מידע על בקשות רשת ויומני תפעול מופיע ב<a href="${privacyHash()}">מדיניות הפרטיות</a>.</p>`
    : `
      <h2>Browser storage</h2>
      <p>Mifrat uses your browser's local storage to remember preferences and work between visits.</p>
      <ul>
        <li><code>mifrat:lang</code> language</li>
        <li><code>mifrat:currency</code> currency</li>
        <li><code>mifrat:region</code> regular or Eilat price view</li>
        <li><code>mifrat:build</code> build draft</li>
        <li><code>mifrat:part-names</code> names of the parts in your build, in case one leaves the catalog</li>
        <li><code>mifrat:theme</code> light or dark mode</li>
        <li><code>mifrat:view</code> list layout</li>
        <li><code>mifrat:notice</code> store notice you dismissed</li>
        <li><code>mifrat:compare</code> parts marked for comparison</li>
        <li><code>mifrat:saved</code> saved parts</li>
        <li><code>mifrat:builds</code> saved parts lists</li>
        <li><code>mifrat:fx:ils-usd</code> exchange rate reused through the end of its UTC update day</li>
        <li><code>mifrat:visit</code> date of the last day this browser was counted in the anonymous statistics</li>
        <li><code>mifrat:activity</code> parts and build links already counted on the last day you visited, and the time of the last report, so they are not counted twice</li>
      </ul>
      <p>You can clear site data in your browser settings. This removes preferences, drafts, comparison selections and saved lists from this device.</p>

      <h2>Infrastructure cookies</h2>
      <p>The site interface sets no cookies and includes no advertising scripts or third-party analytics. Our anonymous statistics do not use cookies. Cloudflare, our hosting and security provider, may set security cookies such as <code>__cf_bm</code> when bot protection is enabled. See the <a href="${privacyHash()}">Privacy Policy</a> for details on network requests and operational logs.</p>`;

  renderLegalPage(container, lang, title, he ? "אחסון בדפדפן ועוגיות אבטחה" : "Browser storage and security cookies", body);
}
