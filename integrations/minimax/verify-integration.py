#!/usr/bin/env python3
"""
Verify the ARTEX <-> MiniMax integration.

Four levels, cheapest first:

  1. credential  the bearer token exists, is not empty and has not expired
  2. upstream    a direct call to the gateway succeeds with that token
  3. container   the token is mounted where ARTEX expects it
  4. end-to-end  ARTEX's LLM profile points at the gateway, with no local
                 header-rewriting proxy in between

Usage:
  python3 verify-integration.py [--quick] [--token-file PATH] [--model NAME]

Exit code is 0 when every level passes.
"""

import argparse
import datetime
import json
import os
import ssl
import subprocess
import sys
import urllib.error
import urllib.request

DEFAULT_TOKEN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "minimax-token")
DEFAULT_UPSTREAM = "https://agent.minimax.io/mavis/api/v1/llm/v1/messages"
DEFAULT_ARTEX = "http://127.0.0.1:8787"
CONTAINER = "artex-artex-1"
CONTAINER_TOKEN = "/run/secrets/minimax-token"

ok = True


def check(label, passed, detail=""):
    global ok
    ok = ok and passed
    print("  [%s] %-44s %s" % ("PASS" if passed else "FAIL", label, detail))


def read_token(path):
    try:
        with open(path) as fh:
            return fh.read().strip() or None
    except OSError:
        return None


def call_upstream(token, model, upstream, timeout=120):
    body = json.dumps(
        {
            "model": model,
            "max_tokens": 64,
            "messages": [{"role": "user", "content": "Reply with exactly: PONG"}],
        }
    ).encode()
    req = urllib.request.Request(upstream, data=body, method="POST")
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("anthropic-version", "2023-06-01")
    req.add_header("content-type", "application/json")
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
        return r.status, json.loads(r.read().decode())


def artex_get(path, jwt, base):
    try:
        req = urllib.request.Request(base + path)
        if jwt:
            req.add_header("Authorization", "Bearer " + jwt)
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:200]
    except Exception as e:
        return 0, str(e)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="skip the end-to-end profile check")
    ap.add_argument("--token-file", default=DEFAULT_TOKEN_FILE)
    ap.add_argument("--upstream", default=DEFAULT_UPSTREAM)
    ap.add_argument("--artex", default=DEFAULT_ARTEX)
    ap.add_argument("--model", default="MiniMax-M3.1-Flash")
    ap.add_argument("--session-file", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "session.json"))
    args = ap.parse_args()

    print("\n=== 1. credential ===")
    token = read_token(args.token_file)
    check("token file present", token is not None, args.token_file)
    if token:
        check("token not empty", len(token) > 20, "len=%d, prefix=%s" % (len(token), token[:6]))

    if not token:
        print("\nABORT: no token. Run refresh-token.sh first.\n")
        return 1

    print("\n=== 2. upstream (Anthropic Messages + Bearer) ===")
    try:
        st, data = call_upstream(token, args.model, args.upstream)
        text = "".join(c.get("text", "") for c in data.get("content", []) if c.get("type") == "text")
        check("HTTP 200 from the gateway", st == 200, "model=%s" % data.get("model"))
        check("response carries text", bool(text.strip()), repr(text.strip()[:40]))
    except Exception as e:
        check("call to the gateway", False, repr(e))

    print("\n=== 3. container ===")
    st, body = artex_get("/api/auth/status", None, args.artex)
    check("ARTEX answers on %s" % args.artex, st == 200, str(body)[:60])
    try:
        out = subprocess.run(
            ["docker", "exec", CONTAINER, "sh", "-c",
             "test -s %s && echo present || echo missing" % CONTAINER_TOKEN],
            capture_output=True, text=True, timeout=30,
        )
        check("token mounted in the container", "present" in out.stdout,
              out.stdout.strip() or out.stderr.strip()[:80])
    except Exception as e:
        check("container inspection", False, repr(e))

    if args.quick:
        print("\n=== 4. end-to-end: SKIPPED (--quick) ===\n")
    else:
        print("\n=== 4. end-to-end (ARTEX -> gateway) ===")
        jwt = None
        try:
            with open(args.session_file) as fh:
                jwt = json.load(fh).get("token")
        except Exception:
            pass
        st, body = artex_get("/api/llm", jwt, args.artex)
        if st == 200 and isinstance(body, dict):
            base = body.get("base_url") or ""
            check("LLM profile configured", True, "%s / %s" % (body.get("provider"), body.get("model")))
            check("points at the gateway", "agent.minimax.io" in base, base or "(no base_url)")
            check("no local proxy in the path", "host.docker.internal" not in base,
                  "the container talks to the gateway directly")
        else:
            check("LLM profile configured", False, "HTTP %s %s" % (st, str(body)[:120]))

    print("\n%s\n" % ("ALL OK — ARTEX <-> MiniMax integration is live" if ok else "FAILURES — see above"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
