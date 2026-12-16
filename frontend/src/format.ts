/** Formatting helpers. All times are shown in the operational timezone, Africa/Dar_es_Salaam. */

export const TIMEZONE = 'Africa/Dar_es_Salaam';

export const humanize = (s: string | null | undefined): string =>
  s ? s.toLowerCase().replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase()) : '—';

const numberFormat = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 });

export const num = (n: number | string | null | undefined): string =>
  n === null || n === undefined || n === '' ? '—' : numberFormat.format(Number(n));

/** Work durations: whole hours or hours/minutes, never rounded whole-hour pay. */
export const workHours = (value: number | string | null | undefined): string => {
  if (value === null || value === undefined || value === '' || !Number.isFinite(Number(value))) return '—';
  const totalMinutes = Math.round(Number(value) * 60);
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  return minutes ? `${hours} h ${minutes} min` : num(hours);
};

export const money = (amount: number | string | null | undefined, currency = 'TZS'): string =>
  amount === null || amount === undefined ? '—' : `${currency} ${numberFormat.format(Number(amount))}`;

const dateTimeFormat = new Intl.DateTimeFormat('en-GB', {
  timeZone: TIMEZONE,
  day: '2-digit',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
});

/** A timestamp (ISO with offset) shown in East Africa Time. */
export const dateTime = (iso: string | null | undefined): string => (iso ? `${dateTimeFormat.format(new Date(iso))} EAT` : '—');

const dateFormat = new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', day: '2-digit', month: 'short', year: 'numeric' });
const weekdayFormat = new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', weekday: 'short' });
const weekdaySwahili = ['Jpl', 'Jtt', 'Jnn', 'Jtn', 'Alh', 'Ijm', 'Jms']; // Sun..Sat

/** A calendar date ("YYYY-MM-DD") — no timezone shift. */
export const dateOnly = (d: string | null | undefined): string => (d ? dateFormat.format(new Date(`${d.slice(0, 10)}T00:00:00Z`)) : '—');

/** A pay month runs from the 26th to the 25th and takes the name of the month it ends in. Matches backend/core/period_dates.py. */
export const PAY_MONTH_END_DAY = 25;

const addMonths = (month: string, count: number): string => {
  const date = new Date(Date.UTC(Number(month.slice(0, 4)), Number(month.slice(5, 7)) - 1 + count, 1));
  return date.toISOString().slice(0, 7);
};

export const payMonth = (d: string): string => (Number(d.slice(8, 10)) > PAY_MONTH_END_DAY ? addMonths(d.slice(0, 7), 1) : d.slice(0, 7));

export const previousMonth = (month: string): string => addMonths(month, -1);

export const payMonthRange = (month: string): { first: string; last: string } => ({
  first: `${addMonths(month, -1)}-${PAY_MONTH_END_DAY + 1}`,
  last: `${month}-${PAY_MONTH_END_DAY}`,
});

/** "26 Oct 2026 – 25 Nov 2026", for showing beside a month picker. */
export const payMonthDates = (month: string): string => {
  if (!/^\d{4}-\d{2}$/.test(month)) return '';
  const { first, last } = payMonthRange(month);
  return `${dateOnly(first)} – ${dateOnly(last)}`;
};

export const weekday = (d: string, lang: 'en' | 'sw' = 'en'): string => {
  const date = new Date(`${d}T00:00:00Z`);
  return lang === 'sw' ? weekdaySwahili[date.getUTCDay()] : weekdayFormat.format(date);
};

export const dayOfMonth = (d: string): number => Number(d.slice(8, 10));

/** Today's date in Dar es Salaam as "YYYY-MM-DD". */
export const todayLocal = (): string => {
  const parts = new Intl.DateTimeFormat('en-CA', { timeZone: TIMEZONE, year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date());
  const get = (t: string) => parts.find((p) => p.type === t)?.value || '';
  return `${get('year')}-${get('month')}-${get('day')}`;
};

/** Shared reporting-period guard. Never expand a mistyped year into centuries. */
export function periodDateError(start: string, end: string): string | null {
  const parsed = [start, end].map(value => new Date(`${value}T00:00:00Z`));
  if ([start, end].some((value, index) =>
    !/^\d{4}-\d{2}-\d{2}$/.test(value) || !Number.isFinite(parsed[index].getTime()) ||
    parsed[index].toISOString().slice(0, 10) !== value)) {
    return 'The pay period has an invalid date. Contact an administrator to correct it.';
  }
  if (parsed.some(date => date.getUTCFullYear() < 2000 || date.getUTCFullYear() > 2100)) {
    return 'Pay-period dates must be between 2000 and 2100. Check the four-digit year.';
  }
  const days = (parsed[1].getTime() - parsed[0].getTime()) / 86400000;
  if (days < 0) return 'The pay-period end date is before its start date.';
  if (days >= 366) return 'A pay period must cover no more than 366 calendar days. Check its dates.';
  return null;
}

/** Every date of a valid, bounded reporting period, inclusive ("YYYY-MM-DD"). */
export function datesBetween(start: string, end: string): string[] {
  if (periodDateError(start, end)) return [];
  const out: string[] = [];
  const d = new Date(`${start}T00:00:00Z`);
  const last = new Date(`${end}T00:00:00Z`);
  while (d <= last) {
    out.push(d.toISOString().slice(0, 10));
    d.setUTCDate(d.getUTCDate() + 1);
  }
  return out;
}

export const timeShort = (t: string | null | undefined): string => (t ? t.slice(0, 5) : '—');

const compactFormat = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 });
/** Short money for chart labels, e.g. "TZS 1.2M"; tooltips and tables keep the full amount. */
export const compactMoney = (amount: number, currency = 'TZS'): string => `${currency} ${compactFormat.format(amount)}`;

export const hoursAge = (hours: number): string => {
  if (hours < 1) return 'under 1 h';
  if (hours < 48) return `${Math.round(hours)} h`;
  return `${Math.floor(hours / 24)} d ${Math.round(hours % 24)} h`;
};

export const ageSince = (iso: string): string => hoursAge((Date.now() - new Date(iso).getTime()) / 3_600_000);

export const fileSize = (bytes: number): string =>
  bytes > 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;

// ---- Labels ----------------------------------------------------------------------------

export const WORKLOG_STATUS_LABELS: Record<string, string> = {
  DRAFT: 'Draft',
  PENDING_CTC_VERIFICATION: 'Awaiting CTC / CSO Technical',
  PENDING_PROVIDER_OTP_CONFIRMATION: 'Awaiting provider confirmation',
  PENDING_TECHNICAL_REVIEW: 'Awaiting technical review',
  PENDING_RPM_AUTHORIZATION: 'Awaiting RM authorization',
  PENDING_FINANCE_REVIEW: 'Awaiting regional finance review',
  FINANCE_REVIEWED: 'Finance reviewed',
  PENDING_ROUTING: 'Awaiting payor routing',
  ROUTED_FHI360: 'Routed to FHI360',
  ROUTED_CSO: 'Routed to CSO',
  APPROVED: 'Approved',
  PAID: 'Paid',
  RETURNED_TO_PROVIDER: 'Returned to provider',
  REJECTED: 'Rejected',
  BUDGET_HOLD: 'Historical hold',
  CANCELLED: 'Cancelled',
};
export const WORKLOG_STATUSES = Object.keys(WORKLOG_STATUS_LABELS);
export const WORKLOG_STATUS_LABELS_SW: Record<string, string> = {
  DRAFT: 'Rasimu', PENDING_CTC_VERIFICATION: 'Inasubiri CTC / CSO', PENDING_TECHNICAL_REVIEW: 'Inasubiri kitaalamu', PENDING_RPM_AUTHORIZATION: 'Inasubiri RM',
  APPROVED: 'Imeidhinishwa', PENDING_FINANCE_REVIEW: 'Inasubiri Fedha', FINANCE_REVIEWED: 'Imekaguliwa na Fedha', ROUTED_FHI360: 'Imetumwa FHI360', ROUTED_CSO: 'Imetumwa CSO',
  PAID: 'Imelipwa', RETURNED_TO_PROVIDER: 'Imerudishwa kwako', REJECTED: 'Imekataliwa', CANCELLED: 'Imefutwa',
  PENDING_PROVIDER_OTP_CONFIRMATION: 'Inasubiri uthibitisho wa mtoa huduma', PENDING_ROUTING: 'Inasubiri kupangiwa mlipaji', BUDGET_HOLD: 'Zuio la kihistoria',
};

export const CLAIM_STATUS_LABELS: Record<string, string> = {
  PENDING_CENTRAL_REVIEW: 'Awaiting assigned Central Finance review',
  DRAFT: 'Draft',
  VALIDATION_NEEDED: 'Validation needed',
  PENDING_COMMUNITY_VERIFICATION: 'Awaiting community verification',
  AWAITING_APPROVAL: 'Awaiting approval',
  PENDING_FINANCE_REVIEW: 'Awaiting regional finance review',
  APPROVED: 'Approved',
  HELD: 'Historical hold',
  BUDGET_HOLD: 'Historical hold',
  PENDING_ROUTING: 'Awaiting payor routing',
  READY: 'Ready for payment',
  EXPORTED: 'Exported',
  HANDED_OFF: 'Handed off to CSO',
  CANCELLED: 'Cancelled',
};
export const CLAIM_STATUSES = Object.keys(CLAIM_STATUS_LABELS);
export const CLAIM_STATUS_LABELS_SW: Record<string, string> = {
  PENDING_CENTRAL_REVIEW: 'Inasubiri mapitio ya Fedha Kuu', DRAFT: 'Rasimu', VALIDATION_NEEDED: 'Inahitaji uhakiki', PENDING_COMMUNITY_VERIFICATION: 'Inasubiri uhakiki wa jamii',
  AWAITING_APPROVAL: 'Inasubiri idhini', PENDING_FINANCE_REVIEW: 'Inasubiri Fedha', APPROVED: 'Imeidhinishwa', HELD: 'Zuio la kihistoria', BUDGET_HOLD: 'Zuio la kihistoria',
  PENDING_ROUTING: 'Inasubiri kupangiwa mlipaji', READY: 'Tayari kwa malipo', EXPORTED: 'Imewekwa kwenye kundi la malipo', HANDED_OFF: 'Imekabidhiwa CSO', CANCELLED: 'Imefutwa',
};

export const PAYMENT_STATUS_LABELS: Record<string, string> = {
  NOT_STARTED: 'Not started',
  PENDING: 'Pending payment',
  PARTIALLY_RECORDED: 'Partially recorded',
  PROOF_REQUIRED: 'Proof required',
  PAID: 'Paid',
  FAILED: 'Failed',
  RECONCILED: 'Reconciled',
};
export const PAYMENT_STATUSES = Object.keys(PAYMENT_STATUS_LABELS);
export const PAYMENT_STATUS_LABELS_SW: Record<string, string> = {
  NOT_STARTED: 'Haijaanza', PENDING: 'Inasubiri malipo', PARTIALLY_RECORDED: 'Imerekodiwa kwa sehemu', PROOF_REQUIRED: 'Inahitaji uthibitisho', PAID: 'Imelipwa',
  PARTIAL: 'Malipo ya sehemu', FAILED: 'Imeshindikana', RECONCILED: 'Imepatanishwa',
};

export const LOCATION_LABELS: Record<string, string> = {
  WITHIN_GEOFENCE: 'Within facility area',
  OUTSIDE_GEOFENCE: 'Outside facility area – for review',
  NO_GPS: 'No location captured – for review',
  NO_GEOFENCE: 'Facility area not configured – for review',
  COMMUNITY_REVIEW: 'Community location – for supervisor review',
  NOT_CAPTURED: 'Location not requested',
};

export const WORKLOG_ACTION_LABELS: Record<string, string> = {
  create: 'Created',
  edit_header: 'Edited header',
  edit_entry: 'Edited daily entry',
  delete_entry: 'Deleted daily entry',
  submit: 'Submit',
  recall: 'Recalled submission for editing',
  cancel: 'Cancel work log',
  verify: 'Verify and approve (CTC)',
  return: 'Return to provider',
  confirm_otp: 'Confirmed by SMS code',
  decline: 'Decline (report a problem)',
  endorse: 'Approve technical review',
  return_to_reviewer: 'Return to previous reviewer',
  reject: 'Reject',
  authorize: 'Authorize (RM)',
  finance_timesheet_approve: 'Approve timesheet',
  finance_review: 'Complete finance review',
  route_fhi360: 'Route to FHI360',
  route_cso: 'Route to CSO',
  paid: 'Record paid',
  hold: 'Historical hold',
  release: 'Release historical hold',
  reopen: 'Reopen for correction',
  facility_endorse: 'Facility in-charge endorsement',
  opened: 'Opened for review',
  otp_resend: 'Requested a new code',
  otp_failed: 'Incorrect code entered',
};

export const CLAIM_ACTION_LABELS: Record<string, string> = {
  central_approve: 'Approve Services for payment',
  create: 'Created',
  verify_community: 'Verify community service',
  revalidate: 'Revalidate',
  submit: 'Submit for approval',
  approve: 'Approve',
  send_back: 'Send back for validation',
  release: 'Release budget hold',
  mark_ready: 'Mark ready for payment',
  cancel: 'Cancel claim',
  export: 'Exported in batch',
  batch_reversed: 'Batch reversed',
  hand_off: 'Handed off to CSO',
  cso_receive: 'CSO acknowledged receipt',
  record_payment: 'Payment recorded',
  upload_proof: 'Proof uploaded',
  confirm_paid: 'Confirm paid',
  reconcile: 'Reconcile',
};

export const CLAIM_ACTION_LABELS_SW: Record<string, string> = {
  central_approve: 'Idhinisha Huduma kwa malipo',
  create: 'Imeundwa',
  verify_community: 'Hakiki huduma ya jamii',
  revalidate: 'Hakiki upya',
  submit: 'Wasilisha kwa idhini',
  approve: 'Idhinisha',
  send_back: 'Rudisha kwa uhakiki',
  release: 'Achilia zuio la bajeti',
  mark_ready: 'Weka tayari kwa malipo',
  cancel: 'Ghairi dai',
  export: 'Imewekwa kwenye kundi la malipo',
  batch_reversed: 'Kundi la malipo limebatilishwa',
  hand_off: 'Imekabidhiwa CSO',
  cso_receive: 'CSO imethibitisha kupokea',
  record_payment: 'Malipo yamerekodiwa',
  upload_proof: 'Uthibitisho umepakiwa',
  confirm_paid: 'Thibitisha yamelipwa',
  reconcile: 'Patanisha',
};

export const WORKLOG_REASON_REQUIRED = new Set(['return', 'return_to_reviewer', 'reject', 'hold', 'release', 'reopen', 'decline']);
export const CLAIM_REASON_REQUIRED = new Set(['send_back', 'cancel']);
export const DESTRUCTIVE_ACTIONS = new Set(['return', 'return_to_reviewer', 'reject', 'hold', 'reopen', 'decline', 'cancel', 'send_back']);

export const ROLE_LABELS: Record<string, string> = {
  PROVIDER: 'Provider',
  SUPERVISOR: 'CTC In-Charge / Supervisor',
  FACILITY_IN_CHARGE: 'Facility In-Charge',
  TECHNICAL_OFFICER: 'FHI360 Technical Officer',
  CSO_TECHNICAL_OFFICER: 'CSO Technical Officer',
  RPM: 'Regional Manager (RM)',
  REGIONAL_FINANCE: 'Regional Finance',
  COMMUNITY_VERIFIER: 'Community Verifier',
  FHI360_FINANCE: 'FHI360 Finance',
  CSO_FINANCE: 'CSO Finance',
  OVERSIGHT: 'Oversight',
  CENTRAL_ADMIN: 'Central Admin',
  REGIONAL_ADMIN: 'Regional Admin',
  SYSTEM_ADMIN: 'System Admin',
  SUPER_ADMIN: 'Super Admin',
};

/** Plain names for payment routes: FHI360 pays route A; the assigned CSO pays routes B and C. */
export const ROUTE_LABELS: Record<string, string> = {
  A: 'FHI360 Payment',
  B: 'CSO Payment · Facility payroll',
  C: 'CSO Payment · Community',
};
export const ROUTE_LABELS_SW: Record<string, string> = {
  A: 'Malipo ya FHI360',
  B: 'Malipo ya CSO · Payroll ya kituo',
  C: 'Malipo ya CSO · Jamii',
};
export const routeLabel = (r: string | null | undefined, lang?: string): string => {
  const sw = lang === 'sw';
  if (!r) return sw ? 'Hakuna njia ya malipo' : 'No payment route';
  return (sw && ROUTE_LABELS_SW[r]) || ROUTE_LABELS[r] || r;
};

export const roleLabel = (r: string | null | undefined): string => (r ? ROLE_LABELS[r] || humanize(r) : '—');
export const label = (map: Record<string, string>, key: string | null | undefined): string => (key ? map[key] || humanize(key) : '—');

/** Cadre names readers recognise, instead of codes such as DATA_CLERK. Unknown codes are made readable. */
export const CADRE_NAMES: Record<string, { en: string; sw: string; short: { en: string; sw: string } }> = {
  CHW: { en: 'Community Health Worker', sw: 'Mhudumu wa Afya Ngazi ya Jamii', short: { en: 'CHW', sw: 'CHW' } },
  HCP: { en: 'Health Care Provider', sw: 'Mtoa Huduma za Afya', short: { en: 'HCP', sw: 'HCP' } },
  DATA_CLERK: { en: 'Data Clerk', sw: 'Karani wa Takwimu', short: { en: 'Data Clerk', sw: 'Karani' } },
};
export const cadreName = (code: string | null | undefined, lang?: string, short = false): string => {
  if (!code) return '—';
  const known = CADRE_NAMES[code];
  if (!known) return humanize(code);
  const sw = lang === 'sw';
  return short ? (sw ? known.short.sw : known.short.en) : sw ? known.sw : known.en;
};

export const WORK_TYPE_NAMES: Record<string, { en: string; sw: string }> = {
  PAYROLL: { en: 'Payroll', sw: 'Mshahara' },
  SERVICES: { en: 'Services', sw: 'Huduma' },
  LEGACY: { en: 'Legacy', sw: 'Ya zamani' },
};
/** A CHW's monthly timesheet is an allowance (stipend, transport, communication), not a salary. */
export const CHW_ALLOWANCE_NAME = { en: 'Allowance', sw: 'Posho' };
export const workTypeName = (type: string | null | undefined, lang?: string, cadre?: string | null): string =>
  !type ? '—'
    : type === 'PAYROLL' && cadre === 'CHW' ? CHW_ALLOWANCE_NAME[lang === 'sw' ? 'sw' : 'en']
      : WORK_TYPE_NAMES[type] ? WORK_TYPE_NAMES[type][lang === 'sw' ? 'sw' : 'en'] : humanize(type);
/** "Payroll timesheet", or for a CHW "Allowance timesheet". */
export const payrollTimesheetName = (cadre: string | null | undefined, sw: boolean): string =>
  cadre === 'CHW' ? (sw ? 'Jedwali la posho' : 'Allowance timesheet') : (sw ? 'Jedwali la mshahara' : 'Payroll timesheet');

/** Two letters for an avatar: "Janeth Mandepu" -> "JM". */
export const initialsOf = (name: string | null | undefined): string =>
  (name || '').split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]?.toUpperCase() || '').join('') || '?';
