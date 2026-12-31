import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { PatientOverviewOverlay } from './PatientOverviewOverlay';
import { MAX_PATIENTS, useSavedSelection } from './savedSelection';
import type { FetchNewestValues, NewestPoint, NewestValuesCase, OverviewCase, Reading } from './types';
import { REFRESH_MS } from './useNewestValues';
import { useOverlayInUrl } from './useOverlayInUrl';

const MINUTE = 60_000;
const STORAGE_KEY = 'wearables.patientOverview.user-1';

const makeCase = (id: string, firstName: string, lastName: string, more: Partial<OverviewCase> = {}): OverviewCase => ({
  caseId: id,
  patientId: `patient-${id}`,
  hospitalCaseId: `9${id}`,
  status: 'active',
  patient: { patientId: `patient-${id}`, firstName, lastName, birthDate: new Date('2000-01-01') },
  ...more,
});

const CASES = [
  makeCase('1', 'Max', 'Muster'),
  makeCase('2', 'Anna', 'Beispiel'),
  makeCase('3', 'Lukas', 'Probe', { status: 'inactive' }),
];

const point = (measurement: string, value: number, age: number): NewestPoint => ({
  measurement,
  timestamp: new Date(Date.now() - age).toISOString(),
  fields: { value, source_platform: 'bluetooth-le', source_device_id: 'Polar 360' },
});

const answer =
  (items: Record<string, NewestPoint[]> = {}): FetchNewestValues =>
  (caseIds) =>
    Promise.resolve({
      generatedAt: new Date().toISOString(),
      cases: caseIds.map((caseId): NewestValuesCase => ({ caseId, status: 'ok', items: items[caseId] ?? [] })),
    });

const noAnswer: FetchNewestValues = () => new Promise(() => {});

// jsdom has no layout and no showModal()
class FakeResizeObserver {
  private callback: ResizeObserverCallback;
  constructor(callback: ResizeObserverCallback) {
    this.callback = callback;
  }
  observe() {
    const entry = { contentRect: { width: 1854, height: 821 } } as ResizeObserverEntry;
    this.callback([entry], this);
  }
  unobserve() {}
  disconnect() {}
}

beforeEach(() => {
  window.localStorage.clear();
  vi.stubGlobal('ResizeObserver', FakeResizeObserver);
  HTMLDialogElement.prototype.showModal = function showModal() {
    this.open = true;
  };
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function Page({ cases, fetchNewest }: { cases: OverviewCase[] | null; fetchNewest: FetchNewestValues }) {
  const [selected, setSelected] = useSavedSelection('user-1');
  const { view, openOverlay, changeView, closeOverlay } = useOverlayInUrl();
  const { pathname, search } = useLocation();
  return (
    <>
      <p data-testid="address">{pathname + search}</p>
      <button onClick={openOverlay}>Patient overview</button>
      {view ? (
        <PatientOverviewOverlay
          cases={cases}
          selected={selected}
          onSelectedChange={setSelected}
          fetchNewest={fetchNewest}
          view={view}
          onViewChange={changeView}
          onClose={closeOverlay}
        />
      ) : null}
    </>
  );
}

type Setup = {
  selected?: string[];
  cases?: OverviewCase[] | null;
  fetchNewest?: FetchNewestValues;
  address?: string;
};

function show({ selected = [], cases = CASES, fetchNewest = answer(), address = '/overview?view=tiles' }: Setup = {}) {
  window.localStorage.setItem(STORAGE_KEY, JSON.stringify(selected));
  return render(
    <MemoryRouter initialEntries={['/before', address]} initialIndex={1}>
      <Page cases={cases} fetchNewest={fetchNewest} />
    </MemoryRouter>,
  );
}

const savedIds = () => JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? '[]') as string[];
const tile = (name: string) => screen.getByRole('heading', { name }).closest('article')!;

test('shows name, birth date, device and only the vitals that exist', async () => {
  show({ selected: ['1'], fetchNewest: answer({ 1: [point('heart-rate', 72, 6 * MINUTE)] }) });
  expect(await screen.findByText('72')).toBeInTheDocument();
  expect(tile('Max Muster')).toHaveTextContent('Max Musterborn 1. Jan 2000Polar 360Heart rate72 bpm6m ago');
  expect(within(tile('Max Muster')).getAllByRole('term')).toHaveLength(1);
  expect(within(tile('Max Muster')).getByRole('link')).toHaveAttribute('href', '/cases/1/dashboard');
});

test('greys out values older than one hour', async () => {
  show({
    selected: ['1'],
    fetchNewest: answer({ 1: [point('heart-rate', 72, 59 * MINUTE), point('blood-oxygen', 97, 61 * MINUTE)] }),
  });
  expect((await screen.findByText('97')).closest('[data-old]')).toBeInTheDocument();
  expect(screen.getByText('72').closest('[data-old]')).toBeNull();
  // Only recent values have the colour of their vital
  expect(screen.getByText('72').parentElement).toHaveClass('text-green-700');
  expect(screen.getByText('97').parentElement?.className).not.toMatch(/text-cyan/);
});

test('shows the heart rate of the last hour as a line', async () => {
  const readings = [58, 34, 6].map((minutes, i): Reading => [(Date.now() - minutes * MINUTE) / 1000, 70 + i]);
  show({
    selected: ['1', '2'],
    fetchNewest: answer({
      1: [{ ...point('heart-rate', 72, 6 * MINUTE), lastHour: readings }],
      2: [point('heart-rate', 80, 6 * MINUTE)],
    }),
  });
  expect(await screen.findByRole('img', { name: 'Last hour: 70 to 72 bpm' })).toBeInTheDocument();
  expect(within(tile('Anna Beispiel')).queryByRole('img')).not.toBeInTheDocument();
});

test('says so if there are no vitals', async () => {
  show({ selected: ['1'] });
  expect(await screen.findByText('No vitals in the last 7 days')).toBeInTheDocument();
});

test('shows the names while the values load', () => {
  show({ selected: ['1'], fetchNewest: noAnswer });
  expect(tile('Max Muster')).toHaveAttribute('aria-busy', 'true');
});

test('does not call a case gone while the patients load', () => {
  show({ selected: ['1'], cases: null, fetchNewest: noAnswer });
  expect(screen.queryByText('This case is no longer available')).not.toBeInTheDocument();
});

test('keeps the values without a connection, and their ages keep counting', async () => {
  vi.useFakeTimers();
  const fetchNewest = vi.fn(answer({ 1: [point('heart-rate', 72, 50 * MINUTE)] }));
  show({ selected: ['1'], fetchNewest });
  await act(() => vi.advanceTimersByTimeAsync(0));
  expect(screen.getByText('50m ago')).toBeInTheDocument();
  expect(screen.getByText('72').closest('[data-old]')).toBeNull();

  fetchNewest.mockRejectedValue(new Error('offline'));
  await act(() => vi.advanceTimersByTimeAsync(REFRESH_MS));
  const banner = screen.getByText(/^Connection lost since \d\d:\d\d$/).textContent!;
  await act(() => vi.advanceTimersByTimeAsync(20 * MINUTE));
  expect(screen.getByText(/^Connection lost/)).toHaveTextContent(banner);
  expect(screen.getByText('72').closest('[data-old]')).toHaveTextContent('1h ago');

  fetchNewest.mockImplementation(answer({ 1: [point('heart-rate', 80, MINUTE)] }));
  await act(() => vi.advanceTimersByTimeAsync(REFRESH_MS));
  expect(screen.getByText('80')).toBeInTheDocument();
  expect(screen.queryByText(/^Connection lost/)).not.toBeInTheDocument();
});

test('a server that does not answer counts as connection lost', async () => {
  vi.useFakeTimers();
  show({ selected: ['1'], fetchNewest: noAnswer });
  await act(() => vi.advanceTimersByTimeAsync(REFRESH_MS));
  expect(screen.getByText(/^Connection lost since/)).toBeInTheDocument();
});

test('asks for nothing while the tab is hidden', async () => {
  vi.useFakeTimers();
  const fetchNewest = vi.fn(answer());
  show({ selected: ['1'], fetchNewest });
  await act(() => vi.advanceTimersByTimeAsync(0));
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
  await act(() => vi.advanceTimersByTimeAsync(5 * REFRESH_MS));
  expect(fetchNewest).toHaveBeenCalledTimes(1);
  hidden.mockReturnValue(false);
  await act(async () => void document.dispatchEvent(new Event('visibilitychange')));
  expect(fetchNewest).toHaveBeenCalledTimes(2);
});

test('updates once per minute, only while that is switched on', async () => {
  vi.useFakeTimers();
  const fetchNewest = vi.fn(answer());
  const { unmount } = show({ selected: ['1'], fetchNewest });
  await act(() => vi.advanceTimersByTimeAsync(3 * MINUTE));
  expect(fetchNewest).toHaveBeenCalledTimes(4);

  const autoUpdate = screen.getByRole('switch', { name: 'Update every minute' });
  expect(autoUpdate).toBeChecked();
  expect(screen.queryByRole('button', { name: 'Update now' })).not.toBeInTheDocument();
  fireEvent.click(autoUpdate);
  await act(() => vi.advanceTimersByTimeAsync(10 * MINUTE));
  expect(fetchNewest).toHaveBeenCalledTimes(4);

  fireEvent.click(screen.getByRole('button', { name: 'Update now' }));
  await act(() => vi.advanceTimersByTimeAsync(0));
  expect(fetchNewest).toHaveBeenCalledTimes(5);

  // Remembered. Opening the view still asks once
  unmount();
  show({ selected: ['1'], fetchNewest });
  await act(() => vi.advanceTimersByTimeAsync(10 * MINUTE));
  expect(screen.getByRole('switch')).not.toBeChecked();
  expect(fetchNewest).toHaveBeenCalledTimes(6);

  // Switching on asks at once
  fireEvent.click(screen.getByRole('switch'));
  await act(() => vi.advanceTimersByTimeAsync(0));
  expect(fetchNewest).toHaveBeenCalledTimes(7);
  await act(() => vi.advanceTimersByTimeAsync(MINUTE));
  expect(fetchNewest).toHaveBeenCalledTimes(8);
});

test('says so if an update fails while auto-update is off', async () => {
  vi.useFakeTimers();
  window.localStorage.setItem('wearables.patientOverview.autoUpdate', 'off');
  show({ selected: ['1'], fetchNewest: noAnswer });
  await act(() => vi.advanceTimersByTimeAsync(MINUTE));
  expect(screen.getByText(/^Connection lost since/)).toBeInTheDocument();
});

test('a case that is gone can be removed', async () => {
  const user = userEvent.setup();
  const fetchNewest: FetchNewestValues = () =>
    Promise.resolve({ generatedAt: new Date().toISOString(), cases: [{ caseId: '1', status: 'not_found' }] });
  show({ selected: ['1', 'gone'], fetchNewest });
  await waitFor(() => expect(screen.getAllByText('This case is no longer available')).toHaveLength(2));
  await user.click(screen.getByRole('button', { name: 'Remove Unknown patient' }));
  expect(savedIds()).toEqual(['1']);
});

test('shows the settings first, then the view', async () => {
  const user = userEvent.setup();
  const fetchNewest = vi.fn(answer());
  show({ selected: ['1'], fetchNewest, address: '/overview?tab=a' });
  await user.click(screen.getByRole('button', { name: 'Patient overview' }));
  expect(screen.getByTestId('address').textContent).toBe('/overview?tab=a&view=settings');
  expect(screen.getByRole('checkbox', { name: /Max Muster/ })).toBeChecked();
  expect(screen.queryByRole('article')).not.toBeInTheDocument();
  expect(fetchNewest).not.toHaveBeenCalled();

  expect(screen.getByRole('button', { name: 'Show 1 patient' })).toHaveFocus();
  await user.keyboard('{Enter}');
  expect(tile('Max Muster')).toBeInTheDocument();
  expect(screen.getByTestId('address').textContent).toBe('/overview?tab=a&view=tiles');
  expect(screen.getByRole('button', { name: 'Settings' })).toHaveFocus();
});

test('shows the settings if nobody is chosen', () => {
  show();
  expect(screen.getByTestId('address').textContent).toBe('/overview?view=settings');
  expect(screen.getByRole('searchbox')).toHaveFocus();
  expect(screen.getByRole('button', { name: 'Show patients' })).toBeDisabled();
});

test('search and filter keep the ticks', async () => {
  const user = userEvent.setup();
  show();
  const search = screen.getByRole('searchbox', { name: 'Search name or case ID' });
  await user.type(search, 'muster');
  await user.click(screen.getByRole('checkbox', { name: /Max Muster/ }));

  await user.clear(search);
  await user.type(search, '92'); // hospital case ID
  expect(screen.getByRole('checkbox', { name: /Max Muster/ })).toBeChecked();
  await user.click(screen.getByRole('checkbox', { name: /Anna Beispiel/ }));

  await user.clear(search);
  await user.click(screen.getByRole('button', { name: 'Inactive' }));
  expect(screen.getAllByRole('checkbox', { checked: true })).toHaveLength(2);
  expect(screen.getByRole('checkbox', { checked: false })).toHaveAccessibleName(/Lukas Probe/);
  expect(savedIds()).toEqual(['1', '2']);

  await user.click(screen.getByRole('checkbox', { name: /Max Muster/ }));
  expect(savedIds()).toEqual(['2']);
  await user.click(screen.getByRole('button', { name: 'Show 1 patient' }));
  expect(tile('Anna Beispiel')).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: 'Max Muster' })).not.toBeInTheDocument();
});

test('changes the order and keeps the keyboard focus', async () => {
  const user = userEvent.setup();
  show({ selected: ['1', '2', '3'] });
  await user.click(screen.getByRole('button', { name: 'Settings' }));
  await user.click(screen.getByRole('button', { name: 'Move Max Muster down' }));
  expect(savedIds()).toEqual(['2', '1', '3']);
  expect(screen.getByRole('button', { name: 'Move Max Muster down' })).toHaveFocus();
  await user.keyboard('{Enter}{Enter}');
  expect(savedIds()).toEqual(['2', '3', '1']);

  await user.click(screen.getByRole('checkbox', { name: /Anna Beispiel/ }));
  expect(screen.getByRole('checkbox', { name: /Lukas Probe/ })).toHaveFocus();
  await user.click(screen.getByRole('button', { name: 'Clear all' }));
  expect(savedIds()).toEqual([]);
});

test('adds all found patients up to the limit', async () => {
  const user = userEvent.setup();
  const many = Array.from({ length: 70 }, (_, i) => makeCase(String(i + 100), 'Test', `Person ${i}`));
  show({ cases: [...CASES, ...many] });
  await user.type(screen.getByRole('searchbox'), 'beispiel');
  await user.click(screen.getByRole('button', { name: 'Add all 1 found' }));
  await user.clear(screen.getByRole('searchbox'));
  await user.click(screen.getByRole('button', { name: 'Add first 63 of 72 found' }));
  expect(savedIds()).toHaveLength(MAX_PATIENTS);
  expect(savedIds()[0]).toBe('2');
  for (const box of screen.getAllByRole('checkbox', { checked: false })) expect(box).toBeDisabled();
  expect(screen.getByText(/The limit of 64 patients is reached/)).toBeInTheDocument();
});

test('tells two cases of one patient apart', () => {
  const second = { ...makeCase('4', 'Max', 'Muster'), patientId: 'patient-1' };
  show({ selected: ['1', '2', '4'], cases: [...CASES, second] });
  expect(screen.getByText(/Case 91/)).toBeInTheDocument();
  expect(screen.getByText(/Case 94/)).toBeInTheDocument();
  expect(screen.queryByText(/Case 92/)).not.toBeInTheDocument();
});

test('Esc leads from the settings back to the tiles, then closes the overlay', async () => {
  const user = userEvent.setup();
  show({ selected: ['1'] });
  await user.click(screen.getByRole('button', { name: 'Settings' }));
  expect(screen.getByRole('searchbox')).toBeInTheDocument();
  await user.keyboard('{Escape}');
  expect(tile('Max Muster')).toBeInTheDocument();
  await user.keyboard('{Escape}');
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(screen.getByTestId('address').textContent).toBe('/overview');
});

test('Esc in the first settings closes the overlay', async () => {
  const user = userEvent.setup();
  show({ selected: ['1'], address: '/overview?view=settings' });
  await user.keyboard('{Escape}');
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

test('Esc goes back exactly once if the overlay was opened with the button', async () => {
  const user = userEvent.setup();
  show({ selected: ['1'], address: '/overview?tab=a' });
  await user.click(screen.getByRole('button', { name: 'Patient overview' }));
  await user.click(screen.getByRole('button', { name: 'Show 1 patient' }));
  expect(screen.getByTestId('address').textContent).toBe('/overview?tab=a&view=tiles');

  const dialog = screen.getByRole('dialog', { name: 'Patient overview' });
  act(() => {
    fireEvent.keyDown(dialog, { key: 'Escape' });
    fireEvent.keyDown(dialog, { key: 'Escape' });
  });
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(screen.getByTestId('address').textContent).toBe('/overview?tab=a');
  expect(screen.getByRole('button', { name: 'Patient overview' })).toHaveFocus();
});
