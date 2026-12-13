import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { ServicesReportPanel } from './ServicesReportPanel';
import * as apiModule from '../../api';

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
jest.mock('../../AuthContext', () => ({ useAuth: () => ({ lang: 'en' }) }));
const mockReload = jest.fn();
let mockWaiting = [];
const NOTHING_READY = { claim_ids: [], claim_count: 0, people: 0, amounts: {}, awaiting_review: { claims: 0, amount: '0' } };
let mockReady = NOTHING_READY;
jest.mock('../../hooks', () => ({
  // The downloads still waiting for a PRF number and the approved Services ready for one; every other list is empty.
  useApi: (path) => ({
    data: path && path.includes('/downloads') ? mockWaiting : path && path.includes('ready-for-prf') ? mockReady : [],
    error: null, loading: false, reload: mockReload,
  }),
  useAction: () => ({ busy: false, error: null, setError: jest.fn(), run: async (fn) => fn() }),
}));

const waitingRow = (extra = {}) => ({ id: 41, awaiting_review: 0, format: 'csv', row_count: 3, claim_count: 2, amounts: { TZS: '750' },
  downloaded_at: '2026-11-08T08:00:00Z', prf: null, blocked: null, ...extra });

async function mount() {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => root.render(<ServicesReportPanel />));
  return { container, close: () => { act(() => root.unmount()); container.remove(); } };
}

async function typePrf(container, value) {
  // The form beside a downloaded file, in the downloads table (the month's PRF box above has its own fields).
  const input = container.querySelector('tr form input[placeholder="PRF/2026/001"]');
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, value);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await act(async () => container.querySelector('tr form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
}

test('after a download, Central Finance records the PRF for exactly that file', async () => {
  mockWaiting = [waitingRow()];
  const headers = new Map([['x-download-id', '41']]);
  const blob = jest.spyOn(apiModule.api, 'blob').mockResolvedValue({ blob: new Blob(), filename: 's.csv', headers: { get: (k) => headers.get(k) } });
  const save = jest.spyOn(apiModule, 'saveBlob').mockImplementation(() => {});
  const post = jest.spyOn(apiModule.api, 'post').mockResolvedValue({ id: 5, prf_number: 'PRF/1', prf_date: '2026-11-08', amounts: { TZS: '750' }, claim_count: 2, note: null, recorded_by: 'CF', recorded_at: '2026-11-08T08:01:00Z' });
  const { container, close } = await mount();
  try {
    await act(async () => [...container.querySelectorAll('button')].find((b) => b.textContent === 'Detailed CSV').click());
    expect(blob).toHaveBeenCalledWith(expect.stringMatching(/format=csv$/), 'GET', expect.any(String));
    expect(mockReload).toHaveBeenCalled(); // the waiting list now has the new download, its form open
    await typePrf(container, ' PRF/1 ');
    expect(post).toHaveBeenCalledWith('/finance/services-payment-report/prf', expect.objectContaining({ download_id: 41, prf_number: 'PRF/1' }));
    expect(container.textContent).toContain('Recorded as PRF PRF/1: 2 claims, TZS 750.');
  } finally {
    close(); blob.mockRestore(); save.mockRestore(); post.mockRestore();
  }
});

test('a PRF number can be recorded later, from the downloads waiting for one', async () => {
  mockWaiting = [waitingRow(), waitingRow({ id: 42, blocked: 'Some claims in this download are already on PRF PRF/1.' })];
  const post = jest.spyOn(apiModule.api, 'post').mockResolvedValue({ id: 6, prf_number: 'PRF/2', prf_date: '2026-11-09', amounts: { TZS: '750' }, claim_count: 2, note: null, recorded_by: 'CF', recorded_at: '2026-11-09T08:00:00Z' });
  const { container, close } = await mount();
  try {
    expect(container.textContent).toContain('Or: record the PRF for a file you downloaded');
    expect(container.textContent).toContain('already on PRF PRF/1'); // a download that can no longer take one says why
    const buttons = [...container.querySelectorAll('button')].filter((b) => b.textContent === 'Record PRF number');
    expect(buttons).toHaveLength(1);
    await act(async () => buttons[0].click());
    await typePrf(container, 'PRF/2');
    expect(post).toHaveBeenCalledWith('/finance/services-payment-report/prf', expect.objectContaining({ download_id: 41, prf_number: 'PRF/2' }));
  } finally {
    close(); post.mockRestore(); mockWaiting = [];
  }
});

test('Central Finance downloads the payment form as PDF or Excel', async () => {
  const blob = jest.spyOn(apiModule.api, 'blob').mockResolvedValue({ blob: new Blob(), filename: 'f', headers: { get: () => null } });
  const save = jest.spyOn(apiModule, 'saveBlob').mockImplementation(() => {});
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => root.render(<ServicesReportPanel />));
  try {
    await act(async () => [...container.querySelectorAll('button')].find((b) => b.textContent === 'Payment form (Excel)').click());
    expect(blob).toHaveBeenLastCalledWith(expect.stringMatching(/format=xlsx/), 'GET', expect.stringMatching(/^services-payment-form-.*\.xlsx$/));
    await act(async () => [...container.querySelectorAll('button')].find((b) => b.textContent === 'Payment form (PDF)').click());
    expect(blob).toHaveBeenLastCalledWith(expect.stringMatching(/format=pdf/), 'GET', expect.stringMatching(/\.pdf$/));
    expect(container.textContent).toContain('Show payment form');
  } finally {
    act(() => root.unmount()); container.remove();
    blob.mockRestore(); save.mockRestore();
  }
});

test('Central Finance downloads every Services timesheet with the payment form last, as one PDF', async () => {
  const blob = jest.spyOn(apiModule.api, 'blob').mockResolvedValue({ blob: new Blob(), filename: 'f', headers: { get: () => null } });
  const save = jest.spyOn(apiModule, 'saveBlob').mockImplementation(() => {});
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => root.render(<ServicesReportPanel />));
  try {
    await act(async () => [...container.querySelectorAll('button')].find((b) => b.textContent === 'Timesheets + payment form (PDF)').click());
    expect(blob).toHaveBeenLastCalledWith(expect.stringMatching(/format=pdf.*timesheets=true/), 'GET', expect.stringMatching(/^services-timesheets-and-payment-form-.*\.pdf$/));
  } finally {
    act(() => root.unmount()); container.remove();
    blob.mockRestore(); save.mockRestore();
  }
});

test('the Record a PRF number box is always there: it covers the approved Services not on a PRF yet', async () => {
  mockReady = { claim_ids: [7, 9], claim_count: 2, people: 2, amounts: { TZS: '720000' }, awaiting_review: { claims: 0, amount: '0' } };
  const post = jest.spyOn(apiModule.api, 'post').mockResolvedValue({ id: 8, prf_number: 'PRF/9', prf_date: '2026-12-01', amounts: { TZS: '720000' }, claim_count: 2, note: null, recorded_by: 'CF', recorded_at: '2026-12-01T08:00:00Z' });
  const { container, close } = await mount();
  try {
    expect(container.textContent).toContain('Approved Services not on a PRF yet: 2 claims for 2 people, total TZS 720,000.');
    const input = container.querySelector('#prf-number');
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, 'PRF/9');
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
    await act(async () => input.closest('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
    expect(post).toHaveBeenCalledWith('/finance/services-payment-report/prf/month', expect.objectContaining({ claim_ids: [7, 9], prf_number: 'PRF/9', region_id: null }));
    expect(container.textContent).toContain('Recorded as PRF PRF/9: 2 claims, TZS 720,000.');
  } finally { close(); post.mockRestore(); mockReady = NOTHING_READY; }
});

test('with nothing approved yet, the PRF fields are shown closed, with what to do', async () => {
  mockReady = { ...NOTHING_READY, awaiting_review: { claims: 3, amount: '90000' } };
  const { container, close } = await mount();
  try {
    expect(container.textContent).toContain('3 claims (TZS 90,000) still wait for your approval. Approve them in the Claims tab and these fields open.');
    expect(container.querySelector('#prf-number').disabled).toBe(true); // the place is there, closed until there is something to record
  } finally { close(); mockReady = NOTHING_READY; }
});
