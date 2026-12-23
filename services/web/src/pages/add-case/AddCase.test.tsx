import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { defaultApi } from '@/api/defaultApi';
import { ResponseError } from '@/api/openapi-client/runtime';
import { ActiveCaseProvider } from '@/lib/activeCase';
import { AddCasePage } from './AddCase';

const found = {
  hospitalCaseId: 'TEST-1',
  firstName: 'Erika',
  lastName: 'Musterfrau',
  birthDate: new Date('1964-08-12'),
  patientNumber: '900001',
  sex: 'female' as const,
};
const failure = (status: number, body: unknown) =>
  new ResponseError(new Response(typeof body === 'string' ? body : JSON.stringify(body), { status }));

const searchFor = async (id = 'TEST-1') => {
  render(
    <MemoryRouter>
      <ActiveCaseProvider>
        <AddCasePage />
      </ActiveCaseProvider>
    </MemoryRouter>,
  );
  await userEvent.type(screen.getByLabelText(/hospital case by id/i), `${id}{enter}`);
};
const expectError = (message: RegExp) =>
  vi.waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(message));

const spies = () => ({
  search: vi.spyOn(defaultApi, 'hospitalCasesHospitalCaseIdGet').mockResolvedValue(found),
  create: vi.spyOn(defaultApi, 'casesFromHospitalCasePost'),
});
let { search, create } = {} as ReturnType<typeof spies>;
beforeEach(() => {
  ({ search, create } = spies());
});

describe('adding a case', () => {
  test('shows patient number and sex, and accepts letters in the case number', async () => {
    await searchFor();
    expect(await screen.findByText('900001')).toBeInTheDocument();
    expect(screen.getByText('Female')).toBeInTheDocument();
    expect(search).toHaveBeenCalledWith({ hospitalCaseId: 'TEST-1' });
    expect(screen.getByLabelText(/hospital case by id/i)).toHaveAttribute('inputmode', 'text');
  });

  test('shows a missing birth date and sex as unknown', async () => {
    search.mockResolvedValue({ ...found, birthDate: undefined, sex: undefined });
    await searchFor();
    expect(await screen.findAllByText('Unknown')).toHaveLength(2);
  });

  test.each([
    [429, { retryAfterSeconds: 61 }, /10 different case numbers.*in 2 minutes/],
    [429, { retryAfterSeconds: 5 }, /in 1 minute\./],
    [429, 'proxy page', /try again later/],
    [400, {}, /not a valid case number/],
    [404, {}, /No case found/],
    [502, { code: 'HOSPITAL_CASE_INCOMPLETE' }, /patient data is incomplete/],
    [502, { code: 'HOSPITAL_CASE_AMBIGUOUS' }, /exactly one patient/],
    [502, 'Bad Gateway', /not available/],
    [503, {}, /temporarily unavailable/],
    [504, {}, /did not answer in time/],
    [500, {}, /Unable to look up the case/],
  ])('explains a search that fails with %i %j', async (status, body, message) => {
    search.mockImplementation(async () => {
      throw failure(status, body);
    });
    await searchFor();
    await expectError(message);
    await userEvent.click(screen.getByRole('button', { name: 'Search' }));
    await vi.waitFor(() => expect(search).toHaveBeenCalledTimes(2));
    await expectError(message);
  });

  test('explains the limit when adding fails too', async () => {
    create.mockRejectedValue(failure(429, { retryAfterSeconds: 600 }));
    await searchFor();
    await userEvent.click(await screen.findByRole('button', { name: /add case to system/i }));
    await expectError(/in 10 minutes/);
  });
});
