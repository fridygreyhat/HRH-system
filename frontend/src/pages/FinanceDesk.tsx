import React, { useEffect, useMemo, useState } from 'react';
import { api, qs } from '../api';
import { useAuth } from '../AuthContext';
import { Alert, AsyncState, Empty, Field } from '../components/ui';
import { WorkLogDrawer } from '../components/worklogs/WorkLogDrawer';
import { supportedServiceFundingSources } from '../components/worklogs/FundingReview';
import { dateTime, money, num, payMonth, payMonthDates, previousMonth, todayLocal } from '../format';
import { useApi } from '../hooks';
import { navigate } from '../nav';
import { SignoffItem, signoffTarget } from '../signoffs';
import './finance-monthly-report.css';
import './polish-finance.css';

type Track = 'PAYROLL' | 'SERVICES';
interface Row {
  work_log_id: number; provider_name: string; cadre: string; facility: string; amount: string | null; flags: string[]; clean: boolean;
}
interface Listing { rows: Row[]; counts: { total: number; clean: number; flagged: number } }
interface Approved { approved: number[]; skipped: { work_log_id: number; provider_name?: string; reason: string }[] }
interface ServicesMonth {
  counts: { review: number; ready: number; hold: number; sent: number };
  ready_total: string;
  central_reviewers: { id: number; name: string }[];
}
const CHUNK = 200;

function parseTarget(target?: string) {
  const match = /^(PAYROLL|SERVICES)(?::(\d{4}-\d{2}):(\d+))?$/.exec(target || '');
  return match ? { track: match[1] as Track, month: match[2], regionId: match[3] } : null;
}

/** One numbered step: done, the one to do now, or not yet. */
function Step({ n, title, state, children }: { n: number; title: string; state: 'done' | 'now' | 'later'; children?: React.ReactNode }) {
  return (
    <li className={`desk-step is-${state}`}>
      <span className="desk-step-n" aria-hidden="true">{state === 'done' ? '✓' : n}</span>
      <div className="desk-step-body">
        <h3>{title}</h3>
        {children}
      </div>
    </li>
  );
}

/**
 * Regional Finance after the technical review, on one page: pick the month and region, then follow the steps.
 * Payroll: approve the timesheets, then sign and send the month to the CSO. Services: approve the timesheets and their
 * amounts, then send the month to FHI360 Central Finance. Flagged timesheets are opened one by one; everything else
 * goes together.
 */
export function FinanceDesk({ initial }: { initial?: string } = {}) {
  const { lang } = useAuth();
  const sw = lang === 'sw';
  const opened = parseTarget(initial);
  const [track, setTrack] = useState<Track>(opened?.track || 'PAYROLL');
  const [month, setMonth] = useState(opened?.month || previousMonth(payMonth(todayLocal())));
  const [regionId, setRegionId] = useState(opened?.regionId || '');
  const [openId, setOpenId] = useState<number | null>(null);
  const [approveConfirmed, setApproveConfirmed] = useState(false);
  const [sendConfirmed, setSendConfirmed] = useState(false);
  const [fundingId, setFundingId] = useState('');
  const [reviewerId, setReviewerId] = useState('');
  const [busy, setBusy] = useState('');
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  const regions = useApi<{ id: number; name: string }[]>('/finance/regions');
  const ready = Boolean(regionId && month);
  const listing = useApi<Listing>(ready ? `/finance/bulk-review${qs({ work_type: track, month, region_id: regionId })}` : null);
  const signoffs = useApi<SignoffItem[]>(track === 'PAYROLL' ? '/finance/monthly-report/status' : null);
  const servicesMonth = useApi<ServicesMonth>(track === 'SERVICES' && ready ? `/finance/services-month${qs({ month, region_id: regionId })}` : null);
  const fundingSources = useApi<{ id: number; name: string; code: string }[]>(track === 'SERVICES' ? '/admin/funding-sources' : null);
  const sources = supportedServiceFundingSources(fundingSources.data || []);

  useEffect(() => { if (!regionId && regions.data?.length === 1) setRegionId(String(regions.data[0].id)); }, [regionId, regions.data]);
  useEffect(() => { setApproveConfirmed(false); setSendConfirmed(false); setNotice(''); setError(''); }, [track, month, regionId]);
  useEffect(() => { if (!fundingId && sources.length === 1) setFundingId(String(sources[0].id)); }, [fundingId, sources]);
  useEffect(() => {
    const reviewers = servicesMonth.data?.central_reviewers || [];
    if (reviewers.length === 1) setReviewerId(String(reviewers[0].id));
    else if (!reviewers.some((r) => String(r.id) === reviewerId)) setReviewerId('');
  }, [servicesMonth.data, reviewerId]);

  const rows = listing.data?.rows || [];
  const clean = useMemo(() => rows.filter((r) => r.clean), [rows]);
  const flagged = useMemo(() => rows.filter((r) => !r.clean), [rows]);
  const payroll = track === 'PAYROLL';
  const signoff = (signoffs.data || []).find((s) => s.work_type === 'PAYROLL' && s.month === month && String(s.region_id) === regionId);
  const regionName = regions.data?.find((r) => String(r.id) === regionId)?.name || '';
  const monthName = new Intl.DateTimeFormat(sw ? 'sw-TZ' : 'en-GB', { month: 'long', year: 'numeric', timeZone: 'UTC' })
    .format(new Date(`${month}-01T00:00:00Z`));
  const reload = () => { listing.reload(); signoffs.reload(); servicesMonth.reload(); };

  const approveClean = async () => {
    const ids = clean.map((r) => r.work_log_id);
    const total: Approved = { approved: [], skipped: [] };
    setBusy('approve'); setError(''); setNotice('');
    try {
      for (let i = 0; i < ids.length; i += CHUNK) {
        const part = await api.post<Approved>('/finance/bulk-approve', {
          work_type: track, month, region_id: Number(regionId), work_log_ids: ids.slice(i, i + CHUNK),
          funding_source_id: payroll ? null : Number(fundingId), review_confirmed: true,
        });
        total.approved.push(...part.approved);
        total.skipped.push(...part.skipped);
      }
      setNotice(sw
        ? `Yameidhinishwa ${num(total.approved.length)}.${total.skipped.length ? ` ${num(total.skipped.length)} yanahitaji kukaguliwa moja moja.` : ''}`
        : `${num(total.approved.length)} approved.${total.skipped.length ? ` ${num(total.skipped.length)} need a look one by one.` : ''}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : (sw ? 'Imeshindikana kuidhinisha.' : 'Could not approve.'));
    } finally {
      setBusy(''); setApproveConfirmed(false); reload();
    }
  };

  const signPayroll = async () => {
    setBusy('send'); setError(''); setNotice('');
    try {
      const report = await api.get<{ digest: string | null }>(`/finance/monthly-report${qs({ month, region_id: regionId, work_type: 'PAYROLL' })}`);
      if (!report.digest) throw new Error(sw ? 'Hakuna Mshahara ulioidhinishwa wa kusaini.' : 'There is no approved Payroll to sign.');
      await api.post('/finance/monthly-report/approve', {
        month, region_id: Number(regionId), work_type: 'PAYROLL', review_confirmed: true, expected_digest: report.digest,
      });
      setNotice(sw ? `Mshahara wa ${monthName}, ${regionName} umesainiwa na kutumwa kwa CSO.` : `${monthName} Payroll for ${regionName} is signed and sent to the CSO.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : (sw ? 'Imeshindikana kutuma kwa CSO.' : 'Could not send to the CSO.'));
    } finally {
      setBusy(''); setSendConfirmed(false); reload();
    }
  };

  const sendServices = async () => {
    setBusy('send'); setError(''); setNotice('');
    try {
      const result = await api.post<{ count: number }>('/finance/services-month/send', {
        month, region_id: Number(regionId), central_reviewer_id: Number(reviewerId), review_confirmed: true,
      });
      setNotice(sw ? `Huduma ${num(result.count)} zimetumwa kwa Fedha Kuu.` : `${num(result.count)} Services ${result.count === 1 ? 'timesheet' : 'timesheets'} sent to Central Finance.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : (sw ? 'Imeshindikana kutuma kwa Fedha Kuu.' : 'Could not send to Central Finance.'));
    } finally {
      setBusy(''); setSendConfirmed(false); reload();
    }
  };

  const approveStep = (
    <AsyncState data={listing.data} error={listing.error} loading={listing.loading}>
      {(data) => (
        <div className="stack">
          {!data.rows.length ? (
            <p className="muted">{sw ? 'Hakuna jedwali linalosubiri idhini yako.' : 'No timesheets are waiting for your approval.'}</p>
          ) : (
            <p>{sw
              ? `Yanasubiri ${num(data.counts.total)}: safi ${num(data.counts.clean)} (yanaidhinishwa pamoja), yenye alama ${num(data.counts.flagged)} (moja moja).`
              : `${num(data.counts.total)} waiting: ${num(data.counts.clean)} clean (approve together), ${num(data.counts.flagged)} flagged (one by one).`}</p>
          )}
          {clean.length > 0 && (
            <div className="stack">
              <details>
                <summary className="small">{sw ? `Ona majina ${num(clean.length)}` : `See the ${num(clean.length)} names`}</summary>
                <div className="table-wrap">
                  <table>
                    <thead><tr><th>{sw ? 'Mtoa huduma' : 'Provider'}</th><th>{sw ? 'Kada' : 'Cadre'}</th><th>{sw ? 'Kituo' : 'Facility'}</th>{!payroll && <th className="num">{sw ? 'Kiasi' : 'Amount'}</th>}</tr></thead>
                    <tbody>
                      {clean.map((r) => (
                        <tr key={r.work_log_id}><td>{r.provider_name}</td><td>{r.cadre}</td><td>{r.facility}</td>{!payroll && <td className="num">{r.amount ? money(r.amount) : '—'}</td>}</tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </details>
              {!payroll && (
                <Field label={sw ? 'Mpango wa fedha' : 'Funding programme'}>
                  <select value={fundingId} onChange={(e) => setFundingId(e.target.value)}>
                    <option value="">{sw ? 'Chagua mpango wa fedha' : 'Choose the funding programme'}</option>
                    {sources.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                  </select>
                </Field>
              )}
              <label className="check-line">
                <input type="checkbox" checked={approveConfirmed} onChange={(e) => setApproveConfirmed(e.target.checked)} />
                <span>{payroll
                  ? (sw ? `Nimekagua majedwali ${num(clean.length)} safi ya Mshahara na ninayaidhinisha.` : `I checked the ${num(clean.length)} clean Payroll timesheets and approve them.`)
                  : (sw ? `Nimekagua majedwali ${num(clean.length)} safi ya Huduma na viasi vyake, na ninayaidhinisha.` : `I checked the ${num(clean.length)} clean Services timesheets and their amounts, and approve them.`)}</span>
              </label>
              <div>
                <button type="button" className="btn btn-primary" disabled={!approveConfirmed || busy !== '' || (!payroll && !fundingId)} onClick={approveClean}>
                  {busy === 'approve' ? (sw ? 'Inaidhinisha…' : 'Approving…') : (sw ? `Idhinisha ${num(clean.length)} yote safi` : `Approve all ${num(clean.length)} clean`)}
                </button>
              </div>
            </div>
          )}
          {flagged.length > 0 && (
            <div className="stack">
              <p className="small"><strong>{sw ? 'Yenye alama: fungua kila moja, kisha idhinisha au rudisha.' : 'Flagged: open each one, then approve or return it.'}</strong></p>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>{sw ? 'Mtoa huduma' : 'Provider'}</th><th>{sw ? 'Sababu' : 'Why'}</th><th /></tr></thead>
                  <tbody>
                    {flagged.map((r) => (
                      <tr key={r.work_log_id}>
                        <td>{r.provider_name}<div className="muted small">{r.cadre} · {r.facility}</div></td>
                        <td className="small">{Array.from(new Set(r.flags)).join('; ')}</td>
                        <td><button type="button" className="btn btn-secondary btn-sm" onClick={() => setOpenId(r.work_log_id)}>{sw ? 'Fungua' : 'Open'}</button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}
    </AsyncState>
  );

  const waiting = listing.data?.counts.total ?? null;
  // Payroll: signed already, waiting to be signed, or not reachable yet.
  const payrollSigned = signoff?.state === 'SIGNED';
  const payrollProviders = signoff?.providers ?? 0;
  const payrollSendable = !payrollSigned && waiting === 0 && payrollProviders > 0;
  // Services: checked and ready to send, sent already.
  const sm = servicesMonth.data;
  const servicesSendable = (sm?.counts.ready || 0) > 0;
  const servicesSent = (sm?.counts.sent || 0) > 0 && !servicesSendable && (sm?.counts.review || 0) === 0 && waiting === 0;

  const stepState = (done: boolean, now: boolean): 'done' | 'now' | 'later' => (done ? 'done' : now ? 'now' : 'later');

  return (
    <div className="stack-lg finance-desk">
      <header className="page-header">
        <h1>{sw ? 'Idhinisha na utume' : 'Approve and send'}</h1>
        <p className="muted">{sw
          ? 'Baada ya mapitio ya kitaalamu: chagua mwezi na mkoa, kisha fuata hatua. Mshahara unaenda kwa CSO, Huduma kwa Fedha Kuu FHI360.'
          : 'After the technical review: choose the month and region, then follow the steps. Payroll goes to the CSO, Services to FHI360 Central Finance.'}</p>
      </header>

      <div className="filters">
        <Field label={sw ? 'Mwezi wa malipo' : 'Pay month'} hint={payMonthDates(month)}>
          <input type="month" value={month} onChange={(e) => setMonth(e.target.value)} />
        </Field>
        {(regions.data?.length || 0) !== 1 && (
          <Field label={sw ? 'Mkoa' : 'Region'}>
            <select value={regionId} onChange={(e) => setRegionId(e.target.value)}>
              <option value="">{sw ? 'Chagua mkoa' : 'Choose a region'}</option>
              {(regions.data || []).map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
            </select>
          </Field>
        )}
      </div>

      <nav className="subnav" aria-label={sw ? 'Aina ya kazi' : 'Work type'}>
        <button type="button" aria-current={payroll ? 'page' : undefined} onClick={() => setTrack('PAYROLL')}>{sw ? 'Mshahara → CSO' : 'Payroll → CSO'}</button>
        <button type="button" aria-current={!payroll ? 'page' : undefined} onClick={() => setTrack('SERVICES')}>{sw ? 'Huduma → Fedha Kuu' : 'Services → Central Finance'}</button>
      </nav>

      <Alert kind="success">{notice || null}</Alert>
      <Alert>{error || null}</Alert>

      {!regionId ? <Empty>{sw ? 'Chagua mkoa ili uanze.' : 'Choose a region to start.'}</Empty> : (
        <ol className="desk-steps" aria-label={payroll ? (sw ? 'Hatua za Mshahara' : 'Payroll steps') : (sw ? 'Hatua za Huduma' : 'Services steps')}>
          {payroll ? <>
            <Step n={1} title={sw ? 'Idhinisha majedwali ya Mshahara' : 'Approve the Payroll timesheets'} state={stepState(waiting === 0 && (payrollProviders > 0 || payrollSigned), (waiting || 0) > 0)}>
              {approveStep}
            </Step>
            <Step n={2} title={sw ? 'Saini na utume kwa CSO' : 'Sign and send to the CSO'} state={stepState(payrollSigned, payrollSendable)}>
              {payrollSigned ? (
                <p className="small">{sw ? `Imesainiwa na ${signoff?.approved_by_name} ${dateTime(signoff?.approved_at || '')}.` : `Signed by ${signoff?.approved_by_name}, ${dateTime(signoff?.approved_at || '')}.`}</p>
              ) : (waiting || 0) > 0 ? (
                <p className="muted small">{sw ? 'Idhinisha majedwali yote ya hatua 1 kwanza.' : 'Approve every timesheet in step 1 first.'}</p>
              ) : !payrollProviders ? (
                <p className="muted small">{sw ? `Hakuna Mshahara ulioidhinishwa wa ${monthName} katika ${regionName}.` : `No approved Payroll for ${monthName} in ${regionName}.`}</p>
              ) : (
                <div className="stack">
                  <p>{sw
                    ? `Watoa huduma ${num(payrollProviders)} wa ${regionName}, ${monthName}. CSO itapokea majedwali ya mshahara na fomu ya malipo.`
                    : `${num(payrollProviders)} ${payrollProviders === 1 ? 'provider' : 'providers'} in ${regionName}, ${monthName}. The CSO receives the salary timesheets and the payment form.`}</p>
                  {signoff?.state === 'CHANGED' && <Alert kind="warn">{sw ? 'Mshahara umebadilika tangu saini ya mwisho: saini tena.' : 'The Payroll changed since it was last signed: sign again.'}</Alert>}
                  <label className="check-line">
                    <input type="checkbox" checked={sendConfirmed} onChange={(e) => setSendConfirmed(e.target.checked)} />
                    <span>{sw ? 'Nimekagua Mshahara wa mwezi huu na ninausaini.' : 'I checked this month’s Payroll and sign it.'}</span>
                  </label>
                  <div className="row">
                    <button type="button" className="btn btn-primary" disabled={!sendConfirmed || busy !== ''} onClick={signPayroll}>
                      {busy === 'send' ? (sw ? 'Inatuma…' : 'Sending…') : (sw ? 'Saini na utume kwa CSO' : 'Sign and send to CSO')}
                    </button>
                    <button type="button" className="btn btn-ghost btn-sm" onClick={() => navigate('finance-monthly', signoffTarget({ month, work_type: 'PAYROLL', region_id: Number(regionId) }))}>
                      {sw ? 'Fungua ripoti kamili' : 'Open the full report'}
                    </button>
                  </div>
                </div>
              )}
            </Step>
            <Step n={3} title={sw ? 'CSO inalipa' : 'The CSO pays'} state={stepState(payrollSigned && (signoff?.paid_providers || 0) >= payrollProviders && payrollProviders > 0, payrollSigned)}>
              {payrollSigned
                ? <p className="small">{sw ? `CSO imelipa ${num(signoff?.paid_providers || 0)} kati ya ${num(payrollProviders)}.` : `Paid by the CSO: ${num(signoff?.paid_providers || 0)} of ${num(payrollProviders)}.`}</p>
                : <p className="muted small">{sw ? 'Baada ya kutuma, CSO inalipa na kupakia uthibitisho.' : 'Once sent, the CSO pays and uploads the proof.'}</p>}
            </Step>
          </> : <>
            <Step n={1} title={sw ? 'Idhinisha majedwali ya Huduma na viasi' : 'Approve the Services timesheets and amounts'} state={stepState(waiting === 0 && ((sm?.counts.ready || 0) + (sm?.counts.sent || 0)) > 0, (waiting || 0) > 0)}>
              {approveStep}
            </Step>
            <Step n={2} title={sw ? 'Tuma kwa Fedha Kuu FHI360' : 'Send to FHI360 Central Finance'} state={stepState(servicesSent, servicesSendable)}>
              {servicesSendable && sm ? (
                <div className="stack">
                  <p>{sw ? `Tayari kutumwa: ${num(sm.counts.ready)}, jumla ${money(sm.ready_total)}.` : `Ready to send: ${num(sm.counts.ready)}, total ${money(sm.ready_total)}.`}</p>
                  {(waiting || 0) > 0 && <Alert kind="warn">{sw ? `Bado ${num(waiting || 0)} hayajaidhinishwa: hayatatumwa sasa.` : `${num(waiting || 0)} still not approved: they are not sent now.`}</Alert>}
                  <Field label={sw ? 'Mkaguzi wa Fedha Kuu' : 'Central Finance approver'}>
                    <select value={reviewerId} onChange={(e) => setReviewerId(e.target.value)}>
                      <option value="">{sw ? 'Chagua mkaguzi' : 'Choose the approver'}</option>
                      {sm.central_reviewers.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
                    </select>
                  </Field>
                  {!sm.central_reviewers.length && <Alert kind="warn">{sw ? 'Hakuna mkaguzi wa Fedha Kuu anayeweza kuidhinisha Huduma hizi. Mwombe msimamizi.' : 'No Central Finance approver can approve these Services. Ask an administrator.'}</Alert>}
                  <label className="check-line">
                    <input type="checkbox" checked={sendConfirmed} onChange={(e) => setSendConfirmed(e.target.checked)} />
                    <span>{sw ? 'Nimekagua Huduma hizi na viasi vyake.' : 'I checked these Services and their amounts.'}</span>
                  </label>
                  <div>
                    <button type="button" className="btn btn-primary" disabled={!sendConfirmed || !reviewerId || busy !== ''} onClick={sendServices}>
                      {busy === 'send' ? (sw ? 'Inatuma…' : 'Sending…') : (sw ? `Tuma ${num(sm.counts.ready)} kwa Fedha Kuu` : `Send ${num(sm.counts.ready)} to Central Finance`)}
                    </button>
                  </div>
                </div>
              ) : (sm?.counts.sent || 0) > 0 ? (
                <p className="small">{sw ? `Zimetumwa kwa Fedha Kuu: ${num(sm?.counts.sent || 0)}.` : `Sent to Central Finance: ${num(sm?.counts.sent || 0)}.`}</p>
              ) : (
                <p className="muted small">{sw ? 'Idhinisha majedwali ya hatua 1 kwanza.' : 'Approve the timesheets in step 1 first.'}</p>
              )}
            </Step>
            <Step n={3} title={sw ? 'Fedha Kuu inaidhinisha na kulipa' : 'Central Finance approves and pays'} state={stepState(false, (sm?.counts.sent || 0) > 0)}>
              <p className="muted small">{(sm?.counts.sent || 0) > 0
                ? (sw ? 'Fedha Kuu inaidhinisha kila dai, inatoa PRF na kulipa.' : 'Central Finance approves each claim, raises the PRF and pays.')
                : (sw ? 'Baada ya kutuma, Fedha Kuu inaidhinisha, inatoa PRF na kulipa.' : 'Once sent, Central Finance approves, raises the PRF and pays.')}</p>
            </Step>
          </>}
        </ol>
      )}
      {openId !== null && <WorkLogDrawer logId={openId} onClose={() => setOpenId(null)} onChanged={reload} />}
    </div>
  );
}
