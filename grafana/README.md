# Grafana Cloud monitoring

The FastAPI API exposes `/metrics` in Prometheus text format. Its request count and duration metrics use route templates rather than raw URLs. Gemini request, latency, and provider-reported token metrics are recorded only when actual Gemini calls occur. On Render's Linux runtime, the process collector provides CPU-time and resident-memory metrics. RAG panels remain empty until the application records real retrievals.

## Render

On the API service, set `PROMETHEUS_METRICS_TOKEN` to a long, random secret in the Render environment settings, then manually deploy a revision containing the monitoring implementation. Do not add the token to source control. The endpoint returns `503` when the setting is empty and requires a Bearer token once configured.

## Grafana Cloud

Use the existing Grafana Cloud Prometheus datasource and its hosted metrics endpoint/scrape configuration:

- Scrape URL: `https://liflow-api-byyo.onrender.com/metrics`
- Authentication: Bearer token, using the same secret value as `PROMETHEUS_METRICS_TOKEN` (do not include the `Bearer ` prefix in the token field)
- Scrape interval: `5s` (optional; matches the dashboard refresh)

Import `liflow-monitoring-dashboard.json` and select the existing Prometheus datasource. No Alloy worker or extra Grafana Cloud environment variables are required for hosted scraping. The dashboard displays only samples emitted by the API; it does not fill missing data with invented values.
