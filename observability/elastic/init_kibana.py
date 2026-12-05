import base64
import json
import os
import urllib.request

auth = "Basic " + base64.b64encode(("sistec_observer:" + os.environ["SISTEC_OBSERVER_PASSWORD"]).encode()).decode()


def post(path, body):
    req = urllib.request.Request("http://kibana:5601" + path, data=json.dumps(body).encode(), headers={
        "Authorization": auth, "Content-Type": "application/json", "kbn-xsrf": "sistec-setup"})
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            json.load(response)
    except Exception:
        raise RuntimeError("No se pudo configurar Kibana: " + path) from None


post("/api/data_views/data_view", {"data_view": {"id": "sistec-logs", "title": "sistec-logs-*",
    "name": "SisTec - solicitudes", "timeFieldName": "@timestamp", "allowNoIndex": True}, "override": True})
post("/api/data_views/default", {"data_view_id": "sistec-logs", "force": True})
post("/api/saved_objects/search/sistec-requests?overwrite=true", {"attributes": {
    "title": "SisTec - seguimiento de solicitudes", "columns": ["app.request_id", "app.route", "app.http_status",
    "app.duration_ms", "app.empresa_id", "app.usuario_id", "app.error_type"], "sort": [["@timestamp", "desc"]],
    "kibanaSavedObjectMeta": {"searchSourceJSON": json.dumps({"query": {"query": "", "language": "kuery"},
        "filter": [], "indexRefName": "kibanaSavedObjectMeta.searchSourceJSON.index"})}},
    "references": [{"name": "kibanaSavedObjectMeta.searchSourceJSON.index", "type": "index-pattern", "id": "sistec-logs"}]})
print("Kibana: vista de logs y búsqueda por request_id configuradas.")
