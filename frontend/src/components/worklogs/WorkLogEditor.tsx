import { ApprovalStepper } from './ApprovalStepper';
import { AdminAudit } from '../AdminAudit';
import React, { useEffect, useMemo, useState } from 'react';
import { api } from '../../api';
import { useOutbox, useReloadOnSync } from '../../offline';
import { useAuth } from '../../AuthContext';
import { dateOnly, datesBetween, dayOfMonth, money, num, periodDateError, todayLocal, WORKLOG_ACTION_LABELS, weekday, workHours } from '../../format';
import { useAction, useApi } from '../../hooks';
import { navigate } from '../../nav';
import { PayoutEstimateData, Section as SectionRow, WorkLogDetail } from '../../types';
import { Alert, AuditTimeline, Field, ReasonDialog, StatusBadge, WorkTypeChip } from '../ui';
import { Icon } from '../Icon';
import '../../pages/polish-provider.css';
import { captureLocation, DayEntryForm } from './DayEntryForm';
import { LEAVE_TYPES, LeaveDay, LeavePanel, leaveName } from './LeavePanel';
import { OtpPanel } from './OtpPanel';
import { ServiceTargets } from './ServiceTargets';
import { EntriesView, FlagsList, latestReturn, returnFlags, TotalsPanel } from './shared';

const WEEK_EN = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const WEEK_SW = ['Jtt', 'Jnn', 'Jtn', 'Alh', 'Ijm', 'Jms', 'Jpl'];

export function HeaderForm({ log, onSaved }: { log: WorkLogDetail; onSaved: (l: WorkLogDetail) => void }) {
  const { t } = useAuth();
  const isHcp = log.cadre.code === 'HCP';
  const hidesPeriodComment = isHcp || ['CHW', 'DATA_CLERK'].includes(log.cadre.code);
  const sections = useApi<SectionRow[]>(log.cadre.uses_section ? '/admin/sections' : null);
  const [occupation, setOccupation] = useState(log.occupation || '');
  const [occupationOther, setOccupationOther] = useState(log.occupation_other || '');
  const [section, setSection] = useState(log.section || '');
  const [comment, setComment] = useState(log.period_comment || '');
  const [saved, setSaved] = useState(false);
  const { busy, error, run } = useAction();
  const options = log.cadre.occupation_options || [];
  const isOther = occupation.toLowerCase().startsWith('other');
  const a = log.assignment;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaved(false);
    const body: Record<string, string | null> = {};
    if (!hidesPeriodComment) body.period_comment = comment.trim() || null;
    if (options.length && occupation) {
      body.occupation = occupation;
      body.occupation_other = isOther ? occupationOther.trim() : null;
    }
    if (log.cadre.uses_section && section) body.section = section;
    const result = await run(() => api.put<WorkLogDetail>(`/worklogs/${log.id}`, body));
    if (result) {
      setSaved(true);
      onSaved(result);
    }
  };

  return (
    <form className="card stack editor-details" onSubmit={submit}>
      <h3>{t('header')}</h3>
      <dl className="facts">
        {(
          [
            ['region', a?.region],
            ['district', a?.district],
            ['ward', a?.ward],
            ['facility', a?.facility],
            ['community', a?.community_area],
          ] as const
        )
          .filter(([, v]) => v)
          .map(([k, v]) => (
            <div key={k}>
              <dt>{t(k)}</dt>
              <dd>{v}</dd>
            </div>
          ))}
      </dl>
      <div className="grid-2">
        {options.length > 0 && (
          <Field label={t('occupation')}>
            <select value={occupation} disabled={!log.can_edit} onChange={(e) => setOccupation(e.target.value)}>
              <option value="">—</option>
              {options.map((o) => (
                <option key={o} value={o}>
                  {o}
                </option>
              ))}
            </select>
          </Field>
        )}
        {options.length > 0 && isOther && (
          <Field label={t('occupationOther')}>
            <input required maxLength={100} disabled={!log.can_edit} value={occupationOther} onChange={(e) => setOccupationOther(e.target.value)} />
          </Field>
        )}
        {log.cadre.uses_section && (
          <Field label={t('section')}>
            <select value={section} disabled={!log.can_edit} onChange={(e) => setSection(e.target.value)}>
              <option value="">—</option>
              {(sections.data || []).map((s) => (
                <option key={s.code} value={s.code}>
                  {s.name}
                </option>
              ))}
            </select>
          </Field>
        )}
      </div>
      {!hidesPeriodComment && <Field label={t('periodComment')}>
        <textarea rows={2} maxLength={2000} disabled={!log.can_edit} value={comment} onChange={(e) => setComment(e.target.value)} />
      </Field>}
      <Alert>{error || sections.error}</Alert>
      {saved && <Alert kind="success">{t('saved')}</Alert>}
      {log.can_edit && (
        <div className="row">
          <button className="btn btn-secondary" disabled={busy}>
            {busy ? t('saving') : t('saveDetails')}
          </button>
        </div>
      )}
    </form>
  );
}

/** One correctly aligned calendar month at a time, within the reporting period. */
export function DayCalendar({
  log,
  selected,
  initialMonth,
  flaggedDates,
  onSelect,
}: {
  log: WorkLogDetail;
  selected: string | null;
  initialMonth?: string;
  flaggedDates: Set<string>;
  onSelect: (d: string) => void;
}) {
  const { t, lang, me } = useAuth();
  const today = todayLocal();
  const dates = useMemo(() => datesBetween(log.period.start_date, log.period.end_date),
    [log.period.start_date, log.period.end_date]);
  const months = useMemo(() => Array.from(new Set(dates.map(date => date.slice(0, 7)))), [dates]);
  const focusDate = selected && selected >= log.period.start_date && selected <= log.period.end_date
    ? selected : today >= log.period.start_date && today <= log.period.end_date ? today : log.period.start_date;
  const preferredMonth = !selected && initialMonth && months.includes(initialMonth)
    ? initialMonth : focusDate.slice(0, 7);
  const [visibleMonth, setVisibleMonth] = useState(preferredMonth);
  // After saving a day the selection clears; stay on that month rather than jumping to today's.
  useEffect(() => { if (selected) setVisibleMonth(selected.slice(0, 7)); }, [selected]);
  useEffect(() => setVisibleMonth(preferredMonth), [log.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const dateError = periodDateError(log.period.start_date, log.period.end_date);
  if (dateError) return <div role="alert" className="alert alert-warn">{dateError} {lang === 'sw' ? 'Wasiliana na msimamizi kurekebisha tarehe za mwezi.' : 'Contact an administrator to correct the monthly reporting dates.'}</div>;
  const month = months.includes(visibleMonth) ? visibleMonth : preferredMonth;
  const monthIndex = months.indexOf(month);
  const visibleDates = dates.filter(date => date.startsWith(`${month}-`));
  const monthLabel = (value: string) => new Intl.DateTimeFormat(lang === 'sw' ? 'sw-TZ' : 'en-GB', {
    month: 'long', year: 'numeric', timeZone: 'UTC',
  }).format(new Date(`${value}-01T00:00:00Z`));
  const byDate = new Map(log.entries.map((e) => [e.entry_date, e]));
  const chwPayroll = ['CHW', 'HCP', 'DATA_CLERK'].includes(log.cadre.code) && log.work_type === 'PAYROLL';
  // Payroll records hours only: each worked date needs the hours worked, nothing to count.
  const timeOnly = log.work_type === 'PAYROLL' && log.workflow_version >= 2 && me?.client_settings.payroll_time_only === true;
  const sundayOff = !log.review_summary.limits.sunday_allowed;
  const missingDates = dates.filter(d => d <= today && !byDate.has(d) &&
    !(sundayOff && new Date(`${d}T00:00:00Z`).getUTCDay() === 0));
  // Restart Monday-first padding for each month, including partial periods.
  const holidays = new Map<string, string>();
  (log.period.holidays || []).forEach((day) => {
    const name = lang === 'sw' ? day.name_sw : day.name_en;
    holidays.set(day.date, holidays.has(day.date) ? `${holidays.get(day.date)} / ${name}` : name);
  });
  const visibleHolidays = visibleDates.filter(d => holidays.has(d));
  const firstDow = visibleDates.length ? (new Date(`${visibleDates[0]}T00:00:00Z`).getUTCDay() + 6) % 7 : 0;
  return (
    <section className="card stack day-calendar" aria-labelledby="cal-title">
      <div className="row-between">
        <h3 id="cal-title">{t('calendar')}</h3>
        <span className="cal-total">
          <span className="sr-only">{lang === 'sw' ? 'Jumla ya kipindi' : 'Period total'}: </span>
          <strong>{num(log.totals.days)}</strong> {t('days').toLowerCase()} · <strong>{workHours(log.totals.hours)}</strong> {t('hours').toLowerCase()}
          {log.entries.some((row) => row.leave_type) && <> · <strong>{num(log.entries.filter((row) => row.leave_type).length)}</strong> {lang === 'sw' ? 'likizo' : 'leave'}</>}
        </span>
      </div>
      <p className="muted small">{log.can_edit ? t('calendarHint') : log.status === 'DRAFT' && log.period.status === 'CLOSED' ? t('periodClosedDraft') : t('locked')}</p>
      {chwPayroll && <div className="notice notice-info cal-missing">
        <div className="cal-missing-text">
          <strong>{lang === 'sw' ? 'Jaza daftari la mwezi mzima' : `Complete your monthly ${log.cadre.code === 'DATA_CLERK' ? 'Data Clerk' : log.cadre.code} timesheet`}</strong>
          <p>{timeOnly
            ? (lang === 'sw' ? 'Chagua kila tarehe uliyofanya kazi na uweke jumla ya masaa ya siku hiyo.' : 'Choose each date you worked and enter the total hours worked that day.')
            : lang === 'sw'
              ? 'Chagua kila tarehe uliyofanya kazi. Weka 0 ikiwa hakuna shughuli.'
              : 'Choose each date you worked. Enter 0 where nothing happened.'}
            {' '}<span className="cal-missing-count">{lang === 'sw'
              ? `Tarehe zilizopita bila rekodi: ${missingDates.length}.`
              : `${missingDates.length} past eligible dates have no entry.`}</span>
            {sundayOff && (lang === 'sw' ? ' Jumapili haziruhusiwi.' : ' Sundays are excluded.')}</p>
        </div>
        {log.can_edit && missingDates.length > 0 && <button type="button" className="btn btn-secondary btn-sm" onClick={() => onSelect(missingDates[0])}>
          {lang === 'sw' ? 'Fungua tarehe inayofuata bila rekodi' : 'Open next date without an entry'}
        </button>}
      </div>}
      <nav className="calendar-navigation" aria-label={lang === 'sw' ? 'Chagua mwezi wa kalenda' : 'Calendar month navigation'}>
        <button type="button" className="btn btn-secondary btn-sm"
          aria-label={lang === 'sw' ? 'Mwezi uliotangulia' : 'Previous month'}
          disabled={monthIndex <= 0} onClick={() => setVisibleMonth(months[monthIndex - 1])}>‹</button>
        <select aria-label={lang === 'sw' ? 'Mwezi wa kalenda' : 'Calendar month'} value={month}
          onChange={event => setVisibleMonth(event.target.value)}>
          {months.map(value => <option key={value} value={value}>{monthLabel(value)}</option>)}
        </select>
        <button type="button" className="btn btn-secondary btn-sm"
          aria-label={lang === 'sw' ? 'Mwezi unaofuata' : 'Next month'}
          disabled={monthIndex < 0 || monthIndex >= months.length - 1}
          onClick={() => setVisibleMonth(months[monthIndex + 1])}>›</button>
      </nav>
      <div className="calendar" role="grid" aria-label={`${t('calendar')} · ${monthLabel(month)}`}>
        {(lang === 'sw' ? WEEK_SW : WEEK_EN).map((d) => (
          <div key={d} className="calendar-head" role="columnheader">
            {d}
          </div>
        ))}
        {Array.from({ length: firstDow }, (_, i) => (
          <div key={`pad-${i}`} aria-hidden />
        ))}
        {visibleDates.map((d) => {
          const entry = byDate.get(d);
          const future = d > today;
          const sunday = sundayOff && new Date(`${d}T00:00:00Z`).getUTCDay() === 0;
          const disabled = future || (!log.can_edit && !entry) || (chwPayroll && sunday && !entry);
          const leave = entry?.leave_type;
          const classes = ['day', entry && !leave ? 'has-entry' : '', leave ? 'is-leave' : '', entry?.pending ? 'is-pending' : '', holidays.has(d) ? 'is-holiday' : '', flaggedDates.has(d) ? 'is-flagged' : '', selected === d ? 'is-selected' : ''].filter(Boolean).join(' ');
          const waiting = entry?.pending ? (lang === 'sw' ? 'imehifadhiwa kwenye simu, haijatumwa' : 'saved on this phone, not sent yet') : '';
          const state = future ? t('future') : chwPayroll && sunday && !entry ? (lang === 'sw' ? 'Jumapili hairuhusiwi' : 'Sunday excluded') : flaggedDates.has(d) ? t('flagged') : leave ? leaveName(leave, lang === 'sw') : entry ? `${t('recorded')}: ${workHours(entry.hours_worked)}${waiting ? ` (${waiting})` : ''}` : '';
          return (
            <button
              key={d}
              type="button"
              className={classes}
              disabled={disabled}
              aria-pressed={selected === d}
              title={holidays.get(d)}
              aria-label={`${weekday(d, lang)} ${d}${holidays.has(d) ? ` – ${holidays.get(d)}` : ''}${state ? ` – ${state}` : ''}`}
              onClick={() => onSelect(d)}
            >
              <span className="day-num">{dayOfMonth(d)}</span>
              <span className="day-meta">{leave ? LEAVE_TYPES[leave]?.short : entry ? workHours(entry.hours_worked) : flaggedDates.has(d) ? '!' : holidays.has(d) ? (lang === 'sw' ? 'Sikukuu' : 'Holiday') : ''}</span>
            </button>
          );
        })}
      </div>
      <div className="legend" aria-hidden>
        <span className="lg-entry">{t('recorded')}</span>
        <span className="lg-flag">{t('flagged')}</span>
        {log.work_type === 'PAYROLL' && <span className="lg-leave">{lang === 'sw' ? 'Likizo (SL ugonjwa, ML uzazi, PL baba)' : 'Leave (SL sick, ML maternity, PL paternity)'}</span>}
        {log.entries.some((entry) => entry.pending) && <span className="lg-pending">{lang === 'sw' ? 'Kwenye simu, haijatumwa' : 'On this phone, not sent yet'}</span>}
        <span>{t('future')}</span>
        {holidays.size > 0 && <span className="lg-holiday">{lang === 'sw' ? 'Sikukuu' : 'Public holiday'}</span>}
      </div>
      {visibleHolidays.length > 0 && <p className="muted small">
        {lang === 'sw' ? 'Sikukuu' : 'Public holidays'}: {visibleHolidays.map(d => `${dateOnly(d)} ${holidays.get(d)}`).join(' · ')}
      </p>}
    </section>
  );
}

function SubmitPanel({ log, onSubmitted }: { log: WorkLogDetail; onSubmitted: (l: WorkLogDetail) => void }) {
  const { me, t, lang } = useAuth();
  const [attest, setAttest] = useState(false);
  const { busy, error, run } = useAction();
  // Submitting needs internet, and every day saved on this phone must reach the server first.
  const { waiting, online } = useOutbox();
  const daysOnPhone = waiting.filter((item) => item.kind === 'entry' && item.logId === log.id).length;
  const gpsRequired = !!me?.client_settings.gps_required_on_submit;
  const gpsOnSubmit = gpsRequired || !!me?.client_settings.gps_capture_events.includes('SUBMIT');
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const result = await run(async () => {
      const fix = gpsOnSubmit ? await captureLocation() : null;
      if (gpsRequired && !fix) throw new Error(t('gpsRequired'));
      return api.post<WorkLogDetail>(`/worklogs/${log.id}/actions/submit`, { attest: true, ...(fix || {}) });
    });
    if (result) {
      setAttest(false);
      onSubmitted(result);
    }
  };
  return (
    <form className="card stack submit-panel" onSubmit={submit}>
      <h3>{t('submitTitle')}</h3>
      {!!log.service_targets?.some(row => row.left) && <p className="alert alert-warn">
        {lang === 'sw'
          ? 'Baadhi ya huduma hazijafikia siku za chini. Bado unaweza kuwasilisha.'
          : 'Some services are below their minimum days. You can still submit.'}
      </p>}
      <label className="row submit-attest" style={{ alignItems: 'flex-start' }}>
        <input type="checkbox" checked={attest} onChange={(e) => setAttest(e.target.checked)} required />
        <span>{t('attest')}</span>
      </label>
      {gpsOnSubmit && <span className="field-hint">{lang === 'sw' ? 'Mahali ulipo panarekodiwa unapowasilisha.' : 'Your location is recorded when you submit.'}</span>}
      <Alert>{error}</Alert>
      {!online && <Alert kind="info">{lang === 'sw'
        ? 'Kuwasilisha kunahitaji mtandao. Unaweza kuendelea kujaza siku; wasilisha mtandao ukirudi.'
        : 'Submitting needs internet. You can keep recording days; submit when you are back online.'}</Alert>}
      {online && daysOnPhone > 0 && <Alert kind="info">{lang === 'sw'
        ? `Siku ${daysOnPhone} zilizohifadhiwa kwenye simu bado zinatumwa. Wasilisha zikishafika.`
        : `${daysOnPhone} ${daysOnPhone === 1 ? 'day' : 'days'} saved on this phone ${daysOnPhone === 1 ? 'is' : 'are'} still being sent. Submit once ${daysOnPhone === 1 ? 'it has' : 'they have'} arrived.`}</Alert>}
      <div className="row">
        <button className="btn btn-primary btn-lg submit-button" disabled={!attest || busy || log.entries.length === 0 || !online || daysOnPhone > 0}>
          {busy ? t('submitting') : t('submit')}
        </button>
      </div>
    </form>
  );
}

/** What the log would earn under configured rates; clearly not an approved amount. */
function PayoutEstimate({ logId, version }: { logId: number; version: string }) {
  const { t, lang } = useAuth();
  const { data } = useApi<PayoutEstimateData>(`/worklogs/${logId}/estimate?v=${encodeURIComponent(version)}`);
  if (!data) return null;
  return (
    <section className="card stack" aria-labelledby="estimate-title">
      <h3 id="estimate-title">{t('estimateTitle')}</h3>
      {data.totals.length ? (
        <>
          <p className="estimate-total">{data.totals.map((x) => money(x.amount, x.currency)).join(' + ')}</p>
          <ul className="muted small">
            {data.lines.map((l, i) => (
              <li key={i}>
                {l.category} · {l.component}: {num(Number(l.units))} × {money(l.rate, l.currency)} = {money(l.amount, l.currency)}
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="muted">{t('estimateNone')}</p>
      )}
      <span className="badge badge-warn" style={{ justifySelf: 'start' }}>{lang === 'sw' ? 'Makadirio tu, si malipo yaliyoidhinishwa.' : 'Estimate only, not approved pay.'}</span>
    </section>
  );
}

/** Provider work-log editor: header, day-by-day entries, totals and submission. */
export function WorkLogEditor({ logId, initialDate, initialMonth, onBack }: { logId: number; initialDate?: string; initialMonth?: string; onBack: () => void }) {
  const { me, t, lang } = useAuth();
  const { data: log, error, loading, setData, reload } = useApi<WorkLogDetail>(`/worklogs/${logId}`);
  useReloadOnSync(reload); // days saved offline were just sent: show what the server now holds
  const [selected, setSelected] = useState<string | null>(initialDate || null);
  const [cancelling, setCancelling] = useState(false);
  const [recalling, setRecalling] = useState(false);
  const flags = useMemo(() => (log ? returnFlags(log) : []), [log]);
  const flaggedDates = useMemo(() => new Set(flags.map((f) => f.entry_date)), [flags]);
  const captureOnEntry = !!me?.client_settings.gps_capture_events.includes('ENTRY');

  useEffect(() => {
    if (selected) document.getElementById('day-form')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, [selected]);

  if (!log) return error ? <Alert>{error}</Alert> : loading ? <p className="muted">{t('loading')}</p> : null;

  const returned = log.status === 'RETURNED_TO_PROVIDER' ? latestReturn(log) : null;
  const entry = selected ? log.entries.find((e) => e.entry_date === selected) : undefined;

  const dayOpen = Boolean(selected && log.can_edit);
  const sw = lang === 'sw';

  return (
    <div className="stack-lg editor">
      <div className="row-between editor-toolbar">
        <button className="btn btn-ghost btn-sm" onClick={onBack}>
          ← {t('back')}
        </button>
        <button className="btn btn-secondary btn-sm" onClick={() => navigate('print', log.id)}>
          {t('print')}
        </button>
      </div>
      <header className="card editor-head">
        <div className="editor-head-top">
          <div className="editor-head-text">
            <WorkTypeChip type={log.work_type} cadre={log.cadre_code} />
            <h2>{log.cadre.form_title || log.cadre.name}</h2>
            <p className="muted small nowrap">{dateOnly(log.period.start_date)} – {dateOnly(log.period.end_date)} · #{log.id}</p>
          </div>
          <div className="badges editor-head-badges">
            <StatusBadge kind="log" status={log.status} />
            {log.claims.map((c) => (
              <span key={c.id} className="badges">
                <StatusBadge kind="claim" status={c.status} />
                <StatusBadge kind="payment" status={c.payment_status} />
              </span>
            ))}
          </div>
        </div>
        <ApprovalStepper status={log.status} audit={log.audit} hoursInStatus={log.hours_in_status} facilityEndorsed={log.endorsements.find((e) => e.version === log.version && e.kind === 'FACILITY_IN_CHARGE')?.actor_name} technicalReviewer={log.cadre?.technical_reviewer_title} workflowVersion={log.workflow_version} workType={log.work_type} communityOnly={!!log.assignment && !log.assignment.facility} />
      </header>
      {log.status === 'REJECTED' && log.can_edit && <Alert kind="warn">
        {sw ? 'Jedwali hili limekataliwa. Lirekebishe na uwasilishe tena.' : 'This timesheet was rejected. Correct it and submit again.'}
      </Alert>}
      {log.status !== 'RETURNED_TO_PROVIDER' && log.review_feedback?.map((feedback, index) =>
        feedback.comment ? <Alert kind="warn" key={index}>{feedback.comment}</Alert> : null)}
      {log.available_actions.includes('recall') && (
        <section className="card editor-recall">
          <div>
            <h3>{sw ? 'Unahitaji kurekebisha taarifa hii?' : 'Need to correct this submission?'}</h3>
            <p className="muted small">{sw
              ? 'Unaweza kuihariri tena hadi mapitio ya CTC yaanze.'
              : 'You can edit it again until CTC review starts.'}</p>
          </div>
          <button className="btn btn-secondary" type="button" onClick={() => setRecalling(true)}>
            {sw ? 'Rudisha ili kuhariri' : 'Return to editing'}
          </button>
        </section>
      )}

      {returned && (
        <div className="alert alert-warn" role="status">
          <strong>{t('returnedTitle')}</strong>
          {returned.comment && (
            <p style={{ margin: '0.3rem 0 0' }}>
              {t('reviewerSays')} ({returned.actor_name || '—'}): “{returned.comment}”
            </p>
          )}
          <FlagsList flags={flags} cadre={log.cadre} lang={lang} />
        </div>
      )}

      {log.awaiting_my_otp && <OtpPanel log={log} onChanged={setData} />}

      <HeaderForm key={log.id} log={log} onSaved={setData} />

      <div className={`editor-main${dayOpen ? ' has-day' : ''}`}>
        <DayCalendar log={log} selected={selected} initialMonth={initialMonth} flaggedDates={flaggedDates} onSelect={setSelected} />
        <div className="editor-side">
          {dayOpen && selected && entry?.leave_type && (
            <LeaveDay key={`leave-${selected}`} log={log} date={selected}
              onSaved={(l) => { setData(l); setSelected(null); }} onClose={() => setSelected(null)} />
          )}
          {dayOpen && selected && !entry?.leave_type && (
            <DayEntryForm
              key={`${selected}-${entry?.id ?? 'new'}`}
              log={log}
              date={selected}
              entry={entry}
              flags={flags}
              captureOnEntry={captureOnEntry}
              onSaved={(l) => {
                setData(l);
                setSelected(null);
              }}
              onClose={() => setSelected(null)}
            />
          )}
          <LeavePanel log={log} onSaved={setData} />
          {log.available_actions.includes('submit') && <SubmitPanel log={log} onSubmitted={setData} />}
          {log.status === 'DRAFT' && log.can_edit && todayLocal() < log.period.end_date && (
            <p className="notice notice-info editor-submit-date">
              <Icon name="calendar" size={18} />
              <span>{sw
                ? `Unaweza kuwasilisha tarehe ${dateOnly(log.period.end_date)}.`
                : `You can submit on ${dateOnly(log.period.end_date)}.`}</span>
            </p>
          )}
          <ServiceTargets rows={log.service_targets} lang={lang} endDate={log.period.end_date} />
          <TotalsPanel log={log} lang={lang} title={t('totals')} />
          {log.work_type !== 'PAYROLL' && <PayoutEstimate logId={log.id} version={log.updated_at} />}
        </div>
      </div>

      {log.entries.length > 0 && (!log.can_edit || !selected) && (
        <section className="card stack">
          <h3>{t('dailyEntries')}</h3>
          <EntriesView log={log} lang={lang} flags={flags} />
        </section>
      )}

      {log.available_actions.includes('cancel') && (
        <div className="row">
          <button className="btn btn-ghost btn-sm" onClick={() => setCancelling(true)}>
            {t('cancelLog')}
          </button>
        </div>
      )}
      {cancelling && (
        <ReasonDialog
          title={t('cancelLog')}
          description={lang === 'sw'
            ? 'Huwezi kutendua hili wala kuanza rekodi mpya ya mwezi huu.'
            : 'This cannot be undone. You cannot start a new record for this month.'}
          required={false}
          danger
          confirmLabel={t('cancelLog')}
          onConfirm={async (comment) => {
            setData(await api.post<WorkLogDetail>(`/worklogs/${log.id}/actions/cancel`, { comment: comment || null, expected_version: log.version }));
            setCancelling(false);
          }}
          onClose={() => setCancelling(false)}
        />
      )}
      {recalling && (
        <ReasonDialog
          title={lang === 'sw' ? 'Urudishe jedwali lililowasilishwa ili kuhariri?' : 'Return submitted timesheet to editing?'}
          description={lang === 'sw'
            ? 'Inaondolewa kwenye foleni ya CTC. Taarifa zako zinabaki.'
            : 'It leaves the CTC queue. Your saved entries stay.'}
          required={false}
          confirmLabel={lang === 'sw' ? 'Rudisha ili kuhariri' : 'Return to editing'}
          onConfirm={async (comment) => {
            const updated = await api.post<WorkLogDetail>(`/worklogs/${log.id}/actions/recall`, {
              comment: comment || null,
              expected_version: log.version,
            });
            setData(updated);
            setSelected(null);
            setRecalling(false);
          }}
          onClose={() => setRecalling(false)}
        />
      )}

      <AdminAudit><details className="card">
        <summary>{t('history')}</summary>
        <div style={{ marginTop: '0.75rem' }}>
          <AuditTimeline rows={log.audit.filter((a) => a.action !== 'opened')} actionLabels={WORKLOG_ACTION_LABELS} statusKind="log" />
        </div>
      </details></AdminAudit>
      <div className="row">
        <button className="btn btn-ghost btn-sm" onClick={reload} disabled={loading}>
          ↻ {t('reload')}
        </button>
      </div>
    </div>
  );
}
