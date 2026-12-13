import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { FinanceDesk } from './FinanceDesk';
import * as apiModule from '../api';

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
jest.mock('../AuthContext', () => ({ useAuth: () => ({ lang: 'en' }) }));
jest.mock('../components/worklogs/WorkLogDrawer', () => ({ WorkLogDrawer: () => null }));
jest.mock('../nav', () => ({ navigate: jest.fn() }));

let mockData = {};
jest.mock('../hooks', () => ({
  useApi: (path) => {
    const key = path && Object.keys(mockData).find((prefix) => path.startsWith(prefix));
    return { data: key ? mockData[key] : null, error: null, loading: false, reload: jest.fn() };
  },
}));

const MONTH = '2026-11';
const row = (id, name, clean = true, amount = null) => ({ work_log_id: id, provider_name: name, cadre: 'CHW', facility: 'Kifanya', amount, flags: clean ? [] : ['Hours over the limit'], clean });
const listing = (rows) => ({ rows, counts: { total: rows.length, clean: rows.filter((r) => r.clean).length, flagged: rows.filter((r) => !r.clean).length } });

async function mount(initial) {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => root.render(<FinanceDesk initial={initial} />));
  return { container, close: () => { act(() => root.unmount()); container.remove(); } };
}
const button = (container, text) => [...container.querySelectorAll('button')].find((b) => b.textContent.startsWith(text));
const tick = async (container, text) => {
  const box = [...container.querySelectorAll('label.check-line')].find((l) => l.textContent.includes(text)).querySelector('input');
  await act(async () => box.click());
};

beforeEach(() => {
  mockData = { '/finance/regions': [{ id: 22, name: 'Njombe' }] };
});

test('Payroll: approve the clean timesheets together; flagged ones are opened one by one; signing waits', async () => {
  mockData['/finance/bulk-review'] = listing([row(1, 'Christina Mafie'), row(2, 'Janeth Mandepu'), row(3, 'Brian Palangyo', false)]);
  mockData['/finance/monthly-report/status'] = [];
  const post = jest.spyOn(apiModule.api, 'post').mockResolvedValue({ approved: [1, 2], skipped: [] });
  const { container, close } = await mount(`PAYROLL:${MONTH}:22`);
  try {
    expect(container.textContent).toContain('3 waiting: 2 clean (approve together), 1 flagged (one by one).');
    expect(container.textContent).toContain('Hours over the limit');
    expect(container.textContent).toContain('Approve every timesheet in step 1 first.');
    expect(button(container, 'Approve all 2 clean').disabled).toBe(true);
    await tick(container, 'I checked the 2 clean Payroll timesheets');
    await act(async () => button(container, 'Approve all 2 clean').click());
    expect(post).toHaveBeenCalledWith('/finance/bulk-approve', expect.objectContaining({
      work_type: 'PAYROLL', month: MONTH, region_id: 22, work_log_ids: [1, 2], funding_source_id: null, review_confirmed: true,
    }));
    expect(container.textContent).toContain('2 approved.');
  } finally { close(); post.mockRestore(); }
});

test('Payroll: when all are approved, one button signs the month and sends it to the CSO', async () => {
  mockData['/finance/bulk-review'] = listing([]);
  mockData['/finance/monthly-report/status'] = [{ month: MONTH, region_id: 22, region_name: 'Njombe', work_type: 'PAYROLL', state: 'NOT_SIGNED', providers: 3, approved_at: null, approved_by_name: null, can_approve: true, to_approve: 0 }];
  const get = jest.spyOn(apiModule.api, 'get').mockResolvedValue({ digest: 'abc123' });
  const post = jest.spyOn(apiModule.api, 'post').mockResolvedValue({});
  const { container, close } = await mount(`PAYROLL:${MONTH}:22`);
  try {
    expect(container.textContent).toContain('3 providers in Njombe');
    await tick(container, 'I checked this month');
    await act(async () => button(container, 'Sign and send to CSO').click());
    expect(get).toHaveBeenCalledWith(expect.stringContaining('/finance/monthly-report?month=2026-11&region_id=22&work_type=PAYROLL'));
    expect(post).toHaveBeenCalledWith('/finance/monthly-report/approve', { month: MONTH, region_id: 22, work_type: 'PAYROLL', review_confirmed: true, expected_digest: 'abc123' });
    expect(container.textContent).toContain('is signed and sent to the CSO');
  } finally { close(); get.mockRestore(); post.mockRestore(); }
});

test('Services: approve with the funding programme, then send the month to Central Finance', async () => {
  mockData['/finance/bulk-review'] = listing([row(5, 'Christina Mafie', true, '360000')]);
  mockData['/admin/funding-sources'] = [{ id: 3, name: 'EpiC', code: 'EPIC' }];
  mockData['/finance/services-month'] = { counts: { review: 0, ready: 2, hold: 0, sent: 0 }, ready_total: '720000', central_reviewers: [{ id: 16, name: 'George Massawe' }] };
  const post = jest.spyOn(apiModule.api, 'post').mockResolvedValue({ approved: [5], skipped: [], count: 2 });
  const { container, close } = await mount(`SERVICES:${MONTH}:22`);
  try {
    await tick(container, 'I checked the 1 clean Services timesheets');
    await act(async () => button(container, 'Approve all 1 clean').click());
    expect(post).toHaveBeenCalledWith('/finance/bulk-approve', expect.objectContaining({ work_type: 'SERVICES', work_log_ids: [5], funding_source_id: 3 }));
    expect(container.textContent).toContain('Ready to send: 2, total TZS 720,000');
    await tick(container, 'I checked these Services');
    await act(async () => button(container, 'Send 2 to Central Finance').click());
    expect(post).toHaveBeenLastCalledWith('/finance/services-month/send', { month: MONTH, region_id: 22, central_reviewer_id: 16, review_confirmed: true });
    expect(container.textContent).toContain('2 Services timesheets sent to Central Finance.');
  } finally { close(); post.mockRestore(); }
});
