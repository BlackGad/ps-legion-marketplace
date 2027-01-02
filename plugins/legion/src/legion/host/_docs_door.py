# Swagger, ReDoc and the description they read. They hold nothing of the owner, so this computer reads them without a key.
import json
from importlib.resources import files
from pathlib import Path
from secrets import token_hex

from fastapi import FastAPI, HTTPException, Request
from starlette.responses import HTMLResponse, JSONResponse, Response

from legion.console._style import DASHBOARD_COLORS
from legion.core._settings_io import SettingsError, load_or_empty
from legion.host._dashboard_door import NO_STORE

ASSETS = files("legion.host")
# Each address and the switches that open it.
PAGES = {
    "/swagger": ("swagger",),
    "/swagger/swagger-ui.css": ("swagger",),
    "/swagger/swagger-ui-bundle.js": ("swagger",),
    "/redoc": ("redoc",),
    "/redoc/redoc.standalone.js": ("redoc",),
    "/openapi.json": ("swagger", "redoc"),
}
_MEDIA = {".css": "text/css", ".js": "text/javascript"}
# Another site cannot load these, not even to learn that Legion runs here.
_HEADERS = NO_STORE | {"Cross-Origin-Resource-Policy": "same-origin"}
_BACKGROUND = DASHBOARD_COLORS["background"]
_TEXT = DASHBOARD_COLORS["text"]
_SURFACE = DASHBOARD_COLORS["selected"]
_LINE = DASHBOARD_COLORS["frame"]
_ACCENT = DASHBOARD_COLORS["id"]

# What both policies share. data: holds the empty tab icon and the libraries' own small pictures.
_POLICY = "default-src 'none'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
# Swagger also shows a picture that "Try it out" fetched, from a blob: address.
_SWAGGER_POLICY = "{policy}; script-src 'nonce-{nonce}'; style-src 'self' 'nonce-{nonce}'; img-src data: blob:"
# ReDoc writes its styles while it runs and gives them no nonce, so inline styles are open. Its search runs in a
# worker that it makes from its own text, so workers may start from blob:.
_REDOC_POLICY = "{policy}; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; img-src data:; worker-src blob:"

# No "Try it out": the stream never ends, a ticket works once and the star takes only the page's key. Their descriptions say so.
_SWAGGER_SCRIPT = """
const untried = ["/channel/events", "/dashboard/box", "/dashboard/pin"];
SwaggerUIBundle({
  url: "/openapi.json",
  dom_id: "#page",
  validatorUrl: null,
  // Swagger gives the JSON part of a letter a file name, which the service refuses. Text goes without one.
  requestInterceptor: async (request) => {
    const metadata = request.body instanceof FormData ? request.body.get("metadata") : null;
    if (metadata instanceof Blob) request.body.set("metadata", await metadata.text());
    return request;
  },
  plugins: [() => ({statePlugins: {spec: {wrapSelectors: {
    allowTryItOutFor: (original) => (state, path, method) => !untried.includes(path) && original(path, method),
  }}}})],
});
"""
_SWAGGER_STYLE = f"""
html.dark-mode, html.dark-mode .swagger-ui, html.dark-mode .swagger-ui .scheme-container {{ background: {_BACKGROUND}; }}
body {{ margin: 0; }}
@media (max-width: 600px) {{
  .swagger-ui .opblock-tag {{ flex-wrap: wrap; }}
  .swagger-ui .opblock-tag small {{ flex-basis: 100%; }}
}}
"""

# ReDoc always adds its maker's logo from the internet. The address is dropped before the browser asks for it.
_REDOC_SCRIPT = """
const remote = (value) => String(value).startsWith("https://cdn.redoc.ly/");
const source = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, "src");
Object.defineProperty(HTMLImageElement.prototype, "src", {...source, set(value) {
  if (!remote(value)) source.set.call(this, value);
}});
const setAttribute = Element.prototype.setAttribute;
Element.prototype.setAttribute = function (name, value) {
  if (name !== "src" || !remote(value)) setAttribute.call(this, name, value);
};
// A developer who writes a program reads that group first. Swagger keeps the order of the description.
fetch("/openapi.json").then((answer) => answer.json()).then((description) => {
  description.tags.sort((one) => (one.name === "Your program" ? -1 : 1));
  Redoc.init(description, OPTIONS, document.getElementById("page"));
});
"""
_FONT = '"Segoe UI", system-ui, sans-serif'
_REDOC_OPTIONS = {
    "nativeScrollbars": True,
    # Samples come open, and so do nested fields, down to the files of a letter.
    "jsonSamplesExpandLevel": "all",
    "schemaExpansionLevel": 3,
    "theme": {
        "colors": {
            "primary": {"main": _ACCENT},
            "text": {"primary": _TEXT, "secondary": DASHBOARD_COLORS["detail"]},
            "border": {"dark": _LINE, "light": _LINE},
            "gray": {"50": _SURFACE, "100": _SURFACE},
            # ReDoc's own green and red are too dark to read on a dark page.
            "responses": {
                name: {"color": color, "backgroundColor": _SURFACE, "tabTextColor": color} for name, color in (("success", "#7FD6A0"), ("error", "#FF8F87"), ("redirect", _TEXT), ("info", _TEXT))
            },
        },
        "typography": {
            "fontFamily": _FONT,
            "headings": {"fontFamily": _FONT},
            "code": {"color": _TEXT, "backgroundColor": _SURFACE},
            "links": {"color": _ACCENT, "visited": _ACCENT, "hover": _ACCENT},
        },
        "schema": {"nestedBackground": _SURFACE, "requireLabelColor": "#FF8F87"},
        "sidebar": {"backgroundColor": _SURFACE, "textColor": _TEXT},
        "rightPanel": {"backgroundColor": "#03060D"},
    },
}
_REDOC_STYLE = f"""
body {{ margin: 0; background: {_BACKGROUND}; color: {_TEXT}; font-family: {_FONT}; }}
img[alt="redocly logo"] {{ display: none; }}
[role="search"] input {{ color: {_TEXT}; }}
/* ReDoc keeps dark words and a white chosen tab whatever the theme says. */
h5, h5 span {{ color: {DASHBOARD_COLORS["detail"]} !important; }}
[role="tab"][aria-selected="true"] {{ background: {_LINE} !important; }}
"""


def _page(title: str, style: str, library: str, script: str, policy: str, *, head: str = "", html: str = "") -> HTMLResponse:
    nonce = token_hex(16)
    body = (
        f'<!doctype html><html lang="en"{html}><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>Legion · {title}</title><link rel="icon" href="data:,">{head}<style nonce="{nonce}">{style}</style>'
        f'<body><div id="page"></div><script nonce="{nonce}" src="{library}"></script><script nonce="{nonce}">{script}</script>'
    )
    # same-origin, not no-referrer: with no-referrer the browser would send "Origin: null" with a POST from the page.
    headers = _HEADERS | {"Content-Security-Policy": policy.format(policy=_POLICY, nonce=nonce), "Referrer-Policy": "same-origin"}
    return HTMLResponse(body, headers=headers)


class DocsDoor:
    def __init__(self, home: Path) -> None:
        self.home = home

    def require(self, request: Request) -> None:
        # Read at each call, so a switch counts at once. Settings that cannot be read open nothing.
        path = request.url.path
        try:
            settings = load_or_empty(self.home, references=False)
        except (SettingsError, OSError):
            raise HTTPException(404) from None
        if not any(getattr(settings, switch) for switch in PAGES[path]):
            raise HTTPException(404)

    def mount(self, app: FastAPI) -> None:
        for path in PAGES:
            name = path.rsplit("/", 1)[1]
            endpoint = {"swagger": self.swagger, "redoc": self.redoc, "openapi.json": self.description}.get(name, self.library)
            app.add_api_route(path, endpoint, methods=["GET"], response_class=Response, include_in_schema=False)

    def swagger(self, request: Request) -> HTMLResponse:
        self.require(request)
        head = '<link rel="stylesheet" href="/swagger/swagger-ui.css">'
        return _page("Swagger", _SWAGGER_STYLE, "/swagger/swagger-ui-bundle.js", _SWAGGER_SCRIPT, _SWAGGER_POLICY, head=head, html=' class="dark-mode"')

    def redoc(self, request: Request) -> HTMLResponse:
        self.require(request)
        script = _REDOC_SCRIPT.replace("OPTIONS", json.dumps(_REDOC_OPTIONS))
        return _page("ReDoc", _REDOC_STYLE, "/redoc/redoc.standalone.js", script, _REDOC_POLICY)

    def description(self, request: Request) -> JSONResponse:
        self.require(request)
        return JSONResponse(request.app.openapi(), headers=_HEADERS)

    def library(self, request: Request) -> Response:
        self.require(request)
        name = request.url.path.rsplit("/", 1)[1]
        data = ASSETS.joinpath(name).read_bytes()  # file-ok: Legion's own package
        return Response(data, media_type=_MEDIA[Path(name).suffix], headers=_HEADERS | {"X-Content-Type-Options": "nosniff"})
