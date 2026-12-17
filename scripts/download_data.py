"""Download KAP and macro inputs independently. No training or report publication."""
import argparse
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent


def require_network():
    if os.environ.get("CODEX_SANDBOX_NETWORK_DISABLED") == "1":
        raise SystemExit("Bu Codex oturumunda ağ kapalı (CODEX_SANDBOX_NETWORK_DISABLED=1). "
                         "İndirme için ağ erişimli bir oturum veya macOS Terminal kullanın.")


def diagnose(url):
    try:
        with urlopen(url, timeout=12) as response:
            return f"HTTP {response.status}", True
    except HTTPError as exc:
        return f"HTTP {exc.code}", False
    except (URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        stage = "DNS" if isinstance(reason, socket.gaierror) else "TLS" if isinstance(reason, ssl.SSLError) else "Bağlantı"
        return f"{stage} hatası: {reason}", False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Only diagnose public website connectivity")
    parser.add_argument("--source", choices=["kap", "macro", "all"], default="all")
    args = parser.parse_args()
    require_network()
    failed = []
    for source, url, commands in [
        ("kap", "https://www.kap.org.tr/en", [
            ["fetch_kap_financials_2010_2020.py", "--archives-only"],
            ["fetch_kap_financials_2010_2020.py", "--catalog-only"]]),
        ("macro", "https://www.tcmb.gov.tr/", [["fetch_external_macro_and_risk.py", "--refresh"]]),
    ]:
        if args.source not in ("all", source):
            continue
        if args.check:
            status, ok = diagnose(url)
            print(url, status, flush=True)
            if not ok:
                failed.append(source)
            continue
        for script, *flags in commands:
            result = subprocess.run([sys.executable, "-B", str(HERE/script), *flags])
            if result.returncode:
                failed.append(" ".join([script, *flags]))
    if failed:
        raise SystemExit("Tamamlanamayan işlemler: " + ", ".join(failed))


if __name__ == "__main__":
    main()
