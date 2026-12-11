{{/*
Expand the name of the chart.
*/}}
{{- define "runwise.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Fully qualified app name, truncated to 63 chars (DNS label limit).
*/}}
{{- define "runwise.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Chart name and version, as used by the chart label.
*/}}
{{- define "runwise.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Common labels.
*/}}
{{- define "runwise.labels" -}}
helm.sh/chart: {{ include "runwise.chart" . }}
{{ include "runwise.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: runwise
{{- end }}

{{/*
Selector labels (immutable once a Deployment exists).
*/}}
{{- define "runwise.selectorLabels" -}}
app.kubernetes.io/name: {{ include "runwise.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
ServiceAccount name.
*/}}
{{- define "runwise.serviceAccountName" -}}
{{- if .Values.serviceAccount.create }}
{{- default (include "runwise.fullname" .) .Values.serviceAccount.name }}
{{- else }}
{{- default "default" .Values.serviceAccount.name }}
{{- end }}
{{- end }}

{{/*
Container image reference; the tag defaults to the chart appVersion.
*/}}
{{- define "runwise.image" -}}
{{- printf "%s:%s" .Values.image.repository (default .Chart.AppVersion .Values.image.tag | toString) }}
{{- end }}

{{/*
True (non-empty) when the chart should create its own Secret.
*/}}
{{- define "runwise.createSecret" -}}
{{- if and (not .Values.secrets.existingSecret) (or .Values.secrets.anthropicApiKey .Values.secrets.slackWebhookUrl .Values.secrets.webhookToken) -}}
true
{{- end -}}
{{- end }}

{{/*
Name of the Secret holding sensitive settings, or empty when there is none.
*/}}
{{- define "runwise.secretName" -}}
{{- if .Values.secrets.existingSecret -}}
{{- .Values.secrets.existingSecret -}}
{{- else if include "runwise.createSecret" . -}}
{{- include "runwise.fullname" . -}}
{{- end -}}
{{- end }}

{{/*
Directory Runwise loads runbooks from. In "replace" mode the extra runbooks live in their own
directory and the built-in ones are ignored.
*/}}
{{- define "runwise.runbookDir" -}}
{{- if and .Values.runbooks.extra (eq .Values.runbooks.mode "replace") -}}
/etc/runwise/runbooks
{{- else -}}
{{- .Values.config.runbookDir -}}
{{- end -}}
{{- end }}

{{/*
Directory the extra runbook files are mounted into.
*/}}
{{- define "runwise.extraRunbookDir" -}}
{{- if eq .Values.runbooks.mode "replace" -}}
/etc/runwise/runbooks
{{- else -}}
{{- printf "%s/extra" (trimSuffix "/" .Values.config.runbookDir) -}}
{{- end -}}
{{- end }}

{{/*
Prometheus job label for the scraped Service (the ServiceMonitor uses the Service name).
*/}}
{{- define "runwise.jobSelector" -}}
job="{{ include "runwise.fullname" . }}", namespace="{{ .Release.Namespace }}"
{{- end }}
