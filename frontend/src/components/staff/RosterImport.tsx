import React, { useRef, useState } from 'react';
import { api, saveBlob } from '../../api';
import { useAuth } from '../../AuthContext';
import { useAction, useApi } from '../../hooks';
import { dateTime, humanize, num } from '../../format';
import { RosterAccount, RosterImport as RosterImportRow } from '../../types';
import { Alert, AsyncState, Field, Section } from '../ui';
import { RowErrors } from '../budgets/TrackerSync';

interface Template {
  columns: string[];
  required: string[];
}

/** The accounts workbook comes inside the import response (its passwords are never stored), so it is saved from there. */
export function saveAccountsFile(base64: string, filename: string): void {
  const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
  saveBlob({ blob: new Blob([bytes], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }), filename });
}

function CreatedAccounts({ result }: { result: RosterImportRow }) {
  const accounts: RosterAccount[] = result.accounts || [];
  if (!accounts.length) {
    return <Alert kind="info">No new sign-in accounts were needed: everyone in this file who was imported already has one.</Alert>;
  }
  return (
    <div className="stack">
      <Alert kind="warn">
        {num(accounts.length)} sign-in account{accounts.length === 1 ? '' : 's'} created. The temporary passwords are shown only now: download
        the list before you leave this page, and give each person their own username and password privately. They choose a new password the
        first time they sign in.
      </Alert>
      {result.accounts_file && (
        <div className="row">
          <button type="button" className="btn btn-primary btn-sm" onClick={() => saveAccountsFile(result.accounts_file as string, result.accounts_filename || 'hrh-accounts.xlsx')}>
            Download the accounts (Excel)
          </button>
        </div>
      )}
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th className="num">Line</th>
              <th>Name</th>
              <th>Username</th>
              <th>Temporary password</th>
              <th>Roles</th>
            </tr>
          </thead>
          <tbody>
            {accounts.map((a) => (
              <tr key={a.staff_id}>
                <td className="num">{a.line}</td>
                <td>
                  <span className="cell-main">{a.name}</span>
                  <span className="cell-sub">{a.phone}</span>
                </td>
                <td><code>{a.username}</code></td>
                <td><code>{a.temporary_password}</code></td>
                <td>{a.roles.join(', ')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** Registry tab remounts (and refetches) when the user switches back, so no refresh callback is needed. */
export function RosterImport() {
  const { hasRole } = useAuth();
  const canCreateAccounts = hasRole('SYSTEM_ADMIN', 'SUPER_ADMIN');
  const [createAccounts, setCreateAccounts] = useState(false);
  const template = useApi<Template>('/staff/import-template');
  const history = useApi<RosterImportRow[]>('/staff/imports');
  const fileRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [source, setSource] = useState('ROSTER_IMPORT');
  const [result, setResult] = useState<RosterImportRow | null>(null);
  const [open, setOpen] = useState<number | null>(null);
  const { busy, error, run } = useAction();
  const download = useAction();

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!file) return;
    const form = new FormData();
    form.append('file', file);
    form.append('enrollment_source', source);
    if (canCreateAccounts && createAccounts) form.append('create_accounts', 'true');
    setResult(null);
    const res = await run(() => api.upload<RosterImportRow>('/staff/import', form));
    if (res) {
      setResult(res);
      setFile(null);
      if (fileRef.current) fileRef.current.value = '';
      history.reload();
    }
  };

  return (
    <div className="stack-lg">
      <Section title="Import an approved roster">
        <AsyncState data={template.data} error={template.error} loading={template.loading}>
          {(t) => (
            <div className="stack">
              <p className="small">
                CSV columns (* required):{' '}
                {t.columns.map((c, i) => (
                  <React.Fragment key={c}>
                    {i > 0 && ', '}
                    <code>{c}</code>
                    {t.required.includes(c) ? '*' : ''}
                  </React.Fragment>
                ))}
              </p>
              <pre className="json small">{t.columns.join(',')}</pre>
              <p className="muted small">
                <code>cadre</code> is a code (e.g. CHW); place names must match exactly; <code>start_date</code> is YYYY-MM-DD. Existing phones update that person.
              </p>
              <div className="row">
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  disabled={download.busy}
                  onClick={() => download.run(async () => saveBlob(await api.blob('/staff/import-template.xlsx', 'GET', 'hrh-roster-template.xlsx')))}
                >
                  {download.busy ? 'Preparing…' : 'Download Excel template'}
                </button>
              </div>
              <p className="muted small">
                The template has these columns, dropdowns for cadre, region, section and organization, a How to fill sheet and the accepted
                place names for your regions. Upload the filled workbook as it is; there is no need to save it as CSV.
              </p>
              <Alert>{download.error}</Alert>
            </div>
          )}
        </AsyncState>
        <form className="stack" onSubmit={submit}>
          <div className="grid-2">
            <Field label="Roster file (Excel or CSV)">
              <input ref={fileRef} type="file" accept=".xlsx,.csv,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" onChange={(e) => setFile(e.target.files?.[0] || null)} required />
            </Field>
            <Field label="Enrollment source">
              <select value={source} onChange={(e) => setSource(e.target.value)}>
                <option value="ROSTER_IMPORT">Roster import</option>
                <option value="ENGAGEMENT_LIST">Engagement list</option>
              </select>
            </Field>
          </div>
          {canCreateAccounts && (
            <div>
              <label>
                <input type="checkbox" checked={createAccounts} onChange={(e) => setCreateAccounts(e.target.checked)} />
                {' '}Also create a sign-in account for every row whose create_account cell is blank
              </label>
              <p className="muted small">
                Pick people one by one in the file's create_account column: YES creates their account, NO leaves it for later. Each account gets
                the username in the file's username column, or one like amina.mwakyusa, and its own temporary password, shown once with an Excel
                download. The account_roles column makes a facility's in-charge an approver there. National ID and TIN may be left blank; bank_name
                and bank_account save the person's bank details.
              </p>
            </div>
          )}
          <Alert>{error}</Alert>
          <div className="row">
            <button className="btn btn-primary" disabled={busy || !file}>
              {busy ? 'Importing…' : 'Import roster'}
            </button>
          </div>
        </form>
        {result && (
          <div className="stack">
            <Alert kind={result.error_count ? (result.created_count || result.updated_count ? 'warn' : 'error') : 'success'}>
              {result.filename}: {num(result.total_rows)} rows — {num(result.created_count)} created, {num(result.updated_count)} updated (rotated),{' '}
              {num(result.error_count)} with errors
              {result.total_rows - result.created_count - result.updated_count - result.error_count > 0 &&
                `, ${num(result.total_rows - result.created_count - result.updated_count - result.error_count)} unchanged`}
              .
            </Alert>
            {(result.errors || []).length > 0 && <RowErrors errors={result.errors || []} />}
            {result.accounts && <CreatedAccounts result={result} />}
          </div>
        )}
      </Section>

      <Section title="Import history">
        <AsyncState data={history.data} error={history.error} loading={history.loading} empty="No roster imports yet.">
          {(rows) => (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>File</th>
                    <th className="num">Rows</th>
                    <th className="num">Created</th>
                    <th className="num">Updated</th>
                    <th className="num">Errors</th>
                    <th>Details</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => {
                    const errs = r.errors || [];
                    return (
                      <React.Fragment key={r.id}>
                        <tr>
                          <td>
                            <span className="cell-main">{r.filename}</span>
                            <span className="cell-sub">
                              {dateTime(r.created_at)} · {humanize(r.enrollment_source)}
                            </span>
                          </td>
                          <td className="num">{num(r.total_rows)}</td>
                          <td className="num">{num(r.created_count)}</td>
                          <td className="num">{num(r.updated_count)}</td>
                          <td className="num">{r.error_count ? <strong className="text-danger">{num(r.error_count)}</strong> : num(r.error_count)}</td>
                          <td>
                            {errs.length ? (
                              <button type="button" className="btn btn-ghost btn-sm" aria-expanded={open === r.id} onClick={() => setOpen(open === r.id ? null : r.id)}>
                                {open === r.id ? 'Hide errors' : `Show ${errs.length} error${errs.length === 1 ? '' : 's'}`}
                              </button>
                            ) : (
                              <span className="muted">—</span>
                            )}
                          </td>
                        </tr>
                        {open === r.id && (
                          <tr>
                            <td colSpan={6}>
                              <RowErrors errors={errs} />
                            </td>
                          </tr>
                        )}
                      </React.Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </AsyncState>
      </Section>
    </div>
  );
}
