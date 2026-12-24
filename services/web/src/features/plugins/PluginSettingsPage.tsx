import { useCallback, useEffect, useRef, useState } from 'react';
import { Download, SlidersHorizontal, X } from 'lucide-react';
import { useLocation } from 'react-router-dom';
import { PageHeader } from '@/components/custom/PageHeader';
import { StatusCallout } from '@/components/custom/StatusCallout';
import { Button } from '@/components/ui/button';
import {
  pluginsApi,
  type AnalysisSchema,
  type AnalysisSettings,
  type Plugin,
  type SettingChange,
  type SettingSchema,
  type SettingValue,
} from './api';
import { useModalDialog } from './useModalDialog';
import { usePlugins } from './usePlugins';

const INPUT =
  'ui-control-h w-full rounded-xl border border-input bg-background px-3 text-sm text-foreground ' +
  'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring';

const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

const messageOf = (error: unknown, fallback: string) => (error instanceof Error ? error.message : fallback);
const formatTime = (value: string) =>
  new Date(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });

const isShare = (schema: SettingSchema | undefined) => schema?.['x-unit'] === 'share';
const unitOf = (schema: SettingSchema) => (isShare(schema) ? '%' : schema['x-unit']);
/** A share is stored as 0.7 and shown as 70 %. */
const shown = (value: SettingValue | undefined, schema: SettingSchema | undefined): string =>
  isShare(schema) ? String(Math.round(Number(value) * 1000) / 10) : String(value ?? '');
/** LINEAR_SPLINE as "Linear spline" */
const readable = (option: string) => option.charAt(0) + option.slice(1).toLowerCase().replace(/_/g, ' ');
const withUnit = (value: SettingValue | undefined, schema: SettingSchema | undefined): string => {
  if (!schema) return String(value ?? '');
  const text = schema.enum ? readable(String(value)) : shown(value, schema);
  const unit = unitOf(schema);
  return unit ? `${text} ${unit}` : text;
};

const differsFromDefault = (schema: AnalysisSchema, current: AnalysisSettings) =>
  Object.entries(schema.schema.properties).some(
    ([name, field]) => field.default !== undefined && field.default !== current.values[name],
  );

/** "Cosinor – heart rate" as method and measurement; other titles have no method. */
const titleParts = (title: string) => {
  const [method, ...rest] = title.split(' – ');
  return rest.length > 0 ? { method, subject: rest.join(' – ') } : { method: null, subject: title };
};

/** The analyses of one method next to each other; otherwise in the plugin's order. */
const byMethod = (schemas: AnalysisSchema[]) => {
  const methods = [...new Set(schemas.map(({ title }) => titleParts(title).method))];
  return methods.flatMap((method) => schemas.filter(({ title }) => titleParts(title).method === method));
};

/** A tag as it is, a commit shortened. */
const shortVersion = (version: string) => (/^[0-9a-f]{40}$/.test(version) ? version.slice(0, 7) : version);

/** Settings and export, one section per plugin, for the roles that the platform's plugin list names. */
export function PluginSettingsPage() {
  const { plugins, error } = usePlugins();
  const { hash } = useLocation();
  const [loaded, setLoaded] = useState(0);
  const countLoaded = useCallback(() => setLoaded((count) => count + 1), []);
  const mayManage = (plugin: Plugin) => plugin.canConfigure || plugin.canExport;
  // someone who manages plugins also sees those without settings, to know what is installed
  const managed = plugins?.some(mayManage) ? plugins.filter((plugin) => mayManage(plugin) || !plugin.hasApi) : [];

  useEffect(() => {
    // again after each plugin's settings have loaded, because they push the sections below them down
    if (plugins && hash) document.getElementById(hash.slice(1))?.scrollIntoView();
  }, [plugins, hash, loaded]);

  return (
    <>
      <PageHeader
        title="Analysis settings"
        description="How the analyses calculate their results, and downloads of the results for research."
      />
      {error ? <StatusCallout tone="error" message={error} /> : null}
      {!plugins && !error ? <p className="text-sm text-muted-foreground">Loading…</p> : null}
      {plugins && managed.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          Your account cannot change or export any analysis. An administrator can tell you who can.
        </p>
      ) : null}
      <div className="space-y-6">
        {managed.map((plugin) => (
          <section
            key={plugin.name}
            id={`plugin-${plugin.name}`}
            className="surface-card scroll-mt-24 p-4 md:p-6"
            aria-labelledby={`plugin-${plugin.name}-title`}
          >
            <div className="flex flex-wrap items-baseline justify-between gap-x-4">
              <h2 id={`plugin-${plugin.name}-title`} className="text-section-title">
                {plugin.title}
              </h2>
              {plugin.version ? (
                <p className="m-0 text-sm text-muted-foreground" title={plugin.version}>
                  {plugin.name}, version {shortVersion(plugin.version)}
                </p>
              ) : null}
            </div>
            {plugin.hasApi ? null : (
              <p className="m-0 mt-3 max-w-[70ch] text-sm text-muted-foreground">
                The settings of this plugin are fixed when it is installed. There is nothing to change or export here.
              </p>
            )}
            {plugin.canConfigure ? <Settings plugin={plugin} onLoaded={countLoaded} /> : null}
            {plugin.canExport ? <Export plugin={plugin} /> : null}
          </section>
        ))}
      </div>
    </>
  );
}

function Settings({ plugin, onLoaded }: { plugin: Plugin; onLoaded: () => void }) {
  const [schemas, setSchemas] = useState<AnalysisSchema[] | null>(null);
  const [settings, setSettings] = useState<AnalysisSettings[]>([]);
  const [editing, setEditing] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([pluginsApi.schema(plugin.name), pluginsApi.settings(plugin.name)])
      .then(([nextSchemas, nextSettings]) => {
        if (cancelled) return;
        setSettings(nextSettings);
        setSchemas(nextSchemas);
        onLoaded();
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(messageOf(err, 'The settings could not be loaded.'));
      });
    return () => {
      cancelled = true;
    };
  }, [plugin.name, onLoaded]);

  if (error) return <StatusCallout tone="error" message={error} className="mt-4" />;
  if (!schemas) return <p className="text-sm text-muted-foreground">Loading the settings…</p>;
  const edited = schemas.find(({ id }) => id === editing);
  const editedSettings = settings.find(({ id }) => id === editing);

  return (
    <div className="mt-3">
      <p className="m-0 max-w-[70ch] text-sm text-muted-foreground">
        A change applies to all patients. It takes effect when a patient's next measurements arrive. Until then, you see
        the earlier results. Results for past periods stay as they are, unless new measurements arrive for them.
      </p>
      <div role="status">{saved ? <StatusCallout tone="success" message={saved} className="mt-4" /> : null}</div>
      <ul className="m-0 mt-4 grid list-none gap-4 p-0 sm:grid-cols-2 lg:grid-cols-3">
        {byMethod(schemas).map((schema) => {
          const current = settings.find((entry) => entry.id === schema.id);
          return current ? (
            <AnalysisCard
              key={schema.id}
              schema={schema}
              current={current}
              onEdit={() => {
                setSaved(null);
                setEditing(schema.id);
              }}
            />
          ) : null;
        })}
      </ul>
      {edited && editedSettings ? (
        <AnalysisEditor
          key={edited.id}
          plugin={plugin}
          schema={edited}
          current={editedSettings}
          onClose={() => setEditing(null)}
          onChanged={(next, message) => {
            setSettings(next);
            setSaved(message);
            setEditing(null);
          }}
        />
      ) : null}
      <History plugin={plugin} schemas={schemas} />
    </div>
  );
}

type AnalysisCardProps = { schema: AnalysisSchema; current: AnalysisSettings; onEdit: () => void };

function AnalysisCard({ schema, current, onEdit }: AnalysisCardProps) {
  const { method, subject } = titleParts(schema.title);
  const fields = Object.entries(schema.schema.properties);
  const different = fields.filter(([name, field]) => field.default !== undefined && field.default !== current.values[name]);

  return (
    <li className="flex flex-col rounded-2xl border border-border bg-background p-4">
      <div className="flex min-h-6 items-center justify-between gap-2">
        {method ? (
          <span className="rounded-full border border-border bg-muted px-2.5 py-0.5 text-xs font-bold text-foreground">{method}</span>
        ) : null}
        <code className="ml-auto truncate text-xs text-muted-foreground">{schema.id}</code>
      </div>
      <h3 className="m-0 mt-2 text-base font-bold text-foreground first-letter:uppercase">{subject}</h3>
      {schema.description ? <p className="m-0 mt-1 text-sm text-muted-foreground">{schema.description}</p> : null}
      {different.length > 0 ? (
        <dl className="m-0 mt-3 space-y-1 text-sm">
          {different.map(([name, field]) => (
            <div key={name} className="flex justify-between gap-3">
              <dt className="text-muted-foreground">{field.title ?? name}</dt>
              <dd className="m-0 shrink-0 font-bold text-foreground">{withUnit(current.values[name], field)}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      <div className="mt-auto flex items-end justify-between gap-3 pt-4">
        <p className="m-0 min-w-0 break-words text-xs text-muted-foreground">
          {different.length === 0 ? `${fields.length} settings, all at their default` : null}
          {different.length > 0 && current.changedAt ? `Changed by ${current.changedBy}, ${formatTime(current.changedAt)}` : null}
        </p>
        <Button variant="outline" size="sm" className="shrink-0" aria-label={`Edit ${schema.title}`} onClick={onEdit}>
          <SlidersHorizontal aria-hidden />
          Edit
        </Button>
      </div>
    </li>
  );
}

function History({ plugin, schemas }: { plugin: Plugin; schemas: AnalysisSchema[] }) {
  const [changes, setChanges] = useState<SettingChange[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Loaded anew each time it is opened: a change needs a few seconds until it is stored.
  const load = () => {
    setError(null);
    pluginsApi
      .changes(plugin.name)
      .then(setChanges)
      .catch((err: unknown) => setError(messageOf(err, 'The changes could not be loaded.')));
  };

  return (
    <details className="mt-4" onToggle={(event) => event.currentTarget.open && load()}>
      <summary className="cursor-pointer text-sm font-medium text-foreground">Earlier changes</summary>
      {error ? <StatusCallout tone="error" message={error} className="mt-2" /> : null}
      {changes?.length === 0 ? <p className="m-0 mt-2 text-sm text-muted-foreground">No changes so far.</p> : null}
      {changes && changes.length > 0 ? (
        <div className="overflow-x-auto">
          <table className="mt-2 w-full text-left text-sm">
            <thead className="text-muted-foreground">
              <tr>
                {['When', 'Who', 'Analysis', 'Setting', 'Before', 'After'].map((title) => (
                  <th key={title} scope="col" className="py-1.5 pr-4 font-medium">
                    {title}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {changes.map((change) => {
                const analysis = schemas.find((schema) => schema.id === change.analysis);
                const setting = analysis?.schema.properties[change.setting];
                return (
                  <tr
                    key={`${change.changedAt} ${change.analysis} ${change.setting}`}
                    className="border-t border-border align-top"
                  >
                    <td className="whitespace-nowrap py-1.5 pr-4">{formatTime(change.changedAt)}</td>
                    <td className="py-1.5 pr-4">{change.changedBy}</td>
                    <td className="py-1.5 pr-4">{analysis?.title ?? change.analysis}</td>
                    <td className="py-1.5 pr-4">{setting?.title ?? change.setting}</td>
                    <td className="py-1.5 pr-4">{withUnit(change.old, setting)}</td>
                    <td className="py-1.5 pr-4">{withUnit(change.new, setting)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : null}
    </details>
  );
}

type AnalysisEditorProps = {
  plugin: Plugin;
  schema: AnalysisSchema;
  current: AnalysisSettings;
  onClose: () => void;
  onChanged: (settings: AnalysisSettings[], message: string) => void;
};

function AnalysisEditor({ plugin, schema, current, onClose, onChanged }: AnalysisEditorProps) {
  const { dialogRef, close, closeOnBackdrop } = useModalDialog();
  const fields = Object.entries(schema.schema.properties);
  const initial = Object.fromEntries(fields.map(([name, field]) => [name, shown(current.values[name], field)]));
  const [draft, setDraft] = useState<Record<string, string>>(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const changed = fields.filter(([name]) => draft[name] !== initial[name]);

  const run = async (action: () => Promise<AnalysisSettings[]>, message: string) => {
    setBusy(true);
    setError(null);
    try {
      onChanged(await action(), message);
    } catch (err) {
      setError(messageOf(err, 'The change could not be saved.'));
      setBusy(false);
    }
  };

  const save = () => {
    const values = Object.fromEntries(
      changed.map(([name, field]): [string, SettingValue] => {
        const text = draft[name];
        if (field.type === 'boolean') return [name, text === 'true'];
        if (field.type === 'string') return [name, text];
        return [name, isShare(field) ? Number(text) / 100 : Number(text)];
      }),
    );
    void run(() => pluginsApi.save(plugin.name, schema.id, values), `${schema.title}: the new settings are saved.`);
  };

  const field = ([name, setting]: [string, SettingSchema]) => (
    <Field
      key={name}
      id={`${plugin.name}-${schema.id}-${name}`}
      name={name}
      setting={setting}
      value={draft[name]}
      onChange={(value) => setDraft((previous) => ({ ...previous, [name]: value }))}
    />
  );
  const simple = fields.filter(([, setting]) => !setting['x-advanced']);
  const advanced = fields.filter(([, setting]) => setting['x-advanced']);

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="editor-title"
      onClose={onClose}
      onClick={closeOnBackdrop}
      className={
        'm-auto max-h-[calc(100dvh-2rem)] w-[min(44rem,calc(100vw-2rem))] max-w-none overflow-hidden rounded-2xl border border-border ' +
        'bg-card p-0 text-card-foreground shadow-[var(--shadow-modal)] backdrop:bg-[hsl(var(--slate-900)/0.6)]'
      }
    >
      <form
        className="flex max-h-[calc(100dvh-2rem)] flex-col"
        onSubmit={(event) => {
          event.preventDefault();
          save();
        }}
      >
        <header className="flex shrink-0 items-start justify-between gap-4 border-b border-border px-5 py-4">
          <div>
            <h2 id="editor-title" className="m-0 text-xl font-bold leading-tight text-foreground">
              {schema.title}
            </h2>
            {schema.description ? <p className="m-0 mt-1 text-sm text-muted-foreground">{schema.description}</p> : null}
          </div>
          <Button variant="outline" size="icon" className="shrink-0" onClick={close} aria-label="Close settings">
            <X aria-hidden />
          </Button>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          <div className="grid gap-x-6 gap-y-5 md:grid-cols-2">{simple.map(field)}</div>
          {advanced.length > 0 ? (
            <details className="mt-5">
              <summary className="cursor-pointer text-sm font-medium text-foreground">More settings</summary>
              <div className="mt-4 grid gap-x-6 gap-y-5 md:grid-cols-2">{advanced.map(field)}</div>
            </details>
          ) : null}
        </div>
        <footer className="shrink-0 border-t border-border px-5 py-4">
          {error ? <StatusCallout tone="error" message={error} className="mb-4" /> : null}
          <div className="flex flex-wrap justify-end gap-2">
            {differsFromDefault(schema, current) ? (
              <Button
                variant="ghost"
                className="mr-auto"
                disabled={busy}
                onClick={() =>
                  void run(() => pluginsApi.reset(plugin.name, schema.id), `${schema.title}: the default settings are used again.`)
                }
              >
                Use the default settings
              </Button>
            ) : null}
            <Button variant="outline" disabled={busy} onClick={close}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy || changed.length === 0}>
              Save changes
            </Button>
          </div>
        </footer>
      </form>
    </dialog>
  );
}

type FieldProps = {
  id: string;
  name: string;
  setting: SettingSchema;
  value: string;
  onChange: (value: string) => void;
};

function Field({ id, name, setting, value, onChange }: FieldProps) {
  const unit = unitOf(setting);
  const common = {
    id,
    value,
    'aria-describedby': `${id}-hint`,
    className: INPUT,
  };
  const bound = (limit: number | undefined) =>
    limit === undefined ? undefined : isShare(setting) ? limit * 100 : limit;
  const options =
    setting.enum?.map((option) => ({ option, label: readable(option) })) ??
    (setting.type === 'boolean'
      ? [
          { option: 'true', label: 'Yes' },
          { option: 'false', label: 'No' },
        ]
      : null);

  return (
    <div>
      <label htmlFor={id} className="text-sm font-medium text-foreground">
        {setting.title ?? name}
      </label>
      <div className="mt-1.5 flex items-center gap-2">
        {options ? (
          <select {...common} onChange={(event) => onChange(event.target.value)}>
            {options.map(({ option, label }) => (
              <option key={option} value={option}>
                {label}
              </option>
            ))}
          </select>
        ) : (
          <input
            {...common}
            required
            type={setting.type === 'string' ? 'text' : 'number'}
            step={setting.type === 'integer' ? 1 : 'any'}
            min={bound(setting.minimum)}
            max={bound(setting.maximum)}
            onChange={(event) => onChange(event.target.value)}
          />
        )}
        {unit ? <span className="w-8 shrink-0 text-sm text-muted-foreground">{unit}</span> : null}
      </div>
      <p id={`${id}-hint`} className="m-0 mt-1.5 text-xs leading-snug text-muted-foreground">
        {setting.description}
        {setting.default === undefined ? null : ` Default: ${withUnit(setting.default, setting)}.`}
      </p>
    </div>
  );
}

type FhirState = { state: 'idle' | 'preparing' | 'empty' } | { state: 'ready'; url: string } | { state: 'failed'; message: string };

function Export({ plugin }: { plugin: Plugin }) {
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [patient, setPatient] = useState('');
  const [analysis, setAnalysis] = useState('');
  const [analyses, setAnalyses] = useState<AnalysisSchema[]>([]);
  const [fhir, setFhir] = useState<FhirState>({ state: 'idle' });
  const abortRef = useRef<AbortController | null>(null);
  useEffect(() => () => abortRef.current?.abort(), []);
  useEffect(() => {
    let cancelled = false;
    // Without the list, the export still offers all analyses.
    pluginsApi.schema(plugin.name).then((list) => !cancelled && setAnalyses(list), () => {});
    return () => {
      cancelled = true;
    };
  }, [plugin.name]);

  const filter = {
    patient: patient.trim() || undefined,
    analysis: analysis || undefined,
    from: from ? new Date(`${from}T00:00:00`) : undefined,
    // the last day is included
    to: to ? new Date(new Date(`${to}T00:00:00`).setHours(24)) : undefined,
  };
  const invalid = from && to && from > to
    ? '"From" must not be later than "To".'
    : filter.patient && !UUID.test(filter.patient)
      ? 'This is not a patient ID. It has 32 letters and digits in five groups, as in the exported files.'
      : null;
  const change = (set: (value: string) => void) => (event: { target: { value: string } }) => {
    set(event.target.value);
    abortRef.current?.abort();
    setFhir({ state: 'idle' });
  };

  const prepare = async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setFhir({ state: 'preparing' });
    try {
      const url = await pluginsApi.prepareFhir(plugin.name, filter, controller.signal);
      if (!controller.signal.aborted) setFhir(url ? { state: 'ready', url } : { state: 'empty' });
    } catch (err) {
      if (!controller.signal.aborted) {
        setFhir({ state: 'failed', message: messageOf(err, 'The export could not be prepared.') });
      }
    }
  };

  const dateInput = (label: string, value: string, set: (value: string) => void) => (
    <label className="text-sm font-medium text-foreground">
      {label}
      <input
        type="date"
        value={value}
        onChange={change(set)}
        className={`${INPUT} mt-1.5 block font-normal`}
      />
    </label>
  );

  return (
    <div className="mt-6">
      <h3 className="m-0 text-base font-bold text-foreground">Export the results</h3>
      <p className="m-0 mt-1 max-w-[70ch] text-sm text-muted-foreground">
        The files hold the results under the patient IDs, of all patients unless you name one. Treat them as health data.
      </p>
      <div className="mt-4 flex flex-wrap items-end gap-3">
        {dateInput('From', from, setFrom)}
        {dateInput('To', to, setTo)}
        {analyses.length > 0 ? (
          <label className="text-sm font-medium text-foreground">
            Analysis
            <select value={analysis} onChange={change(setAnalysis)} className={`${INPUT} mt-1.5 block font-normal`}>
              <option value="">All</option>
              {analyses.map(({ id, title }) => (
                <option key={id} value={id}>
                  {title}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        <label className="text-sm font-medium text-foreground">
          Patient ID
          <input
            value={patient}
            onChange={change(setPatient)}
            placeholder="All patients"
            spellCheck={false}
            autoComplete="off"
            className={`${INPUT} mt-1.5 block w-[21rem] max-w-full font-normal`}
          />
        </label>
      </div>
      <div className="mt-4 flex flex-wrap items-end gap-3">
        {invalid ? null : (
          <Button asChild variant="outline">
            <a href={pluginsApi.csvUrl(plugin.name, filter)} download>
              <Download aria-hidden />
              Download CSV table
            </a>
          </Button>
        )}
        {fhir.state === 'ready' ? (
          <Button asChild variant="outline">
            <a href={fhir.url} download>
              <Download aria-hidden />
              Download FHIR file
            </a>
          </Button>
        ) : (
          <Button variant="outline" disabled={invalid !== null || fhir.state === 'preparing'} onClick={() => void prepare()}>
            {fhir.state === 'preparing' ? 'Preparing the FHIR file…' : 'Prepare FHIR file'}
          </Button>
        )}
      </div>
      {invalid ? <StatusCallout tone="error" message={invalid} className="mt-3" /> : null}
      {fhir.state === 'empty' ? <p className="m-0 mt-3 text-sm text-muted-foreground">There are no results for this choice.</p> : null}
      {fhir.state === 'failed' ? <StatusCallout tone="error" message={fhir.message} className="mt-3" /> : null}
    </div>
  );
}
