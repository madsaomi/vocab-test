"""Hourly HTTPS checks. Only monitor.notify can send a Telegram message."""
import http.client
import socket
import ssl
import time
from datetime import UTC, datetime, timedelta

from monitor import notify

DOMAINS = ("vocabulary-stanford.uz", "www.vocabulary-stanford.uz")
ORIGIN = "web-production-039b6115.up.railway.app"


def probe(host, address):
    # Connect directly to Railway for origin checks, retaining custom SNI and Host.
    context = ssl.create_default_context()
    with socket.create_connection((address, 443), timeout=10) as raw:
        with context.wrap_socket(raw, server_hostname=host) as tls:
            expiry = ssl.cert_time_to_seconds(tls.getpeercert()["notAfter"])
            tls.sendall(f"GET /healthz HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
            with http.client.HTTPResponse(tls) as response:
                response.begin()
                if response.status != 200 or response.read(16) != b"ok":
                    raise OSError(f"HTTP {response.status}, /healthz")
    return datetime.fromtimestamp(expiry, UTC)


def check(host, address, now):
    label = host + (" (Railway)" if address == ORIGIN else " (Cloudflare)")
    for attempt in range(3):
        try:
            expiry = probe(host, address)
            break
        except (OSError, ValueError, KeyError, http.client.HTTPException) as exc:
            if attempt == 2:
                return f"{label}: HTTPS error: {exc}"
            time.sleep(5)
    stamp = expiry.strftime("%Y-%m-%d %H:%M UTC")
    print(f"{label}: OK, expires {stamp}")
    # Daily warnings at 09:17 Tashkent, hourly during the final 24 hours.
    remaining = expiry - now
    if remaining <= timedelta(days=1) or (now.hour == 4 and remaining <= timedelta(days=14)):
        return f"{label}: TLS certificate expires {stamp}"


def main():
    now = datetime.now(UTC)
    alerts = []
    for host in DOMAINS:
        for address in (host, ORIGIN):
            issue = check(host, address, now)
            if issue:
                print(issue)
                alerts.append(issue)
    if alerts:
        try:
            notify(alerts)
        except Exception:
            raise SystemExit("Telegram delivery failed") from None
        print("Owner notified")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
