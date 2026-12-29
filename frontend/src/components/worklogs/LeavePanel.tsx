import React, { useState } from 'react';
import { api } from '../../api';
import { useAuth } from '../../AuthContext';
import { dateOnly, todayLocal } from '../../format';
import { useAction } from '../../hooks';
import { WorkLogDetail } from '../../types';
import { Alert, Field } from '../ui';
import { Icon } from '../Icon';

/** Sick, maternity and paternity leave, recorded as in Odoo: a type, the first and last day, and a short description. */
export const LEAVE_TYPES: Record<string, { en: string; sw: string; short: string }> = {
  SICK: { en: 'Sick leave', sw: 'Likizo ya ugonjwa', short: 'SL' },
  MATERNITY: { en: 'Maternity leave', sw: 'Likizo ya uzazi', short: 'ML' },
  PATERNITY: { en: 'Paternity leave', sw: 'Likizo ya baba', short: 'PL' },
};

export const leaveName = (type: string | null | undefined, sw: boolean) =>
  type && LEAVE_TYPES[type] ? LEAVE_TYPES[type][sw ? 'sw' : 'en'] : '';

/** The working days from one date to another: Monday to Saturday, not public holidays. */
export function leaveDayCount(start: string, end: string, holidays: Set<string>): number {
  if (!start || !end || end < start) return 0;
  let count = 0;
  for (let d = new Date(`${start}T00:00:00Z`); d <= new Date(`${end}T00:00:00Z`); d.setUTCDate(d.getUTCDate() + 1)) {
    const iso = d.toISOString().slice(0, 10);
    if (d.getUTCDay() !== 0 && !holidays.has(iso)) count += 1;
  }
  return count;
}

export function LeavePanel({ log, onSaved }: { log: WorkLogDetail; onSaved: (log: WorkLogDetail) => void }) {
  const { lang } = useAuth();
  const sw = lang === 'sw';
  const [open, setOpen] = useState(false);
  const today = todayLocal();
  const last = log.period.end_date < today ? log.period.end_date : today;
  const [type, setType] = useState('SICK');
  const [start, setStart] = useState(last);
  const [end, setEnd] = useState(last);
  const [note, setNote] = useState('');
  const save = useAction();
  if (log.work_type !== 'PAYROLL' || !log.can_edit || log.period.start_date > today) return null;
  const holidays = new Set((log.period.holidays || []).map((day) => day.date));
  const days = leaveDayCount(start, end, holidays);
  const counts = log.totals.leave_days || {};
  const taken = Object.entries(counts).filter(([, n]) => n > 0);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    const result = await save.run(() => api.post<WorkLogDetail>(`/worklogs/${log.id}/leave`,
      { leave_type: type, start_date: start, end_date: end, note: note.trim() || null }));
    if (result) {
      onSaved(result);
      setOpen(false);
      setNote('');
    }
  };

  return (
    <section className="card stack leave-panel" aria-labelledby="leave-title">
      <div className="row-between">
        <h3 id="leave-title"><Icon name="calendar" size={18} /> {sw ? 'Likizo' : 'Leave'}</h3>
        {!open && <button type="button" className="btn btn-secondary btn-sm" onClick={() => setOpen(true)}>
          {sw ? 'Rekodi likizo' : 'Record leave'}
        </button>}
      </div>
      <p className="muted small">{taken.length
        ? taken.map(([key, n]) => `${leaveName(key, sw)}: ${n} ${sw ? 'siku' : n === 1 ? 'day' : 'days'}`).join(' · ')
        : sw ? 'Ulikuwa kwenye likizo ya ugonjwa, ya uzazi au ya baba? Rekodi siku hizo hapa badala ya masaa.'
          : 'Were you on sick, maternity or paternity leave? Record those days here instead of hours.'}</p>
      {open && (
        <form className="stack" onSubmit={submit} aria-label={sw ? 'Rekodi likizo' : 'Record leave'}>
          <Field label={sw ? 'Aina ya likizo' : 'Leave type'}>
            <select value={type} onChange={(e) => setType(e.target.value)}>
              {Object.entries(LEAVE_TYPES).map(([key, value]) => <option key={key} value={key}>{value[sw ? 'sw' : 'en']}</option>)}
            </select>
          </Field>
          <div className="form-grid">
            <Field label={sw ? 'Kuanzia' : 'From'}>
              <input type="date" required min={log.period.start_date} max={last} value={start}
                onChange={(e) => { setStart(e.target.value); if (e.target.value > end) setEnd(e.target.value); }} />
            </Field>
            <Field label={sw ? 'Hadi' : 'To'}>
              <input type="date" required min={start || log.period.start_date} max={last} value={end} onChange={(e) => setEnd(e.target.value)} />
            </Field>
          </div>
          <p className="small"><strong>{sw ? 'Muda' : 'Duration'}:</strong> {days} {sw ? 'siku za kazi' : days === 1 ? 'working day' : 'working days'}
            <span className="muted"> {sw ? '(Jumapili na sikukuu hazihesabiwi)' : '(Sundays and public holidays are not counted)'}</span></p>
          <Field label={sw ? 'Maelezo (si lazima)' : 'Description (optional)'}>
            <textarea rows={2} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)}
              placeholder={sw ? 'Mf. nimelazwa hospitali' : 'e.g. admitted to hospital'} />
          </Field>
          {save.error && <Alert>{save.error}</Alert>}
          <div className="row">
            <button type="submit" className="btn btn-primary" disabled={save.busy || days === 0}>
              {save.busy ? '…' : sw ? `Hifadhi siku ${days} za likizo` : `Save ${days} leave ${days === 1 ? 'day' : 'days'}`}
            </button>
            <button type="button" className="btn btn-secondary" onClick={() => setOpen(false)}>{sw ? 'Ghairi' : 'Cancel'}</button>
          </div>
          <p className="muted small">{sw ? `Tarehe ${dateOnly(log.period.start_date)} hadi ${dateOnly(last)}. Inahitaji mtandao.`
            : `Dates from ${dateOnly(log.period.start_date)} to ${dateOnly(last)}. Needs internet.`}</p>
        </form>
      )}
    </section>
  );
}

/** A leave day opened from the calendar: what it is, and a way to remove it (to record work instead). */
export function LeaveDay({ log, date, onSaved, onClose }: { log: WorkLogDetail; date: string; onSaved: (log: WorkLogDetail) => void; onClose: () => void }) {
  const { lang } = useAuth();
  const sw = lang === 'sw';
  const entry = log.entries.find((row) => row.entry_date === date);
  const remove = useAction();
  if (!entry?.leave_type) return null;
  const drop = async () => {
    const result = await remove.run(() => api.del<WorkLogDetail>(`/worklogs/${log.id}/entries/${date}`));
    if (result) onSaved(result);
  };
  return (
    <section className="card stack day-form" id="day-form" aria-label={`${leaveName(entry.leave_type, sw)} ${dateOnly(date)}`}>
      <div className="row-between">
        <h3>{dateOnly(date)}</h3>
        <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>{sw ? 'Funga' : 'Close'}</button>
      </div>
      <p><span className="chip chip-leave">{leaveName(entry.leave_type, sw)}</span></p>
      {entry.evidence_text && <p className="small">{entry.evidence_text}</p>}
      <p className="muted small">{sw ? 'Siku ya likizo haina masaa ya kazi.' : 'A leave day has no hours worked.'}</p>
      {remove.error && <Alert>{remove.error}</Alert>}
      {log.can_edit && <button type="button" className="btn btn-secondary" disabled={remove.busy} onClick={drop}>
        {sw ? 'Ondoa siku hii ya likizo' : 'Remove this leave day'}
      </button>}
    </section>
  );
}
