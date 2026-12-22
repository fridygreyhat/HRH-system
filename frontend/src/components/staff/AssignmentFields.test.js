import React, { useState } from 'react';
import { createRoot } from 'react-dom/client';
import { act, Simulate } from 'react-dom/test-utils';
import { AssignmentFields, EMPTY_ASSIGNMENT } from './AssignmentFields';

jest.mock('../../AuthContext', () => ({
  useAuth: () => ({ me: { roles: ['CENTRAL_ADMIN'], scopes: [] }, hasRole: (...roles) => roles.includes('CENTRAL_ADMIN') }),
}));
jest.mock('../../hooks', () => ({
  ...jest.requireActual('../../hooks'),
  useApi: path => ({
    data: path === '/admin/regions' ? [{ id: 1, name: 'Arusha' }]
      : path === '/admin/districts' ? [{ id: 2, name: 'Arusha CC', region_id: 1 }]
      : path === '/admin/wards' ? [{ id: 3, name: 'Olasiti', district_id: 2 }, { id: 4, name: 'Empty ward', district_id: 2 }]
      : path === '/admin/facilities' ? [
        { id: 10, name: 'Magereza Dispensary', ward_id: 3, hfr_code: '109439-0', is_active: true },
        { id: 11, name: 'Closed Dispensary', ward_id: 3, hfr_code: '100000-1', is_active: false },
      ] : [],
    error: null, loading: false, reload: jest.fn(),
  }),
}));

let container;
let root;
let latest;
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

function Harness({ initial }) {
  const [value, setValue] = useState(initial);
  latest = value;
  return <AssignmentFields value={value} onChange={setValue} showSection={false} />;
}
const facilitySelect = () => [...container.querySelectorAll('select')].find(s => s.textContent.includes('Not on the list'));
const nameInput = () => container.querySelector('input[autocomplete="off"]');

test('the ward lists its active facilities with HFR codes, and an unlisted one can be typed', () => {
  act(() => root.render(<Harness initial={{ ...EMPTY_ASSIGNMENT, region_id: '1', district_id: '2', ward_id: '3' }} />));
  const select = facilitySelect();
  expect([...select.options].map(o => o.textContent)).toEqual(['Select…', 'Magereza Dispensary (HFR 109439-0)', 'Not on the list: type the name']);
  expect(nameInput()).toBeNull();
  act(() => Simulate.change(select, { target: { value: 'Magereza Dispensary' } }));
  expect(latest.facility_name).toBe('Magereza Dispensary');
  act(() => Simulate.change(facilitySelect(), { target: { value: '__other__' } }));
  expect(latest.facility_name).toBe('');
  act(() => Simulate.change(nameInput(), { target: { value: 'New Clinic' } }));
  expect(latest.facility_name).toBe('New Clinic');
  act(() => Simulate.change(nameInput(), { target: { value: '' } }));
  expect(nameInput()).not.toBeNull();
});

test('a ward without listed facilities asks for the name', () => {
  act(() => root.render(<Harness initial={{ ...EMPTY_ASSIGNMENT, region_id: '1', district_id: '2', ward_id: '4' }} />));
  expect(facilitySelect()).toBeUndefined();
  expect(nameInput().disabled).toBe(false);
});
