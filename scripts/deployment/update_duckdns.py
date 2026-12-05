"""Update the approved DuckDNS hostname without logging its account token."""
import argparse
import ipaddress
import os
import socket
import sys
import time
import urllib.parse
import urllib.request

HOSTNAME = "sistecdomain.duckdns.org"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def validate(hostname: str, address: str, token: str) -> str:
    if hostname != HOSTNAME:
        raise ValueError("Only the approved DuckDNS hostname may be changed")
    ip = ipaddress.IPv4Address(address)
    if not ip.is_global:
        raise ValueError("Use the application's public Elastic IPv4 address")
    if not token or any(character in token for character in "\r\n\x00"):
        raise ValueError("Configure the DUCKDNS_TOKEN repository secret")
    return str(ip)


def update(hostname: str, address: str, token: str) -> None:
    address = validate(hostname, address, token)
    parameters = urllib.parse.urlencode({"domains": hostname.removesuffix(".duckdns.org"),
                                         "token": token, "ip": address})
    request = urllib.request.Request("https://www.duckdns.org/update?" + parameters,
                                     headers={"User-Agent": "SisTec-deployment/1"})
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=20) as response:
            result = response.read(256).decode("ascii").strip()
    except Exception:
        # HTTP exceptions embed the request URL, which contains the account token.
        raise RuntimeError("DuckDNS update could not be confirmed; check connectivity and the repository secret") from None
    if result != "OK":
        raise RuntimeError("DuckDNS rejected the update; verify domain ownership and DUCKDNS_TOKEN")


def wait_for_dns(hostname: str, address: str, timeout: int = 300) -> None:
    deadline = time.monotonic() + timeout
    while True:
        try:
            answers = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
            ipv4 = {answer[4][0] for answer in answers if answer[0] == socket.AF_INET}
            ipv6 = {answer[4][0] for answer in answers if answer[0] == socket.AF_INET6}
            if ipv4 == {address} and not ipv6:
                return
        except socket.gaierror:
            pass
        if time.monotonic() >= deadline:
            raise RuntimeError("DNS has not converged to the application IPv4; check cached A records and stale AAAA records")
        time.sleep(5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--hostname", required=True)
    parser.add_argument("--ipv4", required=True)
    args = parser.parse_args()
    try:
        update(args.hostname, args.ipv4, os.environ.get("DUCKDNS_TOKEN", ""))
        wait_for_dns(args.hostname, args.ipv4)
        print("DuckDNS points to the application Elastic IP; DNS verification passed.")
    except Exception as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
