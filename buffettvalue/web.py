"""Legacy local UI. Manual inputs cannot produce financial valuations."""
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def page(error=None):
    warning = ('<p role="alert">' + escape(str(error)) + '</p>') if error else ''
    return ("""<!doctype html><html lang="fr"><head><meta charset="utf-8">
<title>BuffettValue — DCF</title><meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{font:16px system-ui;max-width:760px;margin:2rem auto;padding:0 1rem}
.notice{background:#fff4d6;padding:1rem}p[role=alert]{color:#a00}</style></head><body>
<h1>BuffettValue — DCF</h1>
<p class="notice">Cette interface locale ne calcule plus de valorisation. Aucun résultat n’est produit à partir
d’hypothèses, de fichiers ou de prix saisis manuellement. Utilisez l’application servie, qui exige
Company Facts SEC et un cours MKD avec provenance. Les observations MKD restent staged_unverified.</p>""" +
            warning + '</body></html>')


class Handler(BaseHTTPRequestHandler):
    def _respond(self, status, body, content_type="text/html; charset=utf-8"):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/":
            return self._respond(200, page())
        if self.path == "/health":
            return self._respond(200, '{"status":"ok","mode":"RESEARCH_ONLY","dcf_enabled":false}', "application/json")
        return self._respond(404, "Not found", "text/plain")

    def do_POST(self):
        if self.path != "/calculate":
            return self._respond(404, "Not found", "text/plain")
        return self._respond(
            422,
            page(error="Calcul refusé : seules les données SEC et MKD avec provenance permettent un DCF."),
        )


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("invalid port")
    print(f"BuffettValue DCF: http://127.0.0.1:{args.port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
