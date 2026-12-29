import React from 'react';
import { createRoot } from 'react-dom/client';
import { act, Simulate } from 'react-dom/test-utils';
import { LeavePanel, leaveDayCount } from './LeavePanel';
import { api } from '../../api';

jest.mock('../../AuthContext', () => ({ useAuth: () => ({ t: key => key, lang: 'en' }) }));
jest.mock('../../api', () => ({ api: { post: jest.fn(), del: jest.fn() } }));
jest.mock('../../format', () => ({ ...jest.requireActual('../../format'), todayLocal: () => '2026-11-25' }));

const log = {
  id: 7, work_type: 'PAYROLL', can_edit: true, entries: [],
  period: { start_date: '2026-10-26', end_date: '2026-11-25', holidays: [] },
  totals: { days: 0, hours: 0, measures: {}, leave_days: { SICK: 0, MATERNITY: 0 } },
};

let host;
let root;
beforeEach(() => { host = document.createElement('div'); document.body.appendChild(host); root = createRoot(host); });
afterEach(() => { act(() => root.unmount()); host.remove(); jest.clearAllMocks(); });

test('counts working days only: Sundays and public holidays are not leave days', () => {
  expect(leaveDayCount('2026-11-02', '2026-11-09', new Set())).toBe(7); // Mon to the next Mon, less Sunday
  expect(leaveDayCount('2026-11-02', '2026-11-09', new Set(['2026-11-03']))).toBe(6);
  expect(leaveDayCount('2026-11-09', '2026-11-02', new Set())).toBe(0);
});

test('records maternity leave from one day to another, with the type and description, like Odoo', async () => {
  const saved = jest.fn();
  api.post.mockResolvedValue({ ...log, totals: { ...log.totals, leave_days: { SICK: 0, MATERNITY: 7 } } });
  act(() => root.render(<LeavePanel log={log} onSaved={saved} />));
  expect(host.textContent).toContain('Were you on sick, maternity or paternity leave?');
  act(() => Simulate.click([...host.querySelectorAll('button')].find(b => b.textContent === 'Record leave')));
  const [type] = host.querySelectorAll('select');
  expect([...type.options].map(o => o.textContent)).toEqual(['Sick leave', 'Maternity leave', 'Paternity leave']);
  act(() => Simulate.change(type, { target: { value: 'MATERNITY' } }));
  const [from, to] = host.querySelectorAll('input[type="date"]');
  act(() => Simulate.change(from, { target: { value: '2026-11-02' } }));
  act(() => Simulate.change(to, { target: { value: '2026-11-09' } }));
  act(() => Simulate.change(host.querySelector('textarea'), { target: { value: 'Delivered at the hospital' } }));
  expect(host.textContent).toContain('Duration: 7 working days');
  await act(async () => Simulate.submit(host.querySelector('form')));
  expect(api.post).toHaveBeenCalledWith('/worklogs/7/leave',
    { leave_type: 'MATERNITY', start_date: '2026-11-02', end_date: '2026-11-09', note: 'Delivered at the hospital' });
  expect(saved).toHaveBeenCalled();
});

test('is not offered on Services', () => {
  act(() => root.render(<LeavePanel log={{ ...log, work_type: 'SERVICES' }} onSaved={() => {}} />));
  expect(host.textContent).toBe('');
});
