"""Idempotent index retention and distinct writer, Kibana and observer accounts."""
import base64
import json
import os
import urllib.request

base = "http://elasticsearch:9200"
authorization = "Basic " + base64.b64encode(("elastic:" + os.environ["SISTEC_ELASTIC_PASSWORD"]).encode()).decode()


def request(method, path, body):
    req = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode(), headers={
        "Authorization": authorization, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            return json.load(response)
    except Exception:
        raise RuntimeError("No se pudo configurar Elasticsearch: " + path) from None


request("PUT", "/_ilm/policy/sistec-logs-retention", {"policy": {"phases": {
    "hot": {"actions": {}}, "delete": {"min_age": "7d", "actions": {"delete": {}}}}}})
properties = {name: {"type": "keyword"} for name in (
    "request_id", "service", "environment", "event_id", "event", "level", "logger", "method", "route", "error_type", "operation")}
properties.update({name: {"type": "long"} for name in ("usuario_id", "empresa_id", "process_id", "http_status")})
properties["duration_ms"] = {"type": "double"}
request("PUT", "/_index_template/sistec-logs", {"index_patterns": ["sistec-logs-*"], "priority": 200,
    "template": {"settings": {"number_of_shards": 1, "number_of_replicas": 0,
        "index.lifecycle.name": "sistec-logs-retention"},
        "mappings": {"dynamic": False, "properties": {"@timestamp": {"type": "date"},
            "app": {"properties": properties}}}}})
request("PUT", "/_security/role/sistec_logs_writer", {"cluster": ["monitor"], "indices": [{
    "names": ["sistec-logs-*"], "privileges": ["create_doc", "create_index", "view_index_metadata"]}]})
request("PUT", "/_security/user/sistec_logs_writer", {"password": os.environ["SISTEC_LOG_WRITER_PASSWORD"],
    "roles": ["sistec_logs_writer"]})
request("POST", "/_security/user/kibana_system/_password", {"password": os.environ["SISTEC_KIBANA_PASSWORD"]})
request("PUT", "/_security/role/sistec_logs_reader", {"indices": [{"names": ["sistec-logs-*"],
    "privileges": ["read", "view_index_metadata"]}]})
request("PUT", "/_security/user/sistec_observer", {"password": os.environ["SISTEC_OBSERVER_PASSWORD"],
    "roles": ["kibana_admin", "sistec_logs_reader"]})
print("Elasticsearch: cuentas, plantilla y retención de siete días configuradas.")
