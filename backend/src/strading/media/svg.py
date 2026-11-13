"""Strict SVG validation (owner, D-067: SVG is allowed only with extra security).

SVG is XML that browsers and viewers can execute, so it is never treated as harmless. The file
is **validated, never rewritten**: anything outside a small allowlist of inert drawing elements
rejects the whole file (``TYPE_NOT_ALLOWED``), so the stored bytes and their SHA-256 are exactly
what passed. Parsing uses ``defusedxml``: no DTD, no entities, no external references, so XXE
and entity-expansion ("billion laughs") attacks fail at the parser.

Refused:
* a DOCTYPE, entities or processing instructions other than the XML declaration;
* any element outside ``_ALLOWED`` (script, foreignObject, image, a, iframe, object, embed,
  audio, video, feImage, animate/set/animateMotion/animateTransform, handler, listener …);
* any event-handler attribute (``on…``);
* any link that is not a same-document fragment (``href``/``xlink:href`` must start with ``#``);
* ``javascript:``, ``vbscript:`` or ``data:`` anywhere in an attribute or a style;
* CSS that imports or fetches (``@import``, ``url(`` other than ``url(#id)``, ``expression(``);
* elements or attributes in a namespace other than SVG, XLink, XML and inert editor metadata;
* nesting deeper than ``_MAX_DEPTH`` or more than ``_MAX_ELEMENTS`` elements.
"""

from __future__ import annotations

import re
from pathlib import Path

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import ParseError, iterparse

from strading.media.errors import Rejection

_SVG = "http://www.w3.org/2000/svg"
_XLINK = "http://www.w3.org/1999/xlink"
_XML = "http://www.w3.org/XML/1998/namespace"
# Inert metadata that drawing tools write (Inkscape, Sodipodi, RDF/Dublin Core/Creative Commons).
_EDITOR_NAMESPACES = frozenset(
    {
        "http://www.inkscape.org/namespaces/inkscape",
        "http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd",
        "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
        "http://purl.org/dc/elements/1.1/",
        "http://creativecommons.org/ns#",
        "http://web.resource.org/cc/",
    }
)
_ALLOWED = frozenset(
    {
        "svg", "g", "defs", "symbol", "use", "title", "desc", "metadata", "style",
        "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
        "text", "tspan", "textPath",
        "linearGradient", "radialGradient", "stop", "pattern", "clipPath", "mask", "marker",
        "filter", "feBlend", "feColorMatrix", "feComponentTransfer", "feComposite",
        "feConvolveMatrix", "feDiffuseLighting", "feDisplacementMap", "feDistantLight",
        "feDropShadow", "feFlood", "feFuncA", "feFuncB", "feFuncG", "feFuncR",
        "feGaussianBlur", "feMerge", "feMergeNode", "feMorphology", "feOffset",
        "fePointLight", "feSpecularLighting", "feSpotLight", "feTile", "feTurbulence",
    }
)  # fmt: skip
_DANGEROUS_VALUE = re.compile(r"(?i)(javascript|vbscript|data)\s*:")
_URL = re.compile(r"(?i)url\s*\(\s*['\"]?\s*([^)'\"\s]*)")
_CSS_ACTIVE = re.compile(r"(?i)(@import|expression\s*\()")
_MAX_DEPTH = 64
_MAX_ELEMENTS = 200_000


def _split(tag: str) -> tuple[str, str]:
    if tag.startswith("{"):
        namespace, _, local = tag[1:].partition("}")
        return namespace, local
    return "", tag


def _check_css(text: str) -> None:
    if _CSS_ACTIVE.search(text) or _DANGEROUS_VALUE.search(text):
        raise Rejection("TYPE_NOT_ALLOWED", "active CSS in SVG")
    for target in _URL.findall(text):
        if not target.startswith("#"):
            raise Rejection("TYPE_NOT_ALLOWED", "external url() in SVG")


def _check_attributes(attributes: dict[str, str]) -> None:
    for name, value in attributes.items():
        namespace, local = _split(name)
        if namespace not in ("", _XLINK, _XML, _SVG) and namespace not in _EDITOR_NAMESPACES:
            raise Rejection("TYPE_NOT_ALLOWED", "attribute in an unknown namespace in SVG")
        if local.lower().startswith("on"):
            raise Rejection("TYPE_NOT_ALLOWED", "event handler attribute in SVG")
        if local == "href" and not value.strip().startswith("#"):
            raise Rejection("TYPE_NOT_ALLOWED", "external link in SVG")
        if _DANGEROUS_VALUE.search(value):
            raise Rejection("TYPE_NOT_ALLOWED", "script or data URI in an SVG attribute")
        if local == "style" or "url(" in value.lower():
            _check_css(value)


class _Walker:
    """Checks each element as the parser streams it (start and end events)."""

    def __init__(self) -> None:
        self.depth = 0
        self.elements = 0
        self.root_seen = False
        self.in_metadata = 0

    def start(self, namespace: str, local: str, attributes: dict[str, str]) -> None:
        self.depth += 1
        self.elements += 1
        if self.depth > _MAX_DEPTH or self.elements > _MAX_ELEMENTS:
            raise Rejection("TYPE_NOT_ALLOWED", "SVG too deep or too large")
        if not self.root_seen:
            self.root_seen = True
            if (namespace, local) != (_SVG, "svg"):
                raise Rejection("TYPE_NOT_ALLOWED", "the root element is not <svg>")
        if namespace == _SVG:
            if local not in _ALLOWED:
                raise Rejection("TYPE_NOT_ALLOWED", f"SVG element <{local}> not allowed")
            if local == "metadata":
                self.in_metadata += 1
        elif not (namespace in _EDITOR_NAMESPACES and (self.in_metadata or local == "namedview")):
            raise Rejection("TYPE_NOT_ALLOWED", "element in an unknown namespace in SVG")
        _check_attributes(attributes)

    def end(self, namespace: str, local: str, text: str | None) -> None:
        self.depth -= 1
        if namespace == _SVG and local == "metadata":
            self.in_metadata -= 1
        if namespace == _SVG and local == "style" and text:
            _check_css(text)


def _walk(path: Path, walker: _Walker) -> None:
    for event, element in iterparse(
        str(path), events=("start", "end", "pi"), forbid_dtd=True, forbid_entities=True
    ):
        if event == "pi":  # e.g. <?xml-stylesheet href="https://…"?> fetches external CSS
            raise Rejection("TYPE_NOT_ALLOWED", "processing instruction in SVG")
        namespace, local = _split(element.tag)
        if event == "start":
            walker.start(namespace, local, dict(element.attrib))
        else:
            walker.end(namespace, local, element.text)
            element.clear()


def validate_svg(path: Path) -> None:
    """Raise ``Rejection`` unless ``path`` is an SVG made only of inert drawing content."""
    walker = _Walker()
    try:
        _walk(path, walker)
    except DefusedXmlException:
        raise Rejection("TYPE_NOT_ALLOWED", "DTD or entity in SVG") from None
    except (ParseError, UnicodeDecodeError, ValueError) as exc:
        raise Rejection("CORRUPT", f"SVG does not parse: {type(exc).__name__}") from None
    if not walker.root_seen:
        raise Rejection("CORRUPT", "empty SVG")
