{{/* Labels of one component: {{ include "llm-worker.labels" (list . "chat") }} */}}
{{- define "llm-worker.selector" -}}
app.kubernetes.io/name: llm-worker
app.kubernetes.io/instance: {{ (index . 0).Release.Name }}
app.kubernetes.io/component: {{ index . 1 }}
{{- end }}

{{- define "llm-worker.labels" -}}
{{ include "llm-worker.selector" . }}
app.kubernetes.io/managed-by: {{ (index . 0).Release.Service }}
helm.sh/chart: {{ (index . 0).Chart.Name }}-{{ (index . 0).Chart.Version }}
{{- end }}

{{- define "llm-worker.image" -}}
image: "{{ .Values.image.repository }}:{{ .Values.image.tag }}"
imagePullPolicy: {{ .Values.image.pullPolicy }}
{{- end }}

{{/* OpenAI-compatible base URL of a tier: {{ include "llm-worker.llmUrl" (list . "light") }} */}}
{{- define "llm-worker.llmUrl" -}}
{{- $ := index . 0 -}}
http://llm-{{ index . 1 }}.{{ $.Release.Namespace }}.svc.cluster.local:{{ $.Values.llm.port }}/v1
{{- end }}

{{/* Environment of every component. Secrets come from envFrom only: WORKER_DSN refers to the password there. */}}
{{- define "llm-worker.env" -}}
{{- with .Values.database }}
- name: WORKER_DSN
  value: {{ printf "postgresql://%s:$(WORKER_DB_PASSWORD)@%s:%v/%s" .user .host .port .name | quote }}
{{- end }}
- name: WORKER_LLM_LIGHT_BASE_URL
  value: {{ include "llm-worker.llmUrl" (list . "light") | quote }}
- name: WORKER_LLM_LIGHT_MODEL
  value: {{ .Values.llm.light.model | quote }}
- name: WORKER_LLM_HEAVY_BASE_URL
  value: {{ include "llm-worker.llmUrl" (list . "heavy") | quote }}
- name: WORKER_LLM_HEAVY_MODEL
  value: {{ .Values.llm.heavy.model | quote }}
# Images from before the two tiers read only these; they get the light tier.
- name: WORKER_LLM_BASE_URL
  value: {{ include "llm-worker.llmUrl" (list . "light") | quote }}
- name: WORKER_LLM_MODEL
  value: {{ .Values.llm.light.model | quote }}
- name: WORKER_WEB_PORT
  value: {{ .Values.config.webPort | quote }}
- name: WORKER_SCHEDULER_PORT
  value: {{ .Values.config.schedulerPort | quote }}
- name: WORKER_TICK_SECONDS
  value: {{ .Values.config.schedulerTickSeconds | quote }}
{{- with .Values.config.dbLordUrl }}
# patient names for the UI; the token is WORKER_DB_LORD_TOKEN in the Secret
- name: WORKER_DB_LORD_URL
  value: {{ . | quote }}
{{- end }}
{{- end }}

{{- define "llm-worker.extraEnv" -}}
{{- range $k, $v := . }}
- name: {{ $k }}
  value: {{ $v | quote }}
{{- end }}
{{- end }}

{{- define "llm-worker.envFrom" -}}
envFrom:
  - secretRef:
      name: {{ .Values.secretRef }}
{{- end }}
