import React, { useState } from 'react';
import { api, ApiError, qs, saveBlob } from '../../api';
import { useAuth } from '../../AuthContext';
import { dateOnly, dateTime, money, num, payMonth, payMonthDates, previousMonth, todayLocal } from '../../format';
import { useAction, useApi } from '../../hooks';
import { Alert, Field } from '../ui';
import { PrfProofDialog } from './PrfProofDialog';
import { PaymentForm, PaymentFormView } from '../finance/PaymentFormView';

interface Prf {
  id: number;
  paid_count: number;
  prf_number: string;
  prf_date: string;
  amounts: Record<string, string>;
  claim_count: number;
  note: string | null;
  recorded_by: string;
  recorded_at: string;
}

interface Download {
  id: number;
  awaiting_review: number;
  format: string;
  row_count: number;
  claim_count: number;
  amounts: Record<string, string>;
  downloaded_at: string;
  prf: Prf | null;
  /** Why this download can no longer take a PRF number (claims since paid, cancelled or on another PRF), or null. */
  blocked: string | null;
}

/** Approved Services of the month not on a PRF yet: what a PRF recorded now covers. */
interface ReadyForPrf {
  claim_ids: number[];
  claim_count: number;
  people: number;
  amounts: Record<string, string>;
  awaiting_review: { claims: number; amount: string };
}

const amountsText = (amounts: Record<string, string>) => Object.entries(amounts).map(([currency, total]) => money(total, currency)).join(' + ') || '—';

/** Central Finance downloads the routed Services for a month, then records the PRF it raised for exactly that file,
 * straight away or later from the list of downloads waiting for a PRF number. `onPaid` refreshes the claim list once a
 * proof marks claims paid; `asTab` shows it open as the page's PRF tab instead of a folded panel. */
export function ServicesReportPanel({ onPaid, asTab = false }: { onPaid?: () => void; asTab?: boolean } = {}) {
  const { lang } = useAuth();
  const sw = lang === 'sw';
  // Work is approved after the month ends on the 25th, so the last finished month is the one ready to pay.
  const [month, setMonth] = useState(previousMonth(payMonth(todayLocal())));
  const [includePrf, setIncludePrf] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [nothing, setNothing] = useState('');
  const [openId, setOpenId] = useState<number | null>(null);
  const [recorded, setRecorded] = useState('');
  const [number, setNumber] = useState('');
  const [date, setDate] = useState(todayLocal());
  const [note, setNote] = useState('');
  const [proofFor, setProofFor] = useState<Prf | null>(null);
  const [paidNotice, setPaidNotice] = useState('');
  const save = useAction();
  const prfs = useApi<Prf[]>(month ? `/finance/services-payment-report/prfs${qs({ month })}` : null);
  const waiting = useApi<Download[]>(month ? `/finance/services-payment-report/downloads${qs({ month })}` : null);
  const [prfNumber, setPrfNumber] = useState('');
  const [prfDate, setPrfDate] = useState(todayLocal());
  const [prfNote, setPrfNote] = useState('');
  const direct = useAction();
  const [showForm, setShowForm] = useState(false);
  const [regionId, setRegionId] = useState('');
  const regions = useApi<{ id: number; name: string }[]>('/finance/regions');
  const readyNow = useApi<ReadyForPrf>(month ? `/finance/services-payment-report/ready-for-prf${qs({ month, region_id: regionId })}` : null);
  const form = useApi<PaymentForm>(showForm && month ? `/finance/services-payment-form${qs({ month, include_prf: includePrf, region_id: regionId })}` : null);

  const fetchReport = async (format: 'csv' | 'pdf' | 'xlsx', timesheets = false) => {
    setBusy(true);
    setError('');
    setNothing('');
    setRecorded('');
    save.setError(null);
    try {
      const result = await api.blob(`/finance/services-payment-report/export${qs({ month, format, include_prf: includePrf, region_id: regionId, timesheets })}`, 'GET',
        format === 'csv' ? `services-payment-${month}.csv` : timesheets ? `services-timesheets-and-payment-form-${month}.pdf` : `services-payment-form-${month}.${format}`);
      saveBlob(result);
      const id = result.headers?.get('x-download-id');
      waiting.reload();
      if (id) setOpenId(Number(id));
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        setNothing(sw ? `Hakuna Huduma zilizotumwa kwa Fedha Kuu kwa ${monthText} bado, kwa hiyo hakuna cha kupakua.` : `No Services have been sent to Central Finance for ${monthText} yet, so there is nothing to download.`);
      } else {
        setError(e instanceof Error ? e.message : (sw ? 'Imeshindikana kupakua ripoti ya Huduma.' : 'Could not download the Services report.'));
      }
    } finally {
      setBusy(false);
    }
  };

  const recordForMonth = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!readyNow.data) return;
    const result = await direct.run(() => api.post<Prf>('/finance/services-payment-report/prf/month', {
      month, region_id: regionId ? Number(regionId) : null, claim_ids: readyNow.data!.claim_ids,
      prf_number: prfNumber.trim(), prf_date: prfDate, note: prfNote.trim() || null,
    }));
    if (result) {
      setRecorded(sw ? `Imerekodiwa kama PRF ${result.prf_number}: madai ${num(result.claim_count)}, ${amountsText(result.amounts)}.`
        : `Recorded as PRF ${result.prf_number}: ${num(result.claim_count)} ${result.claim_count === 1 ? 'claim' : 'claims'}, ${amountsText(result.amounts)}.`);
      setPrfNumber('');
      setPrfNote('');
      readyNow.reload();
      waiting.reload();
      prfs.reload();
    }
  };

  const openForm = (id: number | null) => {
    setOpenId(id);
    setNumber('');
    setNote('');
    setDate(todayLocal());
    save.setError(null);
  };

  const record = async (event: React.FormEvent, download: Download) => {
    event.preventDefault();
    const result = await save.run(() => api.post<Prf>('/finance/services-payment-report/prf', {
      download_id: download.id, prf_number: number.trim(), prf_date: date, note: note.trim() || null,
    }));
    if (result) {
      setRecorded(sw ? `Imerekodiwa kama PRF ${result.prf_number}: madai ${num(result.claim_count)}, ${amountsText(result.amounts)}.`
        : `Recorded as PRF ${result.prf_number}: ${num(result.claim_count)} ${result.claim_count === 1 ? 'claim' : 'claims'}, ${amountsText(result.amounts)}.`);
      openForm(null);
      waiting.reload();
      prfs.reload();
      readyNow.reload();
    }
  };

  const monthDate = new Date(`${month}-01T00:00:00Z`);
  const monthText = Number.isNaN(monthDate.getTime()) ? month : new Intl.DateTimeFormat(sw ? 'sw' : 'en-GB', { month: 'long', year: 'numeric', timeZone: 'UTC' }).format(monthDate);
  const awaitingProof = (prfs.data || []).filter((prf) => prf.paid_count < prf.claim_count).length;
  const prfCount = prfs.data?.length ?? null;

  const ready = (waiting.data || []).filter((row) => !row.blocked).length;
  const canRecord = (readyNow.data?.claim_count || 0) > 0;
  const title = sw ? 'Ripoti ya malipo ya Huduma, PRF na uthibitisho wa malipo' : 'Services payment report, PRF and proof of payment';
  const meta = (
    <span className="fin-prf-meta">
      {monthText}
      {ready > 0 && <> · <span className="fin-prf-due">{sw ? `${num(ready)} ${ready === 1 ? 'inasubiri' : 'zinasubiri'} namba ya PRF` : `${num(ready)} awaiting a PRF number`}</span></>}
      {prfCount !== null && <> · {sw ? `PRF ${num(prfCount)}` : `${num(prfCount)} ${prfCount === 1 ? 'PRF' : 'PRFs'}`}</>}
      {awaitingProof > 0 && <> · <span className="fin-prf-due">{sw ? `${num(awaitingProof)} ${awaitingProof === 1 ? 'inasubiri' : 'zinasubiri'} uthibitisho` : `${num(awaitingProof)} awaiting proof`}</span></>}
    </span>
  );
  const body = (
      <div className="stack">
        <div className="row">
          <Field label={sw ? 'Mwezi wa ripoti ya Huduma' : 'Services report month'} hint={payMonthDates(month)}>
            <input type="month" required value={month} onChange={(e) => { setMonth(e.target.value); openForm(null); setRecorded(''); setNothing(''); setError(''); }} />
          </Field>
          {(regions.data?.length || 0) > 1 && (
            <Field label={sw ? 'Mkoa' : 'Region'}>
              <select value={regionId} onChange={(e) => { setRegionId(e.target.value); openForm(null); }}>
                <option value="">{sw ? 'Mikoa yote' : 'All regions'}</option>
                {(regions.data || []).map((region) => <option key={region.id} value={region.id}>{region.name}</option>)}
              </select>
            </Field>
          )}
          <button className="btn btn-primary" disabled={busy || !month} onClick={() => fetchReport('pdf', true)}>{sw ? 'Majedwali + fomu ya malipo (PDF)' : 'Timesheets + payment form (PDF)'}</button>
          <button className="btn btn-secondary" disabled={busy || !month} onClick={() => fetchReport('pdf')}>{sw ? 'Fomu ya malipo (PDF)' : 'Payment form (PDF)'}</button>
          <button className="btn btn-secondary" disabled={busy || !month} onClick={() => fetchReport('xlsx')}>{sw ? 'Fomu ya malipo (Excel)' : 'Payment form (Excel)'}</button>
          <button className="btn btn-ghost" disabled={busy || !month} onClick={() => fetchReport('csv')}>{sw ? 'CSV ya kina' : 'Detailed CSV'}</button>
          <button className="btn btn-ghost" disabled={!month} aria-expanded={showForm} onClick={() => setShowForm(!showForm)}>
            {showForm ? (sw ? 'Ficha fomu' : 'Hide payment form') : (sw ? 'Onyesha fomu ya malipo' : 'Show payment form')}
          </button>
        </div>
        {showForm && (form.error
          ? <Alert kind="warn">{form.error}</Alert>
          : form.data ? <>
            {(form.data.awaiting_central_review?.claims || 0) > 0 && (
              <Alert kind="warn">{sw
                ? `Madai ${num(form.data.awaiting_central_review!.claims)} (${money(form.data.awaiting_central_review!.amount)}) bado yanasubiri idhini ya Fedha Kuu, kwa hiyo hayamo kwenye fomu. Yaidhinishe kwenye orodha ya madai hapa chini.`
                : `${num(form.data.awaiting_central_review!.claims)} routed ${form.data.awaiting_central_review!.claims === 1 ? 'claim' : 'claims'} (${money(form.data.awaiting_central_review!.amount)}) still ${form.data.awaiting_central_review!.claims === 1 ? 'awaits' : 'await'} Central Finance approval, so ${form.data.awaiting_central_review!.claims === 1 ? 'it is' : 'they are'} not on the form. Approve them in the claims list below.`}</Alert>
            )}
            {form.data.rows.length > 0
              ? <PaymentFormView form={form.data} sw={sw} />
              : <p className="muted">{sw ? 'Hakuna Huduma zilizoidhinishwa na Fedha Kuu kwa mwezi huu bado.' : 'No Services approved by Central Finance for this month yet.'}</p>}
          </> : <p className="muted">{sw ? 'Inapakia…' : 'Loading…'}</p>)}
        <label className="check-line small">
          <input type="checkbox" checked={includePrf} onChange={(e) => setIncludePrf(e.target.checked)} />
          <span>{sw ? 'Jumuisha madai yaliyo kwenye PRF tayari (kumbukumbu tu, haiwezi kurekodi PRF)' : 'Include claims already on a PRF (reference only, cannot record a PRF)'}</span>
        </label>
        <Alert>{error}</Alert>
        <Alert kind="info">{nothing || null}</Alert>

        <section className="card stack prf-record" aria-label={sw ? 'Rekodi namba ya PRF' : 'Record a PRF number'}>
          <h3>{sw ? `Rekodi namba ya PRF ya ${monthText}` : `Record a PRF number for ${monthText}`}</h3>
          <Alert kind="success">{recorded || null}</Alert>
          {readyNow.error && <Alert>{readyNow.error}</Alert>}
          {/* The PRF fields are always here. They open once approved Services are waiting for a PRF; until then a line says why. */}
          <form className="stack" onSubmit={recordForMonth}>
            {!readyNow.data?.awaiting_review ? null : readyNow.data.claim_count > 0 ? (
              <p>{sw
                ? `Huduma zilizoidhinishwa ambazo bado hazina PRF: madai ${num(readyNow.data.claim_count)} ya watu ${num(readyNow.data.people)}, jumla ${amountsText(readyNow.data.amounts)}. PRF utakayorekodi inahusu hizi zote.`
                : `Approved Services not on a PRF yet: ${num(readyNow.data.claim_count)} ${readyNow.data.claim_count === 1 ? 'claim' : 'claims'} for ${num(readyNow.data.people)} ${readyNow.data.people === 1 ? 'person' : 'people'}, total ${amountsText(readyNow.data.amounts)}. The PRF you record covers all of them.`}</p>
            ) : readyNow.data.awaiting_review.claims > 0 ? (
              <Alert kind="warn">{sw
                ? `Madai ${num(readyNow.data.awaiting_review.claims)} (${money(readyNow.data.awaiting_review.amount)}) bado yanasubiri idhini yako. Yaidhinishe kwenye kichupo cha Madai: sehemu hizi zitafunguka.`
                : `${num(readyNow.data.awaiting_review.claims)} ${readyNow.data.awaiting_review.claims === 1 ? 'claim' : 'claims'} (${money(readyNow.data.awaiting_review.amount)}) still ${readyNow.data.awaiting_review.claims === 1 ? 'waits' : 'wait'} for your approval. Approve ${readyNow.data.awaiting_review.claims === 1 ? 'it' : 'them'} in the Claims tab and these fields open.`}</Alert>
            ) : (prfCount || 0) > 0 ? (
              <Alert kind="success">{sw
                ? `Huduma zote zilizoidhinishwa za ${monthText} ziko kwenye PRF. Mpya zitaonekana hapa ukishaziidhinisha.`
                : `Every approved Service for ${monthText} is on a PRF. New ones appear here once you approve them.`}</Alert>
            ) : (
              <Alert kind="info">{sw
                ? `Hakuna Huduma zilizoidhinishwa zinazosubiri PRF kwa ${monthText} bado, kwa hiyo sehemu hizi zimefungwa. Zitafunguka Fedha ya Mkoa ikishatuma Huduma za mwezi huu na wewe kuziidhinisha kwenye kichupo cha Madai.`
                : `No approved Services are waiting for a PRF in ${monthText} yet, so these fields are closed. They open once Regional Finance sends this month's Services and you approve them in the Claims tab.`}</Alert>
            )}
            <div className="grid-2">
              <Field label={sw ? 'Namba ya PRF' : 'PRF number'}>
                <input id="prf-number" required maxLength={50} value={prfNumber} disabled={!canRecord} onChange={(e) => setPrfNumber(e.target.value)} placeholder="PRF/2026/001" />
              </Field>
              <Field label={sw ? 'Tarehe ya PRF' : 'PRF date'}>
                <input id="prf-date" type="date" required max={todayLocal()} value={prfDate} disabled={!canRecord} onChange={(e) => setPrfDate(e.target.value)} />
              </Field>
            </div>
            <Field label={sw ? 'Maelezo (si lazima)' : 'Note (optional)'}>
              <input id="prf-note" maxLength={1000} value={prfNote} disabled={!canRecord} onChange={(e) => setPrfNote(e.target.value)} />
            </Field>
            <div><button type="submit" className="btn btn-primary" disabled={!canRecord || direct.busy || !prfNumber.trim()}>{direct.busy ? (sw ? 'Inahifadhi…' : 'Saving…') : (sw ? 'Rekodi PRF' : 'Record PRF')}</button></div>
            <Alert>{direct.error}</Alert>
          </form>
        </section>

        <section className="stack" aria-label={sw ? 'Upakuaji unaosubiri namba ya PRF' : 'Downloads waiting for a PRF number'}>
          <h3>{sw ? 'Au: rekodi PRF kwa faili ulilopakua' : 'Or: record the PRF for a file you downloaded'}</h3>
          <p className="muted small">{sw
            ? 'Ikiwa PRF ilitolewa kwa faili ulilopakua, irekodi kwa faili hilo: inahusu madai yaliyokuwa kwenye faili hilo tu.'
            : 'If the PRF was raised for a file you downloaded, record it against that file: it covers exactly the claims that were in it.'}</p>
          {waiting.error && <Alert>{waiting.error}</Alert>}
          {waiting.data && !waiting.data.length && (
            <p className="muted small">{sw ? 'Hakuna faili lililopakuliwa linalosubiri namba ya PRF kwa mwezi huu.' : 'No downloaded file is waiting for a PRF number this month.'}</p>
          )}
          {!!waiting.data?.length && (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>{sw ? 'Imepakuliwa' : 'Downloaded'}</th><th className="num">{sw ? 'Madai' : 'Claims'}</th><th className="num">{sw ? 'Jumla' : 'Total'}</th><th>{sw ? 'Namba ya PRF' : 'PRF number'}</th></tr>
                </thead>
                <tbody>
                  {waiting.data.map((row) => (
                    <React.Fragment key={row.id}>
                      <tr>
                        <td><span className="cell-main">{dateTime(row.downloaded_at)}</span><span className="cell-sub">{row.format.toUpperCase()}</span></td>
                        <td className="num">{num(row.claim_count)}</td>
                        <td className="num nowrap">{amountsText(row.amounts)}</td>
                        <td>
                          {row.blocked
                            ? <span className="small muted">{row.blocked}</span>
                            : openId === row.id
                              ? <button type="button" className="btn btn-ghost btn-sm" onClick={() => openForm(null)}>{sw ? 'Funga' : 'Close'}</button>
                              : <button type="button" className="btn btn-primary btn-sm" onClick={() => openForm(row.id)}>{sw ? 'Rekodi namba ya PRF' : 'Record PRF number'}</button>}
                        </td>
                      </tr>
                      {openId === row.id && !row.blocked && (
                        <tr>
                          <td colSpan={4}>
                            <form className="stack" onSubmit={(event) => record(event, row)} aria-label={sw ? 'Rekodi PRF' : 'Record the PRF'}>
                              <div className="grid-2">
                                <Field label={sw ? 'Namba ya PRF' : 'PRF number'}>
                                  <input required autoFocus maxLength={50} value={number} onChange={(e) => setNumber(e.target.value)} placeholder="PRF/2026/001" />
                                </Field>
                                <Field label={sw ? 'Tarehe ya PRF' : 'PRF date'}>
                                  <input type="date" required max={todayLocal()} value={date} onChange={(e) => setDate(e.target.value)} />
                                </Field>
                              </div>
                              <Field label={sw ? 'Maelezo (si lazima)' : 'Note (optional)'}>
                                <input maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} />
                              </Field>
                              <div><button type="submit" className="btn btn-primary" disabled={save.busy || !number.trim()}>{save.busy ? (sw ? 'Inahifadhi…' : 'Saving…') : (sw ? 'Rekodi PRF' : 'Record PRF')}</button></div>
                              <Alert>{save.error}</Alert>
                            </form>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <h3>{sw ? `PRF za ${monthText}` : `PRFs for ${monthText}`}</h3>
        {prfs.error && <Alert>{prfs.error}</Alert>}
        {prfs.data && !prfs.data.length && <p className="muted small">{sw ? 'Hakuna PRF iliyorekodiwa kwa mwezi huu.' : 'No PRF recorded for this month yet.'}</p>}
        {!!prfs.data?.length && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr><th>{sw ? 'Namba ya PRF' : 'PRF number'}</th><th>{sw ? 'Tarehe' : 'Date'}</th><th className="num">{sw ? 'Madai' : 'Claims'}</th><th className="num">{sw ? 'Jumla' : 'Total'}</th><th>{sw ? 'Malipo' : 'Payment'}</th><th>{sw ? 'Imerekodiwa na' : 'Recorded by'}</th><th>{sw ? 'Maelezo' : 'Note'}</th></tr>
              </thead>
              <tbody>
                {prfs.data.map((prf) => (
                  <tr key={prf.id}>
                    <td className="nowrap"><strong>{prf.prf_number}</strong></td>
                    <td className="nowrap">{dateOnly(prf.prf_date)}</td>
                    <td className="num">{num(prf.claim_count)}</td>
                    <td className="num nowrap">{amountsText(prf.amounts)}</td>
                    <td>
                      {prf.paid_count >= prf.claim_count
                        ? <span className="badge badge-success">{sw ? 'Imelipwa' : 'Paid'}</span>
                        : <>
                          <div className="small">{sw ? `Yamelipwa ${num(prf.paid_count)} kati ya ${num(prf.claim_count)}` : `Paid ${num(prf.paid_count)} of ${num(prf.claim_count)}`}</div>
                          <button type="button" className="btn btn-primary btn-sm" onClick={() => { setPaidNotice(''); setProofFor(prf); }}>
                            {sw ? 'Pakia uthibitisho wa malipo' : 'Upload proof of payment'}
                          </button>
                        </>}
                    </td>
                    <td><span className="cell-main">{prf.recorded_by}</span><span className="cell-sub">{dateTime(prf.recorded_at)}</span></td>
                    <td>{prf.note || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <Alert kind="success">{paidNotice || null}</Alert>
        {proofFor && <PrfProofDialog prf={proofFor} onClose={() => setProofFor(null)} onDone={(paid) => {
          setPaidNotice(sw ? `Uthibitisho umehifadhiwa. Madai ${num(paid)} kwenye PRF ${proofFor.prf_number} yamerekodiwa kuwa yamelipwa.` : `Proof saved. ${num(paid)} claim(s) on PRF ${proofFor.prf_number} are recorded as paid.`);
          setProofFor(null);
          prfs.reload();
          onPaid?.();
        }} />}
      </div>
  );

  if (asTab) {
    return (
      <section className="card stack fin-prf-panel" aria-label={title}>
        <div className="row-between"><h2>{title}</h2>{meta}</div>
        {body}
      </section>
    );
  }
  return (
    <details className="card folded fin-prf-panel" aria-label={sw ? 'Nyaraka za malipo ya Huduma' : 'Services payment documentation'}>
      <summary>
        <span className="fin-prf-title">{title}</span>
        {meta}
      </summary>
      {body}
    </details>
  );
}
