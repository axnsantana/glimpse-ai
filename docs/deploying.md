# Deploying behind a reverse proxy

Glimpse runs inside your NiceGUI app, so it needs nothing beyond what NiceGUI needs behind nginx, Caddy, Traefik or a cloud load balancer: WebSocket upgrades on the app's path. This page records what was tested, and one setting to check if you use `mcp=`.

## Tested with nginx

On 2026-12-20, nginx 1.24 with its default timeouts (60 seconds for `proxy_read_timeout`), in front of NiceGUI 4.2 and Chromium, with this config:

```nginx
map $http_upgrade $connection_upgrade {
    default upgrade;
    ''      close;
}

server {
    listen 80;
    server_name app.example.com;

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

This is NiceGUI's usual WebSocket setup. Nothing in it is specific to Glimpse, and no timeout had to be raised.

| Check | Result |
|---|---|
| A normal answer streams in, with its source chip and "What the assistant saw" (example 02, offline demo) | Passed |
| A model that says nothing for 90 seconds, longer than the proxy's 60-second read timeout, then answers | Passed. NiceGUI's Socket.IO pings keep the connection open |
| An answer that streams for 90 seconds | Passed |
| The panel left idle for 4 minutes, then a question | Passed |
| A reload with `keep_history=True` shows the conversation again | Passed |
| Closing the tab mid-answer stops the model call | Passed. The server log showed the engine cancelled within seconds |

[`tests/e2e/proxy_app.py`](../tests/e2e/proxy_app.py) is the page used for the slow checks. Its engine answers by the question, "silent 90" or "long 90", and logs when an answer is cancelled, so you can repeat the checks behind your own proxy.

A request that waits longer than `request_timeout=` (300 seconds by default) with no event from the model is given up on, whatever the proxy does.

## If you use `mcp=`

A proxy on the same computer connects to the app from `127.0.0.1`, so to Glimpse every request through it can look local. Glimpse refuses MCP requests from other computers unless you pass `mcp_allow_remote=True`, and with a proxy it relies on three things to tell:

- `proxy_set_header Host $host;` makes the MCP endpoint refuse a request for your public host name (421, "Invalid Host header").
- `X-Forwarded-For`, `X-Real-IP`, `Forwarded`, `Via` or `X-Forwarded-Host` makes Glimpse refuse the request (403), and Uvicorn uses `X-Forwarded-For` for the client address too.
- With `mcp=True`, every request still needs the token from a browser the user paired.

A bare `proxy_pass` that sets none of these headers passes requests from anywhere as local. That matters most for `mcp="dev"`, which needs no token. Never run `mcp="dev"` behind a proxy, and if you don't want agents to reach the app from outside, block the path at the proxy:

```nginx
location /_glimpse/mcp { return 404; }
```

## If you use `history=`

A folder must be on a disk that outlives the server. On Cloud Run and similar hosts the local disk is lost with each instance, so use a bucket. Several servers can share one location. The bucket needs `roles/storage.objectUser` for the account your app runs as. See [history.md](history.md).

## Not tested yet

Caddy, Traefik and cloud load balancers, and HTTP/2 between the proxy and the browser. They need the same WebSocket support, and reports are welcome in [#14](https://github.com/axnsantana/glimpse-ai/issues/14).
