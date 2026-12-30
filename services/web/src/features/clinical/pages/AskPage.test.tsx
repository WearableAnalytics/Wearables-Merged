import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import patients from '@fixtures/web/patients.json';
import tasks from '@fixtures/web/tasks.json';
import flu from '@fixtures/web/task_explain_progressive_flu.json';
import stable from '@fixtures/web/task_explain_stable_control.json';
import failed from '@fixtures/web/task_failed.json';
import pending from '@fixtures/web/task_pending.json';
import created from '@fixtures/web/chat_created.json';
import type { ExplainTask, TaskSummary } from '../types';
import { AskPage } from './AskPage';

vi.mock('../api', async (importOriginal) => {
  const real = await importOriginal<typeof import('../api')>();
  return { ...real, chatApi: { patients: vi.fn(), ask: vi.fn(), tasks: vi.fn(), task: vi.fn() } };
});
const { chatApi } = await import('../api');
const api = vi.mocked(chatApi);

const FLU = patients.find((p) => p.display_name === 'P-010')!;
const asTask = (t: unknown) => t as ExplainTask;

beforeEach(() => {
  api.patients.mockResolvedValue(patients);
  api.tasks.mockResolvedValue(tasks as TaskSummary[]);
  api.task.mockResolvedValue(asTask(flu));
});

const renderPage = (entry = '/clinical/ask') =>
  render(
    <MemoryRouter initialEntries={[entry]}>
      <AskPage />
    </MemoryRouter>,
  );

describe('the form', () => {
  test('choosing a patient fills in the last seven nights with data', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.selectOptions(await screen.findByLabelText('Patient'), FLU.patient_id);
    expect(screen.getByLabelText('From')).toHaveValue('2026-03-08');
    expect(screen.getByLabelText('To')).toHaveValue('2026-03-14');
  });

  test('refuses more than 14 nights before sending anything', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.selectOptions(await screen.findByLabelText('Patient'), FLU.patient_id);
    await user.clear(screen.getByLabelText('From'));
    await user.type(screen.getByLabelText('From'), '2026-02-01');
    await user.type(screen.getByLabelText('Question'), 'Better?');
    await user.click(screen.getByRole('button', { name: 'Send question' }));
    expect(screen.getByRole('alert')).toHaveTextContent('at most 14 nights');
    expect(api.ask).not.toHaveBeenCalled();
  });

  test('opening an earlier question brings its patient and nights back into the form', async () => {
    const user = userEvent.setup();
    renderPage();
    const recent = await screen.findByRole('list', { name: 'Recent questions' });
    await user.click(within(recent).getAllByRole('button')[0]);
    await screen.findByRole('heading', { name: 'P-010' });
    expect(screen.getByLabelText('Patient')).toHaveValue(FLU.patient_id);
    expect(screen.getByLabelText('From')).toHaveValue('2026-03-08');
    expect(screen.getByLabelText('To')).toHaveValue('2026-03-14');
  });
});

describe('asking', () => {
  test('sends the question, waits for the worker and shows the answer', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    api.ask.mockResolvedValue(created);
    api.task.mockResolvedValueOnce(asTask(pending)).mockResolvedValue(asTask(flu));
    renderPage();
    await user.selectOptions(await screen.findByLabelText('Patient'), FLU.patient_id);
    await user.type(screen.getByLabelText('Question'), 'Is it getting worse?');
    await user.click(screen.getByRole('button', { name: 'Send question' }));

    expect(api.ask).toHaveBeenCalledWith({
      text: 'Is it getting worse?', patient_id: FLU.patient_id, start: '2026-03-08', end: '2026-03-14',
    });
    expect(await screen.findByText(/In the queue/)).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(2000));
    expect(await screen.findByRole('heading', { name: 'P-010' })).toBeInTheDocument();
    vi.useRealTimers();
  });
});

describe('waiting for an answer', () => {
  test('a network hiccup does not stop following the question', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.task
      .mockResolvedValueOnce(asTask(pending))
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValue(asTask(flu));
    renderPage(`/clinical/ask?task=${flu.task_id}`);
    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(await screen.findByRole('heading', { name: 'P-010' })).toBeInTheDocument();
    expect(screen.queryByText(/Failed to fetch/)).not.toBeInTheDocument();
    vi.useRealTimers();
  });

  test('an answer the server refuses is shown at once, without retrying', async () => {
    const { ApiError } = await import('../api');
    api.task.mockRejectedValue(new ApiError(404, 'no task 999'));
    renderPage('/clinical/ask?task=999');
    expect(await screen.findByText(/no task 999/)).toBeInTheDocument();
    expect(api.task).toHaveBeenCalledTimes(1);
  });

  test('gives up after several failures in a row and says why', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.task.mockRejectedValue(new TypeError('Failed to fetch'));
    renderPage(`/clinical/ask?task=${flu.task_id}`);
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(await screen.findByText(/Failed to fetch/)).toBeInTheDocument();
    vi.useRealTimers();
  });
});

describe('the answer', () => {
  const openFlu = async () => {
    renderPage(`/clinical/ask?task=${flu.task_id}`);
    return screen.findByRole('heading', { name: 'P-010' });
  };

  test('starts with a conclusion built from the values, above the AI summary', async () => {
    await openFlu();
    const headline = screen.getByTestId('headline');
    expect(headline).toHaveTextContent(/^Since Wed 11 Mar, \d+ of 12 measurements deviate/);
    const summary = screen.getByRole('region', { name: 'AI summary' });
    expect(headline.compareDocumentPosition(summary) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  test('the AI summary cites values by name and date, and a citation marks its cell', async () => {
    const user = userEvent.setup();
    await openFlu();
    const summary = screen.getByRole('region', { name: 'AI summary' });
    expect(summary).not.toHaveTextContent(/\b[dsc]\d*:\w+/);
    await user.click(within(summary).getByRole('button', { name: 'Resting heart rate, 11 Mar' }));
    const cell = screen.getByTestId('cell-d3:rhr');
    expect(cell).toHaveAttribute('data-cited', 'true');
  });

  test('a made-up citation is struck through and says so', async () => {
    const withInvalid = structuredClone(flu);
    withInvalid.output.summary.text += ' [d9:invented]';
    (withInvalid.output.summary as { invalid_cited_ids: string[] }).invalid_cited_ids = ['d9:invented'];
    api.task.mockResolvedValue(asTask(withInvalid));
    await openFlu();
    const made = screen.getByText('Not in the data');
    expect(made.tagName).toBe('S');
    expect(made).toHaveAttribute('title', expect.stringMatching(/made this reference up/));
  });

  test('normal cells show the value only; deviating cells also show the distance from baseline', async () => {
    await openFlu();
    expect(screen.getByTestId('cell-d6:rhr')).toHaveTextContent(/^62$/);
    expect(screen.getByTestId('cell-d3:rhr')).toHaveTextContent('+2.0 SD');
  });

  test('a stable patient gets the calm conclusion and the note', async () => {
    api.task.mockResolvedValue(asTask(stable));
    renderPage(`/clinical/ask?task=${stable.task_id}`);
    expect(await screen.findByTestId('headline')).toHaveTextContent(/^No measurement deviates/);
  });

  test('a failed task says what happened and what to do', async () => {
    api.task.mockResolvedValue(asTask(failed));
    renderPage(`/clinical/ask?task=${failed.task_id}`);
    expect(await screen.findByText(/No answer: APIConnectionError/)).toBeInTheDocument();
  });

  test('never shows an internal id or an ISO date', async () => {
    await openFlu();
    const text = document.body.textContent ?? '';
    expect(text).not.toMatch(/\b[dsc]\d*:\w+/);
    expect(text).not.toMatch(/\d{4}-\d{2}-\d{2}/);
  });
});

describe('recent questions', () => {
  test('each line names the patient, the nights, the state and the time', async () => {
    renderPage();
    const recent = await screen.findByRole('list', { name: 'Recent questions' });
    const first = within(recent).getAllByRole('button')[0];
    expect(first).toHaveTextContent('P-010');
    expect(first).toHaveTextContent('Sun 8 Mar – Sat 14 Mar');
    expect(first).toHaveTextContent('Waiting');
  });
});

void waitFor;
