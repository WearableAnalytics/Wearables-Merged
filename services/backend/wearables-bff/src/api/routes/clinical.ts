import express from 'express';
import type { Request, Response } from 'express';
import { logger } from '../../logger.js';

/**
 * The clinician pages' APIs in the llm-worker (chat: questions about one patient; scheduler: watch rules and shift
 * reports), proxied under `${API_PREFIX}/clinical/{chat,scheduler}/...` to `<service URL>/api/...`.
 *
 * Mounted behind the practitioner/admin check. The user's email from the session replaces whatever name the body
 * carries in the field each write endpoint records (who asked, who owns a group, who changed a rule), and the list of
 * chat questions is limited to the user's own.
 */
export type ClinicalUpstreams = { chat?: string; scheduler?: string };
export type ClinicalOptions = { timeoutMs?: number };

const DEFAULT_TIMEOUT_MS = 15_000;

type Service = keyof ClinicalUpstreams;

const PATH = /^\/(chat|scheduler)(\/[A-Za-z0-9_\-/]*)$/;
const METHODS = new Set(['GET', 'POST', 'PUT']);

/** [service, method, path] -> the body field that names the user */
const USER_FIELDS: [Service, string, RegExp, string][] = [
  ['chat', 'POST', /^\/chat$/, 'submitted_by'],
  ['scheduler', 'POST', /^\/cohorts$/, 'owner'],
  ['scheduler', 'POST', /^\/rules$/, 'user'],
  ['scheduler', 'PUT', /^\/rules\/\d+$/, 'user'],
  ['scheduler', 'POST', /^\/rules\/\d+\/(run-now|activate|pause|archive|mute)$/, 'user'],
];

/** [service, path] -> the query parameter that limits a list to the user */
const USER_QUERIES: [Service, RegExp, string][] = [['chat', /^\/tasks$/, 'submitted_by']];

const userField = (service: Service, method: string, path: string) =>
  USER_FIELDS.find(([s, m, p]) => s === service && m === method && p.test(path))?.[3];

function userQuery(service: Service, path: string, url: string, email: string): string {
  const params = new URLSearchParams(url.includes('?') ? url.slice(url.indexOf('?') + 1) : '');
  const name = USER_QUERIES.find(([s, p]) => s === service && p.test(path))?.[2];
  if (name) {
    params.delete(name);
    params.append(name, email);
  }
  const query = params.toString();
  return query ? `?${query}` : '';
}

export function clinicalRouter(upstreams: ClinicalUpstreams, options: ClinicalOptions = {}): express.Router {
  const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  const router = express.Router();

  router.all('/*', async (req: Request, res: Response) => {
    const match = PATH.exec(req.path);
    if (!match || match[2].includes('//')) {
      res.status(404).json({ error: 'Not found' });
      return;
    }
    if (!METHODS.has(req.method)) {
      res.status(405).json({ error: 'Method not allowed' });
      return;
    }
    const service = match[1] as Service;
    const path = match[2];
    const baseUrl = upstreams[service]?.replace(/\/+$/, '');
    if (!baseUrl) {
      res.status(503).json({ error: `The ${service} API is not configured` });
      return;
    }

    let body: string | undefined;
    if (req.method !== 'GET') {
      const payload = { ...((req.body ?? {}) as Record<string, unknown>) };
      const field = userField(service, req.method, path);
      if (field) payload[field] = req.user?.email ?? 'clinician';
      body = JSON.stringify(payload);
    }

    const query = userQuery(service, path, req.url, req.user?.email ?? 'clinician');
    const abort = new AbortController();
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      abort.abort();
    }, timeoutMs);
    res.on('close', () => abort.abort());
    try {
      const upstream = await fetch(`${baseUrl}/api${path}${query}`, {
        method: req.method,
        headers: body === undefined ? { accept: 'application/json' } : { accept: 'application/json', 'content-type': 'application/json' },
        body,
        signal: abort.signal,
      });
      res.status(upstream.status);
      const type = upstream.headers.get('content-type');
      if (type) res.setHeader('content-type', type);
      res.send(Buffer.from(await upstream.arrayBuffer()));
    } catch (error) {
      if (timedOut) {
        if (!res.headersSent) res.status(504).json({ error: `The ${service} API did not answer in time` });
        return;
      }
      if (abort.signal.aborted) return;
      logger.error(`Clinical ${service} API request failed`, error as Error);
      if (!res.headersSent) res.status(502).json({ error: `The ${service} API is unavailable` });
    } finally {
      clearTimeout(timer);
    }
  });

  return router;
}
