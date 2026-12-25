"""Adjuster portal, with mandatory Cognito authentication on AWS."""

from pathlib import Path

from portal_auth import create_portal

from .routers import router

app = create_portal(
    "Adjuster Portal", "adjuster", router, Path(__file__).resolve().parent / "static"
)
