import React, { useState } from 'react';
import { api } from '../../api';
import { saveEntry } from '../../offline';
import { useAuth } from '../../AuthContext';
import { dateOnly, weekday } from '../../format';
import { useAction } from '../../hooks';
import { ReturnFlag, WorkLogDetail, WorkLogEntry } from '../../types';
import { Alert, Field } from '../ui';
import { FieldLabel, flagFieldLabel } from './shared';
import { GroupedIndicators } from './GroupedIndicators';
import { AdditionalServices, ServiceDraft } from './AdditionalServices';
import { confirmAction } from '../ConfirmDialog';

export interface GpsFix {
  gps_lat: number;
  gps_lon: number;
  gps_accuracy_m: number;
}

/** Ask the browser for one location sample. Resolves null when unavailable or refused. */
export function captureLocation(): Promise<GpsFix | null> {
  return new Promise((resolve) => {
    if (!('geolocation' in navigator)) {
      resolve(null);
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const { latitude, longitude, accuracy } = pos.coords;
        const valid = [latitude, longitude, accuracy].every(Number.isFinite) &&
          latitude >= -90 && latitude <= 90 && longitude >= -180 && longitude <= 180 && accuracy >= 0;
        resolve(valid ? { gps_lat: latitude, gps_lon: longitude, gps_accuracy_m: Math.round(accuracy) } : null);
      },
      () => resolve(null),
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 },
    );
  });
}

const ID_LIKE = /\d{8,}/;

type MeasureInput = Record<string, string | boolean | undefined>;

function initialMeasures(log: WorkLogDetail, entry?: WorkLogEntry): MeasureInput {
  const out: MeasureInput = {};
  log.cadre.fields.forEach((f) => {
    const v = entry?.measures[f.key];
    if (v === undefined || v === null) out[f.key] = f.field_type === 'BOOLEAN' ? undefined : '';
    else out[f.key] = f.field_type === 'BOOLEAN' ? Number(v) === 1 : String(Number(v));
  });
  return out;
}

interface Props {
  log: WorkLogDetail;
  date: string;
  entry?: WorkLogEntry;
  flags: ReturnFlag[];
  captureOnEntry: boolean;
  onSaved: (log: WorkLogDetail) => void;
  onClose: () => void;
}

/** One day's entry: hours (or start/end), one input per cadre field, evidence and optional GPS. */
export function DayEntryForm({ log, date, entry, flags, captureOnEntry, onSaved, onClose }: Props) {
  const { t, lang, me } = useAuth();
  // Payroll records only the hours worked each day: no start or end time, no activity and no indicators.
  const timeOnly = log.work_type === 'PAYROLL' && log.workflow_version >= 2 && me?.client_settings.payroll_time_only === true;
  const requiresGps = ['CHW', 'HCP', 'DATA_CLERK'].includes(log.cadre.code);
  const captureGps = requiresGps || captureOnEntry;
  const dayOfWeek = new Date(`${date}T12:00:00Z`).getUTCDay();
  const isSaturday = dayOfWeek === 6;
  const isSunday = dayOfWeek === 0;
  const limits = log.review_summary.limits;
  const minimumHours = isSaturday ? Number(limits.saturday_min_hours) : 0.25;
  const maximumHours = Number(isSaturday ? limits.saturday_max_hours : limits.daily_hours);
  const saturdaySpan = Number(limits.saturday_min_hours) === Number(limits.saturday_max_hours)
    ? limits.saturday_max_hours : `${limits.saturday_min_hours}–${limits.saturday_max_hours}`;
  const backdateAccess = log.backdate_access;
  const dateGrant = backdateAccess?.grants.find((grant) => grant.entry_date === date);
  const cadreActivities = log.cadre.activities || [];
  const allActivities = log.cadre.code === 'CHW' && (log.work_type === 'SERVICES' || log.work_type === 'PAYROLL')
    ? cadreActivities.filter((activity) => !activity.item_type || activity.item_type === log.work_type)
    : cadreActivities;
  const applicableActivities = allActivities.filter((activity) =>
    (timeOnly ? activity.key === 'daily_attendance' : !(log.cadre.code === 'HCP' && log.work_type === 'PAYROLL' && activity.key === 'daily_attendance')) &&
    (!activity.effective_start_date || activity.effective_start_date <= date) &&
    (!activity.effective_end_date || date < activity.effective_end_date),
  );
  const activities = !timeOnly && entry?.activity_key && !(log.cadre.code === 'HCP' && log.work_type === 'PAYROLL' && entry.activity_key === 'daily_attendance') && !applicableActivities.some((activity) => activity.key === entry.activity_key)
    ? [...applicableActivities, ...allActivities.filter((activity) => activity.key === entry.activity_key)]
    : applicableActivities;
  const isHcp = log.cadre.code === 'HCP';
  const isChw = log.cadre.code === 'CHW';
  const isDataClerk = log.cadre.code === 'DATA_CLERK';
  const hidesEvidence = isHcp || isChw || isDataClerk;
  const defaultChwActivity = applicableActivities.find((activity) => activity.key === 'chw_daily_timesheet');
  const defaultClerkActivity = applicableActivities.find((activity) => activity.key === 'data_clerk_daily_timesheet');
  const attendance = log.work_type === 'PAYROLL' ? (isChw ? defaultChwActivity : isDataClerk ? defaultClerkActivity : undefined) || applicableActivities.find((activity) => activity.key === 'daily_attendance') : undefined;
  const [activityKey, setActivityKey] = useState(timeOnly ? 'daily_attendance' : (isHcp && entry?.activity_key === 'daily_attendance' ? '' : entry?.activity_key) || attendance?.key || (isHcp ? '' : (isChw ? defaultChwActivity : isDataClerk ? defaultClerkActivity : undefined)?.key || applicableActivities[0]?.key || allActivities[0]?.key || ''));
  const selectedActivity = activities.find((activity) => activity.key === activityKey);
  const activityType = selectedActivity?.item_type || log.work_type;
  const [indicatorGroupKey, setIndicatorGroupKey] = useState('');
  const isGroupedIndicators = Boolean(selectedActivity?.groups?.length) && ((isChw && activityType === 'PAYROLL') || isDataClerk);
  const selectedIndicatorGroup = selectedActivity?.groups?.find((group) => group.key === indicatorGroupKey)
    || selectedActivity?.groups?.[0];
  const requiresLocation = Boolean(selectedActivity?.requires_location || activityKey === 'secondary_facility');
  const direct = timeOnly || log.cadre.hours_mode === 'DIRECT' || Boolean(selectedActivity?.hours_input);
  const attendanceOnly = timeOnly || (log.work_type === 'PAYROLL' && !isChw && !isHcp && !isDataClerk);
  const visibleFields = attendanceOnly || (!isHcp && !isChw && !isDataClerk && selectedActivity?.item_type === 'PAYROLL')
    ? []
    : selectedActivity
      ? selectedActivity.fields.flatMap((key) => log.cadre.fields.filter((field) => field.key === key))
      : isHcp ? [] : log.cadre.fields;
  const initialMinutes = entry ? Math.round(Number(entry.hours_worked) * 60) : 0;
  const [hours, setHours] = useState(entry ? String(Math.floor(initialMinutes / 60)) : '');
  const [minutes, setMinutes] = useState(String(initialMinutes % 60));
  const [activityLocation, setActivityLocation] = useState(entry?.activity_location || '');
  const [start, setStart] = useState(entry?.start_time?.slice(0, 5) || '');
  const [end, setEnd] = useState(entry?.end_time?.slice(0, 5) || '');
  const [measures, setMeasures] = useState<MeasureInput>(() => initialMeasures(log, entry));
  const [evidence, setEvidence] = useState(entry?.evidence_text || '');
  const [comment, setComment] = useState(entry?.comment || '');
  const [additionalServices, setAdditionalServices] = useState<ServiceDraft[]>(() =>
    (entry?.activity_snapshot?.additional_services || []).map(item => ({
      activity_key: item.activity.key, activity_location: item.activity_location,
      measures: Object.fromEntries(Object.entries(item.measures).map(([key, value]) => [key, typeof value === 'boolean' ? value : String(value)])),
    })));
  const [gps, setGps] = useState<GpsFix | null>(null);
  const [gpsState, setGpsState] = useState<'idle' | 'busy' | 'ok' | 'failed'>('idle');
  const [validationError, setValidationError] = useState<string | null>(null);
  const save = useAction();
  const remove = useAction();

  const flaggedFields = new Set(flags.filter((f) => f.entry_date === date).map((f) => f.field));
  const dayFlags = flags.filter((f) => f.entry_date === date);
  const idWarning = !hidesEvidence && (ID_LIKE.test(evidence) || ID_LIKE.test(comment));

  const getLocation = async () => {
    setGpsState('busy');
    const fix = await captureLocation();
    setGps(fix);
    setGpsState(fix ? 'ok' : 'failed');
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (requiresGps && (!gps || gpsState !== 'ok')) {
      setValidationError(lang === 'sw' ? 'Nasa mahali ulipo kabla ya kuhifadhi siku hii.' : 'Capture your current location before saving this day.');
      return;
    }
    const missing = (attendanceOnly ? [] : selectedActivity?.required_fields || []).filter((key) => measures[key] === undefined || measures[key] === '');
    if (missing.length) {
      if (isGroupedIndicators) {
        const firstIncompleteGroup = selectedActivity?.groups?.find((group) => group.fields.some((key) => missing.includes(key)));
        if (firstIncompleteGroup) setIndicatorGroupKey(firstIncompleteGroup.key);
        const groupName = firstIncompleteGroup ? (lang === 'sw' ? firstIncompleteGroup.label_sw : firstIncompleteGroup.label_en) : '';
        setValidationError(lang === 'sw'
          ? `Jaza viashiria vyote vinavyohitajika katika kundi la ${groupName}. Weka sifuri au chagua Ndiyo/Hapana.`
          : `Complete all required indicators in ${groupName}. Enter zero for none and choose Yes or No for each checklist item.`);
      } else {
        setValidationError(lang === 'sw' ? 'Jaza viashiria vyote vinavyohitajika. Weka sifuri au chagua Ndiyo/Hapana.' : 'Complete all required activity indicators. Enter zero for none and choose Yes or No for each checklist item.');
      }
      return;
    }
    for (const item of additionalServices) {
      const activity = activities.find(candidate => candidate.key === item.activity_key);
      if (!activity || (activity.required_fields || []).some(key => item.measures[key] === undefined || item.measures[key] === '')) {
        setValidationError(lang === 'sw' ? 'Jaza viashiria vyote vinavyohitajika kwa kila huduma ya ziada. Weka sifuri ikiwa hakuna.' : 'Complete all required indicators for every additional service. Enter zero for none.');
        return;
      }
    }
    setValidationError(null);
    const payload: Record<string, unknown> = {
      activity_key: activityKey,
      ...(requiresLocation ? { activity_location: activityLocation.trim() } : {}),
      ...(!hidesEvidence ? { evidence_text: evidence.trim(), comment: comment.trim() || null } : {}),
      measures: Object.fromEntries(
        visibleFields
          .filter((f) => measures[f.key] !== undefined && measures[f.key] !== '')
          .map((f) => [f.key, f.field_type === 'BOOLEAN' ? measures[f.key] === true : Number(measures[f.key])]),
      ),
      ...(log.work_type === 'SERVICES' ? { additional_services: additionalServices.map(item => ({
        ...item,
        measures: Object.fromEntries(Object.entries(item.measures).filter(([, value]) => value !== '').map(([key, value]) =>
          [key, typeof value === 'boolean' ? value : Number(value)])),
      })) } : {}),
    };
    if (direct) {
      const duration = Number(hours) + Number(minutes) / 60;
      if (!Number.isInteger(Number(hours)) || !Number.isInteger(Number(minutes)) || duration < minimumHours || duration > maximumHours) {
        setValidationError(lang === 'sw' ? `Weka masaa na dakika kati ya saa ${minimumHours} na ${maximumHours}.` : `Enter hours and minutes between ${minimumHours} and ${maximumHours} hours.`);
        return;
      }
      payload.hours_worked = Number(duration.toFixed(6));
    }
    else {
      payload.start_time = start;
      payload.end_time = end;
    }
    if (captureGps && gps) Object.assign(payload, gps);
    // Without internet the day is kept on this phone and sent when the connection is back.
    const result = await save.run(() => saveEntry(log as WorkLogDetail, date, payload));
    if (result) onSaved(result.log);
  };

  const del = async () => {
    const sw = lang === 'sw';
    if (!(await confirmAction({
      title: t('confirmDelete'),
      message: sw
        ? `Masaa na shughuli zilizorekodiwa ${dateOnly(date)} zitaondolewa. Unaweza kuiingiza siku hii tena baadaye.`
        : `The hours and activities recorded for ${dateOnly(date)} will be removed. You can enter the day again afterwards.`,
      confirmLabel: sw ? 'Futa siku' : 'Delete day',
      danger: true,
    }))) return;
    const result = await remove.run(() => api.del<WorkLogDetail>(`/worklogs/${log.id}/entries/${date}`));
    if (result) onSaved(result);
  };

  const busy = save.busy || remove.busy;

  return (
    <form className="card stack day-form" onSubmit={submit} aria-label={`${t('editingDay')} ${dateOnly(date)}`} id="day-form">
      <div className="row-between day-form-head">
        <h3>
          <span className="day-form-kicker">{t('editingDay')}</span>
          {weekday(date, lang)} {dateOnly(date)}
        </h3>
        <button type="button" className="btn btn-ghost btn-sm" onClick={onClose}>
          {t('close')}
        </button>
      </div>

      <p className={isSunday ? 'alert alert-warn' : 'muted small day-form-limits'}>
        {lang === 'sw'
          ? `Jumatatu–Ijumaa: hadi saa ${limits.daily_hours} kwa siku, ${limits.weekly_hours} kwa wiki. Jumamosi: saa ${saturdaySpan}. Hakuna kazi Jumapili.`
          : `Mon–Fri: up to ${limits.daily_hours} hours per day, ${limits.weekly_hours} per week. Saturday: ${saturdaySpan} hours. No Sunday work.`}
      </p>
      {backdateAccess && backdateAccess.enabled !== false && (
        <p className="notice notice-info" role="note">
          {dateGrant
            ? (lang === 'sw'
              ? <>Tarehe hii ina ruhusa ya kujaza hadi <strong>{new Date(dateGrant.expires_at).toLocaleString()}</strong>.</>
              : <>This date has approved backdated access until <strong>{new Date(dateGrant.expires_at).toLocaleString()}</strong>.</>)
            : (lang === 'sw'
              ? <>Kujaza kunafungwa saa {backdateAccess.grace_hours} baada ya kazi.</>
              : <>Entries close {backdateAccess.grace_hours} hours after the work.</>)}
        </p>
      )}

      {dayFlags.length > 0 && (
        <div className="alert alert-warn">
          <strong>{t('flagged')}:</strong>
          <ul>
            {dayFlags.map((f, i) => (
              <li key={`${f.field}-${i}`}>
                {flagFieldLabel(log.cadre, f.field, lang)}
                {f.note ? `: ${f.note}` : ''}
              </li>
            ))}
          </ul>
        </div>
      )}

      {timeOnly && (
        <p className="notice notice-info" role="note">
          {lang === 'sw'
            ? `${log.cadre.code === 'CHW' ? 'Posho' : 'Mshahara'}: weka jumla ya masaa uliyofanya kazi siku hii (hadi saa ${maximumHours}). Hakuna shughuli wala viashiria vya kujaza.`
            : `${log.cadre.code === 'CHW' ? 'Allowance' : 'Payroll'}: enter the total hours you worked this day (up to ${maximumHours} hours). No activities or indicators are needed.`}
        </p>
      )}
      {!timeOnly && activities.length > 0 && (log.work_type !== 'PAYROLL' || isHcp || ((isChw || isDataClerk) && activities.length > 1)) && (
        <Field
          label={isHcp
            ? log.work_type === 'PAYROLL' ? (lang === 'sw' ? 'Shughuli ya daftari la siku / kaskedi' : 'Daily timesheet activity / cascade')
              : activityType === 'SERVICES' ? (lang === 'sw' ? 'Huduma' : 'Service')
                : (lang === 'sw' ? 'Aina ya shughuli ya HCP' : 'HCP activity type')
            : isDataClerk
              ? activityType === 'SERVICES' ? (lang === 'sw' ? 'Huduma' : 'Service')
                : (lang === 'sw' ? 'Shughuli ya daftari la siku' : 'Daily timesheet activity')
            : lang === 'sw' ? 'Aina ya shughuli' : 'Activity'}
        >
          <select required value={activityKey} onChange={(e) => { setActivityKey(e.target.value); setAdditionalServices(items => items.filter(item => item.activity_key !== e.target.value)); }}>
            {isHcp && <option value="">— {lang === 'sw' ? 'Chagua shughuli' : 'Select an activity'} —</option>}
            {activities.map((activity) => (
              <option key={activity.key} value={activity.key}>
                {isDataClerk
                  ? activity.key === 'data_clerk_daily_timesheet'
                    ? (lang === 'sw' ? 'Daftari la kila siku' : 'Daily timesheet')
                    : activity.key === 'data_clerk_secondary_facility'
                      ? (lang === 'sw' ? 'Kituo kingine' : 'Secondary facility')
                      : activity.key === 'data_clerk_weekend_clinic'
                        ? (lang === 'sw' ? 'Kliniki za mwisho wa wiki' : 'Weekend Clinics')
                        : (lang === 'sw' ? activity.label_sw : activity.label_en)
                  : (lang === 'sw' ? activity.label_sw : activity.label_en)}
              </option>
            ))}
          </select>
        </Field>
      )}
      {requiresLocation && (
        <Field label={lang === 'sw' ? 'Jina la kituo kingine' : 'Secondary facility name'}>
          <input required maxLength={255} value={activityLocation} onChange={(e) => setActivityLocation(e.target.value)} />
        </Field>
      )}

      {direct ? (
        <Field label={<FieldLabel field={{ label_en: 'Hours worked', label_sw: 'Masaa uliyofanya kazi' }} lang={lang} />} className={flaggedFields.has('hours') ? 'flagged-field' : undefined}>
          <div className="grid-2">
            <input aria-label="Whole hours worked" type="number" inputMode="numeric" min="0" max={maximumHours} step="1" required value={hours} onChange={(e) => setHours(e.target.value)} />
            <select aria-label="Minutes worked" value={minutes} onChange={event => setMinutes(event.target.value)}>
              {Array.from({ length: 60 }, (_, minute) => <option key={minute} value={minute}>{lang === 'sw' ? `dakika ${minute}` : `${minute} min`}</option>)}
            </select>
          </div>
        </Field>
      ) : (
        <div className={`grid-2${flaggedFields.has('hours') ? ' flagged-field' : ''}`}>
          <Field label={<FieldLabel field={{ label_en: 'Start time', label_sw: 'Muda wa kuanza' }} lang={lang} />}>
            <input type="time" required value={start} onChange={(e) => setStart(e.target.value)} />
          </Field>
          <Field label={<FieldLabel field={{ label_en: 'End time', label_sw: 'Muda wa kumaliza' }} lang={lang} />}>
            <input type="time" required value={end} onChange={(e) => setEnd(e.target.value)} />
          </Field>
        </div>
      )}

      {visibleFields.length > 0 && (
        <GroupedIndicators
          fields={visibleFields}
          groups={selectedActivity?.groups}
          requiredFields={selectedActivity?.required_fields || []}
          flaggedFields={flaggedFields}
          measures={measures}
          lang={lang}
          yesLabel={t('yes')}
          noLabel={t('no')}
          onChange={(key, value) => setMeasures({ ...measures, [key]: value })}
          selectedGroupKey={isGroupedIndicators ? selectedIndicatorGroup?.key : undefined}
          onGroupChange={isGroupedIndicators ? setIndicatorGroupKey : undefined}
          nativeRequired={!isGroupedIndicators}
          groupSelectorLabel={isDataClerk ? (lang === 'sw' ? 'Kundi la viashiria' : 'Indicator group') : undefined}
        />
      )}

      {log.workflow_version >= 2 && log.work_type === 'SERVICES' && <AdditionalServices
        activities={activities} fields={log.cadre.fields} primaryKey={activityKey}
        value={additionalServices} onChange={setAdditionalServices} lang={lang}
      />}
      {!hidesEvidence && (
        <>
          <p className="notice" role="note">{t('evidenceWarning')}</p>
          <Field label={t('evidence')} className={flaggedFields.has('evidence') ? 'flagged-field' : undefined}>
            <textarea rows={3} required minLength={3} maxLength={2000} value={evidence} onChange={(e) => setEvidence(e.target.value)} />
          </Field>
          <Field label={t('comment')} className={flaggedFields.has('comment') ? 'flagged-field' : undefined}>
            <textarea rows={2} maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)} />
          </Field>
          {idWarning && <Alert kind="warn">{t('evidenceWarning')}</Alert>}
        </>
      )}

      {captureGps && (
        <div className={`stack day-gps${flaggedFields.has('location') ? ' flagged-field' : ''}`}>
          <div className="row">
            <button type="button" className="btn btn-secondary" onClick={getLocation} disabled={gpsState === 'busy'}>
              {gpsState === 'busy' ? t('loading') : t('captureGps')}
            </button>
            {gpsState === 'ok' && gps && (
              <span className="badge badge-success">
                {t('gpsCaptured')} (±{gps.gps_accuracy_m} m)
              </span>
            )}
          </div>
          {gpsState === 'failed' && <Alert kind="warn">{t('gpsFailed')}</Alert>}
          {requiresGps && <span className="field-hint">
            {lang === 'sw' ? 'Nasa mahali ulipo kabla ya kuhifadhi siku hii.' : 'Capture your location before saving this day.'}
          </span>}
        </div>
      )}

      <Alert>{validationError || save.error || remove.error}</Alert>
      <div className="row day-form-actions">
        <button className="btn btn-primary btn-lg" disabled={busy || isSunday || (requiresGps && (!gps || gpsState !== 'ok')) || (!hidesEvidence && evidence.trim().length < 3)}>
          {save.busy ? t('saving') : t('saveDay')}
        </button>
        {entry && (
          <button type="button" className="btn btn-ghost" onClick={del} disabled={busy}>
            {t('deleteDay')}
          </button>
        )}
      </div>
    </form>
  );
}
