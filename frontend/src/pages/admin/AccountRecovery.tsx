import React, { useState } from 'react';
import { api, qs } from '../../api';
import { dateTime } from '../../format';
import { useApi } from '../../hooks';
import { AdminUser } from '../../types';
import { Alert, AsyncState, Field, Modal } from '../../components/ui';
import { confirmAction } from '../../components/ConfirmDialog';

export const RESET_CONFIRMATION = 'RESET NON-SUPER-ADMIN PASSWORDS';
interface IssuedPassword { username: string; full_name: string; phone: string | null; temporary_password: string }

/** The one copy of the new passwords: a CSV file saved on this computer. */
function saveIssued(rows: IssuedPassword[]) {
  const cell = (value: string | null) => `"${String(value ?? '').replace(/"/g, '""')}"`;
  const text = ['Username,Full name,Phone,Temporary password', ...rows.map(r => [r.username, r.full_name, r.phone, r.temporary_password].map(cell).join(','))].join('\r\n');
  const url = URL.createObjectURL(new Blob([text], { type: 'text/csv' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = `temporary-passwords-${new Date().toISOString().slice(0, 10)}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
interface LoginFailure {
  id: number; created_at: string; username: string; reason: string; message: string;
  user_id: number | null; full_name?: string; is_active?: boolean; is_locked?: boolean; failed_signins?: number; blocked?: boolean;
}

/** 12 characters without look-alikes (no 0/O, 1/l/I), easy to read out over the phone. */
function temporaryPassword() {
  const alphabet = 'abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789';
  const bytes = new Uint32Array(12);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, b => alphabet[b % alphabet.length]).join('');
}

export function AccountRecovery({ users, onReset, onOpen }: { users: AdminUser[] | null; onReset: () => void; onOpen?: (userId: number) => void }) {
  const [acting, setActing] = useState<number | null>(null);
  const [rowError, setRowError] = useState('');
  const [issued, setIssued] = useState<{ username: string; password: string } | null>(null);
  const [open, setOpen] = useState(false);
  const [confirmation, setConfirmation] = useState('');
  const [reason, setReason] = useState('');
  const [username, setUsername] = useState('');
  const [filter, setFilter] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const failures = useApi<LoginFailure[]>(`/admin/login-failures${qs({ username: filter })}`);
  const targets = (users || []).filter(user => !user.roles.includes('SUPER_ADMIN'));
  const protectedCount = (users || []).length - targets.length;
  const close = () => {
    if (busy) return;
    setOpen(false); setConfirmation(''); setReason(''); setError('');
  };
  const act = async (row: LoginFailure, what: 'unlock' | 'reset') => {
    if (row.user_id === null) return;
    const password = what === 'reset' ? temporaryPassword() : '';
    if (what === 'reset' && !(await confirmAction({
      title: `Give ${row.username} a new temporary password?`,
      message: 'Their current password stops working immediately. The new one is shown once, here.',
      confirmLabel: 'Reset password', danger: true,
    }))) return;
    setActing(row.id); setRowError(''); setIssued(null); setNotice('');
    try {
      if (what === 'unlock') {
        await api.post(`/admin/users/${row.user_id}/unlock`);
        setNotice(`${row.username} can sign in again from any device.`);
      } else {
        await api.post(`/admin/users/${row.user_id}/reset-password`, { new_password: password });
        setIssued({ username: row.username, password });
      }
      failures.reload(); onReset();
    } catch (err) {
      setRowError(err instanceof Error ? err.message : 'That did not work. Refresh and try again.');
    } finally { setActing(null); }
  };
  const reset = async (event: React.FormEvent) => {
    event.preventDefault();
    if (confirmation !== RESET_CONFIRMATION || !users || busy) return;
    setBusy(true); setError(''); setNotice('');
    try {
      const result = await api.post<{ reset_count: number; super_admins_unchanged: number; passwords: IssuedPassword[] }>('/admin/user-password-reset', {
        confirmation, expected_count: targets.length, reason,
      });
      saveIssued(result.passwords);
      setConfirmation(''); setReason(''); setOpen(false);
      setNotice(`${result.reset_count} accounts reset, each with its own temporary password (downloaded as a file, shown only once). `
        + `${result.super_admins_unchanged} Super Admin account(s) unchanged. Give each person only their own password; they choose a new one at sign-in. Delete the file afterwards.`);
      onReset(); failures.reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Reset failed. Refresh Users before retrying.');
    } finally { setBusy(false); }
  };
  return <div className="stack card">
    <div className="section-head">
      <div><h3>Account recovery</h3></div>
      <button className="btn btn-secondary" disabled={!users || !targets.length} onClick={() => { setNotice(''); setOpen(true); }}>
        Reset all non-Super-Admin passwords
      </button>
    </div>
    <Alert kind="success">{notice}</Alert>
    <h4>Failed sign-ins</h4>
    <form className="row" onSubmit={event => { event.preventDefault(); setFilter(username.trim()); failures.reload(); }}>
      <Field label="Username"><input value={username} onChange={event => setUsername(event.target.value)} placeholder="All usernames" /></Field>
      <button className="btn btn-secondary" type="submit">Find failures</button>
      <button className="btn btn-secondary" type="button" onClick={() => failures.reload()}>Refresh failures</button>
    </form>
    <Alert>{rowError}</Alert>
    {issued && <Alert kind="success">
      Temporary password for <strong>{issued.username}</strong>: <code>{issued.password}</code>. It is shown only now: give it to them
      privately. They choose their own at sign-in, and every device may try again.
    </Alert>}
    <AsyncState data={failures.data} error={failures.error} loading={failures.loading} empty="No failed sign-ins found.">
      {rows => {
        const first = new Set<number>();  // the actions go on each account's newest row only
        const seen = new Set<string>();
        rows.forEach(row => { if (!seen.has(row.username)) { seen.add(row.username); first.add(row.id); } });
        return <div className="table-wrap"><table className="table">
          <thead><tr><th>Time</th><th>Username</th><th>Failure and next action</th><th>Actions</th></tr></thead>
          <tbody>{rows.map(row => <tr key={row.id}>
            <td>{dateTime(row.created_at)}</td>
            <td>{row.username}{row.full_name && <div className="muted small">{row.full_name}</div>}</td>
            <td>{row.message}{first.has(row.id) && row.blocked && <div className="small"><strong>
              {row.is_locked ? 'Locked now.' : `Blocked now on the device that failed (${row.failed_signins} wrong).`}</strong></div>}</td>
            <td>{first.has(row.id) && (row.user_id === null
              ? <span className="muted small">No account has this username</span>
              : <div className="row">
                {row.blocked && <button type="button" className="btn btn-primary btn-sm" disabled={acting !== null}
                  onClick={() => act(row, 'unlock')}>{row.is_locked ? 'Unlock' : 'Clear failed sign-ins'}</button>}
                <button type="button" className="btn btn-secondary btn-sm" disabled={acting !== null}
                  onClick={() => act(row, 'reset')}>Reset password</button>
                {onOpen && <button type="button" className="btn btn-secondary btn-sm" onClick={() => onOpen(row.user_id as number)}>
                  Open account</button>}
              </div>)}</td>
          </tr>)}</tbody>
        </table></div>;
      }}
    </AsyncState>
    {open && <Modal title="Reset non-Super-Admin passwords" onClose={close}>
      <form className="stack" onSubmit={reset}>
        <Alert>{error}</Alert>
        <p>This will reset <strong>{targets.length} accounts</strong> in <strong>{window.location.hostname}</strong>, including filtered-out ones. All {protectedCount} Super Admin account(s) will remain unchanged.</p>
        <p>Sessions end; users must choose a new password at sign-in.</p>
        <Alert kind="warn">Each account gets its own random temporary password. The list downloads once as a file: give each person only their own, privately, then delete the file.</Alert>
        <Field label="Reason for reset"><textarea required minLength={10} maxLength={500} value={reason} onChange={event => setReason(event.target.value)} disabled={busy} /></Field>
        <Field label={`Type ${RESET_CONFIRMATION}`}><input required value={confirmation} onChange={event => setConfirmation(event.target.value)} disabled={busy} autoComplete="off" /></Field>
        <div className="row">
          <button type="button" className="btn btn-secondary" disabled={busy} onClick={close}>Cancel</button>
          <button type="submit" className="btn btn-primary" disabled={busy || confirmation !== RESET_CONFIRMATION}>{busy ? 'Resetting passwords…' : 'Confirm password reset'}</button>
        </div>
      </form>
    </Modal>}
  </div>;
}
