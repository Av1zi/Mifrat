import { t } from "../i18n";
import { cookiesPath } from "../state";
import { setPageTitle } from "../titles";
import type { Lang } from "../types";
import { legalContact, renderLegalPage } from "./legal";

export function renderPrivacy(container: HTMLElement, lang: Lang): void {
  const he = lang === "he";
  const title = t(lang, "privacyTitle");
  setPageTitle(lang, title);

  const body = he
    ? `
      <h2>מפעיל האתר</h2>
      <p>מפרט הוא פרויקט עצמאי להשוואת מחירי רכיבי מחשב בישראל. לפניות בנושא פרטיות אפשר לפנות למפעיל האתר בכתובת ${legalContact}. הגלישה והשוואת המחירים פתוחות ללא חשבון.</p>

      <h2>אחסון בדפדפן</h2>
      <p>העדפות התצוגה, טיוטת הבנייה, רשימות החלקים השמורות והמוצרים ששמרתם או סימנתם להשוואה נשמרים באחסון המקומי של הדפדפן. הפרטים והוראות הניקוי מופיעים ב<a href="${cookiesPath()}">מדיניות העוגיות</a>.</p>

      <h2>קישורים לשיתוף</h2>
      <p>קישור קצר נוצר רק כשמבקשים אותו בעמוד הבנייה: בלחיצה על יצירת קישור או בייצוא של המפרט. לשם כך הדפדפן שולח את מזהי המוצרים ואת שיבוצם במפרט. אנחנו שומרים ב-Cloudflare D1 את הרשימה, מזהה הקישור, מועד היצירה וערך גיבוב לזיהוי רשימות זהות. כל מי שיש לו את הקישור יכול לפתוח אותו. הרשומה נשמרת ללא מועד תפוגה ואין באתר אפשרות למחוק קישור קצר. איננו שומרים עם הרשימה מידע על מי שיצר אותה.</p>

      <h2>סטטיסטיקה אנונימית</h2>
      <p>אנחנו סופרים כמה דפדפנים מבקרים באתר ביום, בחודש ובסך הכל, וכמה מהם חדשים, כדי לדעת אם האתר בשימוש ולשפר אותו. הדפדפן שומר את תאריך היום האחרון שבו נספר, ושולח לשרת רק אם זה הביקור הראשון בחודש ואם זה הביקור הראשון בכלל. </p>
      <p>אנחנו סופרים גם כמה דפדפנים פתוחים באתר באותו זמן, כמה מבקרים בשבוע, אילו עמודי מוצר נצפים ואילו קישורי מפרט קצרים נפתחים. כל עוד העמוד מוצג, הדפדפן שולח דיווח לכל היותר פעם בחמש דקות, ודיווח נוסף כשעוזבים את העמוד אם נצפו בו מוצרים או קישורים שעוד לא דווחו. הדיווח כולל את מזהי המוצרים והקישורים שנצפו ואם זה הדיווח הראשון בשבוע. כדי לספור כל מוצר או קישור פעם אחת ביום, הדפדפן שומר אצלו את רשימת הפריטים שכבר נספרו באותו יום.</p>
      <p>בשרת נשמרים מספרים מצטברים בלבד: כמה דפדפנים ביקרו, וכמה צפו בכל מוצר או פתחו כל קישור בכל יום. איננו שומרים איתם מזהה מבקר, כתובת IP או פרטי מכשיר, ולא רושמים אילו פריטים נצפו יחד. ספירות הצפיות נמחקות אחרי כ-90 יום, והספירה של מי שנמצא באתר אחרי כיומיים. מספרי המבקרים נשמרים ללא מועד תפוגה. כתובת ה-IP משמשת להגבלת קצב, כמתואר בהמשך, ואינה נשמרת עם הספירה. דפדפנים ששולחים אות <span dir="ltr">Do Not Track</span> או <span dir="ltr">Global Privacy Control</span> אינם נספרים.</p>
      <p>איננו משתמשים בנתונים לפרסום, לבניית פרופיל או למכירה.</p>

      <h2>דיווחים מהאתר</h2>
      <p>אפשר לדווח על מידע שגוי או חסר במוצר ועל תקלות באתר. דיווח על מוצר כולל את מזהה המוצר, השדה, הערך שהוצג, ומה שכתבתם: ההצעה לתיקון, הקישור וההערה. דיווח על תקלה כולל את התיאור שכתבתם, כתובת העמוד, גודל החלון, השפה, אזור המחירים, מצב התצוגה וזיהוי הדפדפן. הפרטים האלה מוצגים בטופס לפני השליחה.</p>
      <p>הדיווחים נשמרים ב-Cloudflare D1 ומשמשים לתיקון האתר בלבד. איננו שומרים איתם שם, כתובת IP או מזהה מבקר, ולכן לא נוכל להשיב להם. דיווח שטופל נמחק אחרי כ-90 יום. דיווח שעוד לא טופל נשמר עד לטיפול בו. אנא אל תכתבו בדיווח פרטים אישיים.</p>

      <h2>פניות במייל</h2>
      <p>אם תשלחו מייל, נקבל את כתובת הדוא״ל שלכם ואת תוכן ההודעה, כולל קבצים שתבחרו לצרף. הפנייה היא מרצונכם והמידע משמש לטיפול בפנייה, למענה ולמעקב לפי הצורך. בלי פרטי חזרה ייתכן שלא נוכל להשיב. Proton Mail מספקת את תיבת הדוא״ל ומעבדת את ההודעות לצורך השירות. אנא הימנעו משליחת מידע רגיש שאינו דרוש לפנייה.</p>

      <h2>אירוח וספקי שירות</h2>
      <ul>
        <li><b>Cloudflare.</b> מספקת אירוח ואבטחה ומעבדת את כתובת ה-IP ונתוני הבקשה לצורך מסירת האתר, הגנה משימוש לרעה ואבחון תקלות. כתובת העמוד היא חלק מהבקשה, ובעמודי החיפוש, ההשוואה והבנייה היא כוללת את החיפוש או את רשימת החלקים. השרת משתמש בכתובת ה-IP כדי להגביל יצירת קישורים קצרים, את הסטטיסטיקה האנונימית, דיווחים מהאתר וניסיונות סיסמה שגויים בעמוד הניהול. לשם כך נשמר מונה תחת ערך גיבוב של הכתובת במטמון הזמני של Cloudflare, למשך יום לכל היותר. בקשות שמגיעות לשרת עשויות להירשם ביומני תפעול, לרבות כתובת העמוד ונתוני הבקשה.</li>
        <li><b>שער חליפין.</b> בתצוגת דולר הדפדפן מבקש שער מ-<code>api.frankfurter.dev</code>. הספק מקבל את כתובת ה-IP ונתוני החיבור הדרושים למענה, והשער נשמר בדפדפן לשימוש חוזר.</li>
        <li><b>קישורים לאתרים אחרים.</b> כפתורי הקנייה מעבירים לאתרי הספקים. כשפותחים אתר חיצוני, הטיפול במידע שם כפוף למדיניות שלו.</li>
      </ul>
      <p>ספקי השירות עשויים לעבד מידע מחוץ לישראל.</p>

      <h2>עיון במידע ותיקונו</h2>
      <p>אפשר לבקש לעיין במידע אישי עליכם ולבקש את תיקונו או, לפי העניין, את מחיקתו בהתאם לחוק הגנת הפרטיות. לפניות כאלה ולשאלות על המדיניות כתבו לכתובת ${legalContact}.</p>`
    : `
      <h2>Site operator</h2>
      <p>Mifrat is an independent project for comparing PC part prices in Israel. For privacy matters, you can reach the site operator at ${legalContact}. Browsing and comparing prices are open without an account.</p>

      <h2>Browser storage</h2>
      <p>Display preferences, build drafts, saved builds, saved parts and parts marked for comparison are held in your browser's local storage. The <a href="${cookiesPath()}">Cookie Policy</a> explains what is stored and how to clear it.</p>

      <h2>Share links</h2>
      <p>A short link is made only when you ask for one on the builder page: when you press Create link or export the build. To do that, your browser sends the product IDs and their slots. We store the parts list, link ID, creation time and a hash used to recognize identical lists in Cloudflare D1. Anyone with the link can open it. The record has no expiry and the site has no option to delete a short link. We store nothing with the list about who made it.</p>

      <h2>Anonymous statistics</h2>
      <p>We count how many browsers visit the site per day, per month and overall, and how many of them are new, to know whether it is used and to improve it. Your browser keeps the date of the last day it was counted, and tells our server only whether this is its first visit of the month and its first visit ever.</p>
      <p>We also count how many browsers have the site open at the same time, how many visit per week, which part pages are viewed and which short build links are opened. While the page is visible, your browser sends a report at most once every five minutes, plus one when you leave the page if it showed parts or links not reported yet. A report holds the IDs of the parts and links viewed and whether it is this browser's first report of the week. To count each part or link once a day, your browser keeps its own list of what was already counted that day.</p>
      <p>The server keeps totals only: how many browsers visited, and how many viewed each part or opened each link on each day. We store no visitor identifier, IP address or device details with them, and do not record which items were viewed together. View counts are deleted after about 90 days, and the count of browsers on the site after about two days. Visitor totals have no expiry. Your IP address is used for rate limiting, as described below, and is not stored with the count. Browsers that send a Do Not Track or Global Privacy Control signal are not counted.</p>
      <p>We do not use this data for advertising or profiling, and we do not sell it.</p>

      <h2>Reports from the site</h2>
      <p>You can report wrong or missing information about a part, and bugs on the site. A report about a part holds the product ID, the field, the value that was shown, and what you wrote: the suggested fix, the link and the note. A bug report holds your description, the page address, window size, language, price region, light or dark mode and browser identification. The form shows these details before you send it.</p>
      <p>Reports are stored in Cloudflare D1 and used only to fix the site. We store no name, IP address or visitor identifier with them, so we cannot reply. A report is deleted about 90 days after it was handled. One that was not handled yet is kept until it is. Please leave personal details out of reports.</p>

      <h2>Contact by email</h2>
      <p>If you email us, we receive your email address and message, including any attachments you choose to send. Contact is voluntary. We use the information to handle, respond to and follow up on your request as needed. We may be unable to reply without contact details. Proton Mail hosts the inbox and processes messages to provide the email service. Please avoid sending sensitive information that we do not need to handle your request.</p>

      <h2>Hosting and service providers</h2>
      <ul>
        <li><b>Cloudflare.</b> Cloudflare provides hosting and security and processes your IP address and request data to deliver the site, prevent abuse and diagnose issues. The page address is part of the request, and on the search, compare and builder pages it includes your search or parts list. Our server uses your IP address to limit short-link creation, the anonymous statistics, reports from the site and wrong passwords on the admin page. For that it keeps a counter under a hashed form of the address in Cloudflare's temporary cache for up to a day. Requests that reach the server can appear in operational logs, including the page address and request data.</li>
        <li><b>Exchange rate.</b> In USD mode, your browser requests an exchange rate from <code>api.frankfurter.dev</code>. The provider receives your IP address and the connection data needed to respond. The rate is kept in the browser for reuse.</li>
        <li><b>External links.</b> Buy buttons open vendor sites. When you open an external site, its own privacy policy applies there.</li>
      </ul>
      <p>Service providers may process information outside Israel.</p>

      <h2>Access and correction</h2>
      <p>You may request access to personal information about you and ask for it to be corrected or, where applicable, deleted under Israel's Privacy Protection Law. Email ${legalContact} for requests and questions about this policy.</p>`;

  renderLegalPage(container, lang, title, he ? "כיצד מפרט מטפל במידע" : "How Mifrat handles information", body);
}
