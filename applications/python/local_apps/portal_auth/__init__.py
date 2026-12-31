"""Shared portal boundary. Only the local demo uses the browser's mock sign-in."""

import base64
import hashlib
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from time import time_ns
from urllib.parse import urlencode

import httpx
import jwt
from claims_core import aws
from claims_core.config import load_environment, workspace_root
from claims_observability import PortalTracing
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

TOKEN = "__Host-claims-id"
FLOW = "__Host-claims-login"


class Cognito:
    """Authorization code + PKCE with a separate public app client per portal."""

    def __init__(self, role):
        aws.validate_application()
        if role == "customer":
            arn = aws.required("AGENTCORE_RUNTIME_ARN")
            if not re.fullmatch(r"arn:aws:bedrock-agentcore:us-east-2:\d{12}:runtime/[\w-]+", arn):
                raise RuntimeError("Invalid AGENTCORE_RUNTIME_ARN")
        self.role = role
        self.origin = aws.required("PORTAL_ORIGIN")
        self.domain = aws.required("COGNITO_DOMAIN")
        self.client = aws.required("COGNITO_CLIENT_ID")
        pool = aws.required("COGNITO_USER_POOL_ID")
        if not re.fullmatch(r"https://[a-z0-9.-]+", self.origin):
            raise RuntimeError("PORTAL_ORIGIN must be an HTTPS origin")
        if not re.fullmatch(
            r"https://[a-z0-9-]+\.auth\.us-east-2\.amazoncognito\.com", self.domain
        ):
            raise RuntimeError("Invalid COGNITO_DOMAIN")
        if not re.fullmatch(r"us-east-2_[A-Za-z0-9]+", pool):
            raise RuntimeError("Invalid COGNITO_USER_POOL_ID")
        self.issuer = f"https://cognito-idp.{aws.region()}.amazonaws.com/{pool}"
        self.keys = jwt.PyJWKClient(f"{self.issuer}/.well-known/jwks.json", timeout=5)
        self.callback = self.origin + "/auth/callback"

    def verify(self, token, nonce=None):
        key = self.keys.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            issuer=self.issuer,
            audience=self.client,
            options={"require": ["exp", "iat", "sub", "token_use"], "strict_aud": True},
        )
        if claims["token_use"] != "id" or not claims["sub"]:
            raise jwt.InvalidTokenError()
        if nonce and claims.get("nonce") != nonce:
            raise jwt.InvalidTokenError()
        groups = claims.get("cognito:groups")
        if groups != [self.role]:
            raise PermissionError
        return claims["sub"]

    def login(self):
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        params = urlencode(
            dict(
                response_type="code",
                scope="openid",
                client_id=self.client,
                redirect_uri=self.callback,
                state=state,
                nonce=nonce,
                code_challenge=challenge.rstrip(b"=").decode(),
                code_challenge_method="S256",
            )
        )
        response = RedirectResponse(f"{self.domain}/oauth2/authorize?{params}", 303)
        response.set_cookie(
            FLOW,
            f"{state}.{nonce}.{verifier}",
            max_age=300,
            secure=True,
            httponly=True,
            samesite="lax",
        )
        return response

    async def finish(self, request):
        flow = request.cookies.get(FLOW, "").split(".")
        code = request.query_params.get("code")
        if (
            not code
            or len(flow) != 3
            or not all(flow)
            or request.query_params.get("state") != flow[0]
        ):
            return JSONResponse({"detail": "Invalid sign-in request"}, 400)
        async with httpx.AsyncClient(timeout=10) as http:
            response = await http.post(
                self.domain + "/oauth2/token",
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "client_id": self.client,
                    "redirect_uri": self.callback,
                    "code_verifier": flow[2],
                },
            )
        response.raise_for_status()
        token = response.json()["id_token"]
        await run_in_threadpool(self.verify, token, flow[1])
        result = RedirectResponse(self.origin + "/", 303)
        result.delete_cookie(FLOW, secure=True, httponly=True)
        result.set_cookie(TOKEN, token, secure=True, httponly=True, samesite="lax")
        return result

    async def protect(self, request, call_next):
        path = request.url.path
        api = path.startswith("/api/")
        if request.method not in {"HEAD", "GET"} and request.headers.get("origin") != self.origin:
            return JSONResponse({"detail": "Invalid origin"}, 403)
        try:
            if path == "/auth/callback":
                return await self.finish(request)
            token = request.cookies.get(TOKEN)
            if not token:
                raise jwt.InvalidTokenError()
            request.state.subject = await run_in_threadpool(self.verify, token)
        except PermissionError:
            return JSONResponse({"detail": "Incorrect portal role"}, 403)
        except (jwt.PyJWTError, httpx.HTTPError, ValueError, KeyError, TypeError):
            if api or path == "/auth/callback":
                return JSONResponse({"detail": "Sign-in required"}, 401)
            return self.login()
        return await call_next(request)


def frontend(role: str) -> Path:
    directory = {"customer": "customer-portal", "adjuster": "adjuster-portal"}[role]
    module = Path(__file__).resolve()
    # Container wheels include a private copy. Editable installs read the checkout.
    packaged = module.parent / "frontend"
    root = packaged if packaged.is_dir() else workspace_root().parent.parent / "shared/frontend"
    return root / directory


def create_portal(title: str, role: str, router) -> FastAPI:
    load_environment()
    auth = Cognito(role) if aws.aws_mode() else None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        tracing = None
        if auth is None and not aws.aws_mode():
            tracing = PortalTracing.configured(role, workspace_root() / ".local/langfuse.env")
        app.state.tracing = tracing
        try:
            yield
        finally:
            app.state.tracing = None
            if tracing:
                await run_in_threadpool(tracing.close)

    app = FastAPI(title=title, lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, exc):
        return JSONResponse({"detail": "Invalid request"}, 422)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        if request.url.path == "/healthz" and request.method == "GET":
            response = JSONResponse({"status": "ok"})
        elif auth:
            response = await auth.protect(request, call_next)
        else:
            peer = request.client.host if request.client else ""
            host = request.url.hostname
            loopback = peer in {"127.0.0.1", "::1"} and host in {"localhost", "127.0.0.1", "::1"}
            internal = peer == "testclient" and host == "testserver"
            origin = request.headers.get("origin")
            if not (loopback or internal) or (
                origin is not None and origin != str(request.base_url).rstrip("/")
            ):
                response = JSONResponse({"detail": "Local access only"}, 403)
            elif tracing := getattr(app.state, "tracing", None):
                start = time_ns()
                status = 500
                try:
                    response = await call_next(request)
                    status = response.status_code
                finally:
                    template = getattr(request.scope.get("route"), "path", "")
                    tracing.record(template, status, start)
            else:
                response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/api/identity")
    def identity():
        return {"role": role if auth else None}

    app.include_router(router)
    app.mount("/", StaticFiles(directory=frontend(role), html=True), name="static")
    return app
