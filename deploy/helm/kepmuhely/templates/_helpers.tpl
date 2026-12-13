{{- define "kepmuhely.fullname" -}}
{{- printf "%s" .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "kepmuhely.selectorLabels" -}}
app.kubernetes.io/name: kepmuhely
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "kepmuhely.labels" -}}
{{ include "kepmuhely.selectorLabels" . }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version }}
{{- end -}}
