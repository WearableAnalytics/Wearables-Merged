import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, expect, test, vi } from 'vitest';
import { ThemeProvider } from '@/context/ThemeContext';
import { AnalysisButtons } from './AnalysisButtons';
import { PluginPage } from './PluginPage';
import { PluginSettingsPage } from './PluginSettingsPage';

const RHYTHM = { id: 'chrono-wear-rhythm', title: 'Daily rhythm', description: 'When is the peak of the day?', days: 30, icon: 'day-night' };
const REGULARITY = { id: 'chrono-wear-regularity', title: 'Regularity', description: 'How stable is the rhythm?', days: 14 };
const plugin = (changes = {}) => ({
  name: 'chrono-wear', title: 'Body clock', shortTitle: 'Wearable', icon: 'watch', version: 'v0.1.0', hasApi: true, dashboards: [RHYTHM, REGULARITY], canConfigure: false, canExport: false, ...changes,
});

type Answer = { status?: number; body: unknown };
let answers: Record<string, Answer | Answer[]>;
let requests: { method: string; path: string; body: unknown }[];

beforeEach(() => {
  answers = {};
  requests = [];
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }));
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    const key = `${init.method ?? 'GET'} ${url}`;
    requests.push({ method: init.method ?? 'GET', path: url, body: init.body ? JSON.parse(init.body as string) : undefined });
    const answer = answers[key];
    const next = Array.isArray(answer) ? (answer.length > 1 ? answer.shift() : answer[0]) : answer;
    if (!next) throw new Error(`unexpected request ${key}`);
    return new Response(next.body === null ? null : JSON.stringify(next.body), { status: next.status ?? 200 });
  });
  // not part of jsdom
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.open = true;
  };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.open = false;
    this.dispatchEvent(new Event('close'));
  };
});

const show = (element: React.ReactElement) =>
  render(
    <MemoryRouter>
      <ThemeProvider>{element}</ThemeProvider>
    </MemoryRouter>,
  );
const showButton = () => show(<AnalysisButtons caseToken="case-token" patientLabel="Max M., 01 Jan 2000" />);

test('the round button opens an analysis of this patient', async () => {
  answers['GET /api/plugins'] = { body: { plugins: [plugin()] } };
  showButton();
  await userEvent.click(await screen.findByRole('button', { name: 'Wearable' }));
  const menu = screen.getByRole('region', { name: 'Body clock' });
  expect(within(menu).queryByText('Settings and export')).toBeNull();
  await userEvent.click(within(menu).getByRole('button', { name: /Daily rhythm/ }));

  const dialog = screen.getByRole('dialog', { name: 'Daily rhythm' });
  expect(within(dialog).getByText('Max M., 01 Jan 2000')).toBeInTheDocument();
  const url = () => new URL(dialog.querySelector('iframe')!.src, 'http://localhost');
  expect(url().pathname).toBe('/proxy/embed');
  expect(Object.fromEntries(url().searchParams)).toEqual({
    deviceId: 'case-token', dashboardUid: 'chrono-wear-rhythm', from: 'now-30d', to: 'now', theme: 'light',
  });

  // another analysis starts with its own time range; a chosen one stays
  await userEvent.click(within(dialog).getByRole('button', { name: 'Regularity' }));
  expect(url().searchParams.get('from')).toBe('now-14d');
  await userEvent.click(within(dialog).getByRole('button', { name: '3 months' }));
  await userEvent.click(within(dialog).getByRole('button', { name: 'Daily rhythm' }));
  expect(url().searchParams.get('from')).toBe('now-90d');

  await userEvent.click(within(dialog).getByRole('button', { name: 'Close analysis' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(screen.getByRole('button', { name: 'Wearable' })).toHaveFocus();
});

test('the switch opens the dashboard with fixed axes, where there is one', async () => {
  answers['GET /api/plugins'] = { body: { plugins: [plugin({ dashboards: [{ ...RHYTHM, sameScale: true }, REGULARITY] })] } };
  showButton();
  await userEvent.click(await screen.findByRole('button', { name: 'Wearable' }));
  await userEvent.click(screen.getByRole('button', { name: /Daily rhythm/ }));
  const dialog = screen.getByRole('dialog');
  const uid = () => new URL(dialog.querySelector('iframe')!.src, 'http://localhost').searchParams.get('dashboardUid');
  await userEvent.click(within(dialog).getByRole('switch', { name: 'Fixed grid for comparing' }));
  expect(uid()).toBe('chrono-wear-rhythm-same-scale');

  await userEvent.click(within(dialog).getByRole('button', { name: 'Regularity' }));
  expect(uid()).toBe('chrono-wear-regularity');
  expect(within(dialog).queryByRole('switch', { name: 'Fixed grid for comparing' })).toBeNull();
  await userEvent.click(within(dialog).getByRole('button', { name: 'Daily rhythm' }));
  expect(uid()).toBe('chrono-wear-rhythm-same-scale');
});

test('the results are updated every 30 seconds only when the user wants it', async () => {
  answers['GET /api/plugins'] = { body: { plugins: [plugin()] } };
  showButton();
  await userEvent.click(await screen.findByRole('button', { name: 'Wearable' }));
  await userEvent.click(screen.getByRole('button', { name: /Daily rhythm/ }));
  const dialog = screen.getByRole('dialog');
  const refresh = () => new URL(dialog.querySelector('iframe')!.src, 'http://localhost').searchParams.get('refresh');
  expect(refresh()).toBeNull();
  await userEvent.click(within(dialog).getByRole('switch', { name: 'Update every 30 seconds' }));
  expect(refresh()).toBe('30s');
});

test('a page of explanations has no time range and no updates', async () => {
  const TERMS = { id: 'chrono-wear-terms', title: 'Terms', description: 'What do the terms mean?', static: true };
  answers['GET /api/plugins'] = { body: { plugins: [plugin({ dashboards: [TERMS, RHYTHM, REGULARITY] })] } };
  showButton();
  await userEvent.click(await screen.findByRole('button', { name: 'Wearable' }));
  const entries = screen.getAllByRole('button').map((entry) => entry.textContent);
  expect(entries.findIndex((entry) => entry?.startsWith('Terms'))).toBeGreaterThan(entries.findIndex((entry) => entry?.startsWith(REGULARITY.title)));
  await userEvent.click(screen.getByRole('button', { name: /Daily rhythm/ }));
  const dialog = screen.getByRole('dialog');
  const refresh = () => new URL(dialog.querySelector('iframe')!.src, 'http://localhost').searchParams.get('refresh');
  await userEvent.click(within(dialog).getByRole('switch', { name: 'Update every 30 seconds' }));
  await userEvent.click(within(dialog).getByRole('button', { name: 'Terms' }));
  expect(refresh()).toBeNull();
  expect(within(dialog).queryByRole('switch')).toBeNull();
  expect(within(dialog).queryByRole('group', { name: 'Time range' })).toBeNull();
  await userEvent.click(within(dialog).getByRole('button', { name: 'Daily rhythm' }));
  expect(refresh()).toBe('30s');
});

test('a page of the plugin gets new data every 30 seconds and keeps the old if that fails', async () => {
  const path = 'POST /api/plugins/chrono-wear/page/room/data';
  const element = (live: boolean) => (
    <ThemeProvider>
      <PluginPage plugin="chrono-wear" id="room" title="Room" caseToken="case-token" live={live} />
    </ThemeProvider>
  );
  answers[path] = [{ body: { data: 1 } }, { body: { data: 2 } }, { status: 500, body: null }];
  vi.useFakeTimers();
  try {
    const { rerender } = render(element(false));
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(requests).toHaveLength(1);
    rerender(element(true));
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(requests).toHaveLength(2);
    expect(screen.queryByText(/The update failed/)).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(screen.getByText(/The update failed/)).toBeInTheDocument();
    rerender(element(false));
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(requests).toHaveLength(3);
  } finally {
    vi.useRealTimers();
  }
});

test('every plugin has its own button, menu and tabs; Escape closes the menu', async () => {
  const icu = plugin({
    name: 'chrono-icu', title: 'Body clock on the ward', shortTitle: 'ICU', canExport: true,
    dashboards: [{ ...RHYTHM, id: 'chrono-icu-rhythm', title: 'Vital signs' }, { ...REGULARITY, id: 'chrono-icu-map', title: 'Rhythm map' }],
  });
  answers['GET /api/plugins'] = { body: { plugins: [plugin(), icu] } };
  showButton();
  await userEvent.click(await screen.findByRole('button', { name: 'Wearable' }));
  expect(within(screen.getByRole('region', { name: 'Body clock' })).queryByText('Vital signs')).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: 'ICU' }));
  const menu = screen.getByRole('region', { name: 'Body clock on the ward' });
  expect(screen.queryByRole('region', { name: 'Body clock' })).toBeNull();
  expect(within(menu).queryByText('Daily rhythm')).toBeNull();
  expect(within(menu).getByRole('link', { name: 'Settings and export' })).toHaveAttribute('href', '/plugins#plugin-chrono-icu');
  await userEvent.keyboard('{Escape}');
  expect(screen.queryByRole('region')).toBeNull();
  expect(screen.getByRole('button', { name: 'ICU' })).toHaveFocus();

  await userEvent.click(screen.getByRole('button', { name: 'ICU' }));
  await userEvent.click(screen.getByRole('button', { name: /Vital signs/ }));
  const tabs = within(screen.getByRole('dialog')).getByRole('group', { name: 'Analysis' });
  expect(within(tabs).getAllByRole('button').map((tab) => tab.textContent)).toEqual(['Vital signs', 'Rhythm map']);
});

test('a page of the plugin is sandboxed and gets the data only after it has asked, as itself', async () => {
  const room = { id: 'chrono-wear-room', title: 'Room', description: 'How does it look?', page: true };
  answers['GET /api/plugins'] = { body: { plugins: [plugin({ dashboards: [RHYTHM, room] })] } };
  answers['POST /api/plugins/chrono-wear/page/chrono-wear-room/data'] = { body: { patient: { age: 70 }, data: { signals: [] } } };
  showButton();
  await userEvent.click(await screen.findByRole('button', { name: 'Wearable' }));
  await userEvent.click(screen.getByRole('button', { name: /Room/ }));
  const dialog = screen.getByRole('dialog', { name: 'Room' });
  expect(within(dialog).queryByRole('group', { name: 'Time range' })).toBeNull();
  const frame = dialog.querySelector('iframe')!;
  expect(frame.getAttribute('src')).toBe('/api/plugins/chrono-wear/page/chrono-wear-room');
  expect(frame.getAttribute('sandbox')).toBe('allow-scripts');
  await waitFor(() => expect(requests.at(-1)!.body).toEqual({ caseToken: 'case-token' }));

  const post = vi.spyOn(frame.contentWindow!, 'postMessage').mockImplementation(() => {});
  fireEvent(window, new MessageEvent('message', { data: { type: 'page-ready' }, source: window }));
  expect(post).not.toHaveBeenCalled();
  fireEvent(window, new MessageEvent('message', { data: { type: 'page-ready' }, source: frame.contentWindow }));
  await waitFor(() => expect(post).toHaveBeenCalledWith({ type: 'platform-data', patient: { age: 70 }, data: { signals: [] } }, '*'));
  expect(post).toHaveBeenCalledWith({ type: 'platform-data', theme: 'light' }, '*');
});

test('a page says why it has no data when the user may not see the patient', async () => {
  const room = { id: 'chrono-wear-room', title: 'Room', description: 'How does it look?', page: true };
  const error = 'You do not have access to the data of this patient.';
  answers['GET /api/plugins'] = { body: { plugins: [plugin({ dashboards: [room] })] } };
  answers['POST /api/plugins/chrono-wear/page/chrono-wear-room/data'] = { status: 403, body: { error } };
  showButton();
  await userEvent.click(await screen.findByRole('button', { name: 'Wearable' }));
  await userEvent.click(screen.getByRole('button', { name: /Room/ }));
  const frame = screen.getByRole('dialog', { name: 'Room' }).querySelector('iframe')!;
  const post = vi.spyOn(frame.contentWindow!, 'postMessage').mockImplementation(() => {});
  fireEvent(window, new MessageEvent('message', { data: { type: 'page-ready' }, source: frame.contentWindow }));
  await waitFor(() => expect(post).toHaveBeenCalledWith({ type: 'platform-data', error }, '*'));
});

test('no button without analyses or when the list cannot be loaded', async () => {
  answers['GET /api/plugins'] = [{ body: { plugins: [plugin({ dashboards: [] })] } }, { status: 503, body: { error: 'down' } }];
  showButton();
  showButton();
  await waitFor(() => expect(requests).toHaveLength(2));
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(screen.queryByRole('button')).toBeNull();
});

const SCHEMA = {
  analyses: [{
    id: 'cosinor-hr', title: 'Daily rhythm, heart rate', description: 'Fits a curve.',
    schema: { properties: {
      minCoverageFraction: { title: 'Wearing time needed', type: 'number', minimum: 0, maximum: 1, default: 0.3, 'x-unit': 'share' },
      imputation: { title: 'Fill gaps', type: 'string', enum: ['NONE', 'LINEAR_SPLINE'], default: 'NONE' },
      minPoints: { title: 'Smallest number of intervals', type: 'integer', minimum: 3, default: 3, 'x-advanced': true },
    } },
  }],
};
const settings = (values: object, changedAt: string | null = null) => ({
  analyses: [{ id: 'cosinor-hr', changedAt, changedBy: changedAt && 'dr.weber@example.test', values: { minCoverageFraction: 0.3, imputation: 'NONE', minPoints: 3, ...values } }],
});

test('settings: only changes are sent, shares are shown in percent, errors stay visible', async () => {
  answers = {
    'GET /api/plugins': { body: { plugins: [plugin({ canConfigure: true })] } },
    'GET /api/plugins/chrono-wear/config/schema': { body: SCHEMA },
    'GET /api/plugins/chrono-wear/config': { body: settings({}) },
    'GET /api/plugins/chrono-wear/config/changes': { body: { data: [{
      changedAt: '2026-12-01T10:00:00Z', analysis: 'cosinor-hr', setting: 'minCoverageFraction', old: '0.5', new: '0.3', changedBy: 'a@example.test',
    }] } },
    'PUT /api/plugins/chrono-wear/config/cosinor-hr': [
      { status: 400, body: { error: 'The server says no.' } },
      { body: settings({ minCoverageFraction: 0.55, imputation: 'LINEAR_SPLINE' }, '2026-12-23T10:00:00Z') },
    ],
    'DELETE /api/plugins/chrono-wear/config/cosinor-hr': { body: settings({}, '2026-12-23T10:01:00Z') },
  };
  show(<PluginSettingsPage />);
  expect(await screen.findByText(/takes effect when a patient's next measurements arrive/)).toBeInTheDocument();
  expect(screen.getByText('3 settings, all at their default')).toBeInTheDocument();
  await userEvent.click(screen.getByText('Earlier changes'));
  fireEvent(screen.getByText('Earlier changes').parentElement!, new Event('toggle')); // in case jsdom does not send it
  expect(await screen.findByText('50 %')).toBeInTheDocument();
  expect(screen.queryByText('Export the results')).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: 'Edit Daily rhythm, heart rate' }));
  expect(screen.getByRole('dialog', { name: 'Daily rhythm, heart rate' })).toBeInTheDocument();
  const coverage = screen.getByLabelText('Wearing time needed');
  expect(coverage).toHaveValue(30);
  const save = screen.getByRole('button', { name: 'Save changes' });
  expect(save).toBeDisabled();

  await userEvent.clear(coverage);
  await userEvent.type(coverage, '55');
  await userEvent.selectOptions(screen.getByLabelText('Fill gaps'), 'Linear spline');
  await userEvent.click(save);
  expect(await screen.findByText('The server says no.')).toBeInTheDocument();
  expect(coverage).toHaveValue(55);
  await userEvent.click(save);
  expect(requests.filter((r) => r.method === 'PUT')[1].body).toEqual({ minCoverageFraction: 0.55, imputation: 'LINEAR_SPLINE' });

  // the dialog closes, and the card shows what is different and who changed it
  expect(await screen.findByText('Daily rhythm, heart rate: the new settings are saved.')).toBeInTheDocument();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.getByText('55 %')).toBeInTheDocument();
  expect(screen.getByText('Linear spline')).toBeInTheDocument();
  expect(screen.getByText(/^Changed by dr\.weber@example\.test/)).toBeInTheDocument();

  await userEvent.click(screen.getByRole('button', { name: 'Edit Daily rhythm, heart rate' }));
  await userEvent.click(screen.getByRole('button', { name: 'Use the default settings' }));
  expect(await screen.findByText('3 settings, all at their default')).toBeInTheDocument();
});

test('settings: the cards of one method stand together', async () => {
  const analyses = ['Cosinor – heart rate', 'Wavelet – heart rate', 'Cosinor – steps', 'Missing data'].map((title, n) => ({ ...SCHEMA.analyses[0], id: `a${n}`, title }));
  answers = {
    'GET /api/plugins': { body: { plugins: [plugin({ canConfigure: true })] } },
    'GET /api/plugins/chrono-wear/config/schema': { body: { analyses } },
    'GET /api/plugins/chrono-wear/config': { body: { analyses: analyses.map(({ id }) => ({ ...settings({}).analyses[0], id })) } },
  };
  show(<PluginSettingsPage />);
  await screen.findByRole('button', { name: 'Edit Missing data' });
  expect(screen.getAllByRole('button', { name: /^Edit / }).map((button) => button.getAttribute('aria-label')))
    .toEqual(['Edit Cosinor – heart rate', 'Edit Cosinor – steps', 'Edit Wavelet – heart rate', 'Edit Missing data']);
});

test('export: the table is a download, the FHIR file is prepared first', async () => {
  answers = {
    'GET /api/plugins': { body: { plugins: [plugin({ canExport: true })] } },
    'GET /api/plugins/chrono-wear/fhir/$export': { status: 202, body: { id: 'job-1' } },
    'GET /api/plugins/chrono-wear/fhir/export/job-1': { body: { output: [{ type: 'Observation' }] } },
  };
  show(<PluginSettingsPage />);
  expect(await screen.findByRole('link', { name: 'Download CSV table' }))
    .toHaveAttribute('href', '/api/plugins/chrono-wear/export/results.csv');
  await userEvent.click(screen.getByRole('button', { name: 'Prepare FHIR file' }));
  expect(await screen.findByRole('link', { name: 'Download FHIR file' }))
    .toHaveAttribute('href', '/api/plugins/chrono-wear/fhir/export/job-1/Observation.ndjson');
});

test('export: of one patient and one analysis', async () => {
  const id = '8bec8899-facd-4a87-9f6e-35475f566afe';
  answers = {
    'GET /api/plugins': { body: { plugins: [plugin({ canExport: true })] } },
    'GET /api/plugins/chrono-wear/config/schema': { body: { analyses: [{ id: 'cosinor', title: 'Daily rhythm', schema: { properties: {} } }] } },
    [`GET /api/plugins/chrono-wear/fhir/$export?patient=${id}&analysis=cosinor`]: { status: 202, body: { id: 'job-1' } },
    'GET /api/plugins/chrono-wear/fhir/export/job-1': { body: { output: [] } },
  };
  show(<PluginSettingsPage />);
  await userEvent.selectOptions(await screen.findByRole('combobox', { name: 'Analysis' }), 'Daily rhythm');
  const patient = screen.getByRole('textbox', { name: 'Patient ID' });
  await userEvent.type(patient, id.slice(0, 8));
  expect(screen.getByText(/This is not a patient ID/)).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Download CSV table' })).toBeNull();
  await userEvent.type(patient, id.slice(8));
  expect(screen.getByRole('link', { name: 'Download CSV table' }))
    .toHaveAttribute('href', `/api/plugins/chrono-wear/export/results.csv?patient=${id}&analysis=cosinor`);
  await userEvent.click(screen.getByRole('button', { name: 'Prepare FHIR file' }));
  expect(await screen.findByText('There are no results for this choice.')).toBeInTheDocument();
});

test('someone without rights is told so', async () => {
  answers['GET /api/plugins'] = { body: { plugins: [plugin()] } };
  show(<PluginSettingsPage />);
  expect(await screen.findByText(/Your account cannot change or export any analysis/)).toBeInTheDocument();
});

test('settings: one section per plugin with its version, also for a plugin without settings', async () => {
  const fixed = plugin({ name: 'chrono-icu', title: 'On the ward', version: 'a'.repeat(40), hasApi: false });
  answers['GET /api/plugins'] = { body: { plugins: [plugin({ canExport: true }), fixed] } };
  show(<PluginSettingsPage />);
  const wear = await screen.findByRole('region', { name: 'Body clock' });
  expect(within(wear).getByText('chrono-wear, version v0.1.0')).toBeInTheDocument();
  const ward = screen.getByRole('region', { name: 'On the ward' });
  expect(within(ward).getByText('chrono-icu, version aaaaaaa')).toBeInTheDocument();
  expect(within(ward).getByText(/fixed when it is installed/)).toBeInTheDocument();
  expect(requests.map((request) => request.path)).toEqual(['/api/plugins', '/api/plugins/chrono-wear/config/schema']);
});

test('says why the buttons of the plugins are missing', async () => {
  answers['GET /api/plugins'] = { status: 502, body: { error: 'Bad gateway' } };
  showButton();
  expect(await screen.findByText(/their list could not be loaded/)).toBeInTheDocument();
  expect(screen.queryByRole('button')).toBeNull();
});

test('says so when a page of the plugin does not answer', async () => {
  answers['POST /api/plugins/chrono-wear/page/room/data'] = { body: { data: 1 } };
  vi.useFakeTimers();
  try {
    show(<PluginPage plugin="chrono-wear" id="room" title="Room" caseToken="case-token" live={false} />);
    expect(screen.getByText('Loading…')).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(15_000));
    expect(screen.getByText(/The plugin did not answer/)).toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});

test('says so when the case has no token, but not while it is loading', async () => {
  answers['GET /api/plugins'] = { body: { plugins: [plugin()] } };
  const element = (caseToken: string | null | undefined) => (
    <MemoryRouter>
      <ThemeProvider>
        <AnalysisButtons caseToken={caseToken} patientLabel="Max M." />
      </ThemeProvider>
    </MemoryRouter>
  );
  const { rerender } = render(element(undefined));
  await waitFor(() => expect(requests).toHaveLength(1));
  expect(screen.queryByRole('status')).toBeNull();
  rerender(element(null));
  expect(await screen.findByText(/no access token/)).toBeInTheDocument();
});

test('gives the reason of the platform when a page of the plugin is not available', async () => {
  answers['POST /api/plugins/chrono-wear/page/room/data'] = { status: 502, body: { error: 'Body clock is not available at the moment.' } };
  show(<PluginPage plugin="chrono-wear" id="room" title="Room" caseToken="case-token" live={false} />);
  expect(await screen.findByText(/Body clock is not available at the moment/)).toBeInTheDocument();
});
