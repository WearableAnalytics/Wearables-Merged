import express from 'express';
import type { Request, Response } from 'express';
import { logger } from '../../logger.js';
import {
  canAccessPatient,
  getUserPatientAccess,
  handleAccessControlError,
  sendPatientAccessDenied,
  type UserPatientAccess,
} from '../../services/accessControl.js';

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

const TASK_ITEM_RE = /^\/tasks\/(\d+)$/;
const RULE_ITEM_RE = /^\/rules\/(\d+)$/;
const RULE_ACTION_RE = /^\/rules\/(\d+)\/(run-now|activate|pause|archive|mute)$/;
const RULE_EVENTS_RE = /^\/rules\/(\d+)\/events$/;
const RULE_REPORTS_RE = /^\/rules\/(\d+)\/reports$/;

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

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

const extractTaskPatientId = (task: Record<string, unknown>): string | null => {
  const params = isRecord(task.params) ? task.params : null;
  if (typeof params?.patient_id === 'string' && params.patient_id.trim()) {
    return params.patient_id.trim();
  }
  const output = isRecord(task.output) ? task.output : null;
  if (typeof output?.patient_id === 'string' && output.patient_id.trim()) {
    return output.patient_id.trim();
  }
  if (typeof task.patient_id === 'string' && task.patient_id.trim()) {
    return task.patient_id.trim();
  }
  return null;
};

const isCohortAccessible = (cohort: unknown, access: UserPatientAccess): boolean => {
  if (!isRecord(cohort) || !Array.isArray(cohort.patient_ids)) return false;
  return cohort.patient_ids.every(
    (pid) => typeof pid === 'string' && canAccessPatient(access, pid),
  );
};

async function fetchAccessibleCohortIds(
  baseUrl: string,
  access: UserPatientAccess,
  signal: AbortSignal,
): Promise<Set<number>> {
  const response = await fetch(`${baseUrl}/api/cohorts`, {
    method: 'GET',
    headers: { accept: 'application/json' },
    signal,
  });
  if (!response.ok) {
    throw new Error(`Unable to inspect cohorts (${response.status})`);
  }
  const raw = (await response.json()) as unknown;
  const accessible = new Set<number>();
  if (!Array.isArray(raw)) return accessible;
  for (const cohort of raw) {
    if (isCohortAccessible(cohort, access) && typeof (cohort as Record<string, unknown>).cohort_id === 'number') {
      accessible.add((cohort as Record<string, unknown>).cohort_id as number);
    }
  }
  return accessible;
}

async function fetchRuleCohortId(
  baseUrl: string,
  ruleId: string,
  signal: AbortSignal,
): Promise<{ status: number; cohortId: number | null }> {
  const response = await fetch(`${baseUrl}/api/rules/${ruleId}`, {
    method: 'GET',
    headers: { accept: 'application/json' },
    signal,
  });
  if (!response.ok) {
    return { status: response.status, cohortId: null };
  }
  const raw = (await response.json()) as unknown;
  if (!isRecord(raw)) return { status: 200, cohortId: null };
  const direct = typeof raw.cohort_id === 'number' ? raw.cohort_id : null;
  const spec = isRecord(raw.spec) && typeof raw.spec.cohort_id === 'number' ? raw.spec.cohort_id : null;
  return { status: 200, cohortId: direct ?? spec };
}

const isKnownClinicalRoute = (service: Service, method: string, path: string): boolean => {
  if (service === 'chat') {
    return (
      (method === 'GET' && path === '/patients') ||
      (method === 'POST' && path === '/chat') ||
      (method === 'GET' && path === '/tasks') ||
      (method === 'GET' && TASK_ITEM_RE.test(path))
    );
  }
  return (
    (method === 'GET' && path === '/patients') ||
    (method === 'GET' && path === '/cohorts') ||
    (method === 'POST' && path === '/cohorts') ||
    (method === 'GET' && path === '/rules') ||
    (method === 'POST' && path === '/rules') ||
    (method === 'GET' && RULE_ITEM_RE.test(path)) ||
    (method === 'PUT' && RULE_ITEM_RE.test(path)) ||
    (method === 'POST' && RULE_ACTION_RE.test(path)) ||
    (method === 'GET' && RULE_EVENTS_RE.test(path)) ||
    (method === 'GET' && RULE_REPORTS_RE.test(path)) ||
    (method === 'GET' && path === '/notifications')
  );
};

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

    const abort = new AbortController();
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      abort.abort();
    }, timeoutMs);
    res.on('close', () => abort.abort());

    try {
      let access: UserPatientAccess;
      try {
        access = await getUserPatientAccess(req.user, abort.signal);
      } catch (error) {
        if (handleAccessControlError(res, error)) return;
        res.status(503).json({ error: 'Current policy is unavailable', code: 'POLICY_UNAVAILABLE' });
        return;
      }

      const sessionEmail = (req.user?.email ?? '').trim().toLowerCase();
      const rawQuery = req.url.includes('?') ? req.url.slice(req.url.indexOf('?') + 1) : '';
      const incomingParams = new URLSearchParams(rawQuery);

      let payload: Record<string, unknown> | undefined;
      if (req.method !== 'GET') {
        payload = { ...((req.body ?? {}) as Record<string, unknown>) };
        const field = userField(service, req.method, path);
        if (field) payload[field] = req.user?.email ?? 'clinician';
      }

      let accessibleCohortIds: Set<number> | undefined;

      if (!access.unrestricted) {
        if (!isKnownClinicalRoute(service, req.method, path)) {
          res.status(403).json({
            message: 'This clinical endpoint requires unrestricted access',
            code: 'PATIENT_ACCESS_RESTRICTED',
          });
          return;
        }

        // Validate any patient_id/patientId query parameter before proxying
        for (const paramName of ['patient_id', 'patientId']) {
          for (const candidate of incomingParams.getAll(paramName)) {
            if (!canAccessPatient(access, candidate)) {
              sendPatientAccessDenied(res);
              return;
            }
          }
        }

        if (service === 'chat' && req.method === 'POST' && path === '/chat') {
          const patientId = typeof payload?.patient_id === 'string' ? payload.patient_id.trim() : '';
          if (!patientId || !canAccessPatient(access, patientId)) {
            sendPatientAccessDenied(res);
            return;
          }
        }

        if (service === 'scheduler' && req.method === 'POST' && path === '/cohorts') {
          const patientIds = payload?.patient_ids;
          if (
            !Array.isArray(patientIds) ||
            patientIds.some((pid) => typeof pid !== 'string' || !canAccessPatient(access, pid))
          ) {
            sendPatientAccessDenied(res);
            return;
          }
        }

        if (service === 'scheduler' && req.method === 'POST' && path === '/rules') {
          const spec = isRecord(payload?.spec) ? payload.spec : null;
          const directPatientIds = spec?.patient_ids ?? payload?.patient_ids;
          if (
            Array.isArray(directPatientIds) &&
            directPatientIds.some((pid) => typeof pid !== 'string' || !canAccessPatient(access, pid))
          ) {
            sendPatientAccessDenied(res);
            return;
          }
          const cohortId =
            typeof spec?.cohort_id === 'number'
              ? spec.cohort_id
              : typeof payload?.cohort_id === 'number'
                ? payload.cohort_id
                : null;
          accessibleCohortIds = await fetchAccessibleCohortIds(baseUrl, access, abort.signal);
          if (cohortId === null || !accessibleCohortIds.has(cohortId)) {
            sendPatientAccessDenied(res);
            return;
          }
        }

        const ruleIdMatch =
          service === 'scheduler'
            ? (RULE_ITEM_RE.exec(path) ??
              RULE_ACTION_RE.exec(path) ??
              RULE_EVENTS_RE.exec(path) ??
              RULE_REPORTS_RE.exec(path))
            : null;

        if (service === 'scheduler' && ruleIdMatch) {
          accessibleCohortIds = await fetchAccessibleCohortIds(baseUrl, access, abort.signal);
          // verify the target rule's cohort first
          if (!(req.method === 'GET' && RULE_ITEM_RE.test(path))) {
            const existingRule = await fetchRuleCohortId(baseUrl, ruleIdMatch[1], abort.signal);
            if (existingRule.status === 404) {
              res.status(404).json({ error: 'Rule not found' });
              return;
            }
            if (existingRule.status !== 200) {
              res.status(existingRule.status).json({ error: 'Unable to verify rule access' });
              return;
            }
            if (existingRule.cohortId === null || !accessibleCohortIds.has(existingRule.cohortId)) {
              sendPatientAccessDenied(res);
              return;
            }
          }
          if (req.method === 'PUT' && RULE_ITEM_RE.test(path)) {
            const spec = isRecord(payload?.spec) ? payload.spec : null;
            const newCohortId =
              typeof spec?.cohort_id === 'number'
                ? spec.cohort_id
                : typeof payload?.cohort_id === 'number'
                  ? payload.cohort_id
                  : null;
            if (newCohortId === null || !accessibleCohortIds.has(newCohortId)) {
              sendPatientAccessDenied(res);
              return;
            }
          }
        }

        if (service === 'scheduler' && req.method === 'GET' && path === '/rules') {
          accessibleCohortIds = await fetchAccessibleCohortIds(baseUrl, access, abort.signal);
        }
      }

      const body = payload === undefined ? undefined : JSON.stringify(payload);
      const query = userQuery(service, path, req.url, req.user?.email ?? 'clinician');
      const upstream = await fetch(`${baseUrl}/api${path}${query}`, {
        method: req.method,
        headers:
          body === undefined
            ? { accept: 'application/json' }
            : { accept: 'application/json', 'content-type': 'application/json' },
        body,
        signal: abort.signal,
      });

      const contentType = upstream.headers.get('content-type');
      const rawBuffer = Buffer.from(await upstream.arrayBuffer());

      const isSingleTaskRead = service === 'chat' && req.method === 'GET' && TASK_ITEM_RE.test(path);
      const needsResponseInspection =
        upstream.ok &&
        (isSingleTaskRead || !access.unrestricted);

      if (!needsResponseInspection) {
        res.status(upstream.status);
        if (contentType) res.setHeader('content-type', contentType);
        res.send(rawBuffer);
        return;
      }

      let parsed: unknown;
      try {
        parsed = JSON.parse(rawBuffer.toString('utf8'));
      } catch {
        // Fail when a restricted response cannot be parsed
        res.status(502).json({ error: `The ${service} API returned an unreadable response` });
        return;
      }

      if (isSingleTaskRead) {
        if (!isRecord(parsed)) {
          res.status(502).json({ error: 'The chat API returned an invalid task payload' });
          return;
        }
        if (!req.user?.isAdmin) {
          const submittedBy =
            typeof parsed.submitted_by === 'string' ? parsed.submitted_by.trim().toLowerCase() : '';
          if (!submittedBy || !sessionEmail || submittedBy !== sessionEmail) {
            res.status(403).json({
              message: 'You do not have access to this task',
              code: 'TASK_ACCESS_DENIED',
            });
            return;
          }
        }
        if (!access.unrestricted) {
          const taskPatientId = extractTaskPatientId(parsed);
          if (!taskPatientId || !canAccessPatient(access, taskPatientId)) {
            sendPatientAccessDenied(res);
            return;
          }
        }
        res.status(upstream.status).json(parsed);
        return;
      }

      if (!access.unrestricted) {
        if (req.method === 'GET' && path === '/patients' && Array.isArray(parsed)) {
          res.status(upstream.status).json(
            parsed.filter((item) => isRecord(item) && typeof item.patient_id === 'string' && canAccessPatient(access, item.patient_id)),
          );
          return;
        }

        if (service === 'chat' && req.method === 'GET' && path === '/tasks' && Array.isArray(parsed)) {
          res.status(upstream.status).json(
            parsed.filter((item) => {
              if (!isRecord(item)) return false;
              const pid = extractTaskPatientId(item);
              return Boolean(pid && canAccessPatient(access, pid));
            }),
          );
          return;
        }

        if (service === 'scheduler' && req.method === 'GET' && path === '/cohorts' && Array.isArray(parsed)) {
          res.status(upstream.status).json(parsed.filter((item) => isCohortAccessible(item, access)));
          return;
        }

        if (service === 'scheduler' && req.method === 'GET' && path === '/rules' && Array.isArray(parsed)) {
          res.status(upstream.status).json(
            parsed.filter(
              (item) =>
                isRecord(item) &&
                typeof item.cohort_id === 'number' &&
                Boolean(accessibleCohortIds?.has(item.cohort_id)),
            ),
          );
          return;
        }

        if (service === 'scheduler' && req.method === 'GET' && RULE_ITEM_RE.test(path)) {
          if (!isRecord(parsed)) {
            sendPatientAccessDenied(res);
            return;
          }
          const spec = isRecord(parsed.spec) ? parsed.spec : null;
          const cohortId =
            typeof parsed.cohort_id === 'number'
              ? parsed.cohort_id
              : typeof spec?.cohort_id === 'number'
                ? spec.cohort_id
                : null;
          if (cohortId === null || !accessibleCohortIds?.has(cohortId)) {
            sendPatientAccessDenied(res);
            return;
          }
          res.status(upstream.status).json(parsed);
          return;
        }

        if (service === 'scheduler' && req.method === 'GET' && RULE_REPORTS_RE.test(path) && Array.isArray(parsed)) {
          const filteredReports = parsed.map((report) => {
            if (!isRecord(report) || !isRecord(report.output) || !Array.isArray(report.output.patients)) {
              return report;
            }
            return {
              ...report,
              output: {
                ...report.output,
                patients: report.output.patients.filter(
                  (p) => isRecord(p) && typeof p.patient_id === 'string' && canAccessPatient(access, p.patient_id),
                ),
              },
            };
          });
          res.status(upstream.status).json(filteredReports);
          return;
        }

        if (service === 'scheduler' && req.method === 'GET' && path === '/notifications' && Array.isArray(parsed)) {
          res.status(upstream.status).json(
            parsed.filter(
              (item) =>
                isRecord(item) &&
                typeof item.patient_id === 'string' &&
                canAccessPatient(access, item.patient_id),
            ),
          );
          return;
        }
      }

      res.status(upstream.status).json(parsed);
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
