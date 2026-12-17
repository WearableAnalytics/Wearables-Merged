import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, expect, test, vi } from 'vitest';
import patients from '@fixtures/scheduler/patients.json';
import { GroupsPage } from './GroupsPage';
import { mockScheduler } from './scheduler.mock';

vi.mock('../api', async (importOriginal) => (await import('./scheduler.mock')).schedulerMockFactory(importOriginal as never));
const { schedulerApi } = await import('../api');
const api = vi.mocked(schedulerApi);

beforeEach(() => mockScheduler(api as never));

test('lists the groups with their patients by name', async () => {
  render(<MemoryRouter><GroupsPage /></MemoryRouter>);
  const row = (await screen.findByText('Ward 3B')).closest('tr')!;
  expect(row).toHaveTextContent('P-010');
});

test('creates a group from a name and chosen patients', async () => {
  const user = userEvent.setup();
  render(<MemoryRouter><GroupsPage /></MemoryRouter>);
  const form = await screen.findByRole('form', { name: 'New patient group' });
  await user.type(within(form).getByLabelText('Name'), 'Night shift');
  await user.click(within(form).getByRole('checkbox', { name: 'P-001' }));
  await user.click(within(form).getByRole('button', { name: 'Create group' }));
  expect(api.createCohort).toHaveBeenCalledWith({ name: 'Night shift', patient_ids: [patients[0].patient_id] });
  expect(await screen.findByText('Night shift')).toBeInTheDocument();
});

test('asks for a name and at least one patient', async () => {
  const user = userEvent.setup();
  render(<MemoryRouter><GroupsPage /></MemoryRouter>);
  const form = await screen.findByRole('form', { name: 'New patient group' });
  await user.click(within(form).getByRole('button', { name: 'Create group' }));
  expect(within(form).getByRole('alert')).toHaveTextContent('Give the group a name.');
  expect(api.createCohort).not.toHaveBeenCalled();
});
