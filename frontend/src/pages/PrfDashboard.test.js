import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { PrfDashboard } from './PrfDashboard';
import * as apiModule from '../api';

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
let mockRoles = ['FHI360_FINANCE'];
jest.mock('../AuthContext', () => ({ useAuth: () => ({ lang: 'en', hasRole: (...roles) => roles.some((r) => mockRoles.includes(r)) }) }));
jest.mock('../components/claims/PrfProofDialog', () => ({
  PrfProofDialog: ({ prf, onDone }) => <button type="button" onClick={() => onDone(2)}>{`Confirm proof for ${prf.prf_number}`}</button>,
}));

let mockData = {};
const mockReload = jest.fn();
jest.mock('../hooks', () => ({
  useApi: (path) => {
    const key = path && Object.keys(mockData).find((prefix) => path.startsWith(prefix));
    return { data: key ? mockData[key] : null, error: null, loading: false, reload: mockReload };
  },
}));

const prf = (id, number, status, extra = {}) => ({
  id, prf_number: number, prf_date: '2026-11-28', month: '2026-11', regions: ['Njombe'], claim_count: 2, prf_claim_count: 2,
  paid_count: status === 'PAID' ? 2 : 0, requested: { TZS: '720000.00' }, paid: { TZS: status === 'PAID' ? '720000.00' : '0.00' },
  status, days_to_pay: status === 'PAID' ? 3 : null, note: null, recorded_by: 'George Massawe', recorded_at: '2026-11-28T09:00:00Z',
  proof: status === 'PAID' ? { proof_id: 9, file_name: 'nmb.pdf', payment_reference: 'NMB-TRF-77821', payment_date: '2026-12-01', uploaded_by: 'George Massawe', uploaded_at: '2026-12-01T10:00:00Z' } : null,
  ...extra,
});
const overview = (prfs) => ({
  regions: [{ id: 22, name: 'Njombe' }],
  kpis: { prfs: prfs.length, requested: { TZS: '1440000.00' }, paid: { TZS: '720000.00' }, awaiting_proof: prfs.filter((p) => p.status !== 'PAID').length,
    outstanding: { TZS: '720000.00' }, fully_paid: prfs.filter((p) => p.status === 'PAID').length, average_days_to_pay: 3 },
  by_month: [{ month: '2026-11', prfs: prfs.length, requested: { TZS: '1440000.00' }, paid: { TZS: '720000.00' } }],
  by_region: [{ region: 'Njombe', prfs: prfs.length, requested: { TZS: '1440000.00' }, paid: { TZS: '720000.00' } }],
  prfs,
});

async function mount(props = {}) {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => root.render(<PrfDashboard {...props} />));
  return { container, close: () => { act(() => root.unmount()); container.remove(); } };
}
const button = (container, text) => [...container.querySelectorAll('button')].find((b) => b.textContent.startsWith(text));

beforeEach(() => {
  mockRoles = ['FHI360_FINANCE'];
  mockData = { '/finance/prf-dashboard': overview([prf(1, 'PRF/2026/014', 'PAID'), prf(2, 'PRF/2026/015', 'AWAITING_PROOF')]) };
  mockReload.mockReset();
});

test('the dashboard shows the totals, the bars and every PRF with its payment and proof', async () => {
  const { container, close } = await mount();
  try {
    expect(container.textContent).toContain('PRF dashboard');
    expect(container.textContent).toContain('PRFs recorded');
    expect(container.textContent).toContain('By work month');
    expect(container.textContent).toContain('By region');
    expect(container.textContent).toContain('PRF/2026/014');
    expect(container.textContent).toContain('NMB-TRF-77821');
    expect(container.textContent).toContain('3 days to pay');
    expect(container.textContent).toContain('Awaiting proof');
    expect(container.textContent).toContain('Not uploaded yet');
  } finally { close(); }
});

test('clicking Awaiting proof shows only the PRFs still to pay', async () => {
  const { container, close } = await mount();
  try {
    const tile = [...container.querySelectorAll('button')].find((b) => b.textContent.includes('Awaiting proof') && b.textContent.includes('still to pay'));
    await act(async () => tile.click());
    expect(container.textContent).toContain('PRF/2026/015');
    expect(container.textContent).not.toContain('PRF/2026/014');
  } finally { close(); }
});

test('Central Finance: the Proof of payment tab lists unpaid PRFs, uploads proof and downloads the list', async () => {
  const blob = jest.spyOn(apiModule.api, 'blob').mockResolvedValue({ blob: new Blob(['x']), filename: 'list.xlsx' });
  const save = jest.spyOn(apiModule, 'saveBlob').mockImplementation(() => {});
  const { container, close } = await mount({ mode: 'proof' });
  try {
    expect(container.textContent).toContain('Proof of payment');
    expect(container.textContent).toContain('PRF/2026/015');
    expect(container.textContent).not.toContain('PRF/2026/014');
    expect(container.textContent).not.toContain('By work month');
    await act(async () => button(container, 'List (Excel)').click());
    expect(blob).toHaveBeenCalledWith('/finance/prf-dashboard/2/list?format=xlsx', 'GET', 'prf-PRF/2026/015-payment-list.xlsx');
    await act(async () => button(container, 'Upload proof').click());
    await act(async () => button(container, 'Confirm proof for PRF/2026/015').click());
    expect(container.textContent).toContain('Proof saved. 2 claim(s) on PRF PRF/2026/015 are recorded as paid.');
    expect(mockReload).toHaveBeenCalled();
  } finally { close(); blob.mockRestore(); save.mockRestore(); }
});

test('Regional Finance and Oversight read the dashboard but cannot upload proof or download the list', async () => {
  mockRoles = ['REGIONAL_FINANCE'];
  const { container, close } = await mount();
  try {
    expect(container.textContent).toContain('PRF/2026/015');
    expect(button(container, 'Upload proof')).toBeUndefined();
    expect(button(container, 'List (')).toBeUndefined();
    expect(button(container, 'View proof')).toBeDefined();
    expect(button(container, 'People')).toBeDefined();
  } finally { close(); }
});
