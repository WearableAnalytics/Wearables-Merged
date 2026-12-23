import express from 'express';
import type { Request, Response } from 'express';
import { Readable } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import type { ReadableStream as WebReadableStream } from 'node:stream/web';
import { logger } from '../../logger.js';

/**
 * Plugins of the platform (gitops/ADDING-A-PLUGIN.md), under `${API_PREFIX}/plugins`. Mounted behind the login check.
 *
 *   GET /                          the plugins with their dashboards, and what the user may do with each
 *   /<name>/config...              settings, for the plugin's configRoles
 *   /<name>/export..., /<name>/fhir...   results of all patients, for its exportRoles
 *
 * The last two are proxied to the Service `<name>-api` of the plugin. It cannot be reached in another way and does not
 * check the user itself; it gets the email of the session in X-Platform-User.
 */
export type PluginDashboard = { id: string; title: string; description: string; days?: number; icon?: string; sameScale?: boolean };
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
export type PluginOptions = { baseUrl?: (name: string) => string; timeoutMs?: number };

const PATH = /^\/([a-z][a-z0-9-]*)(\/(config|export|fhir)(?:\/[A-Za-z0-9_.$-]+)*)$/;
const METHODS = { config: ['GET', 'PUT', 'DELETE'], export: ['GET'], fhir: ['GET', 'DELETE'] };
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

export function pluginsRouter(plugins: Plugin[], options: PluginOptions = {}): express.Router {
  const baseUrl =
    options.baseUrl ?? ((name) => `http://${name}-api.plugin-${name}.svc.cluster.local:8080`);
  const timeoutMs = options.timeoutMs ?? 5 * 60_000; // an export of all patients takes a while
  const router = express.Router();

  router.get('/', (req, res) => {
    const clinician = may(req.user, ['admin', 'practitioner']);
    res.json({
      plugins: plugins.map((plugin) => ({
        name: plugin.name,
        title: plugin.title,
        shortTitle: plugin.shortTitle ?? plugin.title,
        icon: plugin.icon,
        version: plugin.revision ?? null,
        hasApi: plugin.api === true,
        dashboards: clinician ? (plugin.dashboards ?? []) : [],
        canConfigure: plugin.api === true && may(req.user, plugin.configRoles),
        canExport: plugin.api === true && may(req.user, plugin.exportRoles),
      })),
    });
  });

  router.all('/*', async (req: Request, res: Response) => {
    const [, name, path, area] = PATH.exec(req.path) ?? [];
    const plugin = plugins.find((candidate) => candidate.name === name);
    if (!plugin?.api || path.split('/').some((part) => /^\.+$/.test(part))) {
      res.status(404).json({ error: 'Not found' });
      return;
    }
    const kind = area as keyof typeof METHODS;
    if (!may(req.user, kind === 'config' ? plugin.configRoles : plugin.exportRoles)) {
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
      if (upstream.body) await pipeline(Readable.fromWeb(upstream.body as WebReadableStream), res);
      else res.end();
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
