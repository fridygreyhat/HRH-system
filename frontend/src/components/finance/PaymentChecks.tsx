import React, { useMemo, useState } from 'react';
import { qs } from '../../api';
import { num, workHours } from '../../format';
import { useApi } from '../../hooks';
import { Alert, Field } from '../ui';
import './payment-checks.css';

type WorkType = 'PAYROLL' | 'SERVICES';

export interface AttendanceDay {
  date: string;
  start: string | null;
  end: string | null;
  hours: string;
  leave?: string;
}

/** One provider's month, as Regional Finance checks it before approving: GET /finance/payment-checks. */
export interface PaymentCheck {
  staff_id: number;
  provider_name: string;
  cadre_code: string;
  cadre_name: string;
  facility_name: string;
  community_area_name: string | null;
  days: number;
  hours: string;
  days_signed: number;
  leave_days: Record<string, number>;
  salary_scale: string | null;
  attendance: AttendanceDay[];
  bank_name: string | null;
  bank_account_number: string | null;
  bank_branch: string | null;
  mobile_number: string | null;
  mobile_is_wallet: boolean;
  /** A CHW: the CSO pays the monthly allowance to the mobile number, not into a bank account. */
  paid_by_mobile?: boolean;
  bank_missing: boolean;
}

export interface PaymentChecks {
  month: string;
  region_id: number;
  work_type: WorkType;
  providers: PaymentCheck[];
  bank_missing: number;
}

/** Loads once per month, region and work type. Every load is audited on the server: the numbers are shown in full. */
export function usePaymentChecks(month: string, regionId: string, workType: WorkType, enabled: boolean) {
  return useApi<PaymentChecks>(enabled && month && regionId ? `/finance/payment-checks${qs({ month, region_id: regionId, work_type: workType })}` : null);
}

const LEAVE: Record<string, [string, string]> = { SICK: ['Sick leave', 'Likizo ya ugonjwa'], MATERNITY: ['Maternity leave', 'Likizo ya uzazi'], PATERNITY: ['Paternity leave', 'Likizo ya baba'] };

function weekday(date: string, sw: boolean) {
  const d = new Date(`${date}T00:00:00`);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString(sw ? 'sw' : 'en-GB', { weekday: 'short' });
}

/** Where the provider will be paid, and each day of their summary timesheet. */
export function ProviderCheck({ check, workType, sw }: { check: PaymentCheck; workType: WorkType; sw: boolean }) {
  const payroll = workType === 'PAYROLL';
  // Payroll: the CSO pays a salary into the bank, but a CHW's allowance to the mobile wallet. Services: FHI360, mobile.
  const bankPays = payroll && !check.paid_by_mobile;
  const leave = Object.entries(check.leave_days || {});
  return (
    <div className="stack payment-check">
      <dl className="payment-check-numbers">
        <div className={bankPays ? 'is-paid-here' : ''}>
          <dt>{sw ? 'Akaunti ya benki' : 'Bank account'}{bankPays ? (sw ? ' · CSO inalipa hapa' : ' · the CSO pays here') : ''}</dt>
          <dd>
            {check.bank_account_number
              ? <><strong className="mono">{check.bank_account_number}</strong> <span className="muted">{check.bank_name}{check.bank_branch ? `, ${check.bank_branch}` : ''}</span></>
              : <span className="badge badge-warn">{check.bank_missing ? (sw ? 'Haijahifadhiwa: CSO haiwezi kulipa' : 'Not saved: the CSO cannot pay') : (sw ? 'Haihitajiki' : 'Not needed')}</span>}
          </dd>
        </div>
        <div className={!bankPays ? 'is-paid-here' : ''}>
          <dt>
            {check.mobile_is_wallet ? (sw ? 'Namba ya pochi ya simu' : 'Mobile wallet number') : (sw ? 'Namba ya simu iliyosajiliwa' : 'Registered mobile number')}
            {!payroll ? (sw ? ' · FHI360 inalipa hapa' : ' · FHI360 pays here') : check.paid_by_mobile ? (sw ? ' · CSO inalipa posho hapa' : ' · the CSO pays the allowance here') : ''}
          </dt>
          <dd>{check.mobile_number ? <strong className="mono">{check.mobile_number}</strong> : <span className="badge badge-warn">{sw ? 'Haijahifadhiwa' : 'Not saved'}</span>}</dd>
        </div>
      </dl>
      <p className="muted small">
        {sw
          ? `Siku ${num(check.days)} za kazi · masaa ${workHours(check.hours)} · siku ${num(check.days_signed)} zimesainiwa na mtoa huduma`
          : `${num(check.days)} days worked · ${workHours(check.hours)} hours · ${num(check.days_signed)} days signed by the provider`}
        {leave.map(([kind, days]) => ` · ${(LEAVE[kind] || [kind, kind])[sw ? 1 : 0]} ${num(days)}`).join('')}
        {payroll && check.salary_scale ? ` · ${sw ? 'Ngazi' : 'Scale'} ${check.salary_scale}` : ''}
      </p>
      <div className="table-wrap">
        <table className="payment-check-days">
          <caption className="sr-only">{sw ? `Jedwali la muhtasari: ${check.provider_name}` : `Summary timesheet: ${check.provider_name}`}</caption>
          <thead><tr><th scope="col">{sw ? 'Tarehe' : 'Date'}</th><th scope="col">{sw ? 'Siku' : 'Day'}</th><th scope="col">{sw ? 'Kuanza' : 'Start'}</th><th scope="col">{sw ? 'Kumaliza' : 'End'}</th><th scope="col" className="num">{sw ? 'Masaa' : 'Hours'}</th></tr></thead>
          <tbody>
            {check.attendance.map((day) => (
              <tr key={day.date}>
                <td>{day.date}</td><td>{weekday(day.date, sw)}</td>
                {day.leave
                  ? <td colSpan={3}>{(LEAVE[day.leave] || [day.leave, day.leave])[sw ? 1 : 0]}</td>
                  : <><td>{day.start || '—'}</td><td>{day.end || '—'}</td><td className="num">{workHours(day.hours)}</td></>}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const PAGE = 25;

/** Every provider of the region's month, each with their payment numbers and a summary timesheet to open. */
export function PaymentChecksSection({ month, regionId, workType, sw }: { month: string; regionId: string; workType: WorkType; sw: boolean }) {
  const checks = usePaymentChecks(month, regionId, workType, true);
  const [query, setQuery] = useState('');
  const [shown, setShown] = useState(PAGE);
  const rows = useMemo(() => {
    const term = query.trim().toLowerCase();
    const all = checks.data?.providers || [];
    return term ? all.filter((r) => [r.provider_name, r.facility_name, r.bank_account_number, r.mobile_number].some((v) => (v || '').toLowerCase().includes(term))) : all;
  }, [checks.data, query]);
  const payroll = workType === 'PAYROLL';
  return (
    <section className="card stack payment-checks" aria-labelledby="payment-checks-heading">
      <div className="finance-section-heading">
        <div>
          <h2 id="payment-checks-heading">{sw ? 'Hakiki kabla ya kuidhinisha' : 'Check before approving'}</h2>
          <p className="muted small">
            {payroll
              ? (sw ? 'Akaunti ya benki ambayo CSO italipa mshahara au posho ya CHW, namba ya simu, na jedwali la muhtasari la kila mtoa huduma.' : 'The bank account the CSO pays each salary or CHW allowance into, the mobile number, and each provider\'s summary timesheet.')
              : (sw ? 'Namba ya simu ambayo FHI360 italipa huduma, akaunti ya benki, na jedwali la muhtasari la kila mtoa huduma.' : 'The mobile number FHI360 pays Services to, the bank account, and each provider\'s summary timesheet.')}
            {' '}{sw ? 'Kila unapofungua orodha hii inarekodiwa.' : 'Each time this list is opened it is recorded.'}
          </p>
        </div>
      </div>
      {checks.error && <Alert>{checks.error}</Alert>}
      {checks.loading && <p className="muted">{sw ? 'Inapakia…' : 'Loading…'}</p>}
      {checks.data && (
        <>
          {payroll && checks.data.bank_missing > 0 && (
            <Alert kind="warn">
              {sw
                ? `Watoa huduma ${num(checks.data.bank_missing)} hawana akaunti ya benki iliyohifadhiwa: CSO haiwezi kuwalipa hadi akaunti iongezwe kwenye rekodi zao.`
                : `${num(checks.data.bank_missing)} ${checks.data.bank_missing === 1 ? 'provider has' : 'providers have'} no bank account saved: the CSO cannot pay them until it is added on their staff record.`}
            </Alert>
          )}
          <Field label={sw ? 'Tafuta mtoa huduma, kituo au namba' : 'Find a provider, facility or number'}>
            <input type="search" value={query} onChange={(e) => { setQuery(e.target.value); setShown(PAGE); }} />
          </Field>
          {rows.length === 0 ? <p className="muted">{sw ? 'Hakuna mtoa huduma.' : 'No providers.'}</p> : (
            <ul className="payment-check-list">
              {rows.slice(0, shown).map((check) => (
                <li key={`${check.staff_id}-${check.cadre_code}-${check.facility_name}`}>
                  <details>
                    <summary>
                      <strong>{check.provider_name}</strong>
                      <span className="muted"> · {check.cadre_name} · {check.facility_name}</span>
                      <span className="payment-check-summary">
                        {payroll
                          ? (check.bank_account_number ? <span className="mono">{check.bank_account_number}</span> : <span className="badge badge-warn">{sw ? 'Hakuna benki' : 'No bank'}</span>)
                          : <span className="mono">{check.mobile_number || '—'}</span>}
                        <span className="muted"> · {sw ? `siku ${num(check.days)}` : `${num(check.days)} days`}</span>
                      </span>
                    </summary>
                    <ProviderCheck check={check} workType={workType} sw={sw} />
                  </details>
                </li>
              ))}
            </ul>
          )}
          {rows.length > shown && (
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => setShown(shown + PAGE * 4)}>
              {sw ? `Onyesha zaidi (${num(rows.length - shown)} zimebaki)` : `Show more (${num(rows.length - shown)} left)`}
            </button>
          )}
        </>
      )}
    </section>
  );
}
