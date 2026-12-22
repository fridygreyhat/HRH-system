import React from 'react';
import { Field } from '../ui';
import { normalizeTin, TIN_HINT, TIN_INPUT_PATTERN, TIN_LABEL, TIN_MESSAGE } from '../../tin';

/** What only a provider shares at registration: the CSO pays their salary into this bank account. */
export interface ProviderPay {
  tin_number: string;
  bank_name: string;
  bank_account_number: string;
}

export const EMPTY_PROVIDER_PAY: ProviderPay = { tin_number: '', bank_name: '', bank_account_number: '' };

/** Banks most providers use; any other bank can be typed. */
const BANKS = ['CRDB Bank', 'NMB Bank', 'NBC Bank', 'Stanbic Bank', 'Exim Bank', 'Absa Bank', 'Equity Bank', 'DTB Bank',
  'Azania Bank', 'TCB Bank', 'Akiba Commercial Bank', 'Mwanga Hakika Bank', 'Amana Bank', 'I&M Bank', 'KCB Bank'];

const BANK_MESSAGE = "Bank name: letters, digits, spaces and . , ' & / ( ) - only.";
const ACCOUNT_MESSAGE = 'Bank account number: 6 to 34 digits, as on the bank statement.';

/** The request fields, or a message saying what is missing or wrong. Matches backend/api/endpoints/staff.py. */
export function providerPayPayload(v: ProviderPay): { tin_number: string | null; bank_name: string | null; bank_account_number: string | null } | string {
  // The TIN and the bank account are optional (added later on the staff record); what is typed must be valid.
  const tin = normalizeTin(v.tin_number);
  if (tin === null) return TIN_MESSAGE;
  const account = v.bank_account_number.replace(/[\s-]/g, '');
  const bank = v.bank_name.trim();
  if (!bank && !account) return { tin_number: tin || null, bank_name: null, bank_account_number: null };
  if (!bank || !account) return `Enter the ${!bank ? 'bank name' : 'bank account number'} too, or leave both bank fields blank and add them later.`;
  if (!/^[0-9]{6,34}$/.test(account)) return ACCOUNT_MESSAGE;
  if (!/^[A-Za-z0-9][A-Za-z0-9 .,'&/()-]{0,99}$/.test(bank)) return BANK_MESSAGE;
  return { tin_number: tin || null, bank_name: bank, bank_account_number: account };
}

/** No TIN or bank account: sent as empty for Government facility staff, who are paid for Services only. */
export const NO_PROVIDER_PAY = { tin_number: null, bank_name: null, bank_account_number: null };

export const SERVICES_ONLY_NOTE =
  'Government facility staff are paid for Services only, to the mobile wallet of their phone. No TIN or bank account is needed.';

export function ProviderPayFields({ value, onChange, disabled }: { value: ProviderPay; onChange: (v: ProviderPay) => void; disabled?: boolean }) {
  const set = (k: keyof ProviderPay) => (e: React.ChangeEvent<HTMLInputElement>) => onChange({ ...value, [k]: e.target.value });
  return (
    <fieldset className="stack provider-pay">
      <legend>Tax and bank details</legend>
      <p className="muted small">Optional now, and can be added later on the staff record. The CSO pays the salary or CHW allowance into this account, so it cannot pay until the account is saved.</p>
      <div className="grid-2">
        <Field label={`${TIN_LABEL} (optional)`} hint={TIN_HINT}>
          <input inputMode="numeric" value={value.tin_number} onChange={set('tin_number')} pattern={TIN_INPUT_PATTERN} maxLength={13}
            placeholder="123-456-789" autoComplete="off" disabled={disabled} />
        </Field>
        <Field label="Bank name (optional)">
          <input value={value.bank_name} onChange={set('bank_name')} list="provider-banks" maxLength={100} autoComplete="off" disabled={disabled} />
          <datalist id="provider-banks">{BANKS.map((bank) => <option key={bank} value={bank} />)}</datalist>
        </Field>
        <Field label="Bank account number (optional)" hint="As on the bank statement.">
          <input inputMode="numeric" value={value.bank_account_number} onChange={set('bank_account_number')} maxLength={40} autoComplete="off" disabled={disabled} />
        </Field>
      </div>
    </fieldset>
  );
}
