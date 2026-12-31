import express from 'express';
import type { Request, Response } from 'express';
import { Readable } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import type { ReadableStream as WebReadableStream } from 'node:stream/web';
import { logger } from '../../logger.js';
import { compressHealthData } from '../../middleware.js';
import { patientService } from '../../services/index.js';
import { tokenService } from '../../services/tokenService.js';

/**
 * Plugins of the platform (gitops/ADDING-A-PLUGIN.md), under `${API_PREFIX}/plugins`. Mounted behind the login check.
 *
 *   GET /                          the plugins with their dashboards, and what the user may do with each
 *   /<name>/config...              settings, for the plugin's configRoles; GET /config/schema also for exportRoles
 *   /<name>/export..., /<name>/fhir...   results of all patients, for its exportRoles
 *   GET /<name>/page/<dashboard id>      a page of the plugin itself, for those who see its dashboards
 *   POST /<name>/page/<dashboard id>/data   { caseToken }: what the page shows for this patient, for those who may see
 *                                           the patient in the dashboards
 *
 * All but the first are proxied to the Service `<name>-api` of the plugin. It cannot be reached in another way and does
 * not check the user itself; it gets the email of the session in X-Platform-User and the patient in X-Platform-Patient.
 */
export type PluginDashboard = { id: string; title: string; description: string; days?: number; icon?: string; sameScale?: boolean; page?: boolean; static?: boolean };
export type Plugin = {
  name: string;
  title: string;
  shortTitle?: string;
  icon?: string;
  revision?: string;
  api?: boolean;
  configRoles?: string[];
  exportRoles?: string[];
  dashboards?: PluginDashboard[];
};
/** Age and sex are for drawings on a page, only as recorded. The plugin's server does not get them. */
export type PagePatient = { id: string; age?: number; sex?: 'female' | 'male' };
export type PluginOptions = {
  baseUrl?: (name: string) => string;
  timeoutMs?: number;
  patientOf?: (caseToken: string) => Promise<PagePatient | undefined>;
  mayView?: (patientId: string, userId: string) => Promise<boolean>;
};

const PATH = /^\/([a-z][a-z0-9-]*)(\/(config|export|fhir)(?:\/[A-Za-z0-9_.$-]+)*)$/;
const METHODS = { config: ['GET', 'PUT', 'DELETE'], export: ['GET'], fhir: ['GET', 'DELETE'] };
const PAGE_TIMEOUT_MS = 30_000;
// The page is code of the plugin. Without an origin of its own it has neither the session nor access to the web app or
// this API, and it can load nothing. It sees only the data that the web app hands it.
const PAGE_POLICY =
  "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; base-uri 'none'; form-action 'none'";
const RESPONSE_HEADERS = ['content-type', 'content-disposition', 'content-location', 'retry-after', 'x-progress'];

export function parsePlugins(json: string | undefined): Plugin[] {
  if (!json) return [];
  const plugins: unknown = JSON.parse(json);
  if (!Array.isArray(plugins) || !plugins.every((p) => typeof p?.name === 'string' && typeof p?.title === 'string'))
    throw new Error('Invalid configuration: PLUGINS must be a JSON list of plugins with name and title.');
  return plugins as Plugin[];
}

const may = (user: Request['user'], roles: string[] = ['admin']): boolean =>
  roles.some((role) => (role === 'admin' ? user?.isAdmin === true : user?.roles?.includes(role as never)));

async function patientOfCase(caseToken: string): Promise<PagePatient | undefined> {
  const patientId = tokenService.verifyCaseToken(caseToken)?.patientId;
  return patientId ? { id: patientId, ...(await patientService.getAgeAndSex(patientId)) } : undefined;
}

export function pluginsRouter(plugins: Plugin[], options: PluginOptions = {}): express.Router {
  const baseUrl =
    options.baseUrl ?? ((name) => `http://${name}-api.plugin-${name}.svc.cluster.local:8080`);
  const timeoutMs = options.timeoutMs ?? 5 * 60_000; // an export of all patients takes a while
  const patientOf = options.patientOf ?? patientOfCase;
  const mayView = options.mayView ?? ((patientId, userId) => patientService.mayView(patientId, userId));
  const router = express.Router();

  const pageOf = (req: Request, res: Response): Plugin | undefined => {
    const plugin = plugins.find((candidate) => candidate.name === req.params.name);
    const isPage = plugin?.dashboards?.some((dashboard) => dashboard.page === true && dashboard.id === req.params.id);
    if (!plugin?.api || !isPage) {
      res.status(404).json({ error: 'Not found' });
    } else if (!may(req.user, ['admin', 'practitioner'])) {
      res.status(403).json({ error: 'You do not have permission to use this part of the plugin.' });
    } else {
      return plugin;
    }
    return undefined;
  };

  router.get('/:name/page/:id', async (req, res) => {
    const plugin = pageOf(req, res);
    if (!plugin) return;
    try {
      const page = await fetch(`${baseUrl(plugin.name)}/page/${req.params.id}`, { redirect: 'error', signal: AbortSignal.timeout(PAGE_TIMEOUT_MS) });
      if (!page.ok) throw new Error(`The page answered ${page.status}`);
      const html = Buffer.from(await page.arrayBuffer());
      res.setHeader('Content-Security-Policy', PAGE_POLICY);
      res.setHeader('X-Content-Type-Options', 'nosniff');
      res.setHeader('Cache-Control', 'no-cache');
      res.type('html').send(html);
    } catch (error) {
      logger.error(`Page of the plugin ${plugin.name} failed`, error as Error);
      res.status(502).json({ error: `${plugin.title} is not available at the moment.` });
    }
  });

  router.post('/:name/page/:id/data', async (req, res) => {
    const plugin = pageOf(req, res);
    if (!plugin) return;
    try {
      const { caseToken } = (req.body ?? {}) as { caseToken?: unknown };
      const patient = typeof caseToken === 'string' && caseToken ? await patientOf(caseToken) : undefined;
      if (!patient) {
        res.status(403).json({ error: 'The access to this patient has expired. Reload the page.' });
        return;
      }
      const { id, ...drawing } = patient;
      if (!req.user || !(await mayView(id, req.user.userId))) {
        res.status(403).json({ error: 'You do not have access to the data of this patient.' });
        return;
      }
      const answer = await fetch(`${baseUrl(plugin.name)}/page/${req.params.id}/data`, {
        headers: { 'x-platform-user': req.user?.email ?? '', 'x-platform-patient': id },
        redirect: 'error',
        signal: AbortSignal.timeout(PAGE_TIMEOUT_MS),
      });
      if (!answer.ok) throw new Error(`The data of the page answered ${answer.status}`);
      res.setHeader('Cache-Control', 'no-store');
      res.json({ patient: drawing, data: await answer.json() });
    } catch (error) {
      logger.error(`Data for a page of the plugin ${plugin.name} failed`, error as Error);
      res.status(502).json({ error: `${plugin.title} is not available at the moment.` });
    }
  });

  router.get('/', (req, res) => {
    const clinician = may(req.user, ['admin', 'practitioner']);
    res.json({
      plugins: plugins.map((plugin) => ({
        name: plugin.name,
        title: plugin.title,
        shortTitle: plugin.shortTitle ?? plugin.title,
        icon: plugin.icon,
        version: plugin.revision ?? null,
        // false: neither settings nor export, as for an API that only serves pages
        hasApi: plugin.api === true && [plugin.configRoles, plugin.exportRoles].some((roles) => roles?.length !== 0),
        dashboards: clinician ? (plugin.dashboards ?? []) : [],
        canConfigure: plugin.api === true && may(req.user, plugin.configRoles),
        canExport: plugin.api === true && may(req.user, plugin.exportRoles),
      })),
    });
  });

  router.all('/*', compressHealthData, async (req: Request, res: Response) => {
    const [, name, path, area] = PATH.exec(req.path) ?? [];
    const plugin = plugins.find((candidate) => candidate.name === name);
    if (!plugin?.api || path.split('/').some((part) => /^\.+$/.test(part))) {
      res.status(404).json({ error: 'Not found' });
      return;
    }
    const kind = area as keyof typeof METHODS;
    // The names of the analyses are also needed to choose what to export.
    const isSchema = path === '/config/schema' && req.method === 'GET';
    if (!may(req.user, kind === 'config' ? plugin.configRoles : plugin.exportRoles) && !(isSchema && may(req.user, plugin.exportRoles))) {
      res.status(403).json({ error: 'You do not have permission to use this part of the plugin.' });
      return;
    }
    if (!METHODS[kind].includes(req.method)) {
      res.status(405).json({ error: 'Method not allowed' });
      return;
    }

    const query = req.url.includes('?') ? req.url.slice(req.url.indexOf('?')) : '';
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), timeoutMs);
    res.on('close', () => abort.abort());
    try {
      const upstream = await fetch(`${baseUrl(plugin.name)}${path}${query}`, {
        method: req.method,
        headers: {
          'content-type': 'application/json',
          'x-platform-user': req.user?.email ?? '',
          'x-forwarded-prefix': `${req.baseUrl}/${plugin.name}`,
        },
        body: req.method === 'PUT' ? JSON.stringify(req.body ?? {}) : undefined,
        signal: abort.signal,
        redirect: 'error',
      });
      res.status(upstream.status);
      for (const header of RESPONSE_HEADERS) {
        const value = upstream.headers.get(header);
        if (value) res.setHeader(header, value);
      }
      if (!upstream.body) {
        res.end();
        return;
      }
      res.flushHeaders();
      await pipeline(Readable.fromWeb(upstream.body as WebReadableStream), res);
    } catch (error) {
      if (res.destroyed) return;
      logger.error(`Request to the plugin ${plugin.name} failed`, error as Error);
      // A cut-off export must not look complete.
      if (res.headersSent) res.destroy();
      else res.status(502).json({ error: `${plugin.title} is not available at the moment.` });
    } finally {
      clearTimeout(timer);
    }
  });

  return router;
}
