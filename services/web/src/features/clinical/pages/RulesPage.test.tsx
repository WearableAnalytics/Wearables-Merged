import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { RulesPage } from './RulesPage';
import reports from '@fixtures/scheduler/reports.json';
import type { Report } from '../types';
import { mockScheduler } from './scheduler.mock';

vi.mock('../api', async (importOriginal) => (await import('./scheduler.mock')).schedulerMockFactory(importOriginal as never));
const { schedulerApi } = await import('../api');
const api = vi.mocked(schedulerApi);

beforeEach(() => mockScheduler(api as never));

const openRule = async () => {
  render(<MemoryRouter initialEntries={['/clinical/rules?rule=1']}><RulesPage /></MemoryRouter>);
  return screen.findByRole('list', { name: 'Rule facts' });
};

describe('a rule', () => {
  test('shows its state, group and next report', async () => {
    await openRule();
    const facts = screen.getByRole('list', { name: 'Rule facts' });
    expect(facts).toHaveTextContent('Active');
    expect(facts).toHaveTextContent('Ward 3B (5 patients)');
    expect(facts).toHaveTextContent('15 Mar, 14:30');
  });

  test('lists who changed it and when', async () => {
    await openRule();
    const changes = await screen.findByRole('list', { name: 'Changes' });
    const lines = within(changes).getAllByRole('listitem').map((li) => li.textContent);
    expect(lines).toEqual([
      expect.stringMatching(/Ran a report by hand \(dr\.weber@example\.test, 15 Mar, 09:12\)/),
      expect.stringMatching(/Muted until 15 Mar, 02:30 \(dr\.okafor@example\.test, 14 Mar, 18:30\)/),
      expect.stringMatching(/Activated \(dr\.weber@example\.test, 12 Mar, 06:30\)/),
    ]);
  });

  test('can be paused', async () => {
    const user = userEvent.setup();
    await openRule();
    await user.click(screen.getByRole('button', { name: 'Pause' }));
    expect(api.act).toHaveBeenCalledWith(1, 'pause');
    expect(await screen.findByRole('status')).toHaveTextContent('Rule paused.');
  });

  test('can be muted for eight hours', async () => {
    vi.useFakeTimers({ now: new Date('2026-03-15T06:00:00Z'), shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await openRule();
    await user.click(screen.getByRole('button', { name: 'Mute for 8 hours' }));
    expect(api.mute).toHaveBeenCalledWith(1, '2026-03-15T14:00:00.000Z');
    vi.useRealTimers();
  });

  test('can run now, as a report without notifications', async () => {
    const user = userEvent.setup();
    await openRule();
    await user.click(screen.getByRole('button', { name: /Run now/ }));
    expect(api.runNow).toHaveBeenCalledWith(1);
  });

  test('shows the report of a run now once it is done, without reloading', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const history = reports as Report[];
    const done = { ...structuredClone(history[0]), task_id: 400 };
    api.reports
      .mockResolvedValueOnce(history)
      .mockResolvedValueOnce([{ ...done, status: 'processing', output: null }, ...history])
      .mockResolvedValue([done, ...history]);
    await openRule();
    await user.click(screen.getByRole('button', { name: /Run now/ }));
    expect(await screen.findByRole('status')).toHaveTextContent('Review started');
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(await screen.findByRole('status')).toHaveTextContent('The review is done');
    expect(api.reports.mock.calls.length).toBeGreaterThanOrEqual(3);
    vi.useRealTimers();
  });

  test('says so when the patient groups cannot be loaded', async () => {
    api.cohorts.mockRejectedValue(new Error('The scheduler API is unavailable'));
    await openRule();
    expect(await screen.findByRole('status')).toHaveTextContent('Patient groups could not be loaded: The scheduler API is unavailable');
  });
});

describe('the editor', () => {
  test('creates a draft rule from the form', async () => {
    const user = userEvent.setup();
    render(<MemoryRouter initialEntries={['/clinical/rules?rule=new']}><RulesPage /></MemoryRouter>);
    const form = await screen.findByRole('form', { name: 'New watch rule' });
    await user.type(within(form).getByLabelText('Name'), 'Fever watch');
    await user.click(within(form).getByRole('button', { name: 'Create rule (as draft)' }));
    expect(api.createRule).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'watch_rule', name: 'Fever watch', cohort_id: 1, metrics: ['rhr'],
      expect: { match: 'any', min_coverage: 0.6, conditions: [{ signal: 'rhr', op: '>=', z: 2, value: null, persistence_nights: 2 }] },
      schedule: { timezone: 'Europe/Berlin', shifts: ['07:00', '15:00', '23:00'], lead_minutes: 30 },
    }));
  });

  test('refuses shift starts that are not HH:MM', async () => {
    const user = userEvent.setup();
    render(<MemoryRouter initialEntries={['/clinical/rules?rule=new']}><RulesPage /></MemoryRouter>);
    const form = await screen.findByRole('form', { name: 'New watch rule' });
    await user.type(within(form).getByLabelText('Name'), 'X');
    const shifts = within(form).getByLabelText('Shift starts');
    await user.clear(shifts);
    await user.type(shifts, '7 am');
    await user.click(within(form).getByRole('button', { name: 'Create rule (as draft)' }));
    expect(within(form).getByRole('alert')).toHaveTextContent('HH:MM');
    expect(api.createRule).not.toHaveBeenCalled();
  });

  test('editing saves a new version of the same rule', async () => {
    const user = userEvent.setup();
    await openRule();
    await user.click(screen.getByRole('button', { name: 'Edit' }));
    const form = await screen.findByRole('form', { name: /Edit Infection watch/ });
    await user.click(within(form).getByRole('button', { name: 'Save new version' }));
    expect(api.saveRule).toHaveBeenCalledWith(1, expect.objectContaining({ name: 'Infection watch' }));
  });
});
