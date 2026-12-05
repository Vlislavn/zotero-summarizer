"""Conservative recognition of complete operational response templates."""
from __future__ import annotations

import re
from xml.etree import ElementTree

from zotero_summarizer.api.errors import APIError
from zotero_summarizer.services.library.source_text import unreadable_source


_DENIAL_HEADINGS = frozenset({
    'access denied', 'accès refusé', 'acceso denegado', 'zugriff verweigert',
    'доступ запрещен', 'доступ запрещён',
})
_EDGE_TEMPLATE = re.compile(
    r'(?P<header>[^\n]+)\n(?P<message>[^\n]+)\nReference #(?P<reference>[\w.]+)\n'
    r'https://errors\.edgesuite\.net/(?P=reference)', re.IGNORECASE,
)
_BOT_CHALLENGE = re.compile(
    r'(?P<host>[a-z0-9.-]+) Performing security verification '
    r'This website uses a security service to protect against malicious bots\. '
    r'This page is displayed while the website verifies you are not a bot\. '
    r'Verification successful\. Waiting for (?P=host) to res\s*pond '
    r'Ray ID: [a-f0-9]+ Performance and Security by Cloudflare(?: Privacy)?',
    re.IGNORECASE,
)


def _nonblank_lines(text: str) -> str:
    return '\n'.join(line.strip() for line in text.splitlines() if line.strip())


def operational_template(text: str) -> str | None:
    """Recognize whole response envelopes, not words embedded in a paper."""
    normalized = _nonblank_lines(text)
    match = _EDGE_TEMPLATE.fullmatch(normalized)
    if match and match['header'].casefold() in _DENIAL_HEADINGS:
        return 'edge_denial_template'
    if _BOT_CHALLENGE.fullmatch(' '.join(normalized.split())):
        return 'bot_challenge_template'
    from zotero_summarizer.services.library._auth_envelope import authentication_envelope

    if authentication_envelope(normalized):
        return 'authentication_control_envelope'
    if not normalized.startswith('<'):
        return None
    try:
        root = ElementTree.fromstring(normalized)
    except ElementTree.ParseError:
        return None
    # An Error root plus request correlation is an operational API envelope.
    # No HTTP status or authentication cause is inferred from its message/code.
    if root.tag != 'Error':
        return None
    fields = {child.tag: (child.text or '').strip() for child in root}
    if all(fields.get(key) for key in ('Code', 'Message', 'RequestId')):
        return 'request_error_envelope'
    return None


def _unusable(text: str, title: str = '') -> str | None:
    template = operational_template(text)
    if template or not unreadable_source(text, title):
        return template
    normalized = _nonblank_lines(text)
    for match in _EDGE_TEMPLATE.finditer(normalized):
        if match['header'].casefold() in _DENIAL_HEADINGS and normalized[match.end():match.end() + 1] in ('', '\n'):
            return None  # a complete envelope inside other text is not the whole source
    return 'unreadable_source'


def admit_render_sources(content: dict, pdf_content: dict) -> None:
    """Admit selected presentation independently from the optional PDF Q&A body."""
    selected = str(content.get('full_text') or '')
    if not selected.strip():
        # The renderer's existing audit owns empty-extraction errors and details.
        return
    admit_source(selected)
    if content is pdf_content:
        return
    body = str(pdf_content.get('full_text') or '')
    if body.strip() and _unusable(body) is None:
        content['qa_text'] = body
        content['render_sections'] = pdf_content.get('sections') or []
    else:
        content['qa_text'] = ''
        content['render_sections'] = []
        content['qa_diagnostic'] = {
            'code': 'source_unusable' if body.strip() else 'extraction_empty',
            'stage': 'source_admission', 'recovery': 'Provide an original paper PDF for Q&A',
        }


def admit_source(text: str, *, title: str = '') -> None:
    from zotero_summarizer.services.library._review_attempt import record

    record('original', text)
    if not text.strip():
        raise ValueError('Digest assessment requires non-empty source text')
    template = _unusable(text, title)
    if template:
        raise APIError(
            error='source_unusable', message='The selected source is an operational response, not a paper',
            status_code=422, details={
                'stage': 'source_admission', 'recovery': 'Provide an original paper PDF or TeX source',
                'template': template,
            },
        )
