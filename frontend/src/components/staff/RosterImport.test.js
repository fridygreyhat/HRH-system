import React from 'react';
import { createRoot } from 'react-dom/client';
import { act, Simulate } from 'react-dom/test-utils';
import { RosterImport } from './RosterImport';
import { api, saveBlob } from '../../api';

jest.mock('../../api', () => ({ api: { blob: jest.fn(), upload: jest.fn() }, saveBlob: jest.fn() }));
let mockRoles = ['CENTRAL_ADMIN'];
jest.mock('../../AuthContext', () => ({ useAuth: () => ({ hasRole: (...roles) => roles.some(r => mockRoles.includes(r)) }) }));
jest.mock('../../hooks', () => ({
  ...jest.requireActual('../../hooks'),
  useApi: path => ({
    data: path === '/staff/import-template' ? { columns: ['first_name', 'phone'], required: ['first_name', 'phone'] } : [],
    error: null, loading: false, reload: jest.fn(),
  }),
}));

let container;
let root;
beforeEach(() => {
  global.IS_REACT_ACT_ENVIRONMENT = true;
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  jest.clearAllMocks();
  mockRoles = ['CENTRAL_ADMIN'];
});
afterEach(() => {
  act(() => root.unmount());
  container.remove();
});

const button = label => [...container.querySelectorAll('button')].find(b => b.textContent === label);

test('the Excel template downloads with the signed-in session and is saved under its name', async () => {
  const file = { blob: new Blob(['x']), filename: 'hrh-roster-template.xlsx' };
  api.blob.mockResolvedValue(file);
  act(() => root.render(<RosterImport />));
  await act(async () => Simulate.click(button('Download Excel template')));
  expect(api.blob).toHaveBeenCalledWith('/staff/import-template.xlsx', 'GET', 'hrh-roster-template.xlsx');
  expect(saveBlob).toHaveBeenCalledWith(file);
});

test('a failed download says why, and the upload accepts the Excel workbook as well as CSV', async () => {
  api.blob.mockRejectedValue(new Error('Cannot reach the server. Check your connection and try again.'));
  act(() => root.render(<RosterImport />));
  await act(async () => Simulate.click(button('Download Excel template')));
  expect(container.textContent).toContain('Cannot reach the server');
  expect(saveBlob).not.toHaveBeenCalled();
  expect(container.querySelector('input[type="file"]').accept.split(',')).toEqual(expect.arrayContaining(['.xlsx', '.csv']));
});

const chooseFile = () => {
  const input = container.querySelector('input[type="file"]');
  const file = new File(['x'], 'lindi.xlsx');
  Object.defineProperty(input, 'files', { value: [file], configurable: true });
  act(() => Simulate.change(input));
};
const accountsBox = () => [...container.querySelectorAll('label')].find(l => l.textContent.includes('Also create a sign-in account'));

test('only a system administrator is offered to create sign-in accounts', () => {
  act(() => root.render(<RosterImport />));
  expect(accountsBox()).toBeUndefined();
  act(() => root.unmount());
  root = createRoot(container);
  mockRoles = ['SYSTEM_ADMIN'];
  act(() => root.render(<RosterImport />));
  expect(accountsBox()).toBeTruthy();
});

test('with the box ticked the import creates accounts, lists them once and downloads them as Excel', async () => {
  mockRoles = ['SUPER_ADMIN', 'SYSTEM_ADMIN'];
  api.upload.mockResolvedValue({
    id: 7, filename: 'lindi.xlsx', enrollment_source: 'ROSTER_IMPORT', total_rows: 2, created_count: 2, updated_count: 0, error_count: 0,
    errors: [], created_at: '2026-12-16T10:00:00Z', accounts_filename: 'hrh-accounts-import-7.xlsx', accounts_file: btoa('xlsx-bytes'),
    accounts: [
      { line: 2, staff_id: 1, name: 'Selemani Rashidi Mwambe', phone: '+255780587464', username: 'selemani.mwambe', temporary_password: 'Ab3dEf6hJk8m', roles: ['Provider'] },
      { line: 6, staff_id: 5, name: 'Nankalava Hamisi Mohamedi', phone: '+255652320275', username: 'nankalava.mohamedi', temporary_password: 'Qr7sTu9wXy2z', roles: ['Provider', 'CTC In-Charge'] },
    ],
  });
  act(() => root.render(<RosterImport />));
  chooseFile();
  act(() => Simulate.change(accountsBox().querySelector('input'), { target: { checked: true } }));
  await act(async () => Simulate.submit(container.querySelector('form')));
  const form = api.upload.mock.calls[0][1];
  expect(form.get('create_accounts')).toBe('true');
  expect(container.textContent).toContain('2 sign-in accounts created');
  expect(container.textContent).toContain('nankalava.mohamedi');
  expect(container.textContent).toContain('Qr7sTu9wXy2z');
  expect(container.textContent).toContain('Provider, CTC In-Charge');
  await act(async () => Simulate.click(button('Download the accounts (Excel)')));
  const saved = saveBlob.mock.calls[0][0];
  expect(saved.filename).toBe('hrh-accounts-import-7.xlsx');
  expect(saved.blob.size).toBe('xlsx-bytes'.length);
});

test('without the box nothing about accounts is sent', async () => {
  mockRoles = ['SYSTEM_ADMIN'];
  api.upload.mockResolvedValue({ id: 8, filename: 'lindi.xlsx', enrollment_source: 'ROSTER_IMPORT', total_rows: 1, created_count: 1,
    updated_count: 0, error_count: 0, errors: [], created_at: '2026-12-16T10:00:00Z' });
  act(() => root.render(<RosterImport />));
  chooseFile();
  await act(async () => Simulate.submit(container.querySelector('form')));
  expect(api.upload.mock.calls[0][1].get('create_accounts')).toBeNull();
  expect(container.textContent).not.toContain('sign-in account created');
});
