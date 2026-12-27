import React, { useState } from 'react';
import { api } from '../api';
import { useAuth } from '../AuthContext';
import { Alert, AsyncState, Empty, Field, KpiStrip } from '../components/ui';
import { confirmAction } from '../components/ConfirmDialog';
import { dateTime, num } from '../format';
import { useAction, useApi } from '../hooks';
import './polish-review.css';

type Permission = {
  id: number; staff_id: number; cadre: string; region: string; reason: string;
  granted_by_name: string | null; granted_at: string; revoked_at: string | null; revoked_by_name: string | null;
  status: 'ACTIVE' | 'REVOKED';
};
type InCharge = {
  staff_id: number; name: string; cadre: string; region: string; facility: string | null;
  permission: Permission | null; history: Permission[];
};

/** Technical Officers let a CTC In-Charge who also provides services record their own timesheets. Their timesheet then
 *  skips the CTC step (nobody verifies their own work) and comes straight to Technical review. */
export function CtcOwnWork() {
  const { hasRole, lang } = useAuth();
  const sw = lang === 'sw';
  const t = (en: string, swText: string) => (sw ? swText : en);
  const data = useApi<InCharge[]>('/ctc-own-work');
  const [reasons, setReasons] = useState<Record<number, string>>({});
  const grantAction = useAction();
  const revokeAction = useAction();

  if (!hasRole('TECHNICAL_OFFICER', 'SUPER_ADMIN')) {
    return <p className="notice">{t('This page is limited to Technical Officers.', 'Ukurasa huu ni kwa Maafisa wa Kitaalamu tu.')}</p>;
  }

  const grant = async (person: InCharge) => {
    const reason = (reasons[person.staff_id] || '').trim();
    if (reason.length < 5) return;
    const done = await grantAction.run(async () => {
      await api.post<Permission>('/ctc-own-work', { staff_id: person.staff_id, reason });
      return true;
    });
    if (done) {
      setReasons((current) => ({ ...current, [person.staff_id]: '' }));
      await data.reload();
    }
  };
  const revoke = async (person: InCharge, permission: Permission) => {
    if (!(await confirmAction({
      title: t('Revoke permission?', 'Futa ruhusa?'),
      message: t(`${person.name} will no longer be able to start or submit their own timesheets. Timesheets already with Technical review stay there.`,
        `${person.name} hataweza tena kuanzisha au kuwasilisha majedwali yake mwenyewe. Majedwali yaliyo tayari kwenye mapitio ya kitaalamu yanabaki.`),
      confirmLabel: t('Revoke permission', 'Futa ruhusa'),
      danger: true,
    }))) return;
    const done = await revokeAction.run(async () => {
      await api.del<Permission>(`/ctc-own-work/${permission.id}`);
      return true;
    });
    if (done) await data.reload();
  };

  const people = data.data || [];
  const allowed = people.filter((person) => person.permission).length;
  return (
    <div className="stack-lg">
      <header className="page-header">
        <div>
          <h1>{t('CTC In-Charge own work', 'Kazi ya Mkuu wa CTC mwenyewe')}</h1>
          <p className="muted small">{t(
            'A CTC In-Charge who also provides services cannot verify their own timesheet. Allow them here, for their cadre: their timesheets then skip the CTC step and come straight to your Technical review, then RM and Regional Finance as usual.',
            'Mkuu wa CTC anayetoa huduma pia hawezi kuhakiki jedwali lake mwenyewe. Mruhusu hapa, kwa kada yake: majedwali yake yataruka hatua ya CTC na kuja moja kwa moja kwenye mapitio yako ya kitaalamu, kisha RM na Fedha ya Mkoa kama kawaida.')}</p>
        </div>
        <button type="button" className="btn btn-secondary" onClick={() => data.reload()} disabled={data.loading}>
          {data.loading ? t('Refreshing…', 'Inapakia upya…') : t('Refresh', 'Pakia upya')}
        </button>
      </header>

      <KpiStrip label={t('CTC In-Charge permissions', 'Ruhusa za Wakuu wa CTC')} items={[
        { label: t('CTC In-Charges in my area', 'Wakuu wa CTC eneo langu'), value: data.data ? num(people.length) : '—', icon: 'users', tone: 'neutral' },
        { label: t('Allowed to record own work', 'Wameruhusiwa kurekodi kazi yao'), value: data.data ? num(allowed) : '—', icon: 'shield', tone: allowed ? 'info' : 'neutral' },
      ]} />

      {grantAction.error && <Alert>{grantAction.error}</Alert>}
      {revokeAction.error && <Alert>{revokeAction.error}</Alert>}

      <AsyncState data={data.data} error={data.error} loading={data.loading}>
        {(rows) => rows.length === 0 ? (
          <Empty>{t('No CTC In-Charge in your technical area has a staff record. A CTC In-Charge appears here once they are registered as a provider in a cadre you review.',
            'Hakuna Mkuu wa CTC katika eneo lako la kitaalamu mwenye kumbukumbu ya mtumishi. Ataonekana hapa akisajiliwa kama mtoa huduma katika kada unayoipitia.')}</Empty>
        ) : (
          <div className="card">
            <table className="table">
              <thead>
                <tr>
                  <th>{t('CTC In-Charge', 'Mkuu wa CTC')}</th>
                  <th>{t('Cadre', 'Kada')}</th>
                  <th>{t('Region', 'Mkoa')}</th>
                  <th>{t('Facility', 'Kituo')}</th>
                  <th>{t('Permission', 'Ruhusa')}</th>
                  <th>{t('Action', 'Hatua')}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((person) => (
                  <tr key={person.staff_id}>
                    <td>{person.name}</td>
                    <td>{person.cadre}</td>
                    <td>{person.region}</td>
                    <td>{person.facility || '—'}</td>
                    <td>
                      {person.permission ? (
                        <span className="small">
                          <span className="badge badge-success">{t('Allowed', 'Ameruhusiwa')}</span>{' '}
                          {person.permission.granted_by_name} · {dateTime(person.permission.granted_at)}
                          <br /><span className="muted">“{person.permission.reason}”</span>
                        </span>
                      ) : (
                        <span className="badge">{t('Not allowed', 'Hajaruhusiwa')}</span>
                      )}
                    </td>
                    <td>
                      {person.permission ? (
                        <button type="button" className="btn btn-danger btn-sm" disabled={revokeAction.busy}
                          onClick={() => revoke(person, person.permission as Permission)}>
                          {t('Revoke', 'Futa')}
                        </button>
                      ) : (
                        <div className="row">
                          <Field label={t('Reason', 'Sababu')}>
                            <input value={reasons[person.staff_id] || ''} maxLength={1000}
                              placeholder={t('e.g. also provides CTC services', 'mf. pia anatoa huduma za CTC')}
                              onChange={(event) => setReasons((current) => ({ ...current, [person.staff_id]: event.target.value }))} />
                          </Field>
                          <button type="button" className="btn btn-primary btn-sm"
                            disabled={grantAction.busy || (reasons[person.staff_id] || '').trim().length < 5}
                            onClick={() => grant(person)}>
                            {t('Allow', 'Ruhusu')}
                          </button>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </AsyncState>
    </div>
  );
}
