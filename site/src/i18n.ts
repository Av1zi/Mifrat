import type { CompatCode, CompatIssue } from "./build";
import { SPEC_FIELDS, SPEC_LABELS } from "./specSchema.generated";
import type { Lang } from "./types";

// Fixed build order (not alphabetical) — mirrors how someone actually plans
// a build: brain first, then the board it plugs into, then everything else.
export const CATEGORY_ORDER = [
  "cpu",
  "motherboard",
  "memory",
  "gpu",
  "storage",
  "psu",
  "case",
  "case_fan",
  "cpu_cooler",
  "accessories",
] as const;

/**
 * The pipeline's review bucket for listings it could not classify. Kept out of
 * every public list and of search; the admin Catalog tab shows what is in it.
 */
export const HIDDEN_CATEGORY = "other";

const CATEGORY_LABELS: Record<string, { he: string; en: string }> = {
  cpu: { he: "מעבדים", en: "Processors" },
  motherboard: { he: "לוחות אם", en: "Motherboards" },
  memory: { he: "זיכרון", en: "Memory" },
  gpu: { he: "כרטיסי מסך", en: "Graphics Cards" },
  storage: { he: "אחסון", en: "Storage" },
  psu: { he: "ספקי כוח", en: "Power Supplies" },
  case: { he: "מארזים", en: "Cases" },
  case_fan: { he: "מאווררי מארז", en: "Case Fans" },
  fan: { he: "מאווררים", en: "Fans" },
  fan_controller: { he: "בקרי מאווררים", en: "Fan Controllers" },
  cpu_cooler: { he: "קירור מעבד", en: "CPU Cooling" },
  cooler_air: { he: "קירור אוויר למעבד", en: "Air CPU Coolers" },
  aio: { he: "קירור נוזלי למעבד", en: "Liquid CPU Coolers" },
  cooler_accessory: { he: "אביזרי קירור", en: "Cooler Accessories" },
  thermal_paste: { he: "משחות תרמיות", en: "Thermal Paste" },
  thermal: { he: "משחות תרמיות", en: "Thermal" },
  rgb_lighting: { he: "תאורת RGB", en: "RGB Lighting" },
  rgb: { he: "תאורת RGB", en: "RGB" },
  accessories: { he: "אביזרים", en: "Accessories" },
  other: { he: "אחר (זמני – לא סווג)", en: "Other (temporary – uncategorized)" },
};

/** Vendors currently scraped (Plonter stays labelled for old history only). */
export const ACTIVE_VENDORS = ["tms", "yahav", "onepc", "ivory", "ksp"] as const;

const VENDOR_LABELS: Record<string, string> = {
  tms: "TMS",
  onepc: "1PC",
  "1pc": "1PC",
  plonter: "Plonter",
  ivory: "Ivory",
  yahav: "YahavPC",
  ksp: "KSP",
};

const ATTRIBUTE_LABELS: Record<string, { he: string; en: string }> = {
  wifi: { he: "Wi-Fi", en: "Wi-Fi" },
  brand: { he: "מותג", en: "Brand" },
  vendor: { he: "חנות", en: "Shop" },

  // Reference-spec keys: labels only, they never become filters.
  core_clock: { he: "תדר בסיס", en: "Base Clock" },
  boost_clock: { he: "תדר מוגבר", en: "Boost Clock" },
  tdp: { he: "צריכת חשמל (TDP)", en: "TDP" },
  graphics: { he: "גרפיקה משולבת", en: "Integrated Graphics" },
  length: { he: "אורך", en: "Length" },
  memory: { he: "זיכרון וידאו", en: "Video Memory" },
  external_volume: { he: "נפח חיצוני", en: "External Volume" },
  internal_35_bays: { he: "תאי 3.5 אינץ'", en: "3.5\" Bays" },
  noise_level: { he: "רמת רעש", en: "Noise Level" },
  airflow: { he: "ספיקת אוויר", en: "Airflow" },
  channels: { he: "ערוצים", en: "Channels" },
  amount: { he: "כמות", en: "Amount" },

  // Numeric filter attributes
  price: { he: "מחיר", en: "Price" },
  cores: { he: "ליבות", en: "Cores" },
  threads: { he: "נימים", en: "Threads" },
  vram_gb: { he: "זיכרון וידאו (GB)", en: "VRAM (GB)" },
  cooler_height_mm: { he: "גובה קירור (ממ)", en: "Cooler Height (mm)" },
  gpu_length_mm: { he: "אורך כרטיס מסך (ממ)", en: "GPU Length (mm)" },
  memory_clock_mhz: { he: "תדר זיכרון (MHz)", en: "Memory Clock (MHz)" },
  timings: { he: "תזמונים", en: "Timings" },

  // CPU generation / tier (extractors.py)
  tier: { he: "דרגה", en: "Tier" },
  // Legacy ivory aliases (kept just in case any survive normalization)
  cpu_generation: { he: "דור", en: "Generation" },
  cpu_tier: { he: "דרגה", en: "Tier" },

  // Labels so every attribute renders with a readable name instead of its raw key.
  capacity_label: { he: "נפח", en: "Capacity" },
  clearance_item: { he: "פריט מיקוח", en: "Clearance item" },
  external_volume_l: { he: "נפח חיצוני (ליטר)", en: "External Volume (L)" },
  revision: { he: "גרסה", en: "Revision" },
  slots: { he: "עובי חריצים", en: "Slot Width" },
  mpn: { he: "מק\"ט יצרן", en: "MPN" },
  upc: { he: "ברקוד (UPC)", en: "UPC" },
  bundle_only: { he: "נמכר כמארז", en: "Bundle only" },
  cooler_included: { he: "כולל קירור", en: "Cooler included" },

  // CPU core specs (detail-scraped canonical keys)
  l2_cache: { he: "מטמון L2", en: "L2 Cache" },
  l3_cache: { he: "מטמון L3", en: "L3 Cache" },
  codename: { he: "שם קוד", en: "Codename" },
  manufacturing_process: { he: "ליטוגרפיה", en: "Lithography" },
  launch: { he: "השקה", en: "Launch" },
  stepping: { he: "סטפינג", en: "Stepping" },
  memory_controller: { he: "בקר זיכרון", en: "Memory Controller" },
  memory_max: { he: "זיכרון מקסימלי", en: "Max Memory" },
  memory_bandwidth: { he: "רוחב פס זיכרון", en: "Memory Bandwidth" },
  memory_compatibility: { he: "תאימות זיכרון", en: "Memory Compatibility" },
  pcie_lanes: { he: "ערוצי PCIe", en: "PCIe Lanes" },
  chipset_suitability: { he: "ערכות שבבים תואמות", en: "Chipset Support" },
  chipset_interface: { he: "ממשק ערכת שבבים", en: "Chipset Interface" },
  scope_of_delivery: { he: "תכולת האריזה", en: "Box Contents" },
  max_temperature: { he: "טמפרטורה מקסימלית", en: "Max Temperature" },
  thermal_interface_material: { he: "משחה תרמית", en: "Thermal Interface" },
  cpu_features: { he: "תכונות CPU", en: "CPU Features" },
  cpu_compatibility: { he: "תאימות CPU", en: "CPU Compatibility" },
  clock: { he: "תדר שעון", en: "Clock" },
  base_clock: { he: "תדר בסיס", en: "Base Clock" },
  turbo_clock: { he: "תדר מוגבר", en: "Turbo Clock" },
  tdp_tgp: { he: "צריכת חשמל (W)", en: "TDP (W)" },

  // GPU
  gpu_chip: { he: "שבב", en: "GPU Chip" },
  gpu_vendor: { he: "יצרן שבב", en: "GPU Vendor" },
  cooling_type: { he: "סוג קירור", en: "Cooling Type" },
  hdmi_ports: { he: "יציאות HDMI", en: "HDMI Ports" },
  displayport_ports: { he: "יציאות DisplayPort", en: "DisplayPort Ports" },
  dvi_ports: { he: "יציאות DVI", en: "DVI Ports" },
  mini_displayport_ports: { he: "יציאות Mini DP", en: "Mini DisplayPort" },
  vga_ports: { he: "יציאות VGA", en: "VGA Ports" },
  total_slot_width: { he: "רוחב חריצים", en: "Slot Width" },
  gpu_features: { he: "תכונות", en: "GPU Features" },
  blade_design: { he: "עיצוב להבים", en: "Blade Design" },

  // PSU / power
  wattage: { he: "הספק (W)", en: "Wattage (W)" },
  pcie_connectors: { he: "מחברי PCIe", en: "PCIe Connectors" },
  pcie_8pin_connectors: { he: "מחברי 8-pin", en: "8-pin Connectors" },
  eps_connectors: { he: "מחברי EPS", en: "EPS Connectors" },
  pcie_16pin_connectors: { he: "מחברי 16-pin", en: "16-pin Connectors" },
  pcie_12vhpwr_connectors: { he: "מחברי 12VHPWR", en: "12VHPWR Connectors" },
  audio_connectors: { he: "מחברי שמע", en: "Audio Connectors" },
  cpu_power_connectors: { he: "מחברי חשמל CPU", en: "CPU Power Connectors" },

  // Storage
  capacity: { he: "נפח", en: "Capacity" },
  drive_type: { he: "סוג כונן", en: "Drive Type" },
  drive_form_factor: { he: "פורמט כונן", en: "Drive Form Factor" },
  drive_use_case: { he: "שימוש", en: "Use Case" },
  nvme_flag: { he: "NVMe", en: "NVMe" },
  cache: { he: "זיכרון מטמון", en: "Cache" },
  spindle_speed: { he: "מהירות ציר", en: "Spindle Speed" },

  // Memory
  kit: { he: "ערכת זיכרון", en: "Kit" },
  modules: { he: "מודולים", en: "Modules" },
  cas: { he: "CAS", en: "CAS" },
  voltage: { he: "מתח", en: "Voltage" },
  first_word_latency: { he: "השהיית מילה ראשונה", en: "First Word Latency" },
  ecc_registered: { he: "ECC", en: "ECC" },

  // Motherboard
  lan: { he: "רשת", en: "LAN" },
  lan_chip: { he: "שבב רשת", en: "LAN Chip" },
  wireless_std: { he: "תקן אלחוטי", en: "Wireless" },
  usb_a_ports: { he: "יציאות USB-A (אחוריות)", en: "USB-A Ports (rear)" },
  usb_c_ports: { he: "יציאות USB-C (אחוריות)", en: "USB-C Ports (rear)" },
  video_outputs: { he: "יציאות תצוגה", en: "Video Outputs" },
  rgb_headers: { he: "מחברי RGB", en: "RGB Headers" },
  pump_headers: { he: "מחברי משאבה", en: "Pump Headers" },
  usb_headers: { he: "מחברי USB פנימיים", en: "USB Headers" },
  cpu_support: { he: "מעבדים נתמכים", en: "CPU Support" },
  memory_speed_oc: { he: "מהירות זיכרון מקס' (OC)", en: "Max Memory Speed (OC)" },
  power_supply_position: { he: "מיקום ספק כוח", en: "PSU Position" },
  wifi_standard: { he: "תקן Wi-Fi", en: "Wi-Fi Standard" },
  overclock_support: { he: "תמיכת OC", en: "Overclock Support" },
  front_io: { he: "מחברים קדמיים", en: "Front I/O" },
  connectivity: { he: "קישוריות", en: "Connectivity" },
  display_outputs: { he: "יציאות תצוגה", en: "Display Outputs" },
  raid_level: { he: "RAID", en: "RAID" },
  buttons_switches: { he: "כפתורים", en: "Buttons" },

  // Case
  internal_25_bays: { he: "תאי 2.5 אינץ'", en: "2.5\" Bays" },
  maximum_video_card_length: { he: "אורך כרטיס מסך (ממ)", en: "Max Video Card Length" },
  supported_radiator_mm: { he: "רדיאטור נתמך (ממ)", en: "Radiator Support (mm)" },
  optical_drive_support: { he: "תמיכת כונן אופטי", en: "Optical Drive Support" },
  window: { he: "חלון", en: "Window" },

  // Fans / coolers
  argb: { he: "ARGB", en: "ARGB" },
  rgb: { he: "RGB", en: "RGB" },
  fans_per_pack: { he: "מאווררים לערכה", en: "Fans per Pack" },
  fan_features: { he: "תכונות מאוורר", en: "Fan Features" },
  cooler_display: { he: "תצוגה", en: "Display" },
  socket_compat: { he: "תאימות סוקט", en: "Socket Compat" },
  special_features: { he: "תכונות מיוחדות", en: "Special Features" },
  miscellaneous_interfaces: { he: "ממשקים נוספים", en: "Misc Interfaces" },
  power_consumption: { he: "צריכת חשמל", en: "Power Consumption" },
  power_supply: { he: "ספק כוח", en: "Power Supply" },
  total_height: { he: "גובה כולל", en: "Total Height" },
  modules_height: { he: "גובה מודולים", en: "Module Height" },
};

export function categoryLabel(id: string, lang: Lang): string {
  return CATEGORY_LABELS[id]?.[lang] ?? id;
}

export function vendorLabel(id: string): string {
  return VENDOR_LABELS[id] ?? id;
}

export function attributeLabel(key: string, lang: Lang, category?: string): string {
  // The category's own schema label first: SPEC_LABELS is flat, so a field
  // name shared across categories carries ONE category's wording ("type" read
  // "סוג כונן" - drive type - on PSU, case and cooler pages).
  const field = category ? SPEC_FIELDS[category]?.find((f) => f.name === key) : undefined;
  if (field) return field[lang];
  // Schema labels next (one entry per field, generated from
  // scraper/specs/schema.py); the hand list below still covers the
  // transitional derived/alias keys the filter rail reads from attributes.
  return SPEC_LABELS[key]?.[lang] ?? ATTRIBUTE_LABELS[key]?.[lang] ?? key;
}

const STRINGS = {
  he: {
    notListed: "לא מצוין",
    partUnavailable: "החלק אינו זמין כרגע",
    notApplicable: "לא רלוונטי",
    compareTitle: "השוואת מוצרים",
    compareAction: "השוואה",
    compareAdd: "הוספה להשוואה",
    compareRemove: "הסרה מההשוואה",
    compareTrayLabel: "המוצרים להשוואה",
    compareNow: "השוואה",
    compareNeedMore: "בחרו עוד מוצר",
    comparePicking: "בחירת מוצרים להשוואה",
    comparePickHint: "לחצו \"הוספה\" על 2 עד 4 מוצרים.",
    comparePickCategory: "בחרו קטגוריה.",
    compareClear: "ניקוי",
    compareFull: "אפשר להשוות עד 4 מוצרים",
    compareSwitched: "ההשוואה התחילה מחדש: משווים מוצרים מקטגוריה אחת בלבד",
    compareMissing: "חלק מהמוצרים לא נמצאו או שייכים לקטגוריה אחרת והוסרו מההשוואה.",
    compareOnlyDiffs: "הצגת הבדלים בלבד",
    compareSame: "כל הערכים המוצגים זהים.",
    compareRemoveItem: "הסרה",
    savedNav: "שמורים",
    savedAdd: "שמירה",
    savedEmpty: "לחצו על הלב בדף מוצר כדי לשמור אותו כאן.",
    savedBrowse: "לעיון בקטגוריות",
    signalLowest: "הנמוך ב-30 יום",
    signalTypicalTitle: "בהשוואה לחציון המחיר ב-30 הימים האחרונים",
    dropsTitle: "הירידות הגדולות במחיר",
    metaCategoriesDesc: "כל קטגוריות רכיבי המחשב: מעבדים, כרטיסי מסך, לוחות אם, זיכרון ועוד. השוואת מחירים בין חנויות בישראל.",
    metaBuilderDesc: "בניית מחשב עם בדיקת תאימות אוטומטית והשוואת מחירים בין החנויות בישראל.",
    metaCompareDesc: "השוואה צד לצד של מפרט ומחירים בין רכיבי מחשב.",
    metaSavedDesc: "רכיבי המחשב ששמרתם, עם המחיר העדכני ביותר.",
    details: "פרטים",
    homeSearchPlaceholder: "חפשו מעבד, כרטיס מסך, לוח אם…",
    viewCards: "תצוגת כרטיסים",
    viewTable: "תצוגת טבלה",
    viewLabel: "תצוגת הרשימה",
    atVendor: "אצל",
    compatStripOk: "תאימות: לא נמצאו בעיות בין הרכיבים.",
    exportTitle: "ייצוא",
    cheapest: "הזול ביותר",
    cancel: "ביטול",
    availability: "זמין",
    priceHeading: "מחיר",
    regularPriceHeading: "מחיר רגיל",
    eilatPriceHeading: "מחיר באילת",
    builderNav: "בניית מחשב",
    builderTitle: "בניית מחשב",
    totalLabel: "סה״כ:",
    compatibilityIdle: "בחרו רכיבים כדי לבדוק תאימות.",
    copyLink: "העתקת קישור",
    removePart: "הסרה",
    componentHeading: "רכיב",
    skuLabel: "מק״ט",
    appName: "מפרט",
    home: "דף הבית",
    inStockOnly: "במלאי בלבד",
    sortLabel: "מיון",
    sortPriceAsc: "מחיר: מהזול ליקר",
    sortPriceAscShort: "הזול ביותר",
    sortPriceDescShort: "היקר ביותר",
    sortVendorsDesc: "הכי הרבה חנויות",
    sortName: "שם",
    sortNameDesc: "שם (יורד)",
    sortRelevance: "רלוונטיות",
    toggleSeries: "הצגה או הסתרה של קו המחיר של החנות",
    noResults: "לא נמצאו תוצאות",
    outOfStock: "אזל מהמלאי",
    inStock: "במלאי",
    staleData: "מחיר לא עודכן היום",
    eilatLine: "באילת",
    eilatOnlyLine: "באילת בלבד",
    regularLine: "רגיל",
    notInEilat: "לא נמכר באילת",
    eilatPriceUnknown: "המחיר באילת לא ידוע",
    eilatAvailabilityUnknown: "זמינות באילת לא ידועה",
    eilatStockUnknown: "מלאי באילת לא ידוע",
    eilatSubtotal: "סכום ביניים באילת",
    eilatTotal: "סה״כ באילת",
    noticeDismiss: "הסתרת ההודעה",
    prefsToggle: "הגדרות תצוגה",
    subtotal: "סכום ביניים",
    regionToggle: "אזור מחירים",
    regionMain: "כל הארץ",
    regionEilat: "אילת",
    eilatNote: "מחירי אילת פטורים ממע״מ: קנייה בסניף אילת בלבד, בנוכחות הקונה ועם תעודה מזהה, לשימוש אישי ובמגבלת כמות. המחירים נאספים מאתרי החנויות.",
    eilatNoStore: "אין לחנות סניף באילת",
    close: "סגירה",
    filtersHeading: "סינון",
    filtersShowResults: "הצגת תוצאות",
    clearFilters: "איפוס סינון",
    currencyToggle: "מטבע",
    langToggle: "שפה",
    yesLabel: "כן",
    noLabel: "לא",
    merchantsTitle: "חנויות",
    partsShort: "חלקים",
    totalShort: "סה״כ",
    wattageShort: "צריכה משוערת",
    compatFilterLabel: "רק מוצרים שתואמים לבנייה",
    compatFilterHint: "מסתיר אפשרויות שמתנגשות עם החלקים שכבר בחרת",
    linkCopied: "הקישור הועתק!",
    markupTableCopied: "הטבלה הועתקה!",
    markupTextCopied: "הטקסט הועתק!",
    markdownItem: "פריט",
    addAnother: "הוספת עוד",
    wattageNoteTitle: "הערת הספק:",
    compatNoteTitle: "הערת תאימות:",
    compatIncomplete: "חסרים נתונים לאימות חלק מהבדיקות. יש לבדוק את המפרטים לפני הקנייה.",
    compatNoteBody: "הבדיקות מבוססות על מפרטים זמינים. יש לוודא מרווחים פיזיים והתאמת חלקים לפני הקנייה.",
    sharedBuildTitle: "רשימת חלקים",
    builderPageTitle: "בניית מחשב",
    allCategoriesTitle: "כל הקטגוריות",
    productPageTitle: "מוצר",
    browseAllCategories: "עיון בכל הקטגוריות",
    homeBrowseCta: "לכל הקטגוריות",
    homeTileProducts: "מוצרים",
    homeCatsTitle: "קטגוריות",
    hiddenIncompatible: "לא תואמים הוסתרו",
    sortAriaLabel: "מיון תוצאות",
    searchAriaLabel: "חיפוש בקטגוריה",
    priceMinAria: "מחיר מינימום",
    priceMaxAria: "מחיר מקסימום",
    shareLinkAria: "קישור לשיתוף הבנייה",
    createLink: "יצירת קישור",
    shareLinkIdle: "צרו קישור קצר כדי לשתף את המפרט",
    shareLinkPending: "יוצר קישור קצר…",
    shareLinkEmpty: "הוסיפו חלק כדי לקבל קישור",
    shareLinkLoading: "טוען",
    shareLinkWaiting: "אנחנו מנסים ליצור לכם קישור קצר. בינתיים אפשר לקבל קישור ארוך מכפתור ההעתקה.",
    shortLinkNotice: "הקישור שומר את רשימת החלקים בשרת שלנו. כל מי שיש לו את הקישור יכול לפתוח אותה.",
    shortLinkFailed: "לא הצלחנו ליצור קישור קצר כרגע, אז זה הקישור המלא. הוא עובד באותה צורה.",
    buyHeaderLabel: "קנייה",
    quickAddStatus: "נוסף לבנייה",
    homePageTitle: "השוואת מחירי רכיבי מחשב בישראל",
    pickMismatch: "לא ניתן להוסיף לחריץ זה",
    navMain: "ניווט ראשי",
    metaDescription: "השוואת מחירים לרכיבי מחשב מספקים בישראל ותכנון מפרט מחשב.",
    themeDark: "מצב כהה",
    themeLight: "מצב בהיר",
    startBuild: "התחילו לבנות",
    continueBuild: "המשיכו בבנייה שלכם",
    loading: "טוען…",
    loadError: "שגיאה בטעינת הנתונים. נסו לרענן את הדף.",
    sourceLinkLabel: "קוד המקור בגיטהאב",
    min: "מינימום",
    max: "מקסימום",
    priceRange: "טווח מחירים",
    pricesHeading: "מחירים",
    merchantHeading: "חנות",
    regularStockHeading: "מלאי במחיר רגיל",
    shippingHeading: "משלוח",
    totalHeading: "סה״כ",
    buyLabel: "קנייה",
    specsHeading: "מפרט",
    qaKindSpec: "סתירת מפרט",
    qaSpecKept: "נשמר",
    qaSpecDropped: "נפסל",
    similarHeading: "מוצרים דומים",
    variantsHeading: "דגמים קרובים",
    addToPartList: "הוספה לבנייה",
    productNotFound: "המוצר לא נמצא",
    freeShipping: "משלוח חינם",
    productsMenu: "מוצרים",
    searchLabel: "חיפוש מוצרים…",
    copyMarkdown: "העתקה כטבלה",
    copyText: "העתקה כטקסט",
    startNew: "בנייה חדשה",
    newBuildAsk: "להתחיל בנייה חדשה?",
    newBuildConfirm: "ניקוי והתחלה מחדש",
    showMore: "הצג עוד",
    showLess: "הצג פחות",
    quickAdd: "הוספה",
    addConflict: "ייתכן שלא תואם לבנייה שלך",
    addedLabel: "נוסף",
    compatLocked: "נעול על ידי מסנן התאימות",
    priceHistory: "היסטוריית מחירים",
    historyAll: "הכל",
    historyDays: "ימים",
    retry: "נסה שוב",
    privacyTitle: "מדיניות פרטיות",
    termsTitle: "תנאי שימוש",
    cookiesTitle: "מדיניות עוגיות",
    accessibilityTitle: "הצהרת נגישות",
    contactByEmail: "יצירת קשר במייל",
    reportRow: "דיווח על טעות או השלמת נתון",
    reportSpecAsk: "משהו שגוי או חסר?",
    reportSpecButton: "דיווח והצעת תיקון",
    reportBugButton: "דיווח על תקלה באתר",
    reportSpecTitle: "דיווח על מידע שגוי או חסר",
    reportWhich: "מה לא נכון?",
    reportPick: "בחרו מהרשימה",
    reportNotSpec: "מידע אחר",
    reportFieldPrice: "מחיר או קישור לחנות",
    reportFieldName: "שם המוצר או סיווג שגוי",
    reportFieldImage: "תמונה",
    reportFieldOther: "משהו אחר",
    reportShown: "כרגע מופיע:",
    reportFix: "מה צריך להופיע?",
    reportSource: "קישור לדף שמראה את זה (לא חובה)",
    reportNote: "הערה (לא חובה)",
    reportPrivate: "הדיווח אנונימי. אל תכתבו בו פרטים אישיים.",
    reportNeedsDetail: "כתבו מה צריך להופיע, או הסבירו בהערה מה לא נכון.",
    reportSend: "שליחה",
    reportThanks: "תודה, הדיווח התקבל",
    reportThanksSpec: "נבדוק את ההצעה לפני שנעדכן את המפרט.",
    reportThanksBug: "נבדוק את התקלה.",
    reportClose: "סגירה",
    reportFailed: "הדיווח לא נשלח. נסו שוב, או כתבו לנו:",
    reportBugTitle: "דיווח על תקלה באתר",
    reportBugWhat: "מה קרה?",
    reportBugHint: "מה ניסיתם לעשות, ומה קרה במקום",
    reportBugSent: "פרטים שיישלחו עם הדיווח",
    disclaimer:
      "המחירים נאספים אוטומטית מדי יום מאתרי הספקים. הקישורים מובילים לאתר הספק לרכישה - מפרט אינו מוכר דבר בעצמו.",
    qaKindDuplicate: "רישום כפול",
    qaKindNaming: "סתירת שמות",
    qaKindCore: "חסרי מפרט ליבה",
    qaKindIdentityReview: "בדיקת התאמת מוצרים",
    qaKindIdentity: "איחוד לפי דגם",
    qaKindPackaging: "סתירת אריזה",
    qaKindVariant: "סתירת דגם",
    qaKindSplit: "פיצול אפשרי",
    qaKindDeal: "מבצע לא מסומן",
    offerUsed: "משומש",
    offerUsedTip: "החלק משומש, לא חדש",
    offerRefurbished: "מוחדש",
    offerRefurbishedTip: "החלק מוחדש, לא חדש מהקופסה",
    dealBundle: "בקניית מחשב",
    dealBundleTip: "רק בקנייה כחלק ממחשב שלם",
    dealPc: "מבצע מחשב",
    dealPcTip: "בקנייה עם מחשב חדש",
    dealPcTipNoPrice: "מחיר מוזל בקנייה עם מחשב חדש",
    dealClearance: "מציאון",
    dealClearanceTip: "במציאון ועודפים של אותה חנות",
    dealSale: "מבצע",
    dealSaleWas: "במקום",
    dealSaleTip: "מחיר מבצע לכל הקונים",
    bundleOnlyCta: "רק כחלק ממחשב שלם",
    askShopPrice: "החנות לא מפרסמת מחיר",
    askShopCta: "לדף המוצר בחנות",
    qaFilterAll: "הכל",
    qaSamplesWithoutCaps: "מוצגות דוגמאות למקרים פתוחים.",
    qaSample: "מדגם מקרים פתוחים · עד {spec} מחלוקות מפרט לכל קטגוריה",
    qaSampleKind: "מדגם מקרים פתוחים · עד {cap} דוגמאות מהסוג הזה",
    qaEmptySample: "אין מקרים פתוחים במדגם הזה.",
    qaMissingFields: "שדות חסרים",
    qaCollapsed: "אוחד להצעה אחת",
    footerDesc: "השוואת מחירים ובנייה של מחשבים בישראל — נתונים נאספים אוטומטית מאתרי הספקים.",
    donateLink: "תמיכה באתר ב-Ko-fi",
    footerProductsHead: "מוצרים",
    footerBuildHead: "בנייה",
    footerLegalHead: "משפטי",
    megaMainHead: "קטגוריות עיקריות",
    megaCooling: "קירור מעבד",
    megaMoreHead: "עוד קטגוריות",
    megaClose: "סגירת תפריט המוצרים",
    popularNav: "פופולריים",
    popularTitle: "החלקים הפופולריים",
    popularSub: "החלקים שמופיעים בהכי הרבה מפרטים ששותפו באתר",
    popularEmpty: "עדיין אין מספיק מפרטים כדי לדרג.",
    popularEmptyBody: "הדירוג מבוסס על מפרטים שנוצר להם קישור קצר לשיתוף, ויופיע כאן כשיהיו מספיק כאלה.",
    popularNote: "הנתונים מתעדכנים בערך פעם בשעה וכוללים רק ספירה של חלקים, בלי מידע על מי שבנה את המפרט.",
    dropsNav: "ירידות מחיר",
    skipToContent: "דילוג לתוכן",
    homeCrumb: "דף הבית",
    breadcrumbs: "פירורי לחם",
    sectionsNav: "חלקי העמוד",
    allPrices: "לכל המחירים",
    dropsHomeSub: "ב-30 הימים האחרונים: המחיר היום מול המחיר הרגיל בתקופה",
    allDrops: "לכל הירידות",
    dropsPageSub: "המוצרים שהמחיר שלהם ירד הכי הרבה, לפי היסטוריית המחירים היומית מכל החנויות",
    periodLabel: "תקופה",
    days7: "7 ימים",
    days30: "30 ימים",
    filterByCategory: "סינון לפי קטגוריה",
    allLabel: "הכל",
    dropsSortPct: "הירידה הגדולה באחוזים",
    dropsSortAmount: "הירידה הגדולה בשקלים",
    dropsEmpty: "לא נמצאו ירידות מחיר בתקופה הזו.",
    homeStoresLabel: "משווים מחירים בין",
    homeHeroLine1: "מחשב חדש.",
    homeHeroLine2: "בלי לשלם יותר מדי.",
    searchButton: "חיפוש",
    prevLabel: "הקודם",
    nextLabel: "הבא",
    sampleBuildTitle: "בנייה לדוגמה",
    sampleBuildSub: "נבנתה אוטומטית ממחירי היום, רכיבים תואמים",
    yourBuildTitle: "הבנייה שלך",
    yourBuildSub: "במחירים של היום",
    andMoreParts: "ועוד {n} רכיבים",
    openBuild: "פתיחת הבנייה",
    fromStores: "מ-{n} חנויות",
    tabOverview: "סקירה",
    tabSpecs: "מפרט מלא",
    tabHistory: "היסטוריית מחירים",
    toStore: "לחנות",
    lastUpdated: "עדכון אחרון",
    todayLabel: "היום",
    historyLow: "הנמוך",
    historyHigh: "הגבוה",
    historyChange7: "שינוי ב-7 ימים",
    historyScrubHint: "גררו על הגרף לראות את המחיר בכל יום",
    noChange: "ללא שינוי",
    fromPrice: "מ-",
    toBuild: "לבנייה",
    searchInCategory: "חיפוש ב{c}",
    pricesFrom: "מחירים מ-",
    resetLabel: "איפוס",
    pickHeroSub: "מסנן התאימות מסתיר רכיבים עם אי־התאמות ידועות.",
    pagesLabel: "עמודים",
    nameHeading: "שם",
    storesHeading: "חנויות",
    builderSub: "בחרו רכיב לכל שורה. נבדוק תאימות ונמצא את המחיר הזול ביותר לכל חלק.",
    splitTitle: "חלוקה לפי חנות",
    splitEmpty: "בחרו רכיבים כדי לראות איפה הם הכי זולים.",
    splitNote: "כל רכיב נספר בחנות שבה הוא הכי זול כרגע.",
    compatChecksTitle: "בדיקות תאימות",
    compatChecksEmpty: "בחרו לפחות שני רכיבים שקשורים זה לזה (למשל מעבד ולוח אם) כדי להריץ בדיקות.",
    buildSaved: "נשמרה",
    saveBuild: "שמירה",
    buildSaveFailed: "הרשימה לא נשמרה, כי הדפדפן לא מאפשר לאתר לשמור מידע נוסף. כדי לא לאבד אותה, צרו קישור ושמרו אותו.",
    selectionHeading: "בחירה",
    storeHeading: "חנות",
    buildEmptyNote: "עוד לא נבחרו רכיבים",
    detailsLink: "פרטים",
    wattageEstimate: "צריכה משוערת",
    wattageNote: "ההספק הוא הערכה ולא מדידה. הוא מבוסס על הנתונים שהיצרנים מפרסמים לעומס מלא, והצריכה בפועל תהיה שונה. בגיימינג היא בדרך כלל נמוכה יותר.",
    compareHeroSub: "השוואה צד לצד של המפרט והמחירים. הערך הטוב ביותר בכל שורה מסומן בירוק.",
    compareAddProduct: "הוספת מוצר",
    compareUpTo: "עד 4 מוצרים",
    priceRangeLabel: "טווח מחירים",
    productLabel: "מוצר",
    compareBestLegend: "הערך הטוב ביותר",
    copyCompareLink: "העתקת קישור להשוואה",
    savedHeroSub: "המוצרים ורשימות החלקים ששמרת, עם המחירים המעודכנים מכל החנויות.",
    savedFilter: "סינון שמורים",
    savedProducts: "מוצרים",
    savedBuilds: "רשימות חלקים",
    savedProductsSub: "המחיר הזול ביותר כרגע מכל החנויות",
    savedBuildsSub: "הבניות ששמרת מדף בניית המחשב, עם המחיר המעודכן של כל רכיב",
    savedEmptyTitle: "אין מוצרים שמורים",
    savedBuildsEmptyTitle: "אין רשימות חלקים שמורות",
    savedBuildsEmpty: "בדף בניית המחשב לחצו על \"שמירה\" כדי לשמור את הרשימה במכשיר הזה.",
    compareSaved: "השוואת המוצרים השמורים",
    localOnlyTitle: "נשמר רק במכשיר הזה.",
    localOnlyBody: "אין צורך בחשבון: השמורים נשמרים בדפדפן שלך. ניקוי נתוני הדפדפן או מעבר למכשיר אחר לא יציגו אותם.",
    savedGone: "לא נמצא בקטלוג היום",
    untitledBuild: "בנייה ללא שם",
    withLabel: "עם",
    renameBuild: "שינוי שם הרשימה",
    deleteBuild: "מחיקת הרשימה",
    duplicateBuild: "שכפול",
    copyLabel: "עותק",
    allCompatible: "לא נמצאו התנגשויות ידועות",
    hasConflicts: "יש התנגשויות",
    hasWarnings: "יש הערות תאימות",
    nfPageTitle: "הדף לא נמצא",
    nfTag: "שגיאה 404",
    nfTitle: "הרכיב הזה לא נמצא במלאי",
    nfBody: "הדף שחיפשת לא קיים, הוסר או שהכתובת הוקלדה עם טעות. אפשר לחפש מוצר, או להמשיך מאחד המקומות האלה.",
    popularCats: "קטגוריות פופולריות",
    brokenTitle: "הרשימה הזו לא נמצאה",
    brokenBody: "לא הצלחנו לפתוח את רשימת החלקים מהקישור. לרוב זה קורה כשהקישור הועתק רק בחלקו, או כשנמחק ממנו תו.",
    brokenOpened: "הקישור שנפתח",
    brokenToSaved: "לרשימות השמורות",
    brokenHelpTitle: "מה אפשר לעשות",
    brokenHelp1: "לבדוק שהעתקת את כל הקישור, עד הסוף.",
    brokenHelp2: "לבקש ממי ששלח לך את הרשימה לשתף אותה שוב.",
    brokenHelp3: "אם זו רשימה שלך, היא שמורה במכשיר שבו יצרת אותה.",
    compareEmptyTitle: "אין מוצרים להשוואה",
    compareEmptyBody: "עוד לא בחרת מוצרים. הוסיפו 2 עד 4 מוצרים מאותה קטגוריה, ונראה לכם אותם זה לצד זה, עם הערך הטוב ביותר מסומן בכל שורה.",
    compareStep1: "בוחרים קטגוריה",
    compareStep1Body: "למשל מעבדים או כרטיסי מסך.",
    compareStep2: "לוחצים \"הוספה\"",
    compareStep2Body: "על 2 עד 4 מוצרים ברשימה.",
    compareStep3: "לוחצים \"השוואה\"",
    compareStep3Body: "בסרגל שמופיע בתחתית המסך.",
    compareEmptyCta: "לבחירת מוצרים",
    compareFromSaved: "מהמוצרים השמורים",
    dropsEmptyBody: "המחירים נבדקים כל יום; כשמחיר יורד ביותר מ-5% מהמחיר הרגיל שלו הוא יופיע כאן.",
    dropsTry30: "הצגת 30 הימים האחרונים",
    noMatchFor: "לא מצאנו תוצאות עבור",
    noMatchFilters: "אין מוצרים שמתאימים לסינון",
    noMatchBody: "נסו מילים כלליות יותר, בדקו את האיות, או הסירו חלק מהמסננים.",
    noneFitBuild: "אין כאן חלק שמתאים לכל הבנייה שלכם",
    noneFitBuildBody: "כנראה שיש בבנייה חלקים שלא מתאימים זה לזה. אפשר לבדוק את בדיקות התאימות בבנייה, או להציג את כל החלקים.",
    showAllParts: "הצגת כל החלקים",
    clearSearchFilters: "ניקוי החיפוש והסינון",
    productGoneTitle: "המוצר הזה כבר לא בקטלוג",
    productGoneBody: "ייתכן שהחנויות הפסיקו למכור אותו או שהקישור ישן. אפשר למצוא דגם דומה בקטגוריה.",
    backToCategory: "חזרה ל{c}",
    savedNothingTitle: "עוד לא שמרת כלום",
    savedNothingBody: "מוצרים ורשימות חלקים שתשמרו יופיעו כאן, עם המחיר הזול ביותר כרגע. הכל נשמר רק במכשיר הזה, בלי חשבון.",
    savedStepPart: "שמירת מוצר",
    savedStepPartBody: "לחצו על הלב בכרטיס של מוצר או בדף המוצר.",
    savedStepList: "שמירת רשימת חלקים",
    savedStepListBody: "בדף בניית המחשב לחצו על \"שמירה\".",
    searchTitle: "תוצאות חיפוש",
    searchCrumb: "חיפוש",
    searchEmptyPrompt: "מה מחפשים?",
    searchEmptyBody: "נסו מילים כלליות יותר, בדקו את האיות, או חפשו לפי שם הדגם בלבד.",
    didYouMean: "אולי התכוונת ל:",
    clearSearch: "ניקוי החיפוש",
    browseByCategory: "או עיינו לפי קטגוריה",
    searchInCategoryLabel: "לפי קטגוריה:",
    searchMoreHint: "מוצגות 48 התוצאות הראשונות. לחצו על קטגוריה כדי לראות את כולן עם סינון.",
    searchAllResults: "לכל התוצאות עבור",
    searchOpenPage: "לדף החיפוש עבור",
  },
  en: {
    notListed: "Not listed",
    partUnavailable: "Part currently unavailable",
    notApplicable: "Not applicable",
    compareTitle: "Compare parts",
    compareAction: "Compare",
    compareAdd: "Add to compare",
    compareRemove: "Remove from compare",
    compareTrayLabel: "Parts to compare",
    compareNow: "Compare",
    compareNeedMore: "Pick one more part",
    comparePicking: "Picking parts to compare",
    comparePickHint: "Press \"Add\" on 2 to 4 parts.",
    comparePickCategory: "Pick a category.",
    compareClear: "Clear",
    compareFull: "You can compare up to 4 parts",
    compareSwitched: "Compare list restarted: one category at a time",
    compareMissing: "Some parts were not found or belong to another category and were left out.",
    compareOnlyDiffs: "Show differences only",
    compareSame: "All the values shown are identical.",
    compareRemoveItem: "Remove",
    savedNav: "Saved",
    savedAdd: "Save",
    savedEmpty: "Tap the heart on any part to keep it here.",
    savedBrowse: "Browse categories",
    signalLowest: "Lowest in 30 days",
    signalTypicalTitle: "Compared with the median price over the last 30 days",
    dropsTitle: "Biggest price drops",
    metaCategoriesDesc: "Every PC part category: processors, graphics cards, motherboards, memory and more. Price comparison across Israeli stores.",
    metaBuilderDesc: "Build a PC with automatic compatibility checks and price comparison across Israeli stores.",
    metaCompareDesc: "Side-by-side specs and prices for PC parts.",
    metaSavedDesc: "The PC parts you saved, with their latest prices.",
    details: "Details",
    homeSearchPlaceholder: "Search a CPU, graphics card, motherboard…",
    viewCards: "Card view",
    viewTable: "Table view",
    viewLabel: "List layout",
    atVendor: "at",
    compatStripOk: "Compatibility: no issues found between the parts.",
    exportTitle: "Export",
    cheapest: "Cheapest",
    cancel: "Cancel",
    availability: "Availability",
    priceHeading: "Price",
    regularPriceHeading: "Regular price",
    eilatPriceHeading: "Eilat price",
    builderNav: "Builder",
    builderTitle: "Build a PC",
    totalLabel: "Total:",
    compatibilityIdle: "Pick parts to check compatibility.",
    copyLink: "Copy link",
    removePart: "Remove",
    componentHeading: "Component",
    skuLabel: "SKU",
    appName: "Mifrat",
    home: "Home",
    inStockOnly: "In stock only",
    sortLabel: "Sort",
    sortPriceAsc: "Price: low to high",
    sortPriceAscShort: "Lowest price",
    sortPriceDescShort: "Highest price",
    sortVendorsDesc: "Most vendors",
    sortName: "Name",
    sortNameDesc: "Name (Z–A)",
    sortRelevance: "Relevance",
    toggleSeries: "Show or hide this vendor's price line",
    noResults: "No results found",
    outOfStock: "Out of stock",
    inStock: "In stock",
    staleData: "Price not refreshed today",
    eilatLine: "In Eilat",
    eilatOnlyLine: "Eilat only",
    regularLine: "Regular",
    notInEilat: "Not sold in Eilat",
    eilatPriceUnknown: "Eilat price unavailable",
    eilatAvailabilityUnknown: "Eilat availability unknown",
    eilatStockUnknown: "Eilat stock unknown",
    eilatSubtotal: "Eilat subtotal",
    eilatTotal: "Eilat total",
    noticeDismiss: "Dismiss this notice",
    prefsToggle: "Display settings",
    subtotal: "Subtotal",
    regionToggle: "Price region",
    regionMain: "All Israel",
    regionEilat: "Eilat",
    eilatNote: "Eilat prices are VAT-free: in-store purchase at the Eilat branch only, in person with ID, for personal use and within quantity limits. Prices are collected from the stores' sites.",
    eilatNoStore: "No Eilat branch",
    close: "Close",
    filtersHeading: "Filters",
    filtersShowResults: "Show results",
    clearFilters: "Clear filters",
    currencyToggle: "Currency",
    langToggle: "Language",
    yesLabel: "Yes",
    noLabel: "No",
    merchantsTitle: "Merchants",
    partsShort: "Parts",
    totalShort: "Total",
    wattageShort: "Est. wattage",
    compatFilterLabel: "Only parts that fit my build",
    compatFilterHint: "Hides options that conflict with the parts you picked",
    linkCopied: "Link copied!",
    markupTableCopied: "Table copied!",
    markupTextCopied: "Text copied!",
    markdownItem: "Item",
    addAnother: "Add another",
    wattageNoteTitle: "Wattage note:",
    compatNoteTitle: "Compatibility note:",
    compatIncomplete: "Some checks could not be verified with the available specifications.",
    compatNoteBody: "Checks use available specifications. Verify physical clearances and fit before buying.",
    sharedBuildTitle: "Shared Build",
    builderPageTitle: "PC Builder",
    allCategoriesTitle: "All categories",
    productPageTitle: "Product",
    browseAllCategories: "Browse all categories",
    homeBrowseCta: "All categories",
    homeTileProducts: "Products",
    homeCatsTitle: "Categories",
    hiddenIncompatible: "known-incompatible hidden",
    sortAriaLabel: "Sort results",
    searchAriaLabel: "Search in category",
    priceMinAria: "Minimum price",
    priceMaxAria: "Maximum price",
    shareLinkAria: "Share link for this build",
    createLink: "Create link",
    shareLinkIdle: "Create a short link to share this build",
    shareLinkPending: "Creating a short link…",
    shareLinkEmpty: "Add a part to get a link",
    shareLinkLoading: "Loading",
    shareLinkWaiting: "We're trying to create a short link for you. You can still get a long link from the copy button.",
    shortLinkNotice: "The link stores this parts list on our server. Anyone who has the link can open it.",
    shortLinkFailed: "We couldn't make a short link right now, so this is the full one. It works the same way.",
    buyHeaderLabel: "Buy",
    quickAddStatus: "Added to build",
    homePageTitle: "Compare PC Part Prices in Israel",
    pickMismatch: "Cannot add to this slot",
    navMain: "Main navigation",
    metaDescription: "Compare PC part prices from vendors in Israel and plan your PC build.",
    themeDark: "Dark mode",
    themeLight: "Light mode",
    startBuild: "Start Your Build",
    continueBuild: "Continue Your Build",
    loading: "Loading…",
    loadError: "Couldn't load data. Try refreshing the page.",
    sourceLinkLabel: "Source on GitHub",
    min: "Min",
    max: "Max",
    priceRange: "Price Range",
    pricesHeading: "Prices",
    merchantHeading: "Merchant",
    regularStockHeading: "Regular stock",
    shippingHeading: "Shipping",
    totalHeading: "Total",
    buyLabel: "Buy",
    specsHeading: "Specifications",
    qaKindSpec: "Spec conflict",
    qaSpecKept: "Kept",
    qaSpecDropped: "Dropped",
    similarHeading: "Similar products",
    variantsHeading: "Close variants",
    addToPartList: "Add to build",
    productNotFound: "Product not found",
    freeShipping: "FREE shipping",
    productsMenu: "Products",
    searchLabel: "Search products…",
    copyMarkdown: "Copy as table",
    copyText: "Copy as text",
    startNew: "New build",
    newBuildAsk: "Start a new build?",
    newBuildConfirm: "Clear and start new",
    showMore: "Show more",
    showLess: "Show less",
    quickAdd: "Add",
    addConflict: "May not be compatible with your build",
    addedLabel: "Added",
    compatLocked: "Locked by Compatibility Filter",
    priceHistory: "Price History",
    historyAll: "All",
    historyDays: "days",
    retry: "Retry",
    privacyTitle: "Privacy Policy",
    termsTitle: "Terms of Use",
    cookiesTitle: "Cookie Policy",
    accessibilityTitle: "Accessibility Statement",
    contactByEmail: "Contact by email",
    reportRow: "Report or fill in",
    reportSpecAsk: "Something wrong or missing?",
    reportSpecButton: "Report and suggest a fix",
    reportBugButton: "Report a bug",
    reportSpecTitle: "Report wrong or missing information",
    reportWhich: "What is wrong?",
    reportPick: "Choose from the list",
    reportNotSpec: "Other information",
    reportFieldPrice: "Price or store link",
    reportFieldName: "Product name or wrong category",
    reportFieldImage: "Picture",
    reportFieldOther: "Something else",
    reportShown: "The page shows:",
    reportFix: "What should it say?",
    reportSource: "Link to a page that shows it (optional)",
    reportNote: "Note (optional)",
    reportPrivate: "Reports are anonymous. Please leave out personal details.",
    reportNeedsDetail: "Write what it should say, or explain in the note what is wrong.",
    reportSend: "Send",
    reportThanks: "Thanks, we got your report",
    reportThanksSpec: "We check every suggestion before changing the specs.",
    reportThanksBug: "We will look into it.",
    reportClose: "Close",
    reportFailed: "The report was not sent. Try again, or email us:",
    reportBugTitle: "Report a bug",
    reportBugWhat: "What happened?",
    reportBugHint: "What you tried to do, and what happened instead",
    reportBugSent: "Details sent with the report",
    disclaimer:
      "Prices are scraped daily from each vendor's site. Links go to the vendor to buy. Mifrat doesn't sell anything itself.",
    qaKindDuplicate: "Duplicate listing",
    qaKindNaming: "Naming conflict",
    qaKindCore: "Missing core specs",
    qaKindIdentityReview: "Product identity review",
    qaKindIdentity: "Model merge",
    qaKindPackaging: "Packaging conflict",
    qaKindVariant: "Variant conflict",
    qaKindSplit: "Possible split",
    qaKindDeal: "Unflagged deal",
    offerUsed: "Used",
    offerUsedTip: "a used part, not new",
    offerRefurbished: "Refurbished",
    offerRefurbishedTip: "a refurbished part, not new",
    dealBundle: "With a PC",
    dealBundleTip: "only as part of a full PC purchase",
    dealPc: "PC deal",
    dealPcTip: "with a new PC purchase",
    dealPcTipNoPrice: "Cheaper with a new PC purchase",
    dealClearance: "Clearance",
    dealClearanceTip: "clearance listing at the same store",
    dealSale: "Sale",
    dealSaleWas: "was",
    dealSaleTip: "sale price for every buyer",
    bundleOnlyCta: "Only with a PC",
    askShopPrice: "No price published, ask the shop",
    askShopCta: "See it at the shop",
    qaFilterAll: "All",
    qaSamplesWithoutCaps: "Showing examples of open cases.",
    qaSample: "Sample of open cases · up to {spec} spec disagreements per category",
    qaSampleKind: "Sample of open cases · up to {cap} examples of this kind",
    qaEmptySample: "There are no open cases in this sample.",
    qaMissingFields: "Missing fields",
    qaCollapsed: "Folded into one offer",
    footerDesc: "Price comparison and PC building for Israel — data scraped automatically from vendor sites.",
    donateLink: "Support Mifrat on Ko-fi",
    footerProductsHead: "Products",
    footerBuildHead: "Build",
    footerLegalHead: "Legal",
    megaMainHead: "Main categories",
    megaCooling: "CPU cooling",
    megaMoreHead: "More categories",
    megaClose: "Close the products menu",
    popularNav: "Popular parts",
    popularTitle: "Popular parts",
    popularSub: "The parts that appear in the most builds shared on the site",
    popularEmpty: "Not enough builds to rank yet.",
    popularEmptyBody: "The ranking uses builds that were given a short share link. It will show up here once there are enough of them.",
    popularNote: "Updated about once an hour. Only parts are counted, with nothing about who made the build.",
    dropsNav: "Price drops",
    skipToContent: "Skip to content",
    homeCrumb: "Home",
    breadcrumbs: "Breadcrumbs",
    sectionsNav: "Page sections",
    allPrices: "See all prices",
    dropsHomeSub: "Last 30 days: today's price against the usual price over the period",
    allDrops: "All price drops",
    dropsPageSub: "The parts whose price fell the most, from the daily price history of every store",
    periodLabel: "Period",
    days7: "7 days",
    days30: "30 days",
    filterByCategory: "Filter by category",
    allLabel: "All",
    dropsSortPct: "Biggest drop (%)",
    dropsSortAmount: "Biggest drop (amount)",
    dropsEmpty: "No price drops recorded in this period.",
    homeStoresLabel: "Comparing prices from",
    homeHeroLine1: "A new PC.",
    homeHeroLine2: "Without overpaying.",
    searchButton: "Search",
    prevLabel: "Previous",
    nextLabel: "Next",
    sampleBuildTitle: "Sample build",
    sampleBuildSub: "Assembled from today's prices, compatible parts",
    yourBuildTitle: "Your build",
    yourBuildSub: "At today's prices",
    andMoreParts: "and {n} more parts",
    openBuild: "Open the build",
    fromStores: "from {n} stores",
    tabOverview: "Overview",
    tabSpecs: "Full specs",
    tabHistory: "Price history",
    toStore: "To store",
    lastUpdated: "Last updated",
    todayLabel: "today",
    historyLow: "Lowest",
    historyHigh: "Highest",
    historyChange7: "7-day change",
    historyScrubHint: "Drag across the chart to see each day's prices",
    noChange: "No change",
    fromPrice: "from ",
    toBuild: "To build",
    searchInCategory: "Search {c}",
    pricesFrom: "prices from ",
    resetLabel: "Reset",
    pickHeroSub: "Use the compatibility filter to hide known conflicts.",
    pagesLabel: "Pages",
    nameHeading: "Name",
    storesHeading: "Stores",
    builderSub: "Pick a part for each row. We check compatibility and find the cheapest price for every part.",
    splitTitle: "Split by store",
    splitEmpty: "Pick parts to see where each is cheapest.",
    splitNote: "Each part counts at the store where it is cheapest right now.",
    compatChecksTitle: "Compatibility checks",
    compatChecksEmpty: "Pick at least two related parts (say a CPU and a motherboard) to run checks.",
    buildSaved: "Saved",
    saveBuild: "Save",
    buildSaveFailed: "This list was not saved, because the browser is not letting the site store more. To keep it, create a link and save that.",
    selectionHeading: "Selection",
    storeHeading: "Store",
    buildEmptyNote: "No parts picked yet",
    detailsLink: "Details",
    wattageEstimate: "Estimated wattage",
    wattageNote: "This is an estimate, not a measurement. It uses the full-load figures the makers publish, so real use will differ. Gaming usually draws less.",
    compareHeroSub: "Specs and prices side by side. The best value in each row is marked green.",
    compareAddProduct: "Add a part",
    compareUpTo: "Up to 4 parts",
    priceRangeLabel: "Price range",
    productLabel: "Part",
    compareBestLegend: "Best value",
    copyCompareLink: "Copy compare link",
    savedHeroSub: "The parts and parts lists you saved, with today's prices from every store.",
    savedFilter: "Filter saved items",
    savedProducts: "Parts",
    savedBuilds: "Parts lists",
    savedProductsSub: "The cheapest price right now across all stores",
    savedBuildsSub: "Builds you saved from the builder, with each part's current price",
    savedEmptyTitle: "No saved parts",
    savedBuildsEmptyTitle: "No saved parts lists",
    savedBuildsEmpty: "In the builder, press \"Save\" to keep the list on this device.",
    compareSaved: "Compare saved parts",
    localOnlyTitle: "Saved on this device only.",
    localOnlyBody: "No account needed: saved items live in your browser. Clearing browser data or switching devices will not show them.",
    savedGone: "Not in today's catalog",
    untitledBuild: "Untitled build",
    withLabel: "with",
    renameBuild: "Rename the list",
    deleteBuild: "Delete the list",
    duplicateBuild: "Duplicate",
    copyLabel: "copy",
    allCompatible: "No known conflicts",
    hasConflicts: "Has conflicts",
    hasWarnings: "Has compatibility notes",
    nfPageTitle: "Page not found",
    nfTag: "Error 404",
    nfTitle: "This part is out of stock. Permanently.",
    nfBody: "The page you were looking for doesn't exist, was removed, or the address has a typo. Search for a part, or carry on from one of these.",
    popularCats: "Popular categories",
    brokenTitle: "This list wasn't found",
    brokenBody: "We couldn't open the parts list from this link. Usually the link was copied only partly, or a character got deleted.",
    brokenOpened: "The link that was opened",
    brokenToSaved: "To saved lists",
    brokenHelpTitle: "What you can do",
    brokenHelp1: "Check that you copied the whole link, to the very end.",
    brokenHelp2: "Ask whoever sent you the list to share it again.",
    brokenHelp3: "If it's your own list, it is saved on the device you made it on.",
    compareEmptyTitle: "Nothing to compare yet",
    compareEmptyBody: "You haven't picked any parts. Add 2 to 4 parts from the same category and we'll show them side by side, with the best value marked in every row.",
    compareStep1: "Pick a category",
    compareStep1Body: "Say processors or graphics cards.",
    compareStep2: "Press \"Add\"",
    compareStep2Body: "On 2 to 4 parts in the list.",
    compareStep3: "Press \"Compare\"",
    compareStep3Body: "In the bar that appears at the bottom of the screen.",
    compareEmptyCta: "Pick parts",
    compareFromSaved: "From saved parts",
    dropsEmptyBody: "Prices are checked daily; when one falls more than 5% below its usual price it shows up here.",
    dropsTry30: "Show the last 30 days",
    noMatchFor: "No results for",
    noMatchFilters: "No parts match these filters",
    noMatchBody: "Try broader words, check the spelling, or remove some filters.",
    noneFitBuild: "Nothing here fits your whole build",
    noneFitBuildBody: "Some parts in your build probably don't fit each other. Look at the compatibility checks in the builder, or show all parts.",
    showAllParts: "Show all parts",
    clearSearchFilters: "Clear search and filters",
    productGoneTitle: "This part is no longer in the catalog",
    productGoneBody: "The stores may have stopped selling it, or the link is old. You'll likely find a similar model in its category.",
    backToCategory: "Back to {c}",
    savedNothingTitle: "Nothing saved yet",
    savedNothingBody: "Parts and parts lists you save show up here with today's cheapest price. Everything stays on this device, no account needed.",
    savedStepPart: "Save a part",
    savedStepPartBody: "Tap the heart on a part's card or its page.",
    savedStepList: "Save a parts list",
    savedStepListBody: "In the builder, press \"Save\".",
    searchTitle: "Search results",
    searchCrumb: "Search",
    searchEmptyPrompt: "What are you looking for?",
    searchEmptyBody: "Try broader words, check the spelling, or search by the model name alone.",
    didYouMean: "Did you mean:",
    clearSearch: "Clear search",
    browseByCategory: "Or browse by category",
    searchInCategoryLabel: "By category:",
    searchMoreHint: "Showing the first 48 results. Pick a category to see them all with filters.",
    searchAllResults: "All results for",
    searchOpenPage: "Search page for",
  },
} satisfies Record<Lang, Record<string, string>>;

type StringKey = keyof (typeof STRINGS)["he"];

export function t(lang: Lang, key: StringKey): string {
  return STRINGS[lang][key];
}

export function compareCount(lang: Lang, n: number, max: number): string {
  return lang === "he" ? `${n} מתוך ${max}` : `${n} of ${max}`;
}

export function signalDown(lang: Lang, pct: number): string {
  return lang === "he" ? `ירידה של ${pct}%` : `Down ${pct}%`;
}

/** Tab and search-result title of a category page. */
export function categoryTitle(lang: Lang, label: string): string {
  return lang === "he" ? `${label} - השוואת מחירים` : `${label} - Compare Prices`;
}

/** Tab and search-result title of a product page. */
export function productTitle(lang: Lang, name: string): string {
  return lang === "he" ? `${name} - השוואת מחירים` : `${name} - Compare Prices`;
}

/** Meta description for a category page. */
export function categoryMetaDesc(lang: Lang, label: string, count: number): string {
  const n = count.toLocaleString(lang === "he" ? "he-IL" : "en-US");
  return lang === "he"
    ? `השוואת מחירים ל${label} בחנויות בישראל: ${n} מוצרים, עם סינון לפי מפרט.`
    : `Compare ${label.toLowerCase()} prices across Israeli stores: ${n} products with spec filters.`;
}

/** Meta description for a product page. */
export function productMetaDesc(lang: Lang, name: string, vendors: number, price: string | null): string {
  if (lang === "he") {
    return price
      ? `${name} — החל מ-${price}, ${vendorsCount(lang, vendors)}. מפרט והיסטוריית מחירים.`
      : `${name} — מפרט והשוואת חנויות.`;
  }
  return price
    ? `${name} — from ${price}, ${vendorsCount(lang, vendors)}. Specs and price history.`
    : `${name} — specs and store comparison.`;
}

/** Filter sheet's apply button, with the live result count. */
export function showResultsCount(lang: Lang, n: number): string {
  const count = n.toLocaleString(lang === "he" ? "he-IL" : "en-US");
  if (lang === "he") return n === 0 ? "אין תוצאות" : n === 1 ? "הצגת תוצאה אחת" : `הצגת ${count} תוצאות`;
  return n === 0 ? "No results" : n === 1 ? "Show 1 result" : `Show ${count} results`;
}

export function vendorsCount(lang: Lang, n: number): string {
  if (lang === "he") return n === 1 ? "חנות אחת" : `${n} חנויות`;
  return n === 1 ? "1 vendor" : `${n} vendors`;
}

/** Spec-sheet group heading (the schema's own `group` ids). */
export function specGroupLabel(group: string, lang: Lang): string {
  const labels: Record<string, { he: string; en: string }> = {
    identity: { he: "זיהוי", en: "Identity" },
    core: { he: "ליבה", en: "Core" },
    memory: { he: "זיכרון", en: "Memory" },
    storage: { he: "אחסון", en: "Storage" },
    power: { he: "הספק", en: "Power" },
    physical: { he: "פיזי", en: "Physical" },
    io: { he: "חיבורים", en: "Connectivity" },
    other: { he: "נוסף", en: "Other" },
  };
  return labels[group]?.[lang] ?? group;
}

/** "2 problems · 1 warning" for the builder's compatibility strip. */
export function issuesSummary(lang: Lang, errors: number, warnings: number): string {
  const parts: string[] = [];
  if (lang === "he") {
    if (errors > 0) parts.push(errors === 1 ? "בעיית תאימות אחת" : `${errors} בעיות תאימות`);
    if (warnings > 0) parts.push(warnings === 1 ? "אזהרה אחת" : `${warnings} אזהרות`);
  } else {
    if (errors > 0) parts.push(errors === 1 ? "1 problem" : `${errors} problems`);
    if (warnings > 0) parts.push(warnings === 1 ? "1 warning" : `${warnings} warnings`);
  }
  return parts.join(" · ");
}

/** "of 750W" next to the wattage meter. */
export function wattOf(lang: Lang, capacity: number): string {
  return lang === "he" ? `מתוך ${capacity}W` : `of ${capacity}W`;
}

type CompatParams = CompatIssue["params"];

const COMPAT_MESSAGES: Record<CompatCode, Record<Lang, (p: CompatParams) => string>> = {
  socket: {
    he: (p) => `סוקט המעבד (${p.cpu}) אינו תואם ללוח האם (${p.board})`,
    en: (p) => `CPU socket (${p.cpu}) does not match motherboard socket (${p.board})`,
  },
  memoryType: {
    he: (p) => `סוג הזיכרון (${p.memory}) אינו תואם ללוח האם (${p.board})`,
    en: (p) => `Memory type (${p.memory}) does not match motherboard memory type (${p.board})`,
  },
  memorySlots: {
    he: () => "מספר מודולי הזיכרון גדול ממספר החריצים בלוח האם",
    en: () => "More memory modules than motherboard slots",
  },
  memoryMax: {
    he: () => "נפח הזיכרון חורג מהמקסימום של לוח האם",
    en: () => "Memory kit exceeds the motherboard maximum capacity",
  },
  memorySpeed: {
    he: (p) => `הזיכרון (${p.speed}MHz) מהיר ממה שלוח האם מצהיר עליו (${p.max}MHz), ולכן יעבוד לאט יותר`,
    en: (p) => `The memory (${p.speed}MHz) is faster than the motherboard lists (${p.max}MHz), so it will run slower`,
  },
  gpuLength: {
    he: () => "כרטיס המסך ארוך מדי למארז הנבחר",
    en: () => "Graphics card is longer than the selected case supports",
  },
  boardForm: {
    he: (p) => `לוח האם (${p.form}) אינו נכנס למארז`,
    en: (p) => `Motherboard (${p.form}) does not fit the case`,
  },
  coolerHeight: {
    he: (p) => `גובה הקירור (${p.height}mm) עולה על המרווח במארז (${p.max}mm)`,
    en: (p) => `Cooler height (${p.height}mm) exceeds the case clearance (${p.max}mm)`,
  },
  radiator: {
    he: (p) => `המארז לא מצהיר על תמיכה ברדיאטור ${p.size}mm`,
    en: (p) => `The case does not list support for a ${p.size}mm radiator`,
  },
  coolerSocket: {
    he: (p) => `הקירור עשוי שלא להתאים לסוקט המעבד (${p.cpu})`,
    en: (p) => `Cooler may not support CPU socket (${p.cpu})`,
  },
  psuLow: {
    he: (p) => `הספק (${p.capacity}W) חלש מהצריכה המשוערת (${p.watts}W)`,
    en: (p) => `PSU (${p.capacity}W) is below the estimated draw (${p.watts}W)`,
  },
  psuHeadroom: {
    he: (p) => `מרווח הספק קטן: ${p.capacity}W מול צריכה משוערת של ${p.watts}W`,
    en: (p) => `Little wattage headroom: ${p.capacity}W against an estimated ${p.watts}W draw`,
  },
  psuGpu: {
    he: (p) => `כרטיס המסך ממליץ על ספק ${p.recommended}W לפחות (נבחר ${p.capacity}W)`,
    en: (p) => `The card recommends at least ${p.recommended}W (selected ${p.capacity}W)`,
  },
  chipset: {
    he: (p) => `השקע זהה, אבל ערכת השבבים של הלוח (${p.chipset}) לא תומכת במעבד הזה`,
    en: (p) => `Same socket, but the motherboard's ${p.chipset} chipset does not support this CPU`,
  },
  bios: {
    he: (p) => `המעבד חדש יותר מחלק מלוחות ${p.chipset}. ייתכן שיידרש עדכון BIOS, כדאי לשאול את החנות`,
    en: (p) => `This CPU is newer than some ${p.chipset} boards. It may need a BIOS update, so ask the store`,
  },
  boardCpu: {
    he: () => "ללוח הזה כבר מולחם מעבד, ואי אפשר להתקין בו מעבד אחר",
    en: () => "This motherboard comes with a built-in CPU and cannot take another one",
  },
  memoryCpu: {
    he: (p) => `המעבד עובד רק עם זיכרון ${p.cpu}, והזיכרון שנבחר הוא ${p.memory}`,
    en: (p) => `The CPU only works with ${p.cpu} memory, and this kit is ${p.memory}`,
  },
  memoryForm: {
    he: (p) => (p.form === "SO-DIMM"
      ? "זה זיכרון למחשב נייד (SO-DIMM), והוא לא נכנס ללוח האם"
      : "לוח האם דורש זיכרון בגודל של מחשב נייד (SO-DIMM)"),
    en: (p) => (p.form === "SO-DIMM"
      ? "This is laptop memory (SO-DIMM) and does not fit the motherboard"
      : "The motherboard needs laptop-size memory (SO-DIMM)"),
  },
  memoryRegistered: {
    he: (p) => (p.needs === "registered"
      ? "לוח האם דורש זיכרון שרתים (RDIMM), והזיכרון שנבחר הוא זיכרון רגיל"
      : "זה זיכרון שרתים (RDIMM), והוא לא עובד בלוח האם הזה"),
    en: (p) => (p.needs === "registered"
      ? "The motherboard needs registered server memory (RDIMM), and this is regular memory"
      : "This is registered server memory (RDIMM), which does not work in this motherboard"),
  },
  m2Slots: {
    he: (p) => `נבחרו ${p.drives} כונני M.2, ובלוח האם יש ${p.slots} חריצי M.2`,
    en: (p) => `${p.drives} M.2 drives, but the motherboard's M.2 slot count is ${p.slots}`,
  },
  m2Sata: {
    he: () => "כונן ה-M.2 הוא מסוג SATA. יש לוודא שחריץ M.2 בלוח תומך ב-SATA ולא רק ב-NVMe",
    en: () => "The M.2 drive is SATA. Check that an M.2 slot on the board takes SATA, not only NVMe",
  },
  sataPorts: {
    he: (p) => `נבחרו ${p.drives} כונני SATA, ומספר חיבורי ה-SATA בלוח האם הוא ${p.ports}`,
    en: (p) => `${p.drives} SATA drives, but the motherboard's SATA port count is ${p.ports}`,
  },
  driveInterface: {
    he: () => "אחד הכוננים דורש חיבור SAS, U.2 או IDE, שאין ברוב לוחות האם",
    en: () => "One drive needs a SAS, U.2 or IDE connection, which most motherboards do not have",
  },
  driveBays: {
    he: (p) => `נבחרו ${p.drives} כונני 3.5 אינץ', ומספר התאים המתאימים במארז הוא ${p.bays}`,
    en: (p) => `${p.drives} 3.5" drives, but the case's 3.5" bay count is ${p.bays}`,
  },
  driveBays25: {
    he: (p) => `נבחרו ${p.drives} כונני 2.5 אינץ', ומספר המקומות הפנויים להם במארז הוא ${p.bays}`,
    en: (p) => `${p.drives} 2.5" drives, but the case's free bay count for them is ${p.bays}`,
  },
  psuSata: {
    he: (p) => `נבחרו ${p.drives} כונני SATA, ומספר חיבורי החשמל מסוג SATA בספק הכוח הוא ${p.plugs}`,
    en: (p) => `${p.drives} SATA drives, but the power supply's SATA connector count is ${p.plugs}`,
  },
  gpuSlots: {
    he: (p) => `נבחרו ${p.cards} כרטיסי מסך, ומספר חריצי ה-PCIe x16 בלוח האם הוא ${p.slots}`,
    en: (p) => `${p.cards} graphics cards, but the motherboard's PCIe x16 slot count is ${p.slots}`,
  },
  rearConnectors: {
    he: () => "החיבורים בלוח הזה נמצאים מאחור. יש לוודא שהמארז תומך בלוחות כאלה",
    en: () => "This motherboard has its connectors on the back. Check that the case supports such boards",
  },
  coolerPower: {
    he: (p) => `הקירור מדורג ל-${p.rated}W, פחות מה-TDP של המעבד (${p.heat}W)`,
    en: (p) => `The cooler is rated for ${p.rated}W, below the CPU's ${p.heat}W TDP`,
  },
  runsHot: {
    he: (p) => `המעבד הזה מתחמם בעומס מלא ויכול לצרוך עד ${p.watts}W. זה רגיל בדגם הזה, ומומלץ לבחור קירור חזק`,
    en: (p) => `This CPU runs hot at full load and can draw up to ${p.watts}W. That is normal for this model, so pick a strong cooler`,
  },
  noCooler: {
    he: () => "המעבד נמכר בלי קירור, ולא נבחר קירור",
    en: () => "The CPU comes without a cooler, and none is picked",
  },
  noDisplay: {
    he: () => "אין יציאת תצוגה: למעבד אין כרטיס מסך מובנה ולא נבחר כרטיס מסך",
    en: () => "No display output: the CPU has no built-in graphics and no graphics card is picked",
  },
  gpuPlugs: {
    he: (p) => `כרטיס המסך צריך חיבורי 8 פינים בכמות של ${p.need}, ולפי המפרט יש בספק רק ${p.have}`,
    en: (p) => `The graphics card needs ${p.need} × 8-pin power plugs, and the power supply lists ${p.have}`,
  },
  gpuAdapter: {
    he: () => "לכרטיס המסך חיבור 16 פינים, ולספק אין כזה. בדרך כלל מגיע מתאם עם הכרטיס, כדאי לוודא",
    en: () => "The graphics card uses a 16-pin plug the power supply lacks. An adapter usually comes with the card, so check",
  },
  psuSize: {
    he: (p) => (p.type === "ATX"
      ? "המארז קטן, ורבים מהמארזים בגודל הזה דורשים ספק SFX. יש לוודא שספק ATX נכנס"
      : `ספק ${p.type} מיועד למארזי שרתים או למארזים קטנים. יש לוודא שהוא מתאים למארז`),
    en: (p) => (p.type === "ATX"
      ? "This is a small case, and many this size need an SFX power supply. Check that an ATX one fits"
      : `A ${p.type} power supply is made for server or very small cases. Check that it fits this case`),
  },
  psuFit: {
    he: (p) => (p.sizes === "External"
      ? "אין במארז מקום לספק כוח. הוא עובד עם ספק חיצוני"
      : /^SFX/.test(String(p.type)) && /\bATX\b/.test(String(p.sizes))
        ? `ספק ${p.type} במארז לספק ATX דורש מתאם הרכבה. כדאי לוודא שהוא מגיע עם הספק`
        : `ספק ${p.type} לא נכנס למארז. הגודל שהמארז מקבל: ${p.sizes}`),
    en: (p) => (p.sizes === "External"
      ? "This case has no room for a power supply. It runs from an external adapter"
      : /^SFX/.test(String(p.type)) && /\bATX\b/.test(String(p.sizes))
        ? `An ${p.type} power supply needs a mounting bracket in an ATX bay. Check that one comes with it`
        : `The ${p.type} power supply doesn't fit this case, which takes ${p.sizes}`),
  },
  powerUnknown: {
    he: (p) => `אין נתון צריכה עבור ${p.part}, ולכן הצריכה המשוערת נמוכה מהאמיתית`,
    en: (p) => `No power figure for ${p.part}, so the estimated wattage is too low`,
  },
};

export function compatMessage(lang: Lang, issue: CompatIssue): string {
  return COMPAT_MESSAGES[issue.code][lang](issue.params);
}

export function storesCount(lang: Lang, n: number): string {
  return lang === "he" ? `${n} חנויות` : `${n} stores`;
}

/** "Prices updated today at 06:51" (local time), or a date when older. */
export function updatedText(lang: Lang, iso: string): string | null {
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return null;
  const locale = lang === "he" ? "he-IL" : "en-GB";
  const time = new Intl.DateTimeFormat(locale, { hour: "2-digit", minute: "2-digit" }).format(when);
  const dayKey = (d: Date): string => `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
  const now = new Date();
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (dayKey(when) === dayKey(now)) return lang === "he" ? `המחירים עודכנו היום ב-${time}` : `Prices updated today at ${time}`;
  if (dayKey(when) === dayKey(yesterday)) return lang === "he" ? `המחירים עודכנו אתמול ב-${time}` : `Prices updated yesterday at ${time}`;
  const date = new Intl.DateTimeFormat(locale, { day: "numeric", month: "short" }).format(when);
  return lang === "he" ? `המחירים עודכנו ב-${date}` : `Prices updated ${date}`;
}

/** Home intro: names how many stores have prices now, so it follows pauses and returns. */
export function homeHeroSub(lang: Lang, stores: number): string {
  const he = ["", "", "שתי חנויות", "שלוש חנויות", "ארבע חנויות", "חמש חנויות", "שש חנויות"];
  const en = ["", "", "two stores", "three stores", "four stores", "five stores", "six stores"];
  return lang === "he"
    ? `אותו רכיב, ${he[stores] || "חנויות שונות"}, מחירים שונים. אנחנו מראים לכם את הזול ביותר.`
    : `Same part, ${en[stores] || "different stores"}, different prices. We show you the cheapest.`;
}

export function homeCatsSub(lang: Lang, cats: number, parts: string, vendors: number = ACTIVE_VENDORS.length): string {
  return lang === "he"
    ? `${cats} קטגוריות, ${parts} מוצרים מ-${vendors} חנויות`
    : `${cats} categories, ${parts} parts from ${vendors} stores`;
}

export function dropsCount(lang: Lang, n: number, days: number): string {
  return lang === "he" ? `${n} מוצרים ירדו במחיר ב-${days} הימים האחרונים` : `${n} parts dropped in price over the last ${days} days`;
}

export function popularBasis(lang: Lang, builds: number): string {
  return lang === "he" ? `מבוסס על ${builds} מפרטים ששותפו` : `Based on ${builds} shared builds`;
}

export function popularShare(lang: Lang, percent: number, builds: number): string {
  return lang === "he" ? `ב-${percent}% מהמפרטים (${builds})` : `In ${percent}% of builds (${builds})`;
}

export function savingText(lang: Lang, amount: string): string {
  return lang === "he" ? `חוסכים ${amount}` : `Save ${amount}`;
}

/** When a store last listed the price: today / yesterday / N days ago. */
export function lastSeenText(lang: Lang, isoDay: string): string {
  const seen = Date.parse(`${isoDay.slice(0, 10)}T00:00:00`);
  if (!Number.isFinite(seen)) return isoDay;
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const days = Math.round((today.getTime() - seen) / 86_400_000);
  if (days <= 0) return lang === "he" ? "היום" : "Today";
  if (days === 1) return lang === "he" ? "אתמול" : "Yesterday";
  return lang === "he" ? `לפני ${days} ימים` : `${days} days ago`;
}

export function inStockCount(lang: Lang, n: string): string {
  return lang === "he" ? `${n} במלאי` : `${n} in stock`;
}

export function showingText(lang: Lang, from: string, to: string, total: string): string {
  return lang === "he" ? `מציג ${from}–${to} מתוך ${total}` : `Showing ${from}–${to} of ${total}`;
}

export function partsCount(lang: Lang, n: number): string {
  if (lang === "he") return n === 1 ? "רכיב אחד" : `${n} רכיבים`;
  return n === 1 ? "1 part" : `${n} parts`;
}

/** Under a builder total that leaves parts out: "5 of 8 parts priced". */
export function pricedOf(lang: Lang, priced: number, all: number): string {
  return lang === "he" ? `מחיר ל-${priced} מתוך ${all} רכיבים` : `${priced} of ${all} parts priced`;
}

/** What clearing the build does, in the "New build" question. */
export function newBuildBody(lang: Lang, parts: number, saved: boolean): string {
  if (lang === "he") {
    const gone = parts === 1 ? "הרכיב שבחרתם יוסר מהבנייה." : `כל ${parts} הרכיבים שבחרתם יוסרו מהבנייה.`;
    return `${gone} ${saved ? "העותק ששמרתם יישאר בשמורים." : "כדי לא לאבד אותה, שמרו אותה קודם."}`;
  }
  const gone = parts === 1 ? "The part you picked will be removed." : `All ${parts} parts you picked will be removed.`;
  return `${gone} ${saved ? "Your saved copy stays in Saved." : "To keep this build, save it first."}`;
}

/** Builder table foot: "8 parts · cheapest price per part, from 3 stores". */
export function buildFootNote(lang: Lang, parts: number, stores: number): string {
  return lang === "he"
    ? `${partsCount(lang, parts)} · המחיר הזול ביותר לכל רכיב, מ-${stores === 1 ? "חנות אחת" : `${stores} חנויות`}`
    : `${partsCount(lang, parts)} · cheapest price per part, from ${stores === 1 ? "1 store" : `${stores} stores`}`;
}

type OkCheck = "socket" | "memoryType" | "memorySpeed" | "storage" | "coolerSocket" | "boardForm" | "gpuLength" | "coolerFit" | "psu" | "psuGpu";

/** A compatibility check that passed, with the value it matched on when the specs carry it. */
export function compatOkMessage(
  lang: Lang,
  check: OkCheck,
  parts: Record<string, { specs?: Record<string, unknown> }>,
  watts: number
): string {
  const spec = (slot: string, field: string): string => {
    const value = parts[slot]?.specs?.[field];
    return typeof value === "string" || typeof value === "number" ? String(value) : "";
  };
  const detail = (value: string): string => (value ? ` (${value})` : "");
  const he = lang === "he";
  switch (check) {
    case "socket":
      return (he ? "שקע המעבד תואם ללוח האם" : "CPU socket matches the motherboard") + detail(spec("motherboard", "socket") || spec("cpu", "socket"));
    case "memoryType":
      return (he ? "סוג הזיכרון ונפחו מתאימים ללוח האם" : "Memory type and capacity suit the motherboard") + detail(spec("motherboard", "memory_type") || spec("memory", "memory_type"));
    case "memorySpeed":
      return (he ? "מהירות הזיכרון בטווח שהלוח מצהיר עליו" : "Memory speed is within what the board lists") + detail(spec("memory", "speed_mhz") ? `${spec("memory", "speed_mhz")}MHz` : "");
    case "storage":
      return he ? "בלוח האם יש מספיק חיבורים לכוננים" : "The motherboard has enough connections for the drives";
    case "coolerSocket":
      return he ? "הקירור תומך בשקע המעבד" : "The cooler supports the CPU socket";
    case "boardForm":
      return (he ? "לוח האם נכנס למארז" : "The motherboard fits the case") + detail(spec("motherboard", "form_factor"));
    case "gpuLength":
      return he ? "כרטיס המסך נכנס לאורך המארז" : "The graphics card fits the case length";
    case "coolerFit":
      return he ? "הקירור נכנס למארז" : "The cooler fits the case";
    case "psu": {
      const cap = spec("psu", "wattage_w");
      return (he ? "ספק הכוח מספיק" : "The power supply is sufficient") + detail(cap ? (he ? `${cap}W מול ${watts}W משוערים` : `${cap}W against ~${watts}W`) : "");
    }
    case "psuGpu":
      return he ? "ספק הכוח עומד בהמלצת כרטיס המסך" : "The PSU meets the graphics card's recommendation";
  }
}

export function searchResultsCount(lang: Lang, n: number): string {
  const num = n.toLocaleString(lang === "he" ? "he-IL" : "en-US");
  return lang === "he" ? `${num} תוצאות עבור` : `${num} results for`;
}
