"""Images of page elements, for widgets whose data cannot be read as text (CAP-8).

A screenshot is a last resort: extractors give exact values, cost fewer tokens and work with every
model. Images reach a model only through the look_at tool, which is offered only when the developer
turned screenshots on and the engine's model accepts images. Nothing here imports a framework or an
image library: the adapter produces the bytes, and this module only checks and describes them.
"""

from __future__ import annotations

import base64
import hashlib
import math
import struct
from dataclasses import dataclass, field
from typing import Any

SCREENSHOT_MODES = ('unreadable', 'all')
MIME_TYPES = ('image/png', 'image/jpeg', 'image/webp')
MAX_IMAGE_BYTES = 1_000_000
"""Socket.IO caps a message at 1 MB, and no widget crop needs more."""
MIN_SCREENSHOT_SIZE = 256
MAX_SCREENSHOT_SIZE = 2048


class ImageError(ValueError):
    """An image that cannot be sent. The message is safe to show to the model."""


@dataclass(frozen=True)
class Image:
    """One image, already scaled and encoded. Bytes are checked against their stated type."""

    data: bytes = field(repr=False)
    mime: str
    width: int
    height: int
    note: str = ''
    """What the image leaves out, if anything, for the model to know. Set by the adapter."""

    @classmethod
    def from_bytes(cls, data: bytes) -> Image:
        """Check the bytes, and read the type and size from the image itself rather than trusting a caller."""
        if not isinstance(data, bytes | bytearray) or not data:
            raise ImageError('The capture returned no image.')
        if len(data) > MAX_IMAGE_BYTES:
            raise ImageError(f'The image is larger than {MAX_IMAGE_BYTES // 1000} KB.')
        mime, width, height = sniff(bytes(data))
        if width < 1 or height < 1:
            raise ImageError('The image is empty.')
        return cls(bytes(data), mime, width, height)

    @classmethod
    def from_data_url(cls, url: Any) -> Image:
        if not isinstance(url, str) or not url.startswith('data:image/') or ';base64,' not in url:
            raise ImageError('The capture returned no image.')
        try:
            data = base64.b64decode(url.split(';base64,', 1)[1], validate=True)
        except ValueError as error:
            raise ImageError('The capture returned an invalid image.') from error
        return cls.from_bytes(data)

    @property
    def base64(self) -> str:
        return base64.b64encode(self.data).decode('ascii')

    @property
    def data_url(self) -> str:
        """Built from checked bytes and a known type, so it is safe to put in an <img> source."""
        return f'data:{self.mime};base64,{self.base64}'

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.data).hexdigest()[:16]


@dataclass(frozen=True)
class ToolResult:
    """What a tool returns when it has more than text: the text goes to the model first, then the images."""

    text: str
    images: tuple[Image, ...] = ()


def sniff(data: bytes) -> tuple[str, int, int]:
    """The type, width and height of a PNG, JPEG or WebP, from its header."""
    if data.startswith(b'\x89PNG\r\n\x1a\n') and data[12:16] == b'IHDR':
        width, height = struct.unpack('>II', data[16:24])
        return 'image/png', width, height
    if data.startswith(b'\xff\xd8'):
        return ('image/jpeg', *_jpeg_size(data))
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return ('image/webp', *_webp_size(data))
    raise ImageError('The image is not a PNG, JPEG or WebP.')


def _jpeg_size(data: bytes) -> tuple[int, int]:
    index = 2
    while index + 9 < len(data):
        if data[index] != 0xFF:
            index += 1
            continue
        marker = data[index + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7 or marker == 0xFF:
            index += 1 if marker == 0xFF else 2
            continue
        length = struct.unpack('>H', data[index + 2:index + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack('>HH', data[index + 5:index + 9])
            return width, height
        index += 2 + length
    raise ImageError('The JPEG image has no size.')


def _webp_size(data: bytes) -> tuple[int, int]:
    chunk = data[12:16]
    if chunk == b'VP8X' and len(data) >= 30:
        return 1 + int.from_bytes(data[24:27], 'little'), 1 + int.from_bytes(data[27:30], 'little')
    if chunk == b'VP8L' and len(data) >= 25:
        bits = int.from_bytes(data[21:25], 'little')
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b'VP8 ' and len(data) >= 30:
        width, height = struct.unpack('<HH', data[26:30])
        return width & 0x3FFF, height & 0x3FFF
    raise ImageError('The WebP image has no size.')


def fit(width: float, height: float, longest: int) -> tuple[int, int]:
    """Scale down, never up, so the longest edge is at most longest."""
    scale = min(1.0, longest / max(width, height, 1))
    return max(1, round(width * scale)), max(1, round(height * scale))


# Image tokens, by each provider's published rule. Checked 2026-12-19:
# Claude: one token per 28 x 28 px patch. https://platform.claude.com/docs/en/build-with-claude/vision
# OpenAI GPT-5.x: 32 x 32 px patches times 1.2. https://developers.openai.com/api/docs/guides/images-vision
# Gemini 3: a fixed 1,120 tokens at the default media resolution. https://ai.google.dev/gemini-api/docs/media-resolution

GEMINI_IMAGE_TOKENS = 1120


def image_tokens(width: int, height: int, family: str = 'claude') -> int:
    """Input tokens one image costs. Unknown families use the Claude rule, the most expensive of the three per pixel."""
    if family == 'gemini':
        return GEMINI_IMAGE_TOKENS
    if family == 'openai':
        return math.ceil(math.ceil(width / 32) * math.ceil(height / 32) * 1.2)
    return math.ceil(width / 28) * math.ceil(height / 28)


def max_image_tokens(longest: int, family: str = 'claude') -> int:
    """The most one image of at most longest pixels can cost, used to check the budget before capturing."""
    return image_tokens(longest, longest, family)
