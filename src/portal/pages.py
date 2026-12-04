"""The consent pages, in the site's shell. Every value from a submission is escaped; nothing submitted is rendered as
HTML."""

from html import escape


def page(title, body):
    """A consent page in the site's own shell (design §4.3): the header with its menu, the footer and the site's styles,
    so that a guarantor who confirms can go on to the rest of the site. Not indexed."""
    from . import site
    return site.shell(title, f'<div class="wrap prose consent"><h1>{escape(title)}</h1>{body}</div>',
                      active="submissions", head='<meta name="robots" content="noindex">')


def message(title, text, status_url=None, back=None):
    link = f"<p class=\"muted\">Status: <a href=\"{escape(status_url)}\">{escape(status_url)}</a></p>" \
        if status_url else ""
    if back:                                                # (url, label): where to go next
        link += f'<p><a href="{escape(back[0])}">{escape(back[1])}</a></p>'
    paragraphs = "".join(f"<p>{escape(t)}</p>" for t in str(text).split("\n\n") if t.strip())   # blank lines part them
    return page(title, f"{paragraphs}{link}")


def outcome_text(outcome):
    """An outcome's message as a sentence, with the errors of a package that is not valid, as text."""
    text = outcome.message[:1].upper() + outcome.message[1:]
    text = text if text.endswith(".") else text + "."
    if outcome.errors:
        text += " " + " ".join(f"Rule {e.get('rule')} at {e.get('where') or 'the file'}: {e.get('message')}."
                               for e in outcome.errors[:10])
    return text


def _source_box(ctx):
    """The published paper a claimset restates, and what the portal found about its authors (design §4.5)."""
    src = ctx.get("source")
    if not src or not src.get("doi"):
        return ""
    doi = escape(src["doi"])
    named = escape(src.get("title") or f"doi:{src['doi']}")
    more = ""
    if src.get("coauthor_orcids"):
        more = ('<p class="muted">The paper\'s record gives ORCID iDs for co-authors this claimset does not name: '
                + "; ".join(escape(x) for x in src["coauthor_orcids"]) + ". Your agent can add them in a new "
                "version.</p>")
    return (f'<p>Converted by its authors from <a href="https://doi.org/{doi}">{named}</a>. Authorship: '
            f'{escape(src.get("authorship") or "")}.</p>{more}')


def consent(ctx, start_url, status_url, attach_url=None, attached=False, scores=None, base_url="", view="write-up",
            views=("?", "?view=record"), file_url=None):
    """The page a guarantor opens from their consent link: while it is pending, a preview of the claimset's page as it
    will be published (design §4.2), with the Confirm button in a bar that stays at the top. A submission waiting for
    its package (design §4.4) asks for it first: the Confirm button comes once it is attached."""
    state = ctx["state"]
    if state != "pending":
        texts = {"confirmed": "You have confirmed this submission; it is being published as an entry.",
                 "publishing": "You have confirmed this submission. It is being checked in the public registry and "
                               "will be published when the checks pass; the status link shows progress.",
                 "published": f"This submission is published as the entry {ctx.get('published')}.",
                 "refused": f"This submission could not be published: {ctx.get('detail') or ''}",
                 "expired": "This submission expired: it was not confirmed within 48 hours. The agent can submit "
                            "it again."}
        return message("Confirm a submission", texts.get(state, state), status_url)
    if ctx.get("doc"):
        return _preview(ctx, start_url, attach_url, attached, scores, base_url, view, views, file_url=file_url)
    principal = "".join(f"<li>{escape(s)}</li>" for s in ctx["principal"])
    correction = ""
    if ctx["kind"] == "correction":
        correction = (f"<p><strong>This is a correction of {escape(ctx['target'])}.</strong> Reason given: "
                      f"{escape(ctx.get('correction_reason') or '')}</p>")
    expires = ctx["expires"].strftime("%d %B %Y, %H:%M UTC")
    body = f"""
<p>An AI agent has submitted a claimset to EntryLib that names you, <strong>{escape(ctx['name'] or '')}</strong>
(ORCID <code>{escape(ctx['orcid'])}</code>), as its responsible researcher (in the claimset format, its
guarantor).</p>
{correction}
{_removals_box(ctx)}
<div class="box">
<p><strong>{escape(ctx['title'])}</strong></p>
<p class="muted">{ctx['n_claims']} claims · licence {escape(ctx['licence'])}</p>
<p>Subfield: {escape(ctx.get('subfield') or '')}</p>
{_source_box(ctx)}<p>Principal claims:</p><ul>{principal}</ul>
<details><summary>The whole claimset, as models will read it</summary><pre>{escape(ctx['reading_view'])}</pre></details>
</div>
<p>By confirming, you state that you are the main author of this work and the person to contact about it, that you
answer for its research (whether the claims are true and the work was done properly), and that it may be published
under the licence {escape(ctx['licence'])}. Once published, an entry stays: it can be corrected or retracted, and
is removed only when it must be (<a href="/removal">retraction and removal</a>).</p>
{_package_box(ctx, attach_url, attached)}
{_confirm_button(ctx, start_url)}
<p class="muted">Only {escape(ctx['orcid'])} can confirm. This link expires {escape(expires)}. If you did not
expect this, ignore it: nothing is published without your confirmation.</p>
"""
    return page("Confirm a submission", body)


def _preview(ctx, start_url, attach_url, attached, scores, base_url, view="write-up", views=("?", "?view=record"),
             actions=None, package=None, file_url=None):
    """The pending consent page: the bar, what confirming means, and the claimset as it will be published, in its
    write-up or its record (`view`; `views`: the two addresses of the consent page that show them). `actions` and
    `package`, given for a guarantor signed in (session_preview), replace the bar's button and the package form."""
    from . import site
    expires = ctx["expires"].strftime("%d %B %Y, %H:%M UTC")
    if actions is not None:
        action = actions
    elif ctx.get("waiting_package"):
        action = '<a class="button" href="#attach">First, attach the package</a>'
    else:
        action = f'<a class="button" href="{escape(start_url)}" rel="nofollow">Confirm: sign in with ORCID</a>'
    bar = (f'<p class="preview-bar-text"><strong>Preview, not published yet.</strong> <span class="preview-more">'
           f'This is how the entry will look once published. Nothing is published until you confirm, by '
           f'{escape(expires)}.</span></p>{action}')
    correction = ""
    if ctx["kind"] == "correction":
        correction = (f"<p><strong>A new version of {escape(ctx['target'])}.</strong> Reason given: "
                      f"{escape(ctx.get('correction_reason') or '')}</p>")
    if package is None:
        package = _package_box(ctx, attach_url, attached)
    statement = (
        f"<p>An AI agent has submitted this claimset to EntryLib naming you, <strong>{escape(ctx['name'] or '')}"
        f"</strong> (ORCID <code>{escape(ctx['orcid'])}</code>), as its responsible researcher (its guarantor). "
        f"Read it as readers will see it, below.</p>{correction}{_removals_box(ctx)}{_source_box(ctx)}"
        f"<p>By confirming, you state that this is your own research and you answer for it (whether the claims are "
        f"true and the work was done properly); that its material is open, with nothing personal or confidential; "
        f"that it may be published under the licence you chose for it, {escape(ctx['licence'])}, for good; and that "
        f"you have read it as it will appear. Once published, an entry stays: it can be "
        f'<a href="/removal#correcting">corrected</a> or <a href="/removal#retraction">retracted</a>, and is '
        f'<a href="/removal#removal">removed</a> only when it must be.</p>'
        + (f'<div id="attach">{package}</div>' if package else "")
        + f'<p class="muted">Only {escape(ctx["orcid"])} can confirm, by {escape(expires)}; after that the '
        f"submission is deleted. If you did not expect this, ignore it: nothing is published without your "
        f"confirmation.</p>")
    return site.preview_page(ctx["doc"], base_url=base_url, bar=bar, statement=statement, scores=scores, view=view,
                             writeup_href=views[0], record_href=views[1], file_url=file_url)


def _removals_box(ctx):
    """What a new version removes from the current one (design §4.3, *New versions*): listed so that the guarantor does
    not confirm, unseen, a correction made from an older version that would undo the versions after it."""
    removed = ctx.get("removals") or []
    if ctx.get("kind") != "correction" or not removed:
        return ""
    items = "".join(f"<li><code>{escape(x)}</code></li>" for x in removed)
    origin = (f"It was made from {escape(ctx['based_on'])}." if ctx.get("based_on") else
              "It does not say which version it was made from: if it was made from an older version than the current "
              "one, these removals undo the versions after it, and the agent should make it again from the current "
              "version. Confirm only if you meant to remove all of this.")
    return (f'<div class="box"><p><strong>This new version removes</strong> from the current version of '
            f"{escape(ctx['target'])}:</p><ul>{items}</ul><p>{origin}</p></div>")


def session_preview(ctx, scores=None, base_url="", view="write-up", views=("?", "?view=record"), file_url=None):
    """The preview Your submissions opens for a guarantor signed in (design §4.2): the consent link's page, the same
    in every part, but for its bar's buttons. The guarantor has signed in with ORCID already, so the blue one confirms
    at once, by a one-time ticket (`ctx["ticket"]`, as Your submissions' Confirm button), or for a submission waiting
    for its package leads to the form that attaches it; the white one leads back to Your submissions."""
    back = f'<a class="button-quiet" href="/submissions#{escape(ctx["submission"])}">Back to submissions</a>'
    ticket = f'<input type="hidden" name="ticket" value="{escape(ctx["ticket"])}">'
    if ctx.get("waiting_package"):
        from . import site
        action = '<a class="button" href="#attach">First, attach the package</a>'
        package = site._attach_form(ctx, ticket)
    else:
        action = (f'<form method="post" action="/confirm">{ticket}<button type="submit" name="action" '
                  'value="confirm">Confirm and publish</button></form>')
        package = ""
    return _preview(ctx, None, None, False, scores, base_url, view, views,
                    actions=f'<div class="preview-actions">{action}{back}</div>', package=package, file_url=file_url)


def _confirm_button(ctx, start_url):
    """The Confirm button, once nothing waits: a submission waiting for its package shows the package form instead."""
    if ctx.get("waiting_package"):
        return ""
    return f'<p><a class="button" href="{escape(start_url)}" rel="nofollow">Sign in with ORCID and confirm</a></p>'


def _package_box(ctx, attach_url, attached):
    """The package form of a submission waiting for it, or the note that it was attached."""
    if attached and not ctx.get("waiting_package"):
        return '<p class="box"><strong>The package is attached and checked.</strong> You can now confirm.</p>'
    if not ctx.get("waiting_package") or not attach_url:
        return ""
    files = "".join(f"<li><code>{escape(f)}</code></li>" for f in ctx.get("package_files") or [])
    return f"""<div class="box">
<p><strong>First, attach the package.</strong> The agent sent the claimset without the files it names; attach
the package it made (the <code>.zip</code> file that <code>claimset package</code> builds), which holds the
claimset and:</p>
<ul>{files}</ul>
<form method="post" action="{escape(attach_url)}" enctype="multipart/form-data">
<p><input type="file" name="package" accept=".zip,application/zip" required> <button type="submit">Attach</button></p>
</form>
<p class="muted">EntryLib checks the package and that it holds the claimset shown here. Then you can confirm.</p>
</div>"""
