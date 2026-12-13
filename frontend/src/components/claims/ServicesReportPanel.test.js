import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { ServicesReportPanel } from './ServicesReportPanel';
import * as apiModule from '../../api';

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
jest.mock('../../AuthContext', () => ({ useAuth: () => ({ lang: 'en' }) }));
const mockReload = jest.fn();
let mockWaiting = [];
jest.mock('../../hooks', () => ({
  // The downloads still waiting for a PRF number; every other list is empty.
  useApi: (path) => ({ data: path && path.includes('/downloads') ? mockWaiting : [], error: null, loading: false, reload: mockReload }),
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
  const input = container.querySelector('input[placeholder="PRF/2026/001"]');
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, value);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await act(async () => container.querySelector('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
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
    expect(container.textContent).toContain('Waiting for a PRF number');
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
