import express from 'express';
import type { Request, Response } from 'express';
import { asyncRoute, controlRequest } from '../../clients/controlApi.js';
import { auth } from '../../middleware.js';
import {
  canAccessPatient,
  getUserPatientAccess,
  sendPatientAccessDenied,
} from '../../services/accessControl.js';

const router = express.Router();

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const ISO_TIMESTAMP_RE =
  /^\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2}))?$/;

function isUuid(value: unknown): value is string {
  return typeof value === 'string' && UUID_RE.test(value.trim());
}

// Effective patient access for the authenticated caller (used by grafana-proxy and UI)
router.get(
  '/access/me',
  asyncRoute(async (req: Request, res: Response) => {
    const access = await getUserPatientAccess(req.user);
    res.json({
      mode: access.mode,
      unrestricted: access.unrestricted,
      patientIds: Array.from(access.patientIds),
    });
  }),
);

router.get(
  '/access/patients/:patientId',
  asyncRoute(async (req: Request, res: Response) => {
    const patientId = req.params.patientId?.trim();
    if (!patientId) {
      res.status(400).json({ message: 'patientId is required' });
      return;
    }
    const access = await getUserPatientAccess(req.user);
    if (!canAccessPatient(access, patientId)) {
      sendPatientAccessDenied(res);
      return;
    }
    res.json({
      allowed: true,
      mode: access.mode,
      unrestricted: access.unrestricted,
    });
  }),
);

router.get(
  '/admin/access/policy',
  auth.requireAdmin,
  asyncRoute(async (_req: Request, res: Response) => {
    const data = await controlRequest('/access/policy', 'GET');
    res.json(data);
  }),
);

router.put(
  '/admin/access/policy',
  auth.requireAdmin,
  asyncRoute(async (req: Request, res: Response) => {
    const mode = req.body?.mode;
    if (mode !== 'approved_staff' && mode !== 'patient_grants') {
      res.status(400).json({ message: 'mode must be "approved_staff" or "patient_grants"' });
      return;
    }
    const data = await controlRequest('/access/policy', 'PUT', {
      mode,
      actor_id: req.user?.userId ?? null,
    });
    res.json(data);
  }),
);

router.get(
  '/admin/access/grants',
  auth.requireAdmin,
  asyncRoute(async (_req: Request, res: Response) => {
    const data = await controlRequest('/access/grants', 'GET');
    res.json(data);
  }),
);

router.post(
  '/admin/access/grants',
  auth.requireAdmin,
  asyncRoute(async (req: Request, res: Response) => {
    const userId = req.body?.userId ?? req.body?.user_id;
    const patientId = req.body?.patientId ?? req.body?.patient_id;
    const rawExpiresAt = req.body?.expiresAt ?? req.body?.expires_at ?? null;
    if (!isUuid(userId) || !isUuid(patientId) || !isUuid(req.user?.userId)) {
      res.status(400).json({ message: 'Valid userId and patientId are required' });
      return;
    }

    let normalizedExpiresAt: string | null = null;
    if (rawExpiresAt !== null && rawExpiresAt !== undefined && rawExpiresAt !== '') {
      if (typeof rawExpiresAt !== 'string') {
        res.status(400).json({ message: 'expiresAt must be an ISO-8601 timestamp string', code: 'INVALID_EXPIRES_AT' });
        return;
      }
      const trimmed = rawExpiresAt.trim();
      if (trimmed) {
        const parsedMs = ISO_TIMESTAMP_RE.test(trimmed) ? Date.parse(trimmed) : Number.NaN;
        if (!Number.isFinite(parsedMs)) {
          res.status(400).json({ message: 'expiresAt must be a valid ISO-8601 timestamp', code: 'INVALID_EXPIRES_AT' });
          return;
        }
        if (parsedMs <= Date.now()) {
          res.status(400).json({ message: 'expiresAt must be in the future', code: 'EXPIRES_AT_MUST_BE_IN_FUTURE' });
          return;
        }
        normalizedExpiresAt = new Date(parsedMs).toISOString();
      }
    }

    const data = await controlRequest('/access/grants', 'POST', {
      user_id: userId.trim(),
      patient_id: patientId.trim(),
      granted_by: req.user.userId,
      expires_at: normalizedExpiresAt,
    });
    res.status(201).json(data);
  }),
);

router.delete(
  '/admin/access/grants/:userId/:patientId',
  auth.requireAdmin,
  asyncRoute(async (req: Request, res: Response) => {
    const { userId, patientId } = req.params;
    if (!isUuid(userId) || !isUuid(patientId)) {
      res.status(400).json({ message: 'Valid userId and patientId are required' });
      return;
    }
    const actor = req.user?.userId ? `?actor_id=${encodeURIComponent(req.user.userId)}` : '';
    await controlRequest(`/access/grants/${userId}/${patientId}${actor}`, 'DELETE');
    res.json({ ok: true });
  }),
);

router.get(
  '/admin/access/groups',
  auth.requireAdmin,
  asyncRoute(async (_req: Request, res: Response) => {
    const data = await controlRequest('/access/groups', 'GET');
    res.json(data);
  }),
);

router.post(
  '/admin/access/groups',
  auth.requireAdmin,
  asyncRoute(async (req: Request, res: Response) => {
    const name = typeof req.body?.name === 'string' ? req.body.name.trim() : '';
    const description = typeof req.body?.description === 'string' ? req.body.description.trim() : '';
    if (!name) {
      res.status(400).json({ message: 'Group name is required' });
      return;
    }
    const data = await controlRequest('/access/groups', 'POST', {
      name,
      description,
      actor_id: req.user?.userId ?? null,
    });
    res.status(201).json(data);
  }),
);

router.patch(
  '/admin/access/groups/:groupId',
  auth.requireAdmin,
  asyncRoute(async (req: Request, res: Response) => {
    const { groupId } = req.params;
    if (!isUuid(groupId)) {
      res.status(400).json({ message: 'Valid groupId is required' });
      return;
    }
    const body = (req.body ?? {}) as Record<string, unknown>;
    const hasName = Object.prototype.hasOwnProperty.call(body, 'name') && body.name !== undefined;
    const hasDescription =
      Object.prototype.hasOwnProperty.call(body, 'description') && body.description !== undefined;
    if (!hasName && !hasDescription) {
      res.status(400).json({ message: 'At least one of name or description is required' });
      return;
    }

    const payload: Record<string, unknown> = { actor_id: req.user?.userId ?? null };
    if (hasName) {
      const trimmedName = typeof body.name === 'string' ? body.name.trim() : '';
      if (!trimmedName) {
        res.status(400).json({ message: 'Group name cannot be empty' });
        return;
      }
      payload.name = trimmedName;
    }
    if (hasDescription) {
      if (typeof body.description !== 'string') {
        res.status(400).json({ message: 'Group description must be a string' });
        return;
      }
      payload.description = body.description.trim();
    }

    const data = await controlRequest(`/access/groups/${groupId}`, 'PATCH', payload);
    res.json(data);
  }),
);

router.delete(
  '/admin/access/groups/:groupId',
  auth.requireAdmin,
  asyncRoute(async (req: Request, res: Response) => {
    const { groupId } = req.params;
    if (!isUuid(groupId)) {
      res.status(400).json({ message: 'Valid groupId is required' });
      return;
    }
    const actor = req.user?.userId ? `?actor_id=${encodeURIComponent(req.user.userId)}` : '';
    await controlRequest(`/access/groups/${groupId}${actor}`, 'DELETE');
    res.json({ ok: true });
  }),
);

router.post(
  '/admin/access/groups/:groupId/members',
  auth.requireAdmin,
  asyncRoute(async (req: Request, res: Response) => {
    const { groupId } = req.params;
    const userId = req.body?.userId ?? req.body?.user_id;
    if (!isUuid(groupId) || !isUuid(userId)) {
      res.status(400).json({ message: 'Valid groupId and userId are required' });
      return;
    }
    await controlRequest(`/access/groups/${groupId}/members`, 'POST', {
      user_id: userId.trim(),
      actor_id: req.user?.userId ?? null,
    });
    res.json({ ok: true });
  }),
);

router.delete(
  '/admin/access/groups/:groupId/members/:userId',
  auth.requireAdmin,
  asyncRoute(async (req: Request, res: Response) => {
    const { groupId, userId } = req.params;
    if (!isUuid(groupId) || !isUuid(userId)) {
      res.status(400).json({ message: 'Valid groupId and userId are required' });
      return;
    }
    const actor = req.user?.userId ? `?actor_id=${encodeURIComponent(req.user.userId)}` : '';
    await controlRequest(`/access/groups/${groupId}/members/${userId}${actor}`, 'DELETE');
    res.json({ ok: true });
  }),
);

router.post(
  '/admin/access/groups/:groupId/patients',
  auth.requireAdmin,
  asyncRoute(async (req: Request, res: Response) => {
    const { groupId } = req.params;
    const patientId = req.body?.patientId ?? req.body?.patient_id;
    if (!isUuid(groupId) || !isUuid(patientId)) {
      res.status(400).json({ message: 'Valid groupId and patientId are required' });
      return;
    }
    await controlRequest(`/access/groups/${groupId}/patients`, 'POST', {
      patient_id: patientId.trim(),
      actor_id: req.user?.userId ?? null,
    });
    res.json({ ok: true });
  }),
);

router.delete(
  '/admin/access/groups/:groupId/patients/:patientId',
  auth.requireAdmin,
  asyncRoute(async (req: Request, res: Response) => {
    const { groupId, patientId } = req.params;
    if (!isUuid(groupId) || !isUuid(patientId)) {
      res.status(400).json({ message: 'Valid groupId and patientId are required' });
      return;
    }
    const actor = req.user?.userId ? `?actor_id=${encodeURIComponent(req.user.userId)}` : '';
    await controlRequest(`/access/groups/${groupId}/patients/${patientId}${actor}`, 'DELETE');
    res.json({ ok: true });
  }),
);

export default router;
