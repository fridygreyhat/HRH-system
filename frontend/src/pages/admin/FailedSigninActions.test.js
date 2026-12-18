import React from 'react';
import { createRoot } from 'react-dom/client';
import { act, Simulate } from 'react-dom/test-utils';
import { AccountRecovery } from './AccountRecovery';
import { api } from '../../api';
import { confirmAction } from '../../components/ConfirmDialog';

const mockReload = jest.fn();
const row = (id, username, extra) => ({ id, created_at: '2026-12-18T08:00:00Z', username, reason: 'bad_password',
  message: 'Incorrect password. Reset the password if needed.', ...extra });
jest.mock('../../hooks', () => ({
  useApi: () => ({ data: [
    row(3, 'asha.komba', { user_id: 7, full_name: 'Asha Komba', is_active: true, is_locked: false, failed_signins: 5, blocked: true }),
    row(2, 'asha.komba', { user_id: 7, full_name: 'Asha Komba', is_active: true, is_locked: false, failed_signins: 5, blocked: true }),
    row(1, 'no.such.user', { user_id: null, reason: 'unknown_user', message: 'Username not found.' }),
  ], error: null, loading: false, reload: mockReload }),
}));
jest.mock('../../api', () => ({ api: { post: jest.fn() }, qs: () => '' }));
jest.mock('../../components/ConfirmDialog', () => ({ confirmAction: jest.fn() }));

let container, root;
beforeEach(() => {
  global.IS_REACT_ACT_ENVIRONMENT = true;
  container = document.createElement('div'); document.body.appendChild(container);
  root = createRoot(container); jest.clearAllMocks();
});
afterEach(() => { act(() => root.unmount()); container.remove(); });
const buttons = text => [...container.querySelectorAll('button')].filter(el => el.textContent === text);

test('a blocked sign-in can be cleared, reset or opened from the failed sign-ins list', async () => {
  const onReset = jest.fn(), onOpen = jest.fn();
  api.post.mockResolvedValue({});
  act(() => root.render(<AccountRecovery users={[]} onReset={onReset} onOpen={onOpen} />));
  // One set of buttons per account, on its newest row; an unknown username gets none.
  expect(buttons('Clear failed sign-ins')).toHaveLength(1);
  expect(container.textContent).toContain('Blocked now on the device that failed (5 wrong).');
  expect(container.textContent).toContain('No account has this username');

  await act(async () => { Simulate.click(buttons('Clear failed sign-ins')[0]); });
  expect(api.post).toHaveBeenCalledWith('/admin/users/7/unlock');
  expect(container.textContent).toContain('asha.komba can sign in again from any device.');
  expect(mockReload).toHaveBeenCalled(); expect(onReset).toHaveBeenCalled();

  confirmAction.mockResolvedValueOnce(false);
  await act(async () => { Simulate.click(buttons('Reset password')[0]); });
  expect(api.post).toHaveBeenCalledTimes(1);  // cancelled: nothing sent

  confirmAction.mockResolvedValueOnce(true);
  await act(async () => { Simulate.click(buttons('Reset password')[0]); });
  const [path, body] = api.post.mock.calls[1];
  expect(path).toBe('/admin/users/7/reset-password');
  expect(body.new_password).toMatch(/^[a-km-np-zA-HJ-NP-Z2-9]{12}$/);
  expect(container.querySelector('code').textContent).toBe(body.new_password);  // shown once, here

  act(() => Simulate.click(buttons('Open account')[0]));
  expect(onOpen).toHaveBeenCalledWith(7);
});
