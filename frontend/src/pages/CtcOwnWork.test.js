import React from 'react';
import { createRoot } from 'react-dom/client';
import { act, Simulate } from 'react-dom/test-utils';
import { CtcOwnWork } from './CtcOwnWork';
import { useAction, useApi } from '../hooks';
import { useAuth } from '../AuthContext';
import { api } from '../api';
import { confirmAction } from '../components/ConfirmDialog';

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
jest.mock('../hooks', () => ({ useApi: jest.fn(), useAction: jest.fn() }));
jest.mock('../AuthContext', () => ({ useAuth: jest.fn() }));
jest.mock('../components/ConfirmDialog', () => ({ confirmAction: jest.fn() }));
jest.mock('../api', () => ({ ...jest.requireActual('../api'), api: { post: jest.fn(), del: jest.fn() } }));

const permission = { id: 3, staff_id: 9, cadre: 'HCP', region: 'Iringa', reason: 'Also provides CTC services',
  granted_by_name: 'Denis Bikaru', granted_at: '2026-12-01T09:00:00Z', revoked_at: null, revoked_by_name: null, status: 'ACTIVE' };
const people = [
  { staff_id: 8, name: 'Asha Mollel', cadre: 'HCP', region: 'Iringa', facility: 'Frelimo HC', permission: null, history: [] },
  { staff_id: 9, name: 'Judith Mchome', cadre: 'HCP', region: 'Iringa', facility: 'Ipogolo HC', permission, history: [permission] },
];
const reload = jest.fn();

beforeEach(() => {
  useAuth.mockReturnValue({ lang: 'en', hasRole: () => true });
  useApi.mockReturnValue({ data: people, error: null, loading: false, reload });
  useAction.mockReturnValue({ busy: false, error: null, run: async (fn) => fn() });
  api.post.mockResolvedValue({});
  api.del.mockResolvedValue({});
  confirmAction.mockResolvedValue(true);
});

function mount() {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);
  act(() => root.render(<CtcOwnWork />));
  return { container, unmount: () => { act(() => root.unmount()); container.remove(); } };
}

test('Technical allows a CTC In-Charge with a reason, and revokes a permission', async () => {
  const { container, unmount } = mount();
  try {
    expect(container.textContent).toContain('Not allowed');
    expect(container.textContent).toContain('Denis Bikaru');
    const allow = [...container.querySelectorAll('button')].find((b) => b.textContent === 'Allow');
    expect(allow.disabled).toBe(true); // a reason is needed first
    act(() => Simulate.change(container.querySelector('input'), { target: { value: 'Also provides CTC services' } }));
    await act(async () => { Simulate.click(allow); });
    expect(api.post).toHaveBeenCalledWith('/ctc-own-work', { staff_id: 8, reason: 'Also provides CTC services' });
    const revoke = [...container.querySelectorAll('button')].find((b) => b.textContent === 'Revoke');
    await act(async () => { Simulate.click(revoke); });
    expect(api.del).toHaveBeenCalledWith('/ctc-own-work/3');
    expect(reload).toHaveBeenCalledTimes(2);
  } finally {
    unmount();
  }
});

test('other roles are told the page is for Technical Officers', () => {
  useAuth.mockReturnValue({ lang: 'en', hasRole: () => false });
  const { container, unmount } = mount();
  try {
    expect(container.textContent).toContain('Technical Officers');
  } finally {
    unmount();
  }
});
