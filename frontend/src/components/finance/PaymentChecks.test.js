import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { PaymentChecksSection, ProviderCheck } from './PaymentChecks';

const chw = {
  staff_id: 1, provider_name: 'Asha Juma', cadre_code: 'CHW', cadre_name: 'Community Health Worker', facility_name: 'Kidamali',
  community_area_name: null, days: 2, hours: '12', days_signed: 2, leave_days: { SICK: 1 }, salary_scale: 'CHW',
  attendance: [
    { date: '2026-11-03', start: '08:00', end: '14:00', hours: '6' },
    { date: '2026-11-04', start: null, end: null, hours: '0', leave: 'SICK' },
  ],
  bank_name: 'CRDB Bank', bank_account_number: '0152278944001', bank_branch: 'Iringa',
  mobile_number: '+255754000111', mobile_is_wallet: true, bank_missing: false,
};
const noBank = { ...chw, staff_id: 2, provider_name: 'Neema Mussa', bank_name: null, bank_account_number: null, bank_branch: null,
  mobile_number: '+255700000002', mobile_is_wallet: false, bank_missing: true };

let mockData = null;
jest.mock('../../hooks', () => ({
  ...jest.requireActual('../../hooks'),
  useApi: (path) => ({ data: path ? mockData : null, error: null, loading: false, reload: jest.fn() }),
}));

let container;
let root;
beforeEach(() => {
  global.IS_REACT_ACT_ENVIRONMENT = true;
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
});
afterEach(() => {
  act(() => root.unmount());
  container.remove();
});

test('a provider check shows the full bank account, the mobile number and each day of the timesheet', () => {
  act(() => root.render(<ProviderCheck check={chw} workType="PAYROLL" sw={false} />));
  const text = container.textContent;
  expect(text).toContain('0152278944001');
  expect(text).toContain('CRDB Bank, Iringa');
  expect(text).toContain('the CSO pays here');
  expect(text).toContain('Mobile wallet number');
  expect(text).toContain('+255754000111');
  expect(text).toContain('2026-11-03');
  expect(text).toContain('Sick leave');
  expect(container.querySelectorAll('tbody tr')).toHaveLength(2);
});

test('the section warns about providers the CSO cannot pay for lack of a bank account', () => {
  mockData = { month: '2026-11', region_id: 7, work_type: 'PAYROLL', providers: [chw, noBank], bank_missing: 1 };
  act(() => root.render(<PaymentChecksSection month="2026-11" regionId="7" workType="PAYROLL" sw={false} />));
  expect(container.textContent).toContain('1 provider has no bank account saved');
  expect(container.querySelectorAll('details')).toHaveLength(2);
  expect(container.textContent).toContain('No bank');
});
