import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { AuthContext, type AuthContextType } from '@/context/authState';
import { AUTH_SESSION_EXPIRED_EVENT } from '@/lib/authSession';
import { OverviewPage } from './Overview';

const auth = { user: { id: 'user-1', email: 'user@example.test' } } as AuthContextType;
const makeCase = (id: string) => ({ caseId: `case-${id}`, patientId: `patient-${id}`, hospitalCaseId: `9${id}`, status: 'active' });
const makePatient = (id: string, firstName: string, lastName: string) => ({
  patientId: `patient-${id}`,
  firstName,
  lastName,
  birthDate: '2000-01-01',
});

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

let cases = [makeCase('1')];
let patients = [makePatient('1', 'Max', 'Muster')];
let answerNewest: (caseIds: string[]) => Response | Promise<Response>;
let asked: string[][] = [];

const heartRate = (value: number) => ({
  measurement: 'heart-rate',
  timestamp: new Date(Date.now() - 6 * 60_000).toISOString(),
  tags: { 'source-key': 'polar' },
  fields: { value, source_platform: 'bluetooth-le', source_device_id: 'Polar 360' },
  lastHour: [[Date.now() / 1000 - 600, 70], [Date.now() / 1000 - 360, value]],
});
const answerOk = (caseIds: string[]) =>
  json({
    generatedAt: new Date().toISOString(),
    cases: caseIds.map((caseId) => ({ caseId, status: 'ok', items: [heartRate(72)] })),
  });

beforeEach(() => {
  window.localStorage.clear();
  cases = [makeCase('1')];
  patients = [makePatient('1', 'Max', 'Muster')];
  asked = [];
  answerNewest = answerOk;
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    if (url === '/api/cases') return json(cases);
    if (url === '/api/patients') return json(patients);
    if (url !== '/api/cases/newest-values' || init?.method !== 'POST') throw new Error(`Unexpected request: ${url}`);
    const { caseIds } = JSON.parse(init.body as string) as { caseIds: string[] };
    asked.push(caseIds);
    return answerNewest(caseIds);
  });
  // jsdom has no layout and no showModal()
  vi.stubGlobal(
    'ResizeObserver',
    class {
      private callback: ResizeObserverCallback;
      constructor(callback: ResizeObserverCallback) {
        this.callback = callback;
      }
      observe() {
        this.callback([{ contentRect: { width: 1400, height: 700 } } as ResizeObserverEntry], this as ResizeObserver);
      }
      unobserve() {}
      disconnect() {}
    },
  );
  HTMLDialogElement.prototype.showModal = function showModal() {
    this.open = true;
  };
});

afterEach(() => {
  vi.unstubAllGlobals();
});

const show = (address = '/overview') =>
  render(
    <AuthContext.Provider value={auth}>
      <MemoryRouter initialEntries={[address]}>
        <OverviewPage />
      </MemoryRouter>
    </AuthContext.Provider>,
  );

const findButton = () => screen.findByRole('button', { name: 'Patient overview' });

test('looks as before while the patient overview is switched off', async () => {
  answerNewest = () => json({ code: 'NOT_ENABLED' }, 404);
  show('/overview?view=tiles');
  expect(await screen.findByText('Muster')).toBeInTheDocument();
  await waitFor(() => expect(asked).toEqual([[]]));
  await act(async () => {});
  expect(screen.queryByRole('button', { name: 'Patient overview' })).not.toBeInTheDocument();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

test('shows the newest values of the chosen patients', async () => {
  const user = userEvent.setup();
  show();
  await user.click(await findButton());
  await user.click(await screen.findByRole('checkbox', { name: /Max Muster/ }));
  await user.click(screen.getByRole('button', { name: 'Show 1 patient' }));

  const tile = (await screen.findByText('72')).closest('article')!;
  expect(tile).toHaveTextContent('Max Musterborn 1. Jan 2000Polar 360');
  expect(within(tile).getByRole('img', { name: 'Last hour: 70 to 72 bpm' })).toBeInTheDocument();
  expect(within(tile).getByRole('link')).toHaveAttribute('href', '/cases/case-1/dashboard');
  // First whether it is switched on, then the values
  expect(asked).toEqual([[], ['case-1']]);
  expect(window.localStorage.getItem('wearables.patientOverview.user-1')).toBe('["case-1"]');
});

test('the settings list patients that were registered in the meantime', async () => {
  const user = userEvent.setup();
  show();
  const button = await findButton();
  await screen.findByText('Muster');
  cases = [...cases, makeCase('2')];
  patients = [...patients, makePatient('2', 'Anna', 'Beispiel')];
  await user.click(button);
  expect(await screen.findByRole('checkbox', { name: /Anna Beispiel/ })).toBeInTheDocument();
});

test.each([
  ['answers 503', () => json({ code: 'NEWEST_VALUES_UNAVAILABLE' }, 503)],
  ['cannot be reached', () => Promise.reject(new TypeError('Failed to fetch'))],
])('keeps the button if the server %s, and the overlay says so', async (_, answer) => {
  window.localStorage.setItem('wearables.patientOverview.user-1', '["case-1"]');
  answerNewest = answer;
  const user = userEvent.setup();
  show();
  await user.click(await findButton());
  await user.click(await screen.findByRole('button', { name: 'Show 1 patient' }));
  expect(await screen.findByText(/^Connection lost since/)).toBeInTheDocument();
  expect(screen.getByText('No values received yet')).toBeInTheDocument();
});

test('an expired session signs the user out', async () => {
  const expired = vi.fn();
  window.addEventListener(AUTH_SESSION_EXPIRED_EVENT, expired);
  answerNewest = () => json({}, 401);
  show();
  await waitFor(() => expect(expired).toHaveBeenCalled());
  window.removeEventListener(AUTH_SESSION_EXPIRED_EVENT, expired);
});
