# Web server and TLS

Users' services reach jobgate over HTTPS, either directly (jobgate speaks
TLS itself) or through a reverse proxy that terminates TLS. Either way,
tell jobgate the address users reach it at, `public_url`: the API docs at
`/api/docs` show it and send their test requests there, and
`/.well-known/jobgate` reports it.

| Setting | Directly | Behind a proxy on the same host |
|---|---|---|
| `host` | `0.0.0.0` (or the public address) | `127.0.0.1` |
| `port` | e.g. `8443` | e.g. `7777` |
| `tls_cert`, `tls_key` | the certificate and key | unset |
| `public_url` | `https://jobgate.example.org:8443` | `https://jobgate.example.org` |
| `forwarded_allow_ips` | the default (no proxy to trust) | the proxy: `127.0.0.1` (the default) |

jobgate refuses plain HTTP on anything but a loopback address. With the
proxy on another host, listen on the internal address and set
`allow_plain_http = true` and `forwarded_allow_ips` to the proxy's address.

=== "No proxy (TLS in jobgate)"

    jobgate serves HTTPS itself with `tls_cert` (the certificate with its
    chain, PEM) and `tls_key`. The same settings three ways:

    === "TOML file"

        ```toml
        host = "0.0.0.0"
        port = 8443
        tls_cert = "/etc/jobgate/tls/fullchain.pem"
        tls_key = "/etc/jobgate/tls/privkey.pem"
        public_url = "https://jobgate.example.org:8443"
        ```

    === "Environment"

        ```console
        JOBGATE_HOST=0.0.0.0
        JOBGATE_PORT=8443
        JOBGATE_TLS_CERT=/etc/jobgate/tls/fullchain.pem
        JOBGATE_TLS_KEY=/etc/jobgate/tls/privkey.pem
        JOBGATE_PUBLIC_URL=https://jobgate.example.org:8443
        ```

    === "Command line"

        ```console
        jobgate serve --host 0.0.0.0 --port 8443 \
          --tls-cert /etc/jobgate/tls/fullchain.pem \
          --tls-key /etc/jobgate/tls/privkey.pem \
          --public-url https://jobgate.example.org:8443
        ```

    - The service account must be able to read the key: e.g. group
      `jobgate`, mode `0640`. With systemd, the key can stay root's and be
      handed over like a [secret](configuration.md#secrets):
      `LoadCredential=tls-key:/etc/jobgate/tls/privkey.pem` and
      `Environment=JOBGATE_TLS_KEY=%d/tls-key` in the unit (`%d` is the
      service's credentials directory).
    - jobgate reads the certificate at start: restart it after renewal
      (e.g. a certbot `--deploy-hook "systemctl restart jobgate"`).
    - Port 443 needs the capability to bind it: in the
      [hardened unit](systemd.md), uncomment the two
      `CAP_NET_BIND_SERVICE` lines and set `port = 443` and
      `public_url = "https://jobgate.example.org"`.
    - `jobgate init --host 0.0.0.0 --port 8443 --tls-cert ... --tls-key ...
      --public-url ...` writes these settings.

=== "nginx"

    jobgate listens on `127.0.0.1:7777`; nginx terminates TLS and passes
    the scheme and the client's address on.

    ```nginx
    server {
        listen 443 ssl;
        http2 on;
        server_name jobgate.example.org;
        ssl_certificate     /etc/letsencrypt/live/jobgate.example.org/fullchain.pem;
        ssl_certificate_key /etc/letsencrypt/live/jobgate.example.org/privkey.pem;

        location / {
            proxy_pass http://127.0.0.1:7777;
            proxy_set_header Host              $host;
            proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto $scheme;
        }
    }
    ```

    ```toml
    # jobgate
    host = "127.0.0.1"
    port = 7777
    public_url = "https://jobgate.example.org"
    ```

    **Under a path prefix**, e.g. `https://services.example.org/jobgate/`:
    the trailing slashes make nginx strip the prefix, so jobgate keeps
    serving `/api/...`.

    ```nginx
    location /jobgate/ {
        proxy_pass http://127.0.0.1:7777/;
        proxy_set_header Host              $host;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
    ```

    ```toml
    public_url = "https://services.example.org/jobgate"
    ```

=== "Apache httpd"

    With `mod_ssl`, `mod_proxy`, `mod_proxy_http` and `mod_headers`:

    ```apache
    <VirtualHost *:443>
        ServerName jobgate.example.org
        SSLEngine on
        SSLCertificateFile    /etc/letsencrypt/live/jobgate.example.org/fullchain.pem
        SSLCertificateKeyFile /etc/letsencrypt/live/jobgate.example.org/privkey.pem

        ProxyPreserveHost On
        RequestHeader set X-Forwarded-Proto "https"
        ProxyPass        / http://127.0.0.1:7777/
        ProxyPassReverse / http://127.0.0.1:7777/
    </VirtualHost>
    ```

    `mod_proxy` adds `X-Forwarded-For` itself.

    ```toml
    # jobgate
    host = "127.0.0.1"
    port = 7777
    public_url = "https://jobgate.example.org"
    ```

    **Under a path prefix:**

    ```apache
    ProxyPass        /jobgate/ http://127.0.0.1:7777/
    ProxyPassReverse /jobgate/ http://127.0.0.1:7777/
    ```

    ```toml
    public_url = "https://services.example.org/jobgate"
    ```

=== "Caddy"

    Caddy gets and renews the certificate itself, and sets
    `X-Forwarded-For` and `X-Forwarded-Proto`.

    ```caddy
    jobgate.example.org {
        reverse_proxy 127.0.0.1:7777
    }
    ```

    ```toml
    # jobgate
    host = "127.0.0.1"
    port = 7777
    public_url = "https://jobgate.example.org"
    ```

    **Under a path prefix:** `handle_path` strips it.

    ```caddy
    services.example.org {
        handle_path /jobgate/* {
            reverse_proxy 127.0.0.1:7777
        }
    }
    ```

    ```toml
    public_url = "https://services.example.org/jobgate"
    ```

## What jobgate takes from the proxy

- **The scheme and the client's address** from `X-Forwarded-Proto` and
  `X-Forwarded-For`, but only from the addresses in
  `forwarded_allow_ips`. Anyone else's headers are ignored, so nobody can
  pretend to be on HTTPS or come from elsewhere.
- **The host** from `Host`; keep the proxy passing it on
  (`proxy_set_header Host $host`, `ProxyPreserveHost On`; Caddy does).
- **Never the path prefix.** The proxy strips it, and `public_url` tells
  jobgate what it was. Without `public_url`, the docs use scheme and host
  from the request, without a prefix. The docs page and the redirect from
  `/` to the docs work behind any prefix regardless: their links are
  relative.

## Checking it

```console
curl -s https://jobgate.example.org/.well-known/jobgate      # "url" is public_url
curl -sI https://jobgate.example.org/                        # 302 to api/docs
curl -s https://jobgate.example.org/api/docs/openapi.json | python3 -c \
  'import json, sys; print(json.load(sys.stdin)["servers"])'
```

Then open `https://jobgate.example.org/api/docs` in a browser.
