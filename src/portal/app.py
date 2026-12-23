"""The web application: one FastAPI app serving the API, consent pages, the upload page, the search API and the MCP
server (/mcp).

Published files (`/p/...`, `/index.jsonl`, `/llms.txt`) are static and served by Caddy from the
published directory; the app does not serve them in production.
"""

import asyncio
import contextlib
import hmac
import ipaddress
import logging
import os
import re
import tempfile
import urllib.parse
from contextlib import asynccontextmanager
from importlib import resources
from pathlib import Path

import claimset
from fastapi import Body, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import (
    __version__,
    areas,
    consent,
    fetch,
    history,
    ids,
    indexer,
    latex,
    mcp_server,
    notices,
    pages,
    previews,
    ratelimit,
    read,
    scores,
    search,
    site,
    submissions,
    worker,
)
from . import uploads as uploads_
from .config import Settings
from .db import make_pool
from .orcid import OrcidClient, OrcidError

log = logging.getLogger("portal")

#: How often pending submissions past their consent window are deleted.
EXPIRY_INTERVAL_SECONDS = 600

#: No search engine indexes a sign-in address or follows it on.
NOINDEX = "noindex, nofollow"
#: The upload page runs only its own script and sends only to this site; nothing submitted is rendered.
UPLOAD_PAGE_CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; "
                   "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")

#: Pages the app renders (search): no scripts; the site's own styles, fonts and images.
PAGE_CSP = ("default-src 'none'; style-src 'self'; font-src 'self'; img-src 'self'; form-action 'self'; "
            "frame-ancestors 'none'; base-uri 'none'")
#: The home page, as Caddy serves it: the same, and page.js (the claim example's pop-ups).
HOME_CSP = PAGE_CSP.replace("default-src 'none';", "default-src 'none'; script-src 'self';")


class UploadTooLarge(Exception):
    pass


async def _save_body(request, directory):
    """Stream the request body to a temporary file, refusing more than MAX_UPLOAD_BYTES."""
    directory.mkdir(parents=True, exist_ok=True)
    fh = tempfile.NamedTemporaryFile(dir=directory, prefix="upload-", delete=False)
    size = 0
    try:
        async for chunk in request.stream():
            size += len(chunk)
            if size > submissions.MAX_UPLOAD_BYTES:
                raise UploadTooLarge
            fh.write(chunk)
    except BaseException:
        fh.close()
        Path(fh.name).unlink(missing_ok=True)
        raise
    fh.close()
    return Path(fh.name), size


def _client_ip(request):
    host = request.client.host if request.client else None
    try:
        return str(ipaddress.ip_address(host)) if host else None
    except ValueError:                                      # not an address (the test client): no per-address cap
        return None


def _static(name):
    return (resources.files("portal") / "static" / name).read_text(encoding="utf-8")


def _error(status, message, errors=(), warnings=()):
    return JSONResponse({"error": message, "errors": list(errors), "warnings": list(warnings)}, status_code=status)


def _publisher(settings):
    """What publication uses: {registry, store, classifier}, and in github mode {remote, archive} (design §5)."""
    from .classify import HttpClassifier
    from .registry import Registry
    from .storage import FileStore
    out = {"store": FileStore(settings.published_dir, settings.base_url),
           "classifier": HttpClassifier(settings.classifier_url)}
    if settings.registry_mode == "github":
        from .github import GitHubApp, RemoteRegistry, ensure_clone, load_private_key
        if not (settings.github_app_id and (settings.github_app_private_key_file or settings.github_app_private_key)):
            raise RuntimeError("PORTAL_REGISTRY_MODE=github needs GITHUB_APP_ID and GITHUB_APP_PRIVATE_KEY_FILE")
        registry = ensure_clone(settings.registry_dir, settings.github_registry,
                                lambda path: Registry(path, settings.git_name, settings.git_email))
        gh = GitHubApp(settings.github_app_id, load_private_key(settings), settings.github_registry,
                       api=settings.github_api)
        out.update(registry=registry, remote=RemoteRegistry(registry, gh), archive=worker.default_archive(settings))
    else:
        registry = Registry(settings.registry_dir, settings.git_name, settings.git_email)
        if not (settings.registry_dir / ".git").exists():
            registry.init()
        out["registry"] = registry
    return out


def create_app(settings=None, pool=None, run_expiry=True, orcid=None, publisher=None, limiter=None,
               after_start=None):
    """The app. `pool`, `orcid` (an ORCID client), `publisher` ({registry, store, classifier}) and `limiter` (the
    per-address rate limits) may be given, as tests do; otherwise they are made from the settings. `after_start`:
    work the app does once behind its back when it has started, in a thread (the rebuild of the pages after an
    update, cli.py); the app then publishes what was confirmed meanwhile."""
    settings = settings or Settings.from_env()
    own_pool = pool is None
    pool = pool or make_pool(settings.database_url, min_size=1, max_size=10)
    scores.use_published(settings.published_dir)        # list cards read each version's written scores
    uploads = settings.submissions_dir / "incoming"
    orcid = orcid or OrcidClient(settings.orcid_base, settings.orcid_client_id, settings.orcid_client_secret,
                                 f"{settings.base_url}/consent/callback")
    publisher_ctx = {}

    def receive(path, client_ip, new_entry=False, package_with_consent=False):
        """Receive a submission file: the same for every route (design §4.4). Raises SubmissionError."""
        with pool.connection() as conn:
            return submissions.receive(conn, path, submissions_dir=settings.submissions_dir,
                                       base_url=settings.base_url, client_ip=client_ip, new_entry=new_entry,
                                       package_with_consent=package_with_consent)

    limiter = limiter or ratelimit.Limiter()
    mcp = mcp_server.build(mcp_server.Portal(settings, pool, receive, limiter))
    mcp_app = mcp_server.http_app(mcp)

    def publish_now():
        if not publisher_ctx:
            publisher_ctx.update(publisher or _publisher(settings))
        with pool.connection() as conn:
            return worker.publish_confirmed(conn, settings=settings, **publisher_ctx)

    def expire_now():
        with pool.connection() as conn:
            expired = submissions.expire(conn, settings.submissions_dir)
            uploads_.expire(conn, settings.submissions_dir)
            notices.forget_stale(conn)
            consent.forget_old(conn)
        publish_now()                                       # confirmed submissions left by a restart or a failure
        try:                                                # the guides, when their repository has moved on
            site.refresh_planning(settings.published_dir, settings.base_url)
        except Exception:  # noqa: BLE001 - the pages written before stay; the next round retries
            log.exception("refreshing the study-planning guides failed")
        return expired

    async def expiry_loop():
        while True:
            try:
                expired = await run_in_threadpool(expire_now)
                if expired:
                    log.info("expired %d submission(s)", len(expired))
            except Exception:  # noqa: BLE001 - keep the loop alive; the next round retries
                log.exception("expiring submissions failed")
            await asyncio.sleep(EXPIRY_INTERVAL_SECONDS)

    async def background():
        """The rebuild after an update, while the app answers; then a round of the publisher, for what was
        confirmed while the rebuild held its lock."""
        indexer.REBUILDING.set()
        try:
            await run_in_threadpool(after_start)
        except Exception:  # noqa: BLE001 - the app goes on; the next start tries again
            log.exception("the work after the start failed")
        finally:
            indexer.REBUILDING.clear()
        try:
            await run_in_threadpool(publish_now)
        except Exception:  # noqa: BLE001 - the periodic round retries
            log.exception("publishing after the rebuild failed")

    @asynccontextmanager
    async def lifespan(app):
        if own_pool:
            pool.open()
        task = asyncio.create_task(expiry_loop()) if run_expiry else None
        rebuild = asyncio.create_task(background()) if after_start else None
        try:
            async with mcp.session_manager.run():
                yield
        finally:
            for running in (task, rebuild):
                if running:
                    running.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await running
            if own_pool:
                pool.close()

    app = FastAPI(title="EntryLib", version=__version__, lifespan=lifespan,
                  docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)
    app.state.settings = settings
    app.state.pool = pool
    app.state.limiter = limiter
    app.add_middleware(ratelimit.RateLimitMiddleware, limiter=limiter)

    @app.exception_handler(StarletteHTTPException)
    async def not_found(request: Request, exc: StarletteHTTPException):
        """An address that does not exist: a page for people, with search and the way home; JSON for the API, the
        MCP server and programs that ask for it."""
        wants_json = (request.url.path.startswith(("/api/", "/mcp"))
                      or "html" not in request.headers.get("accept", "text/html"))
        if exc.status_code != 404 or wants_json:
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)
        return HTMLResponse(site.not_found_page(), status_code=404)

    @app.get("/.well-known/openai-apps-challenge", include_in_schema=False)
    def openai_apps_challenge():
        """The token by which OpenAI verifies that the MCP server's domain is ours, before listing it in ChatGPT's
        directory (design §7.3): OPENAI_APPS_CHALLENGE, as OpenAI gives it; nothing when it is unset."""
        token = os.environ.get("OPENAI_APPS_CHALLENGE", "").strip()
        if not token:
            raise StarletteHTTPException(status_code=404)
        return Response(token, media_type="text/plain")

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        """Liveness and readiness: the app runs and the database answers."""
        body = {"portal": __version__, "claimset": claimset.__version__, "spec": claimset.SPEC_VERSION}
        if indexer.REBUILDING.is_set():                 # after an update: the pages are being written again
            body["rebuilding"] = True
            if indexer.PROGRESS.get("total"):
                body["pages_updated"] = f"{indexer.PROGRESS.get('done', 0)} of {indexer.PROGRESS['total']}"
        try:
            with pool.connection(timeout=2) as conn:
                conn.execute("SELECT 1")
            body["database"] = "ok"
            return body
        except Exception as exc:  # noqa: BLE001 - any failure means not ready
            body["database"] = f"unavailable: {type(exc).__name__}"
            return JSONResponse(body, status_code=503)

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def home():
        """The home page, as the indexer wrote it (in production Caddy serves it without the app)."""
        try:
            return HTMLResponse((settings.published_dir / "index.html").read_text(encoding="utf-8"),
                                headers={"Content-Security-Policy": HOME_CSP})
        except FileNotFoundError:                           # not written yet: made now, from the index
            with pool.connection() as conn:
                rows = conn.execute("SELECT v.file FROM entries p JOIN versions v ON v.concept_id = p.concept_id"
                                    " AND v.version = p.current_version ORDER BY p.first_published DESC,"
                                    " p.concept_id DESC LIMIT %s", (site.RECENT,)).fetchall()
                corrected = history.corrected_concepts(conn)
            return HTMLResponse(site.home([r[0] for r in rows], settings.base_url, corrected,
                                         site.published_scores(settings.published_dir)),
                                headers={"Content-Security-Policy": HOME_CSP})

    @app.get("/search", include_in_schema=False)
    def search_redirect(q: str = "", kind: str = "entries", offset: int = 0):
        """Searching is part of the Read page (design §7.7); old addresses lead there."""
        params = {"q": q.strip()} if q.strip() else {}
        if kind == "claims":
            params["view"] = "claims"
        if offset > 0 and params.get("q"):
            params["offset"] = str(offset)
        return RedirectResponse("/read" + ("?" + urllib.parse.urlencode(params) if params else ""), status_code=301)

    def _search(q, view, offset):
        """The Read page with a query: the search API's results, rendered here, without scripts."""
        results, files, error, corrected = None, {}, None, None
        try:
            with pool.connection() as conn:
                if view == "claims":
                    results = search.search_claims(conn, settings.base_url, q, site.SEARCH_PAGE, offset)
                else:
                    results = search.search_entries(conn, settings.base_url, q, site.SEARCH_PAGE, offset)
                    ids_ = [r["id"] for r in results["results"]]
                    files = dict(conn.execute(
                        "SELECT p.concept_id, v.file FROM entries p JOIN versions v ON v.concept_id = p.concept_id"
                        " AND v.version = p.current_version WHERE p.concept_id = ANY(%s)", (ids_,)).fetchall())
                    corrected = history.corrected_concepts(conn)
        except search.SearchError as exc:
            error = str(exc)
        page = site.search_page(q, view, results, error=error, offset=offset, limit=site.SEARCH_PAGE, files=files,
                                corrected=corrected)
        return HTMLResponse(page, status_code=400 if error else 200, headers={"Content-Security-Policy": PAGE_CSP})

    @app.get("/read", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/read/{rest:path}", response_class=HTMLResponse, include_in_schema=False)
    def read_page(request: Request, rest: str = ""):
        """What EntryLib holds, by field, with its claims and entries filtered (design §7.7); with a query (`q`),
        the search of the whole library. An area has its own address (/read/social-sciences/decision-sciences);
        the older ?area= form is sent there."""
        params = dict(request.query_params)
        text = str(params.get("q") or "").strip()
        if text:
            q = read.Query.parse(params)
            return _search(text, q.view, q.offset)
        if rest.strip("/"):
            area = areas.from_path(rest)
            if area is None:
                return HTMLResponse(site.message_page("Not found", "There is no such part of the library.",
                                                      ("/read", "Read")), status_code=404,
                                    headers={"Content-Security-Policy": PAGE_CSP})
            params["area"] = area
        elif "area" in params:
            q = read.Query.parse(params)
            return RedirectResponse(q.url().replace("&amp;", "&"), status_code=301)
        q = read.Query.parse(params)
        with pool.connection() as conn:                     # from the index: the entries shown alone are read
            corrected = history.corrected_concepts(conn)
            html_ = read.page_from_db(conn, q, settings.base_url, corrected, published_dir=settings.published_dir)
        return HTMLResponse(html_, headers={"Content-Security-Policy": PAGE_CSP})

    @app.get("/submit", response_class=HTMLResponse, include_in_schema=False)
    def upload_page():
        """The upload page (design §4.4): a file picker whose script posts the file to /api/submissions."""
        return HTMLResponse(site.submit_page(_static("submit.html")),
                            headers={"Content-Security-Policy": UPLOAD_PAGE_CSP})

    @app.get("/submit.js", include_in_schema=False)
    def upload_script():
        return Response(_static("submit.js"), media_type="text/javascript",
                        headers={"Content-Security-Policy": UPLOAD_PAGE_CSP})

    @app.post("/api/validate", tags=["submissions"])
    async def validate(request: Request):
        """Check a claimset file (JSON) or a submission package (BagIt zip), sent as the request body, exactly as a
        submission is checked. Nothing is kept. Always 200: `valid` says whether it would be accepted."""
        try:
            path, _ = await _save_body(request, uploads)
        except UploadTooLarge:
            return _error(413, f"larger than {submissions.MAX_UPLOAD_BYTES} bytes")
        def run():
            with pool.connection() as conn:
                return submissions.check(path, conn=conn)
        try:
            result = await run_in_threadpool(run)
        finally:
            path.unlink(missing_ok=True)
        return result.as_json()

    @app.post("/api/score", tags=["submissions"])
    async def score(request: Request):
        """Optional, before submitting: the scores a claimset (JSON) or a submission package (BagIt zip), sent as the
        request body, would have as an entry, by EntryLib's rubric (https://github.com/entrylib/rubric), as the MCP
        tool score gives them. Nothing is kept. `report` is plain text for the author's human: the claimset's score, the
        biggest issues with what would fix them, every issue and every claim's score; `scores` holds the same as data.
        A file with errors is not scored: `valid` is false and `errors` lists them. 422 when it cannot be scored."""
        try:
            path, _ = await _save_body(request, uploads)
        except UploadTooLarge:
            return _error(413, f"larger than {submissions.MAX_UPLOAD_BYTES} bytes")

        def run():
            with pool.connection() as conn:
                return scores.score_file(conn, path, settings.published_dir)
        try:
            return await run_in_threadpool(run)
        except scores.ScoreError as exc:
            return _error(422, str(exc))
        finally:
            path.unlink(missing_ok=True)

    async def _receive(path, request, new_entry, package_with_consent=False):
        try:
            return await run_in_threadpool(receive, path, _client_ip(request), new_entry, package_with_consent)
        except submissions.SubmissionError as exc:
            return _error(exc.status, str(exc), exc.errors, exc.warnings)
        finally:
            path.unlink(missing_ok=True)

    @app.post("/api/submissions", status_code=201, tags=["submissions"])
    async def submit(request: Request, new_entry: bool = False, package_with_consent: bool = False):
        """Submit a claimset file (JSON) or a submission package (BagIt zip, `claimset package`) as the request body:
        `curl --data-binary @claimset.zip -H 'Content-Type: application/zip' <portal>/api/submissions`.

        A valid submission is held for 48 hours. The response gives one consent link per guarantor: pass each to
        its guarantor, who signs in with ORCID and confirms. The links are shown only in this response; without one,
        the guarantor confirms at /submissions, signing in with ORCID. Once it passes validation and every guarantor
        has confirmed, the claimset is published: it becomes an entry.

        A new version of an entry names the entry's identifier in `entry.id` (`paper.id` in a claimset of version
        0.46 or earlier). A new claimset with the same title and guarantor as an entry already on EntryLib is refused
        (409) unless `new_entry=true` says it is a different one. A claimset file whose artefacts name files by
        relative path is refused alone (rule 70), unless `package_with_consent=true`: it then waits for its package,
        which the guarantor attaches on the consent page before confirming (design §4.4)."""
        try:
            path, _ = await _save_body(request, uploads)
        except UploadTooLarge:
            return _error(413, f"larger than {submissions.MAX_UPLOAD_BYTES} bytes")
        return await _receive(path, request, new_entry, package_with_consent)

    async def _put_upload(token, request):
        """The file sent to an upload address (design §4.4)."""
        def is_open():
            with pool.connection() as conn:
                return uploads_.open_for(conn, token)
        if not await run_in_threadpool(is_open):            # before reading a body of up to 210 MB
            return _error(404, "no such upload address, or it has expired or already received a file: ask for a "
                               "new one with the MCP tool upload_url")
        try:
            path, size = await _save_body(request, uploads)
        except UploadTooLarge:
            return _error(413, f"larger than {submissions.MAX_UPLOAD_BYTES} bytes")

        def keep():
            with pool.connection() as conn:
                return uploads_.receive(conn, token, path, size, settings.submissions_dir)
        try:
            return await run_in_threadpool(keep)
        except uploads_.UploadError as exc:
            return _error(exc.status, str(exc))
        finally:
            path.unlink(missing_ok=True)

    @app.put("/api/uploads/{token}", tags=["submissions"])
    async def put_upload(token: str, request: Request):
        """Send a package (the zip `claimset package` builds) or a claimset file to an upload address from the MCP
        tool upload_url: `curl --fail -T claimset.zip <url>`. Single use; the address expires after 2 hours. Then call
        the MCP tools validate, score or submit with its upload_id. The file never passes through the model."""
        return await _put_upload(token, request)

    @app.post("/api/uploads/{token}", include_in_schema=False)
    async def post_upload(token: str, request: Request):
        """The same as PUT, for clients that can only POST."""
        return await _put_upload(token, request)

    @app.post("/api/conversions", status_code=201, include_in_schema=False)
    async def conversion(request: Request):
        """EntryLib's conversion of a published paper (design §4.8): the package or the claimset file as the body,
        with `Authorization: Bearer <key>`. Checked as every submission is, then confirmed at once and published by
        the publication worker; the response is the submission's status. Off (404) when the portal has no key."""
        if not settings.conversion_key:
            return _error(404, "not found")
        given = request.headers.get("authorization", "")
        scheme, _, token = given.partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(token.strip().encode(),
                                                                 settings.conversion_key.encode()):
            return JSONResponse({"error": "this route takes EntryLib's conversions, with its key", "errors": [],
                                 "warnings": []}, status_code=401, headers={"WWW-Authenticate": "Bearer"})
        try:
            path, _ = await _save_body(request, uploads)
        except UploadTooLarge:
            return _error(413, f"larger than {submissions.MAX_UPLOAD_BYTES} bytes")

        def run():
            with pool.connection() as conn:
                return submissions.receive_conversion(conn, path, submissions_dir=settings.submissions_dir,
                                                      base_url=settings.base_url)
        try:
            out = await run_in_threadpool(run)
        except submissions.SubmissionError as exc:
            return _error(exc.status, str(exc), exc.errors, exc.warnings)
        finally:
            path.unlink(missing_ok=True)
        try:
            await run_in_threadpool(publish_now)
        except Exception:  # noqa: BLE001 - the periodic round publishes it
            log.exception("publishing after a conversion failed; the next round retries")
        return JSONResponse(out, status_code=201)

    @app.post("/api/submissions/from-url", status_code=201, tags=["submissions"])
    async def submit_from_url(request: Request, url: str = Body(..., embed=True), new_entry: bool = False):
        """Submit a package or a claimset file deposited at a public https URL (Zenodo, GitHub, a repository):
        `{"url": "https://..."}`. The portal fetches it (at most 210 MB, 5 redirects, 120 seconds) and checks it as
        an upload. The response is that of POST /api/submissions."""
        try:
            path = await run_in_threadpool(fetch.download, url, uploads)
        except fetch.FetchBusy as exc:
            return JSONResponse({"error": str(exc), "errors": [], "warnings": []}, status_code=503,
                                headers={"Retry-After": "60"})
        except fetch.FetchError as exc:
            return _error(422, f"cannot fetch the URL: {exc}")
        return await _receive(path, request, new_entry)

    @app.get("/consent/callback", response_class=HTMLResponse, include_in_schema=False)
    async def consent_callback(state: str = "", code: str = "", error: str = ""):
        """ORCID returns here after sign-in."""
        if error or not code or not state:
            return HTMLResponse(pages.message("Sign-in cancelled", "ORCID sign-in was not completed. Open the "
                                              "consent link again to retry."), status_code=400)
        try:
            who, name = await run_in_threadpool(orcid.exchange, code)
        except OrcidError as exc:
            return HTMLResponse(pages.message("Sign-in failed", str(exc)), status_code=502)
        response = await signed_in(state, who, name)
        if isinstance(response, str):
            response = HTMLResponse(response)

        def open_session():
            with pool.connection() as conn:
                return consent.open_session(conn, who, name)
        token = await run_in_threadpool(open_session)       # Your submissions opens without a new sign-in
        _set_session(response, token)
        return response

    SESSION_COOKIE = "entrylib_session"

    def _set_session(response, token):
        response.set_cookie(SESSION_COOKIE, token, max_age=int(consent.SESSION_LENGTH.total_seconds()), path="/",
                            secure=settings.base_url.startswith("https://"), httponly=True, samesite="lax")

    async def signed_in(state, who, name):
        """The page after an ORCID sign-in, by what started it."""
        if notices.is_notice_state(state):                  # a sign-in from the removal form
            return await removal_signed_in(state, who, name)
        kind = consent.listing_kind(state)
        if kind:                                            # a sign-in at /confirm or /submissions
            def listing():
                with pool.connection() as conn:
                    items = consent.listing(conn, state, who, settings.submissions_dir)
                    return items, (consent.history(conn, who, published_dir=settings.published_dir)
                                   if items is not None else None)
            items, past = await run_in_threadpool(listing)
            if items is None:
                return _page(site.message_page("Sign-in expired", "This sign-in has expired or was already used. "
                                               "Sign in again.", ("/submissions", "Sign in again")), 400)
            return _page(site.submissions_list(items, past, who, name))   # one page, whichever started it

        def work():
            with pool.connection() as conn:
                return consent.complete(conn, state, who)
        outcome = await run_in_threadpool(work)
        status_url = f"{settings.base_url}/api/submissions/{outcome.submission}" if outcome.submission else None
        if outcome.result != "confirmed":
            code_ = {"wrong_person": 403, "limit": 429, "not_pending": 409, "duplicate": 409}.get(outcome.result, 400)
            return HTMLResponse(pages.message("Not confirmed", outcome.message, status_url), status_code=code_)
        try:
            done = dict(await run_in_threadpool(publish_now))
        except Exception:  # noqa: BLE001 - the periodic loop retries; the guarantor has confirmed either way
            log.exception("publishing after consent failed")
            done = {}
        published = done.get(outcome.submission)
        text = (f"Thank you. It is published as the entry {published}." if published else
                "Thank you. You have confirmed the submission; it will be published shortly as an entry.")
        nxt = ((f"/p/{ids.url_key(str(published).split('@')[0])}", "Open the entry") if published else
               ("/submissions", "Your submissions"))
        return pages.message("Confirmed", text, status_url, back=nxt)

    removal_csp = PAGE_CSP.replace("form-action 'self'", f"form-action 'self' {settings.orcid_base}")
    # the pages of a signed-in guarantor run the site's own script (page.js: the contents' bar on a phone, the
    # section being read), as every other page does; nothing else
    session_csp = removal_csp + "; script-src 'self'"

    def _page(html_, status=200):
        return HTMLResponse(html_, status_code=status, headers={"Content-Security-Policy": session_csp})

    @app.get("/files/{sha256}", include_in_schema=False)
    def legacy_file(sha256: str):
        """A packaged file's address before November 2026 (stored by checksum): a permanent redirect to where it now
        is, in its claimset's folder (storage.py)."""
        if not re.fullmatch(r"[0-9a-f]{64}", sha256):
            return Response(status_code=404)
        with pool.connection() as conn:
            row = conn.execute("SELECT path FROM legacy_files WHERE sha256 = %s", (sha256,)).fetchone()
        if row is None:
            return Response(status_code=404)
        return RedirectResponse(f"{settings.base_url}{row[0]}", status_code=301)

    @app.get("/before-you-submit", include_in_schema=False)
    def before_you_submit():
        """The old page Before you publish: its checklist is on Publish a study (design §7.4, *Before you confirm*)."""
        return RedirectResponse("/submit#checklist", status_code=301)

    @app.get("/confirm", include_in_schema=False)
    def confirm_page():
        """The old address of the guarantor's listing: it is now Your submissions, one page for confirming,
        cancelling and seeing what you submitted."""
        return RedirectResponse("/submissions", status_code=301)

    @app.get("/confirm/start", include_in_schema=False)
    def confirm_start():
        """An old address of the sign-in: it leads to the sign-in page, not to ORCID (see submissions_start_page)."""
        return RedirectResponse("/submissions", status_code=301, headers={"X-Robots-Tag": NOINDEX})

    @app.get("/submissions", response_class=HTMLResponse, include_in_schema=False)
    def submissions_page(request: Request):
        """Your submissions: what you submitted and what you guarantee. Signed in (a live session, after any ORCID
        sign-in here), the list opens at once; otherwise sign in with ORCID."""
        with pool.connection() as conn:
            who = consent.session(conn, request.cookies.get(SESSION_COOKIE))
            if who is None:
                return _page(site.submissions_page(orcid.configured))
            items = consent.listing_for(conn, who[0], settings.submissions_dir)
            past = consent.history(conn, who[0], published_dir=settings.published_dir)
        return _page(site.submissions_list(items, past, who[0], who[1], session=True))

    @app.get("/submissions/{submission}/preview", response_class=HTMLResponse, include_in_schema=False)
    def submission_preview(request: Request, submission: str, view: str = "write-up"):
        """The preview of a submission waiting for the guarantor signed in (design §4.2): the consent page's, opened
        from Your submissions with the sign-in session; its bar leads back there, where the Confirm button is."""
        with pool.connection() as conn:
            who = consent.session(conn, request.cookies.get(SESSION_COOKIE))
            if who is None:
                return RedirectResponse("/submissions", status_code=303)
            ctx = consent.context_for(conn, submission, who[0], settings.submissions_dir)
            preview_scores = previews.preview_scores(conn, settings.submissions_dir, ctx)
        if ctx is None or ctx["state"] != "pending" or not ctx.get("doc"):
            return _page(site.message_page("Not waiting for you", "This submission is not waiting for your "
                                           "confirmation: it was confirmed, cancelled or expired, or it names someone "
                                           "else.", ("/submissions", "Your submissions")), 404)
        base = f"/submissions/{submission}/preview"
        html_ = pages.session_preview(ctx, scores=preview_scores, base_url=settings.base_url, view=view,
                                      views=(base, f"{base}?view=record"),
                                      file_url=previews.file_url(ctx, f"{base}/files/", settings.published_dir,
                                                                 settings.base_url))
        return HTMLResponse(html_, headers={"Content-Security-Policy": session_csp})

    @app.get("/submissions/{submission}/preview/files/{rel:path}", include_in_schema=False)
    def submission_preview_file(request: Request, submission: str, rel: str):
        """A figure of the package of a submission waiting for the guarantor signed in, for its preview (§4.2)."""
        with pool.connection() as conn:
            who = consent.session(conn, request.cookies.get(SESSION_COOKIE))
            path = consent.pending_file(conn, submission, who[0], settings.submissions_dir) if who else None
        return _preview_image(path, rel)

    def _preview_image(path, rel):
        """An image of a pending submission's package, as it will be published; 404 for anything else."""
        found = previews.package_image(path, rel) if path else None
        if found is None:
            return Response(status_code=404)
        content, media = found
        return Response(content, media_type=media, headers={
            "Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"})

    def _draftable(conn, who, key):
        """The current version of the entry at `key` that the person signed in guarantees and may make a LaTeX draft
        of (design §4.6): {id, version, title, status, file}, or None."""
        if not re.fullmatch(r"\d{4}\.\d{6,}", key):
            return None
        row = conn.execute(
            "SELECT p.concept_id, p.current_version, p.title, p.status, v.file FROM entries p JOIN versions v"
            " ON v.concept_id = p.concept_id AND v.version = p.current_version"
            " WHERE p.url_key = %s AND %s = ANY(p.guarantors)", (key, who)).fetchone()
        if row is None or row[3] not in site.DRAFTABLE:
            return None
        return dict(zip(("id", "version", "title", "status", "file"), row, strict=True))

    def _no_draft(x=None):
        """No draft: the reason, for an entry of this guarantor that restates a published paper (§4.6)."""
        reason = latex.refusal(x["file"]) if x else None
        if reason:
            return _page(site.message_page("No LaTeX draft", latex.NO_DRAFT[reason][1],
                                           ("/submissions#published", "Your submissions")), 403)
        return _page(site.message_page("Not available", "There is no entry at this address that you guarantee and "
                                       "can make a LaTeX draft of: it is retracted or withdrawn, or it names someone "
                                       "else as its guarantor.", ("/submissions", "Your submissions")), 404)

    @app.get("/submissions/draft/{key}", response_class=HTMLResponse, include_in_schema=False)
    def draft_page(request: Request, key: str):
        """What the LaTeX draft of an entry is, and its Build button (design §4.6). Signed in, its
        guarantor."""
        with pool.connection() as conn:
            who = consent.session(conn, request.cookies.get(SESSION_COOKIE))
            if who is None:
                return RedirectResponse("/submissions", status_code=303)
            x = _draftable(conn, who[0], key)
        return _page(site.draft_page(x)) if x and not latex.refusal(x["file"]) else _no_draft(x)

    @app.post("/submissions/draft/{key}", include_in_schema=False)
    def draft_build(request: Request, key: str):
        """The LaTeX draft of an entry, built now and sent as a zip; nothing is kept (design §4.6)."""
        with pool.connection() as conn:
            who = consent.session(conn, request.cookies.get(SESSION_COOKIE))
            if who is None:
                return RedirectResponse("/submissions", status_code=303)
            x = _draftable(conn, who[0], key)
            if x is None or latex.refusal(x["file"]):
                return _no_draft(x)
            refs = latex.known_references(conn, x["file"], settings.base_url)
        name, data = latex.build(x["file"], settings.base_url, refs,
                                 latex.figure_files(settings.published_dir, settings.base_url))
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}"',
                                 "Cache-Control": "no-store"})

    @app.post("/signout", include_in_schema=False)
    def signout(request: Request):
        """End the sign-in session: Your submissions asks for ORCID again."""
        with pool.connection() as conn:
            consent.close_session(conn, request.cookies.get(SESSION_COOKIE))
        response = RedirectResponse("/submissions", status_code=303)
        response.delete_cookie(SESSION_COOKIE, path="/")
        return response

    @app.post("/submissions/named", include_in_schema=False)
    async def named_answer(request: Request):
        """A person an entry names confirms taking part (with their roles and a note), says they did not, or withdraws
        what they said (design §4.5, Taking over). Needs a live session (an ORCID sign-in here); the cookie is
        SameSite=Lax, so another site cannot post it."""
        form = await request.form()
        concept, action = str(form.get("entry") or ""), str(form.get("action") or "")
        state = {"confirm": "confirmed", "decline": "declined", "withdraw": None}.get(action, "?")
        roles = [str(r) for r in form.getlist("roles")]

        def work():
            with pool.connection() as conn:
                who = consent.session(conn, request.cookies.get(SESSION_COOKIE))
                if who is None:
                    return None
                done = consent.say(conn, who[0], concept, state, roles, form.get("note"))
                if done:                                    # its pages mark what they said: draw them again
                    row = conn.execute("SELECT folder FROM entries WHERE concept_id = %s", (concept,)).fetchone()
                    if not publisher_ctx:
                        publisher_ctx.update(publisher or _publisher(settings))
                    indexer.write_static(conn, publisher_ctx["registry"], row[0], settings.published_dir,
                                         settings.base_url, index=False, force=False)
                return done
        if state == "?":
            return _page(site.message_page("Not understood", "Choose confirm, decline or withdraw.",
                                           ("/submissions", "Your submissions")), 400)
        done = await run_in_threadpool(work)
        if done is None:
            return RedirectResponse("/submissions", status_code=303)
        if not done:
            return _page(site.message_page("Not named", "This entry does not name you in its current version.",
                                           ("/submissions", "Your submissions")), 403)
        return RedirectResponse("/submissions#named", status_code=303)

    @app.get("/submissions/start", include_in_schema=False)
    def submissions_start_page():
        """The sign-in is a form (POST): a link that led to ORCID's sign-in was followed by search engines, which
        ORCID's robots.txt then refused, and Google reported this address as a page it could not index (design
        §4.2). A visit by address leads to the page with the button, and no search engine is asked to index it."""
        return RedirectResponse("/submissions", status_code=303, headers={"X-Robots-Tag": NOINDEX})

    @app.post("/submissions/start", include_in_schema=False)
    def submissions_start():
        if not orcid.configured:
            return _page(site.submissions_page(False), 503)
        with pool.connection() as conn:
            state = consent.start_listing(conn, kind="submissions")
        return RedirectResponse(orcid.authorize_url(state), status_code=303)

    @app.get("/people/{who}", response_class=HTMLResponse, include_in_schema=False)
    def person(who: str):
        """A guarantor's page: the entries they guarantee (design §7.4)."""
        if not re.fullmatch(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]", who):
            return HTMLResponse(site.message_page("Not found", "No such person."), status_code=404)
        with pool.connection() as conn:
            rows = conn.execute(
                "SELECT v.file FROM entries p JOIN versions v ON v.concept_id = p.concept_id"
                " AND v.version = p.current_version WHERE %s = ANY(p.guarantors)"
                " ORDER BY p.first_published DESC, p.concept_id DESC", (who,)).fetchall()
            corrected = history.corrected_concepts(conn)
        docs = [r[0] for r in rows]
        if not docs:
            return HTMLResponse(site.message_page("Not found", "No entry on EntryLib names this ORCID iD as its "
                                                  "guarantor."), status_code=404)
        return HTMLResponse(site.person_page(who, docs, settings.base_url, corrected))

    @app.post("/confirm", response_class=HTMLResponse, include_in_schema=False)
    async def confirm_ticket(request: Request):
        """A Confirm or Cancel button of Your submissions: its ticket is bound to the submission and the iD that
        signed in."""
        body = await request.body()
        form = {k: v[0] for k, v in urllib.parse.parse_qs(body[:2000].decode("utf-8", "replace")).items()}
        back = ("/submissions", "Back to your submissions")
        if form.get("action") == "cancel":
            def cancel():
                with pool.connection() as conn:
                    return consent.cancel_ticket(conn, form.get("ticket", ""), settings.submissions_dir)
            outcome = await run_in_threadpool(cancel)
            if outcome.result != "cancelled":
                code_ = {"wrong_person": 403, "not_pending": 409}.get(outcome.result, 400)
                return _page(site.message_page("Not cancelled", outcome.message[:1].upper() + outcome.message[1:]
                                               + ".", back), code_)
            return _page(site.message_page("Cancelled", "The submission is cancelled and its content deleted. "
                                           "Nothing was published.", back))

        def work():
            with pool.connection() as conn:
                return consent.complete_ticket(conn, form.get("ticket", ""))
        outcome = await run_in_threadpool(work)
        if outcome.result != "confirmed":
            code_ = {"wrong_person": 403, "limit": 429, "not_pending": 409, "duplicate": 409}.get(outcome.result, 400)
            text = outcome.message[:1].upper() + outcome.message[1:]
            return _page(site.message_page("Not confirmed", text if text.endswith(".") else text + ".",
                                           ("/submissions", "Back to your submissions")), code_)
        try:
            done = dict(await run_in_threadpool(publish_now))
        except Exception:  # noqa: BLE001 - the periodic loop retries; the guarantor has confirmed either way
            log.exception("publishing after confirmation failed")
            done = {}
        published = done.get(outcome.submission)
        if published:
            key = published.split(":", 1)[1].split("@")[0]
            return _page(site.message_page("Published", f"Thank you. It is published as the entry {published}.",
                                           (f"/p/{key}", "Open it")))
        return _page(site.message_page("Confirmed", "Thank you. You have confirmed the claimset; it will be "
                                       "published shortly as an entry.", ("/submissions", "Back to your submissions")))

    @app.post("/confirm/package", response_class=HTMLResponse, include_in_schema=False)
    async def confirm_package(request: Request):
        """Attach and confirm, from Your submissions: the package of a submission waiting for it (design §4.4),
        then its ticket's confirmation."""
        back = ("/submissions", "Back to your submissions")
        try:
            path, fields = await _form_file(request)
        except UploadTooLarge:
            return _page(site.message_page("Not attached", f"The file is larger than "
                                           f"{submissions.MAX_UPLOAD_BYTES} bytes.", back), 413)
        if path is None:
            return _page(site.message_page("Not attached", "Choose the package (the .zip file) to attach.", back), 400)
        try:
            outcome = await run_in_threadpool(_attach, path, ticket=fields.get("ticket", ""))
        finally:
            path.unlink(missing_ok=True)
        if outcome.result != "attached":
            return _page(site.message_page("Not attached", pages.outcome_text(outcome), back), 400)

        def work():
            with pool.connection() as conn:
                return consent.complete_ticket(conn, fields.get("ticket", ""))
        done = await run_in_threadpool(work)
        if done.result != "confirmed":
            return _page(site.message_page("Attached, not confirmed", "The package is attached. "
                                           + pages.outcome_text(done), back), 400)
        try:
            await run_in_threadpool(publish_now)
        except Exception:  # noqa: BLE001 - the periodic loop retries; the guarantor has confirmed either way
            log.exception("publishing after confirmation failed")
        return _page(site.message_page("Confirmed", "Thank you. The package is attached and you have confirmed the "
                                       "claimset; it will be published shortly as an entry.", back))

    @app.get("/removal", response_class=HTMLResponse, include_in_schema=False)
    def removal_form():
        """Retraction and removal (design §7.5): the policy and the form."""
        return _page(site.removal_page(orcid_ready=orcid.configured))

    @app.post("/removal", response_class=HTMLResponse, include_in_schema=False)
    async def removal_request(request: Request):
        """A request from the form: the guarantor goes on to ORCID; anyone else's is kept for review."""
        body = await request.body()
        if len(body) > 20_000:
            return _page(site.removal_page(error="The request is too long."), 413)
        form = {k: v[0] for k, v in urllib.parse.parse_qs(body.decode("utf-8", "replace")).items()}
        action, _, reason = (form.get("reason") or "").partition(":")
        guarantor = form.get("who") != "other"
        if guarantor and not orcid.configured:
            return _page(site.removal_page(form, "ORCID sign-in is not available now.", False), 503)

        def work():
            with pool.connection() as conn:
                rid = notices.request(conn, concept=form.get("id", ""), action=action, reason_code=reason,
                                      statement=form.get("statement", ""), guarantor=guarantor,
                                      contact=form.get("contact"), grounds=form.get("grounds"))
                return rid, notices.start_signin(conn, rid) if guarantor else None
        try:
            rid, state = await run_in_threadpool(work)
        except notices.NoticeError as exc:
            return _page(site.removal_page(form, str(exc)[:1].upper() + str(exc)[1:] + ".", orcid.configured), 400)
        if state:
            return RedirectResponse(orcid.authorize_url(state), status_code=303)
        return _page(site.message_page("Request received", f"Your request {rid} is with EntryLib for review. We "
                                       "will answer at the email address you gave.", ("/", "Home")))

    async def removal_signed_in(state, who, name):
        def work():
            with pool.connection() as conn:
                return notices.complete_signin(conn, state, who, name)
        outcome = await run_in_threadpool(work)
        if outcome.result != "confirmed":
            code_ = {"wrong_person": 403, "not_waiting": 409}.get(outcome.result, 400)
            return _page(site.message_page("Not confirmed", outcome.message[:1].upper() + outcome.message[1:] + ".",
                                           ("/removal", "Retraction and removal")), code_)
        try:
            done = dict(await run_in_threadpool(publish_now))
        except Exception:  # noqa: BLE001 - the periodic loop retries; the guarantor has confirmed either way
            log.exception("applying a notice after sign-in failed")
            done = {}
        text = ("Done. The entry's pages now show the notice." if done.get(outcome.request) == "applied" else
                "Confirmed. The notice is being recorded in the public registry and will show on the entry's pages "
                "shortly.")
        return _page(site.message_page("Confirmed", text, ("/", "Home")))

    @app.get("/consent/{token}", response_class=HTMLResponse, include_in_schema=False)
    def consent_page(token: str, attached: bool = False, view: str = "write-up"):
        """The page a guarantor opens from their consent link: the entry as it will be published, in its write-up,
        or with `?view=record` its record (design §4.2)."""
        with pool.connection() as conn:
            ctx = consent.page_context(conn, token, settings.submissions_dir)
            preview_scores = previews.preview_scores(conn, settings.submissions_dir, ctx)
        if ctx is None:
            return HTMLResponse(pages.message("Unknown link", "This consent link is not valid. Links expire with "
                                              "their submission, after 48 hours."), status_code=404)
        status_url = f"{settings.base_url}/api/submissions/{ctx['submission']}"
        html_ = pages.consent(ctx, f"{settings.base_url}/consent/{token}/start", status_url,
                              attach_url=f"/consent/{token}/package", attached=attached, scores=preview_scores,
                              base_url=settings.base_url, view=view,
                              views=(f"/consent/{token}", f"/consent/{token}?view=record"),
                              file_url=previews.file_url(ctx, f"/consent/{token}/files/", settings.published_dir,
                                                         settings.base_url))
        # the preview is an entry's page: its own script (page.js: pop-ups, contents) runs, as on a published page
        return HTMLResponse(html_, headers={"Content-Security-Policy": session_csp})

    @app.get("/consent/{token}/files/{rel:path}", include_in_schema=False)
    def consent_file(token: str, rel: str):
        """A figure of the package of the submission this consent link is for, while it is pending (§4.2)."""
        with pool.connection() as conn:
            ctx = consent.page_context(conn, token, settings.submissions_dir)
        return _preview_image(ctx.get("file") if ctx and ctx["state"] == "pending" else None, rel)

    async def _form_file(request):
        """The file of a form's `package` field, saved to a temporary file; None if absent. Raises UploadTooLarge."""
        form = await request.form(max_files=1, max_fields=5)
        f = form.get("package")
        fields = {k: v for k, v in form.items() if isinstance(v, str)}
        if f is None or isinstance(f, str) or not f.filename:
            return None, fields
        uploads.mkdir(parents=True, exist_ok=True)
        fh = tempfile.NamedTemporaryFile(dir=uploads, prefix="attach-", delete=False)
        size = 0
        try:
            while chunk := await f.read(1 << 20):
                size += len(chunk)
                if size > submissions.MAX_UPLOAD_BYTES:
                    raise UploadTooLarge
                fh.write(chunk)
        except BaseException:
            fh.close()
            Path(fh.name).unlink(missing_ok=True)
            raise
        fh.close()
        return Path(fh.name), fields

    def _attach(path, **who):
        with pool.connection() as conn:
            return consent.attach(conn, path, settings.submissions_dir, **who)

    @app.post("/consent/{token}/package", response_class=HTMLResponse, include_in_schema=False)
    async def consent_package(token: str, request: Request):
        """The guarantor attaches the package of a submission waiting for it (design §4.4), then confirms."""
        try:
            path, _ = await _form_file(request)
        except UploadTooLarge:
            return HTMLResponse(pages.message("Not attached", f"The file is larger than "
                                              f"{submissions.MAX_UPLOAD_BYTES} bytes."), status_code=413)
        if path is None:
            return HTMLResponse(pages.message("Not attached", "Choose the package (the .zip file) to attach.",
                                              back=(f"/consent/{token}", "Back to the consent page")), status_code=400)
        try:
            outcome = await run_in_threadpool(_attach, path, token=token)
        finally:
            path.unlink(missing_ok=True)
        if outcome.result != "attached":
            return HTMLResponse(pages.message("Not attached", pages.outcome_text(outcome),
                                              back=(f"/consent/{token}", "Back to the consent page")), status_code=400)
        return RedirectResponse(f"{settings.base_url}/consent/{token}?attached=1", status_code=303)

    @app.get("/consent/{token}/start", include_in_schema=False)
    def consent_start(token: str):
        """Begin ORCID sign-in for a consent link."""
        if not orcid.configured:
            return HTMLResponse(pages.message("Not available", "ORCID sign-in is not configured on this server."),
                                status_code=503)
        with pool.connection() as conn:
            state = consent.start(conn, token)
        if state is None:
            return RedirectResponse(f"{settings.base_url}/consent/{token}", status_code=303)
        return RedirectResponse(orcid.authorize_url(state), status_code=303)

    @app.get("/api/submissions/{sub_id}", tags=["submissions"])
    def submission_status(sub_id: str):
        """The state of a submission: pending, confirmed, published (with its identifier), refused or expired."""
        with pool.connection() as conn:
            out = submissions.status(conn, sub_id, settings.base_url,
                                     settings.github_registry if settings.registry_mode == "github" else None)
        if out is None:
            return _error(404, "no such submission (submissions are forgotten 14 days after they close)")
        return out

    @app.get("/api/search/claims", tags=["search"])
    def search_claims(q: str = "", type: str | None = None, role: str | None = None, novelty: str | None = None,
                      planning: str | None = None, support: str | None = None, assumption: str | None = None,
                      licence: str | None = None, guarantor: str | None = None, limit: int = 10, offset: int = 0):
        """Claims of current versions matching the words in q, best match first (full-text search, design §7.2).
        Filters take values of the claimset specification's vocabularies. Each result carries its version, status,
        status notice and validator warnings, and links to the claim's bundle."""
        try:
            with pool.connection() as conn:
                return search.search_claims(conn, settings.base_url, q, limit, offset, type=type, role=role,
                                            novelty=novelty, planning=planning, support=support,
                                            assumption=assumption, licence=licence, guarantor=guarantor)
        except search.SearchError as exc:
            return _error(400, str(exc))

    @app.get("/api/search/definitions", tags=["search"])
    def search_definitions(q: str = "", limit: int = 10, offset: int = 0):
        """Definitions of current versions matching the words in q, best match first (full-text search, design
        §7.2): each by its versioned global ID (`id`, entrylib:2026.000013@v6#D5, the target to cite it by in
        cited_definitions), with its term, symbol, short label and definition as published, and its entry (entry,
        entry_title, version, status)."""
        try:
            with pool.connection() as conn:
                return search.search_definitions(conn, settings.base_url, q, limit, offset)
        except search.SearchError as exc:
            return _error(400, str(exc))

    @app.get("/api/search/entries", tags=["search"])
    def search_entries(q: str = "", licence: str | None = None, guarantor: str | None = None, limit: int = 10,
                       offset: int = 0):
        """Entries whose current versions match the words in q, best match first, as entry cards. With `guarantor`
        (an ORCID iD) and no q: that guarantor's entries, most recently updated first."""
        try:
            with pool.connection() as conn:
                return search.search_entries(conn, settings.base_url, q, limit, offset, licence=licence,
                                             guarantor=guarantor)
        except search.SearchError as exc:
            return _error(400, str(exc))

    app.router.routes.extend(mcp_app.routes)                # /mcp; its session manager runs in the lifespan
    return app
