import { t } from "../i18n";
import { accessibilityHash, cookiesHash, privacyHash } from "../state";
import { setPageTitle } from "../titles";
import type { Lang } from "../types";
import { legalContact, renderLegalPage } from "./legal";

export function renderTerms(container: HTMLElement, lang: Lang): void {
  const he = lang === "he";
  const title = t(lang, "termsTitle");
  setPageTitle(lang, title);

  const body = he
    ? `
      <h2>השוואה ורכישה</h2>
      <p>מפרט הוא כלי עצמאי וחינמי להשוואת מחירי רכיבי מחשב בישראל. שמות הספקים והמותגים מזהים את מקורות ההצעות ואת המוצרים. רכישות, תשלומים, משלוחים, אחריות וביטולים מטופלים מול הספק שממנו רכשתם, לפי תנאיו ובכפוף לדין.</p>

      <h2>מחירים, זמינות ותאימות</h2>
      <p>נתוני המוצרים וההצעות מעודכנים ממקורות חיצוניים ועלולים להיות חלקיים, שגויים או לא מעודכנים. לפני רכישה, בדקו באתר הספק את המחיר הסופי, הזמינות, הסניף ותנאי ההצעה, לרבות משלוח ותנאים למחיר אילת. השוואת התאימות מבוססת על המפרט הזמין ועשויה לסמן מגבלות פיזיות או חשמליות כשיש נתונים מתאימים. בדקו את המידות והדרישות מול היצרן והספק לפני רכישה.</p>

      <h2>קישורים לשיתוף ושימוש בשירות</h2>
      <p>כל מי שיש לו קישור שיתוף יכול לפתוח את רשימת החלקים. קישורים קצרים נשמרים בשרת ללא מועד תפוגה. אין לשבש את פעולת השירות, להציף אותו או לעקוף את מגבלות השימוש שלו.</p>

      <h2>זכויות בתוכן ודיווח על בעיה</h2>
      <p>רישיון GPLv3 במאגר הקוד חל על קוד הפרויקט. הזכויות בשמות מסחריים, בסימני מסחר ובתמונות ובתכנים של צדדים שלישיים שייכות לבעלי הזכויות בהתאמה. אם אתם בעלי זכויות או מייצגים אותם ומבקשים לתקן או להסיר תוכן, כתבו לכתובת ${legalContact} עם כתובת העמוד ותיאור התוכן והזכות הרלוונטית. נבדוק את הפנייה.</p>

      <h2>אחריות ודין חל</h2>
      <p>האתר והמידע בו מוצעים כפי שהם לצורך השוואה ותכנון. למעט אחריות שחלה לפי דין, אין התחייבות לדיוק הנתונים, לתאימות מלאה או לזמינות רציפה של השירות. על השימוש באתר חלים דיני מדינת ישראל. תנאים אלה אינם גורעים מזכויות שהדין אינו מאפשר להתנות עליהן.</p>

      <h2>יצירת קשר</h2>
      <p>לשאלות או לדיווח על מידע שגוי, כתבו לכתובת ${legalContact}. ראו גם את <a href="${privacyHash()}">מדיניות הפרטיות</a>, <a href="${cookiesHash()}">מדיניות העוגיות</a> ו<a href="${accessibilityHash()}">הצהרת הנגישות</a>.</p>`
    : `
      <h2>Comparing and buying</h2>
      <p>Mifrat is a free, independent tool for comparing PC part prices in Israel. Vendor and brand names identify the sources of offers and the products. The vendor you buy from handles purchases, payments, delivery, warranties and cancellations under its terms and applicable law.</p>

      <h2>Prices, availability and compatibility</h2>
      <p>Product and offer data comes from external sources and can be incomplete, inaccurate or out of date. Before buying, check the final price, availability, branch and offer conditions with the vendor, including shipping and Eilat price conditions. Compatibility guidance uses available specifications and may flag physical or electrical limits where the data supports it. Confirm dimensions and requirements with the manufacturer and vendor before purchasing.</p>

      <h2>Share links and use of the service</h2>
      <p>Anyone with a share link can open the parts list. Short links are stored on our server without an expiry date. Do not disrupt or flood the service or bypass its limits.</p>

      <h2>Content rights and reporting issues</h2>
      <p>The GPLv3 license in the source repository applies to the project code. Trade names, trademarks, images and other third-party content belong to their respective rights holders. If you hold or represent rights and want content corrected or removed, email ${legalContact} with the page address and details of the content and the right involved. We will review your request.</p>

      <h2>Liability and governing law</h2>
      <p>The site and its information are provided as is for comparison and planning. Subject to applicable law, we give no warranty of data accuracy, complete compatibility or uninterrupted service. The laws of the State of Israel govern use of the site. These terms preserve rights that cannot be waived under applicable law.</p>

      <h2>Contact</h2>
      <p>For questions or to report inaccurate information, email ${legalContact}. See also our <a href="${privacyHash()}">Privacy Policy</a>, <a href="${cookiesHash()}">Cookie Policy</a> and <a href="${accessibilityHash()}">Accessibility Statement</a>.</p>`;

  renderLegalPage(container, lang, title, he ? "השוואת מחירים ושימוש באתר מפרט" : "Comparing prices and using Mifrat", body);
}
