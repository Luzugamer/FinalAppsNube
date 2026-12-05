"""Create a persistent MFA encryption key outside the repository; never rotate it."""
import argparse
import os
from pathlib import Path
import re
import secrets


def prepare(directory):
    directory = directory.resolve()
    if directory.is_relative_to(Path(__file__).resolve().parents[1]):
        raise RuntimeError("La clave MFA debe guardarse fuera del repositorio")
    directory.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        directory.chmod(0o700)
    path = directory / "mfa.env"
    if path.exists():
        value = path.read_text(encoding="utf-8").strip()
        if not re.fullmatch(r"MFA_ENCRYPTION_KEY=[0-9a-f]{64}", value):
            raise RuntimeError("El archivo existente no tiene el formato esperado; no se modificó")
    else:
        with path.open("x", encoding="utf-8") as output:
            output.write("MFA_ENCRYPTION_KEY=" + secrets.token_hex(32) + "\n")
    if os.name != "nt":
        path.chmod(0o600)
    print(f"Clave persistente preparada: {path}")
    print("Conserve este archivo junto a las copias de seguridad; no se muestra ni se rota su contenido.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, required=True)
    prepare(parser.parse_args().directory)
