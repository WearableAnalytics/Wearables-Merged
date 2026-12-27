import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { HandoverPage } from './HandoverPage';
import { mockScheduler } from './scheduler.mock';

vi.mock('../api', async (importOriginal) => (await import('./scheduler.mock')).schedulerMockFactory(importOriginal as never));
const { schedulerApi } = await import('../api');

beforeEach(() => mockScheduler(vi.mocked(schedulerApi) as never));

const renderPage = async () => {
  render(<MemoryRouter><HandoverPage /></MemoryRouter>);
  return screen.findByRole('heading', { name: 'Infection watch' });
};

const rowOf = (name: string) => screen.getAllByRole('cell', { name: new RegExp(`^${name}`) })[0].closest('tr')!;

describe('the latest report of each active rule', () => {
  test('says when it was made and which nights it covers', async () => {
    await renderPage();
    expect(screen.getByText('Report of 15 Mar, 06:30 for nights up to Sat 14 Mar')).toBeInTheDocument();
  });

  test('each reason is one line with the condition and the values', async () => {
    await renderPage();
    expect(within(rowOf('P-010')).getByText('Resting heart rate ≥ +2 SD, 2 nights in a row: 71 → 77 → 84')).toBeInTheDocument();
  });

  test('missing values are listed with the reasons; unmeasured ones under the patient', async () => {
    await renderPage();
    const rows = screen.getAllByRole('row');
    const withMissing = rows.find((r) => r.textContent?.includes('SpO2 missing on 14 Mar'));
    expect(withMissing).toBeDefined();
    const inTable = screen.getAllByText('Device does not measure: Skin temperature change').map((e) => e.closest('td')).find(Boolean);
    expect(inTable?.textContent).toMatch(/^P-\d{3}/);
  });

  test('a row opens the patient\'s values for the nights of the report', async () => {
    const user = userEvent.setup();
    await renderPage();
    const row = rowOf('P-010');
    await user.click(within(row).getByRole('button', { name: /Show values/ }));
    expect(within(row.nextElementSibling as HTMLElement).getByRole('table')).toBeInTheDocument();
  });

  test('lists the notifications sent', async () => {
    await renderPage();
    const sent = screen.getByRole('region', { name: 'Notifications sent' });
    expect(within(sent).getAllByText('P-010').length).toBeGreaterThan(0);
  });

  test('never shows an internal id or an ISO date', async () => {
    await renderPage();
    const text = document.body.textContent ?? '';
    expect(text).not.toMatch(/\d{4}-\d{2}-\d{2}/);
    expect(text).not.toMatch(/[0-9a-f]{8}-[0-9a-f]{4}-/);
  });
});

describe('without an active rule', () => {
  test('says how to get a report', async () => {
    vi.mocked(schedulerApi.rules).mockResolvedValue([]);
    render(<MemoryRouter><HandoverPage /></MemoryRouter>);
    expect(await screen.findByText(/No active watch rule/)).toBeInTheDocument();
  });
});
