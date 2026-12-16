import React, { useState } from 'react';
import { api, qs, saveBlob, openBlob } from '../api';
import { useAuth } from '../AuthContext';
import { PrfProofDialog } from '../components/claims/PrfProofDialog';
import { Alert, AsyncState, Field, Kpi, KpiStrip } from '../components/ui';
import { dateOnly, money, num, payMonth, todayLocal } from '../format';
import { useApi } from '../hooks';
import './polish-finance.css';

type Amounts = Record<string, string>;
type Status = 'AWAITING_PROOF' | 'PART_PAID' | 'PAID';

interface Proof {
  proof_id: number;
  file_name: string;
  payment_reference: string | null;
  payment_date: string | null;
  uploaded_by: string | null;
  uploaded_at: string;
}

export interface DashboardPrf {
  id: number;
  prf_number: string;
  prf_date: string;
  month: string;
  regions: string[];
  claim_count: number;
  prf_claim_count: number;
  paid_count: number;
  requested: Amounts;
  paid: Amounts;
  status: Status;
  days_to_pay: number | null;
  note: string | null;
  proof: Proof | null;
  recorded_by: string;
  recorded_at: string;
}

interface Overview {
  regions: { id: number; name: string }[];
  kpis: { prfs: number; requested: Amounts; paid: Amounts; awaiting_proof: number; outstanding: Amounts; fully_paid: number; average_days_to_pay: number | null };
  by_month: { month: string; prfs: number; requested: Amounts; paid: Amounts }[];
  by_region: { region: string; prfs: number; requested: Amounts; paid: Amounts }[];
  prfs: DashboardPrf[];
}

interface Beneficiary {
  claim_id: number;
  provider_name: string;
  cadre: string | null;
  region: string | null;
  facility: string | null;
  amount: string;
  paid: string;
  currency: string;
  payment_status: string;
  payment_reference: string | null;
  payment_date: string | null;
}

const amountsText = (amounts: Amounts) => Object.entries(amounts).map(([currency, total]) => money(total, currency)).join(' + ') || money(0);
const tzs = (amounts: Amounts) => Number(amounts.TZS || Object.values(amounts)[0] || 0);

function addMonths(month: string, count: number): string {
  const [year, m] = month.split('-').map(Number);
  const index = year * 12 + (m - 1) + count;
  return `${Math.floor(index / 12)}-${String((index % 12) + 1).padStart(2, '0')}`;
}

function monthName(month: string, sw: boolean, short = false): string {
  const date = new Date(`${month}-01T00:00:00Z`);
  return Number.isNaN(date.getTime()) ? month
    : new Intl.DateTimeFormat(sw ? 'sw' : 'en-GB', { month: short ? 'short' : 'long', year: 'numeric', timeZone: 'UTC' }).format(date);
}

export function StatusTag({ status, sw }: { status: Status; sw: boolean }) {
  if (status === 'PAID') return <span className="badge badge-success">{sw ? 'Imelipwa' : 'Paid'}</span>;
  if (status === 'PART_PAID') return <span className="badge badge-info">{sw ? 'Imelipwa kiasi' : 'Part paid'}</span>;
  return <span className="badge badge-warn">{sw ? 'Inasubiri uthibitisho' : 'Awaiting proof'}</span>;
}

/** Paid against requested, one bar per month or region, on one scale so the bars compare. */
function PaidBars({ title, rows, sw, empty }: { title: string; rows: { label: string; requested: Amounts; paid: Amounts; prfs: number }[]; sw: boolean; empty: string }) {
  const shown = rows.filter((row) => row.prfs > 0);
  const max = Math.max(1, ...shown.map((row) => tzs(row.requested)));
  return (
    <section className="card stack prf-bars" aria-label={title}>
      <h2 className="h3">{title}</h2>
      {!shown.length && <p className="muted small">{empty}</p>}
      {shown.map((row) => {
        const requested = tzs(row.requested);
        const paid = tzs(row.paid);
        const tip = sw ? `${row.label}: zimelipwa ${amountsText(row.paid)} kati ya ${amountsText(row.requested)} · PRF ${num(row.prfs)}`
          : `${row.label}: ${amountsText(row.paid)} paid of ${amountsText(row.requested)} · ${num(row.prfs)} PRF${row.prfs === 1 ? '' : 's'}`;
        return (
          <div className="prf-bar-row" key={row.label} title={tip}>
            <span className="prf-bar-label">{row.label}</span>
            <span className="prf-bar-track" style={{ width: `${Math.max(4, (requested / max) * 100)}%` }} aria-hidden="true">
              <span className="prf-bar-fill" style={{ width: `${requested ? Math.min(100, (paid / requested) * 100) : 0}%` }} />
            </span>
            <span className="prf-bar-value">{amountsText(row.paid)} <span className="muted">/ {amountsText(row.requested)}</span></span>
          </div>
        );
      })}
      {!!shown.length && (
        <p className="prf-bar-key small muted"><span className="prf-key prf-key-paid" aria-hidden="true" /> {sw ? 'Imelipwa' : 'Paid'}
          <span className="prf-key prf-key-requested" aria-hidden="true" /> {sw ? 'Iliyoombwa kwenye PRF' : 'Requested on the PRF'}</p>
      )}
    </section>
  );
}

function Beneficiaries({ prfId, sw }: { prfId: number; sw: boolean }) {
  const detail = useApi<{ rows: Beneficiary[] }>(`/finance/prf-dashboard/${prfId}`);
  return (
    <AsyncState data={detail.data} error={detail.error} loading={detail.loading}>
      {(data) => (
        <div className="table-wrap">
          <table>
            <thead>
              <tr><th>{sw ? 'Mtoa huduma' : 'Provider'}</th><th>{sw ? 'Kada' : 'Cadre'}</th><th>{sw ? 'Mahali' : 'Placement'}</th>
                <th className="num">{sw ? 'Kiasi' : 'Amount'}</th><th className="num">{sw ? 'Imelipwa' : 'Paid'}</th><th>{sw ? 'Kumbukumbu ya malipo' : 'Payment reference'}</th></tr>
            </thead>
            <tbody>
              {data.rows.map((row) => (
                <tr key={row.claim_id}>
                  <td><span className="cell-main">{row.provider_name}</span><span className="cell-sub">#{row.claim_id}</span></td>
                  <td>{row.cadre || '—'}</td>
                  <td><span className="cell-main">{row.facility || '—'}</span><span className="cell-sub">{row.region || ''}</span></td>
                  <td className="num nowrap">{money(row.amount, row.currency)}</td>
                  <td className="num nowrap">{['PAID', 'RECONCILED'].includes(row.payment_status)
                    ? money(row.paid, row.currency) : <span className="badge badge-warn">{sw ? 'Bado' : 'Not yet'}</span>}</td>
                  <td>{row.payment_reference ? <><span className="cell-main">{row.payment_reference}</span><span className="cell-sub">{dateOnly(row.payment_date)}</span></> : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </AsyncState>
  );
}

/** Recorded PRFs, what each requested and paid, and its proof of payment.
 *  `mode="proof"` is Central Finance's Proof of payment tab: the PRFs still to confirm as paid come first. */
export function PrfDashboard({ mode = 'dashboard', onPaid }: { mode?: 'dashboard' | 'proof'; onPaid?: () => void } = {}) {
  const { hasRole, lang } = useAuth();
  const sw = lang === 'sw';
  const central = hasRole('FHI360_FINANCE');
  const proofTab = mode === 'proof';
  const last = payMonth(todayLocal());
  const [start, setStart] = useState(addMonths(last, proofTab ? -11 : -5));
  const [end, setEnd] = useState(last);
  const [regionId, setRegionId] = useState('');
  const [status, setStatus] = useState<'' | Status | 'OPEN'>(proofTab ? 'OPEN' : '');
  const [openId, setOpenId] = useState<number | null>(null);
  const [proofFor, setProofFor] = useState<DashboardPrf | null>(null);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const valid = !!start && !!end && start <= end;
  const data = useApi<Overview>(valid ? `/finance/prf-dashboard${qs({ start, end, region_id: regionId })}` : null);

  const rows = (data.data?.prfs || []).filter((row) => !status || (status === 'OPEN' ? row.status !== 'PAID' : row.status === status));
  const k = data.data?.kpis;

  const download = async (row: DashboardPrf, format: 'xlsx' | 'pdf') => {
    setError('');
    try {
      saveBlob(await api.blob(`/finance/prf-dashboard/${row.id}/list${qs({ format })}`, 'GET', `prf-${row.prf_number}-payment-list.${format}`));
    } catch (e) {
      setError(e instanceof Error ? e.message : (sw ? 'Imeshindikana kupakua orodha.' : 'Could not download the list.'));
    }
  };
  const viewProof = async (row: DashboardPrf) => {
    setError('');
    try {
      openBlob(await api.blob(`/finance/prf-dashboard/${row.id}/proof`, 'GET', row.proof?.file_name || 'proof'));
    } catch (e) {
      setError(e instanceof Error ? e.message : (sw ? 'Imeshindikana kufungua uthibitisho.' : 'Could not open the proof.'));
    }
  };

  const kpis: Kpi[] = k ? [
    { label: sw ? 'PRF zilizorekodiwa' : 'PRFs recorded', value: num(k.prfs), icon: 'receipt',
      note: sw ? `${num(k.fully_paid)} zimelipwa kikamilifu` : `${num(k.fully_paid)} fully paid`,
      onClick: () => setStatus(''), active: status === '' },
    { label: sw ? 'Kiasi kilichoombwa' : 'Requested', value: amountsText(k.requested), icon: 'wallet' },
    { label: sw ? 'Kiasi kilicholipwa' : 'Paid', value: amountsText(k.paid), tone: 'success', icon: 'check',
      onClick: () => setStatus(status === 'PAID' ? '' : 'PAID'), active: status === 'PAID' },
    { label: sw ? 'Zinasubiri uthibitisho' : 'Awaiting proof', value: num(k.awaiting_proof), tone: k.awaiting_proof ? 'warn' : 'neutral', icon: 'clock',
      note: k.awaiting_proof ? `${amountsText(k.outstanding)} ${sw ? 'bado' : 'still to pay'}` : (sw ? 'Hakuna' : 'None'),
      onClick: () => setStatus(status === 'OPEN' ? '' : 'OPEN'), active: status === 'OPEN' },
    { label: sw ? 'Wastani wa siku, PRF hadi malipo' : 'Average days, PRF to paid', icon: 'calendar',
      value: k.average_days_to_pay === null ? '—' : num(k.average_days_to_pay), note: sw ? 'Kwa PRF zilizolipwa' : 'For paid PRFs' },
  ] : [];

  const title = proofTab ? (sw ? 'Uthibitisho wa malipo' : 'Proof of payment') : (sw ? 'Dashibodi ya PRF' : 'PRF dashboard');
  const intro = sw ? 'Baada ya kulipa orodha ya PRF, pakia hati ya benki hapa. Madai yote kwenye PRF yanarekodiwa kuwa yamelipwa, na Fedha za Mkoa na Usimamizi wanaona kwamba yamelipwa.'
    : 'After paying a PRF\'s list, upload the bank document here. Every claim on the PRF is recorded as paid, and Regional Finance and Oversight see it as paid.';

  const body = (
    <div className="stack">
      {proofTab && <p className="muted">{intro}</p>}
      <div className="filters" role="search">
        <Field label={sw ? 'Kuanzia mwezi' : 'From month'}><input type="month" value={start} max={end} onChange={(e) => setStart(e.target.value)} /></Field>
        <Field label={sw ? 'Hadi mwezi' : 'To month'}><input type="month" value={end} min={start} onChange={(e) => setEnd(e.target.value)} /></Field>
        <Field label={sw ? 'Mkoa' : 'Region'}>
          <select value={regionId} onChange={(e) => setRegionId(e.target.value)}>
            <option value="">{sw ? 'Yote' : 'All'}</option>
            {(data.data?.regions || []).map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
          </select>
        </Field>
        <Field label={sw ? 'Hali' : 'Status'}>
          <select value={status} onChange={(e) => setStatus(e.target.value as typeof status)}>
            <option value="">{sw ? 'Zote' : 'All'}</option>
            <option value="OPEN">{sw ? 'Bado kulipwa (zinasubiri uthibitisho)' : 'Not fully paid (awaiting proof)'}</option>
            <option value="PART_PAID">{sw ? 'Imelipwa kiasi' : 'Part paid'}</option>
            <option value="PAID">{sw ? 'Imelipwa' : 'Paid'}</option>
          </select>
        </Field>
      </div>
      {!valid && <Alert kind="warn">{sw ? 'Mwezi wa kwanza usiwe baada ya mwezi wa mwisho.' : 'The first month must not be after the last month.'}</Alert>}
      {k && <KpiStrip label={sw ? 'PRF kwa ufupi' : 'PRFs at a glance'} items={proofTab ? kpis.slice(0, 4) : kpis} />}
      {data.data && !proofTab && (
        <div className="grid-2 prf-charts">
          <PaidBars title={sw ? 'Kwa mwezi wa kazi' : 'By work month'} sw={sw} empty={sw ? 'Hakuna PRF katika miezi hii.' : 'No PRFs in these months.'}
            rows={data.data.by_month.map((m) => ({ label: monthName(m.month, sw, true), requested: m.requested, paid: m.paid, prfs: m.prfs }))} />
          <PaidBars title={sw ? 'Kwa mkoa' : 'By region'} sw={sw} empty={sw ? 'Hakuna PRF katika miezi hii.' : 'No PRFs in these months.'}
            rows={data.data.by_region.map((r) => ({ label: r.region, requested: r.requested, paid: r.paid, prfs: r.prfs }))} />
        </div>
      )}
      <Alert>{error || null}</Alert>
      <Alert kind="success">{notice || null}</Alert>
      <AsyncState data={data.data} error={data.error} loading={data.loading}>
        {() => !rows.length
          ? <p className="muted">{status === 'OPEN'
            ? (sw ? 'Kila PRF katika miezi hii imelipwa. Hakuna kinachosubiri uthibitisho.' : 'Every PRF in these months is paid. Nothing is waiting for proof.')
            : (sw ? 'Hakuna PRF iliyorekodiwa kwa uchaguzi huu.' : 'No PRF recorded for this selection.')}</p>
          : (
            <div className="table-wrap">
              <table className="prf-table">
                <thead>
                  <tr>
                    <th>{sw ? 'PRF na mwezi wa kazi' : 'PRF and work month'}</th><th>{sw ? 'Mkoa' : 'Region'}</th>
                    <th className="num">{sw ? 'Madai' : 'Claims'}</th><th className="num">{sw ? 'Iliyoombwa' : 'Requested'}</th><th className="num">{sw ? 'Imelipwa' : 'Paid'}</th>
                    <th>{sw ? 'Hali' : 'Status'}</th><th>{sw ? 'Uthibitisho wa malipo' : 'Proof of payment'}</th><th>{sw ? 'Hatua' : 'Actions'}</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <React.Fragment key={row.id}>
                      <tr>
                        <td><span className="cell-main"><strong>{row.prf_number}</strong></span>
                          <span className="cell-sub">{monthName(row.month, sw)}</span>
                          <span className="cell-sub">{sw ? 'Tarehe ya PRF' : 'PRF date'} {dateOnly(row.prf_date)} · {row.recorded_by}</span></td>
                        <td>{row.regions.join(', ') || '—'}</td>
                        <td className="num">{num(row.paid_count)} / {num(row.claim_count)}
                          {row.claim_count < row.prf_claim_count && <span className="cell-sub">{sw ? `kati ya ${num(row.prf_claim_count)} kwenye PRF` : `of ${num(row.prf_claim_count)} on the PRF`}</span>}</td>
                        <td className="num nowrap">{amountsText(row.requested)}</td>
                        <td className="num nowrap">{amountsText(row.paid)}</td>
                        <td><StatusTag status={row.status} sw={sw} />
                          {row.days_to_pay !== null && <span className="cell-sub">{sw ? `Siku ${num(row.days_to_pay)} hadi malipo` : `${num(row.days_to_pay)} days to pay`}</span>}</td>
                        <td>{row.proof
                          ? <><span className="cell-main">{row.proof.payment_reference || '—'}</span>
                            <span className="cell-sub">{dateOnly(row.proof.payment_date)} · {row.proof.uploaded_by}</span>
                            <button type="button" className="btn btn-ghost btn-sm" onClick={() => viewProof(row)}>{sw ? 'Fungua uthibitisho' : 'View proof'}</button></>
                          : <span className="muted small">{sw ? 'Bado haijapakiwa' : 'Not uploaded yet'}</span>}</td>
                        <td>
                          <div className="prf-actions">
                            {central && row.status !== 'PAID' && (
                              <button type="button" className="btn btn-primary btn-sm" onClick={() => { setNotice(''); setProofFor(row); }}>
                                {sw ? 'Pakia uthibitisho' : 'Upload proof'}
                              </button>
                            )}
                            {central && <button type="button" className="btn btn-sm" onClick={() => download(row, 'xlsx')}>{sw ? 'Orodha (Excel)' : 'List (Excel)'}</button>}
                            {central && <button type="button" className="btn btn-ghost btn-sm" onClick={() => download(row, 'pdf')}>{sw ? 'Orodha (PDF)' : 'List (PDF)'}</button>}
                            <button type="button" className="btn btn-ghost btn-sm" aria-expanded={openId === row.id} onClick={() => setOpenId(openId === row.id ? null : row.id)}>
                              {openId === row.id ? (sw ? 'Ficha watu' : 'Hide people') : (sw ? 'Watu' : 'People')}
                            </button>
                          </div>
                        </td>
                      </tr>
                      {openId === row.id && (
                        <tr className="prf-detail"><td colSpan={8}><Beneficiaries prfId={row.id} sw={sw} />{row.note && <p className="small muted">{sw ? 'Maelezo' : 'Note'}: {row.note}</p>}</td></tr>
                      )}
                    </React.Fragment>
                  ))}
                </tbody>
              </table>
            </div>
          )}
      </AsyncState>
      {proofFor && <PrfProofDialog prf={proofFor} onClose={() => setProofFor(null)} onDone={(paid) => {
        setNotice(sw ? `Uthibitisho umehifadhiwa. Madai ${num(paid)} kwenye PRF ${proofFor.prf_number} yamerekodiwa kuwa yamelipwa.`
          : `Proof saved. ${num(paid)} claim(s) on PRF ${proofFor.prf_number} are recorded as paid.`);
        setProofFor(null);
        data.reload();
        onPaid?.();
      }} />}
    </div>
  );

  if (proofTab) {
    return <section className="card stack" aria-label={title}><h2>{title}</h2>{body}</section>;
  }
  return (
    <div className="stack-lg">
      <header className="page-header fin-title-only"><h1>{title}</h1></header>
      {body}
    </div>
  );
}
