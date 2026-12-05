"""Generate operator-owned credentials outside the repository, without rotation."""
import argparse
import json
import os
import re
from pathlib import Path
import secrets

KEYS = ("SISTEC_METRICS_TOKEN", "SISTEC_LOG_INGEST_TOKEN", "SISTEC_ELASTIC_PASSWORD",
        "SISTEC_KIBANA_PASSWORD", "SISTEC_LOG_WRITER_PASSWORD", "SISTEC_OBSERVER_PASSWORD", "SISTEC_KIBANA_ENCRYPTION_KEY")


def prepare(directory: Path, profile="all"):
    directory = directory.resolve()
    repo = Path(__file__).resolve().parents[1]
    if directory.is_relative_to(repo):
        raise RuntimeError("El directorio de credenciales debe estar fuera del proyecto")
    if any(character in str(directory) for character in "\n\r\"'$"):
        raise RuntimeError("Utilice un directorio sin comillas, saltos de línea ni signos de dólar")
    directory.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        directory.chmod(0o700)
    config_path = directory / "credentials.json"
    config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.exists() else {}
    monitoring = profile in ("all", "monitoring")
    elk = profile in ("all", "elk")
    keys = tuple(key for key in KEYS if (key == "SISTEC_METRICS_TOKEN" and monitoring) or (key != "SISTEC_METRICS_TOKEN" and elk))
    for key in (*keys, *(("GrafanaPassword",) if monitoring else ())):
        config.setdefault(key, secrets.token_hex(32))
        if not isinstance(config[key], str) or not re.fullmatch(r"[0-9a-f]{64}", config[key]):
            raise RuntimeError("Las credenciales existentes no tienen el formato esperado; no se modificarán")
    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    environment = {key: config[key] for key in keys}
    if monitoring:
        environment["SISTEC_OBS_SECRET_DIR"] = directory.as_posix()
    if elk:
        environment["SISTEC_LOG_INGEST_URL"] = "http://logstash:8080"
    env_path = directory / ("observability.env" if profile == "all" else profile + ".env")
    env_path.write_text("\n".join(f'{key}="{value}"' for key, value in environment.items()) + "\n", encoding="utf-8")
    for filename, value in (("metrics_token", config["SISTEC_METRICS_TOKEN"]), ("grafana_password", config["GrafanaPassword"])) if monitoring else ():
        path = directory / filename
        if not path.exists() or path.read_text(encoding="utf-8") != value:
            path.write_text(value, encoding="utf-8")
        if os.name != "nt":
            # The parent directory is private; Compose mounts only each secret file.
            path.chmod(0o644)
    if os.name != "nt":
        config_path.chmod(0o600)
        env_path.chmod(0o600)
    print(f"Configuración privada: {env_path}")
    print("Se conservaron las credenciales ya existentes. No se modificó la configuración de PostgreSQL ni Redis.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--profile", choices=("monitoring", "elk", "all"), default="all")
    args = parser.parse_args()
    prepare(args.directory, args.profile)
