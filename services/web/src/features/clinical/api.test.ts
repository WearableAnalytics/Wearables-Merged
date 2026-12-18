import { beforeEach, describe, expect, test, vi } from 'vitest';
import rejected from '@fixtures/web/chat_rejected.json';
import { AUTH_SESSION_EXPIRED_EVENT } from '@/lib/authSession';
import { ApiError, chatApi, schedulerApi } from './api';

const fetchMock = vi.fn();
const reply = (status: number, body: unknown) =>
  fetchMock.mockResolvedValueOnce(new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } }));

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
});

describe('requests go through the BFF with the session cookie', () => {
  test('chat paths live under /api/clinical/chat', async () => {
    reply(200, []);
    await chatApi.tasks();
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/clinical/chat/tasks?trigger=chat&template=patient_explain&limit=20');
    expect(init.credentials).toBe('include');
  });

  test('asking sends the question without a user name; the BFF adds it from the session', async () => {
    reply(201, { task_id: 1 });
    await chatApi.ask({ text: 'Why?', patient_id: 'p', start: '2026-03-08', end: '2026-03-14' });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/clinical/chat/chat');
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body)).toEqual({ text: 'Why?', patient_id: 'p', start: '2026-03-08', end: '2026-03-14' });
  });

  test('scheduler actions live under /api/clinical/scheduler', async () => {
    reply(200, {});
    await schedulerApi.act(3, 'pause');
    expect(fetchMock.mock.calls[0][0]).toBe('/api/clinical/scheduler/rules/3/pause');
  });
});

describe('errors carry a readable message', () => {
  test('the API detail', async () => {
    reply(400, rejected);
    await expect(chatApi.patients()).rejects.toEqual(new ApiError(400, rejected.detail));
  });

  test('a validation list', async () => {
    reply(422, { detail: [{ loc: ['body', 'start'], msg: 'invalid date' }] });
    await expect(chatApi.patients()).rejects.toThrow('start: invalid date');
  });

  test('a BFF error', async () => {
    reply(503, { error: 'Clinical API unavailable' });
    await expect(chatApi.patients()).rejects.toThrow('Clinical API unavailable');
  });

  test('an expired session signs the user out', async () => {
    const expired = vi.fn();
    window.addEventListener(AUTH_SESSION_EXPIRED_EVENT, expired);
    reply(401, { error: 'Authentication required' });
    await expect(chatApi.patients()).rejects.toBeInstanceOf(ApiError);
    expect(expired).toHaveBeenCalledOnce();
    window.removeEventListener(AUTH_SESSION_EXPIRED_EVENT, expired);
  });
});
