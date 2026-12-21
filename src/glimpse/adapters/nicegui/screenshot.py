"""Images of single elements, for the look_at tool (CAP-8).

Two ways, tried in order:

1. On the server, when the server already holds the picture. A ui.pyplot or ui.matplotlib figure
   lives in Python, so it is rendered with savefig, with no round trip to the browser.
2. In the browser, by drawing the element's graphics onto one canvas: its canvases (ECharts,
   three.js, Plotly's WebGL layer), images (map tiles, markers, pictures), SVGs (Plotly, Highcharts,
   Mermaid, Leaflet vectors) and the current frame of a video. HTML text and controls inside the
   element are not drawn, and the model is told so.

Only the element is drawn, never what overlaps it, so the panel, tooltips and dialogs stay out of the
image. Descendants that the developer withheld are painted over before the image leaves the browser.
The browser scales the image to the longest edge and encodes it, so it fits in one Socket.IO message,
and the server checks the bytes again before anything is sent to a model.
"""

from __future__ import annotations

import io
import json
import logging
from dataclasses import replace
from types import MappingProxyType
from typing import Any

from nicegui.client import Client
from nicegui.element import Element

from ...images import Image, ImageError, fit
from ...page import ElementSnapshot
from . import _compat, extractors
from .capture import get_meta

log = logging.getLogger('glimpse')

CAPTURE_TIMEOUT = 3.0
"""Seconds to wait for the browser, which waits up to 1.5 s itself for images to load."""
MAX_DPI = 300
MAX_DATA_URL_CHARS = 900_000
"""Under Socket.IO's 1 MB message limit, with room for the rest of the message."""

GRAPHICS_ONLY = ('Only the graphics of this element are in the image: its canvases, pictures, SVG drawings and video '
                 'frame. HTML text, labels and controls inside it are left out.')

_SCRIPT = r'''
const LABELS = '.leaflet-control-attribution, .leaflet-popup-content, .leaflet-tooltip';
const ROOT_ID = %(dom_id)s, LONGEST = %(longest)d, MASKS = %(masks)s, NODE_ID = %(node_id)d;
const root = document.getElementById(ROOT_ID);
if (!root) return {error: 'unmounted'};
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const frame = () => new Promise((resolve) => requestAnimationFrame(() => resolve()));
await frame(); await frame();
const box = root.getBoundingClientRect();
if (box.width < 2 || box.height < 2) return {error: 'hidden'};
const media = root.matches('canvas, img, svg, video') ? [root] : [...root.querySelectorAll('canvas, img, svg, video')];
const pending = media.filter((node) => node.tagName === 'IMG' && !node.complete);
await Promise.race([Promise.all(pending.map((node) => node.decode().catch(() => null))), sleep(1500)]);

const masks = MASKS.map((id) => document.getElementById(id)).filter(Boolean);
const masked = (node) => masks.some((mask) => mask.contains(node));
const shown = (node) => {
  const rect = node.getBoundingClientRect();
  if (rect.width < 1 || rect.height < 1) return false;
  for (let current = node; current && current !== root.parentElement; current = current.parentElement) {
    const style = getComputedStyle(current);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
  }
  return true;
};
const scale = Math.min(LONGEST / Math.max(box.width, box.height), Math.max(window.devicePixelRatio || 1, 1));
const canvas = document.createElement('canvas');
canvas.width = Math.max(1, Math.round(box.width * scale));
canvas.height = Math.max(1, Math.round(box.height * scale));
const context = canvas.getContext('2d');
let background = 'rgb(255, 255, 255)';
for (let current = root; current; current = current.parentElement) {
  const color = getComputedStyle(current).backgroundColor;
  if (color && color !== 'transparent' && !/rgba\(.*,\s*0\)$/.test(color)) { background = color; break; }
}
context.fillStyle = background;
context.fillRect(0, 0, canvas.width, canvas.height);
context.scale(scale, scale);

const readable = (source) => {
  try {
    const probe = document.createElement('canvas');
    probe.width = probe.height = 1;
    const probeContext = probe.getContext('2d');
    probeContext.drawImage(source, 0, 0, 1, 1);
    probeContext.getImageData(0, 0, 1, 1);
    return true;
  } catch (error) { return false; }
};
const corsCopy = async (url) => {
  // A picture from another site taints the canvas unless that site allows it. Fetching it again
  // without credentials works when the site sends CORS headers, as most tile servers do.
  try {
    const response = await fetch(url, {mode: 'cors', credentials: 'omit'});
    return response.ok ? await createImageBitmap(await response.blob()) : null;
  } catch (error) { return null; }
};
const svgImage = (svg, rect) => new Promise((resolve) => {
  const copy = svg.cloneNode(true);
  copy.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
  copy.setAttribute('width', rect.width);
  copy.setAttribute('height', rect.height);
  // rect is where the SVG is after its CSS transform, so the copy must not apply it again. Leaflet moves its
  // shapes layer this way: with the transform kept, a map's areas and routes were drawn away from their place.
  copy.style.transform = 'none';
  // HTML inside an SVG taints the canvas, so labels drawn as HTML, as Mermaid's are, become plain SVG text.
  const originals = svg.querySelectorAll('foreignObject');
  copy.querySelectorAll('foreignObject').forEach((node, index) => {
    const text = document.createElementNS('http://www.w3.org/2000/svg', 'text');
    const width = parseFloat(node.getAttribute('width')) || 0, height = parseFloat(node.getAttribute('height')) || 0;
    text.setAttribute('x', (parseFloat(node.getAttribute('x')) || 0) + width / 2);
    text.setAttribute('y', (parseFloat(node.getAttribute('y')) || 0) + height / 2);
    text.setAttribute('text-anchor', 'middle');
    text.setAttribute('dominant-baseline', 'central');
    const source = originals[index];
    const font = source ? getComputedStyle(source.firstElementChild || source) : null;
    if (font) { text.setAttribute('font-family', font.fontFamily); text.setAttribute('font-size', font.fontSize);
                text.setAttribute('fill', font.color); }
    text.textContent = (node.textContent || '').trim();
    node.replaceWith(text);
  });
  const style = getComputedStyle(svg);
  if (!copy.style.fontFamily) copy.style.fontFamily = style.fontFamily;
  if (!copy.style.fontSize) copy.style.fontSize = style.fontSize;
  const url = URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(copy)], {type: 'image/svg+xml'}));
  const image = new Image();
  image.onload = () => { URL.revokeObjectURL(url); resolve(image); };
  image.onerror = () => { URL.revokeObjectURL(url); resolve(null); };
  image.src = url;
});

// A three.js scene clears its WebGL buffer after each frame, so render once more and draw in the same task.
const component = NODE_ID >= 0 ? getElement(NODE_ID) : null;
const rerender = () => {
  try {
    if (component && component.renderer && component.scene && component.camera) {
      component.renderer.render(component.scene, component.camera);
    }
  } catch (error) { /* drawn as is */ }
};

let drawn = 0, skipped = 0, broken = 0;
const layers = media.filter((node) => !(node.tagName.toLowerCase() === 'svg' && node.parentElement
  && node.parentElement.closest('svg')) && !masked(node) && shown(node));
const sources = [];
for (const node of layers) {
  const tag = node.tagName.toLowerCase();
  const rect = node.getBoundingClientRect();
  let source = node;
  if (tag === 'img' && !node.naturalWidth) { broken += 1; continue; }
  if (tag === 'svg') source = await svgImage(node, rect);
  else if ((tag === 'img' || tag === 'video') && !readable(node)) source = await corsCopy(node.currentSrc || node.src);
  sources.push([node, rect, source]);
}
rerender();
for (const [node, rect, source] of sources) {
  if (!source || (source !== node && !readable(source))) { skipped += 1; continue; }
  context.globalAlpha = Math.max(0, Math.min(1, parseFloat(getComputedStyle(node).opacity) || 1));
  try {
    context.drawImage(source, rect.left - box.left, rect.top - box.top, rect.width, rect.height);
    drawn += 1;
  } catch (error) { skipped += 1; }
}
context.globalAlpha = 1;
// Labels that a map draws as HTML over its tiles, such as the attribution, popups and tooltips.
for (const label of root.querySelectorAll(LABELS)) {
  const text = (label.innerText || '').trim();
  if (!text || masked(label) || !shown(label)) continue;
  const rect = label.getBoundingClientRect(), style = getComputedStyle(label);
  const fill = style.backgroundColor;
  context.fillStyle = fill && fill !== 'transparent' && !/rgba\(.*,\s*0\)$/.test(fill) ? fill : 'rgba(255, 255, 255, 0.8)';
  context.fillRect(rect.left - box.left, rect.top - box.top, rect.width, rect.height);
  const size = parseFloat(style.fontSize) || 12, lines = text.split(/\n+/);
  const left = rect.left - box.left + (parseFloat(style.paddingLeft) || 0);
  const top = rect.top - box.top + (parseFloat(style.paddingTop) || 0);
  context.font = `${style.fontWeight} ${size}px ${style.fontFamily}`;
  context.fillStyle = style.color;
  context.textBaseline = 'top';
  lines.forEach((line, index) => context.fillText(line.trim(), left, top + index * size * 1.25,
                                                  Math.max(1, rect.right - box.left - left)));
}
context.fillStyle = 'rgb(128, 128, 128)';
for (const mask of masks) {
  if (!root.contains(mask)) continue;
  const rect = mask.getBoundingClientRect();
  context.fillRect(rect.left - box.left, rect.top - box.top, rect.width, rect.height);
}
if (!drawn) return {error: skipped ? 'blocked' : (broken ? 'unloaded' : 'nothing')};
let url;
try {
  url = canvas.toDataURL('image/webp', 0.85);
  if (!url.startsWith('data:image/webp')) url = canvas.toDataURL('image/jpeg', 0.85);
  if (url.length > %(max_chars)d) url = canvas.toDataURL('image/jpeg', 0.6);
} catch (error) { return {error: 'blocked'}; }
if (url.length > %(max_chars)d) return {error: 'large'};
return {url, drawn, skipped, broken};
'''

_ERRORS = MappingProxyType({
    'unmounted': 'is not shown in the browser right now, so it cannot be captured.',
    'hidden': 'has no size on screen right now, so it cannot be captured.',
    'blocked': 'could not be captured, because its pictures come from another site that does not allow it.',
    'nothing': 'has no graphics to capture: no canvas, picture, SVG drawing or video.',
    'unloaded': 'could not be captured, because its pictures have not loaded in the browser.',
    'large': 'is too detailed to send as an image at this size.',
})


async def capture_element(client: Client, snapshot: ElementSnapshot, longest: int,
                          exclude_fields: Any = ()) -> Image:
    """An image of one element, with a note on what it leaves out. Raises ImageError with a reason."""
    element = client.elements.get(snapshot.handle) if snapshot.handle is not None else None
    if element is None:
        raise ImageError(f'{snapshot.id} is no longer on the page.')
    figure = _figure(element)
    if figure is not None:
        return _render_figure(figure, longest)
    script = _SCRIPT % {
        'dom_id': json.dumps(element.html_id),
        'longest': longest,
        'masks': json.dumps(_masks(element, exclude_fields)),
        'node_id': element.id if 'Scene' in _compat.class_names(element) else -1,
        'max_chars': MAX_DATA_URL_CHARS,
    }
    try:
        result = await client.run_javascript(script, timeout=CAPTURE_TIMEOUT)
    except TimeoutError:
        raise ImageError(f'{snapshot.id} took too long to capture.') from None
    if not isinstance(result, dict):
        raise ImageError(f'{snapshot.id} could not be captured, because the browser did not answer.')
    if result.get('error'):
        raise ImageError(f'{snapshot.id} {_ERRORS.get(str(result["error"]), "could not be captured.")}')
    image = Image.from_data_url(result.get('url'))
    note = GRAPHICS_ONLY
    if result.get('skipped'):
        note += f' {int(result["skipped"])} picture(s) inside it could not be drawn, because another site does not allow it.'
    if result.get('broken'):
        note += f' {int(result["broken"])} picture(s) inside it had not loaded, so they are missing.'
    return replace(image, note=note)


def _figure(element: Element) -> Any:
    names = _compat.class_names(element)
    if 'Pyplot' in names:
        return getattr(element, 'fig', None)
    if 'Matplotlib' in names:
        return getattr(element, 'figure', None)
    return None


def _render_figure(figure: Any, longest: int) -> Image:
    """A matplotlib figure, rendered on the server at a size that fits the longest edge."""
    width, height = figure.get_size_inches()
    target_width, _ = fit(width * MAX_DPI, height * MAX_DPI, longest)
    dpi = max(10.0, target_width / width)
    buffer = io.BytesIO()
    # No metadata: the Software field names the matplotlib version, which a model does not need.
    figure.savefig(buffer, format='png', dpi=dpi, metadata={'Software': None})
    return Image.from_bytes(buffer.getvalue())


def _masks(root: Element, exclude_fields: Any) -> list[str]:
    """Browser IDs of descendants to paint over: withheld elements and sensitive inputs, as the text walk withholds them."""
    masks = []

    class _Walker:
        pass

    walker = _Walker()
    walker.exclude_fields = exclude_fields  # type: ignore[attr-defined]
    for element in root.descendants():
        if element is root:
            continue
        meta = get_meta(element)
        available = meta.get('available', True)
        if callable(available):
            try:
                available = available()
            except Exception:
                available = False
        if meta.get('excluded') or not available or meta.get('screenshot') is False:
            masks.append(element.html_id)
            continue
        if 'ValueElement' in _compat.class_names(element):
            label = str(element.props.get('label') or '')
            if extractors._is_sensitive_input(element, label, walker):
                masks.append(element.html_id)
    return masks
