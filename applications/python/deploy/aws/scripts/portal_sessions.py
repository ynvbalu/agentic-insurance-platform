"""Separate Cognito authorization-code flows for the two synthetic portal accounts."""

from getpass import getpass
from html.parser import HTMLParser
from urllib.parse import parse_qs, urljoin, urlsplit

from demo_services import USERS
from inventory import require


class LoginForm(HTMLParser):
    def __init__(self):
        super().__init__()
        self.forms = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "form" and (fields.get("method") or "").lower() == "post":
            self.current = (fields.get("action") or "", {})
        if tag == "input" and self.current and fields.get("name"):
            if (
                fields.get("type") in ("hidden", "password", "text", "email")
                or fields["name"] == "username"
            ):
                self.current[1][fields["name"]] = fields.get("value") or ""

    def handle_endtag(self, tag):
        if tag == "form" and self.current:
            if {"username", "password", "_csrf"} <= self.current[1].keys():
                self.forms.append(self.current)
            self.current = None


def authenticate(client, role, origin, domain, client_id):
    response = client.get(origin + "/")
    require(response.status_code == 303, "Portal did not request sign-in")
    target = response.headers["location"]
    query = parse_qs(urlsplit(target).query)
    callback = origin + "/auth/callback"
    require(
        target.startswith(domain + "/oauth2/authorize?")
        and query["redirect_uri"] == [callback]
        and query["client_id"] == [client_id]
        and query["code_challenge_method"] == ["S256"]
        and len(query["state"]) == 1,
        "Unverified authorization request",
    )
    for _ in range(4):
        require(target.startswith(domain + "/"), "Unexpected Cognito redirect")
        page = client.get(target)
        if page.status_code == 200:
            break
        require(page.status_code in (302, 303), "Cognito unavailable")
        target = urljoin(target, page.headers["location"])
    form = LoginForm()
    form.feed(page.text)
    require(form.forms, "Expected the demo Cognito username and password form")
    action, fields = form.forms[0]
    action = urljoin(target, action)
    require(
        action.split("?")[0] == domain + "/login" and fields["_csrf"], "Unverified sign-in form"
    )
    fields.update(username=USERS[role], password=getpass(f"Password for {USERS[role]}: "))
    response = client.post(action, data=fields, headers={"Origin": domain, "Referer": target})
    require(response.status_code in (302, 303), "Cognito sign-in failed. Check the demo user.")
    redirect = response.headers["location"]
    result = parse_qs(urlsplit(redirect).query)
    require(
        redirect.startswith(callback + "?")
        and result.get("state") == query["state"]
        and result.get("code"),
        "Invalid login callback",
    )
    require(client.get(redirect).status_code == 303, "Portal rejected login")
    require(
        client.get(origin + "/api/identity").raise_for_status().json() == {"role": role},
        "Portal role mismatch",
    )
