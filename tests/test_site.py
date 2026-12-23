"""The presentation page should not drift away from the project it describes."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
PAGE = (ROOT / 'site' / 'index.html').read_text()


def test_every_image_on_the_page_exists():
    images = re.findall(r'(?:src|srcset|href)="(images/[^"]+)"', PAGE)
    assert images
    for image in images:
        assert (ROOT / 'site' / image).is_file(), image


def test_the_link_preview_image_exists_and_is_small_enough():
    image = re.search(r'property="og:image" content="https://axnsantana\.github\.io/glimpse-ai/([^"]+)"', PAGE)
    assert image
    path = ROOT / 'site' / image.group(1)
    assert path.is_file()
    assert path.stat().st_size < 300_000, 'WhatsApp may skip larger preview images'


def test_the_recordings_match_the_readme():
    """Pages publishes only site/, so the recordings are copies. Replace both when one changes."""
    recordings = re.findall(r'src="images/([^"]+\.gif)"', PAGE)
    assert recordings
    for name in recordings:
        assert (ROOT / 'site/images' / name).read_bytes() == (ROOT / 'docs/images' / name).read_bytes(), name


def test_every_repository_link_points_at_a_real_file():
    paths = re.findall(r'github\.com/axnsantana/glimpse-ai/blob/main/([^"#]+)', PAGE)
    assert paths
    for path in paths:
        assert (ROOT / path).is_file(), path


def test_every_example_is_listed():
    for path in (ROOT / 'examples').glob('*.py'):
        assert f'examples/{path.name}' in PAGE, path.name


def test_install_requirements_match_the_project():
    project = (ROOT / 'pyproject.toml').read_text()
    assert re.search(r'nicegui>=3\.19\.0,<5', project) and 'NiceGUI 3.19 or 4' in PAGE
    assert 'requires-python = ">=3.11"' in project and 'Python 3.11 or later' in PAGE


def test_the_page_loads_no_tracking_or_unknown_scripts():
    assert not re.findall(r'<script[^>]+src=', PAGE), 'the page has one small inline script and needs nothing else'
    links = re.findall(r'<link[^>]+>', PAGE)
    # A canonical link only names the page's own address. The browser does not load it.
    links.remove('<link rel="canonical" href="https://axnsantana.github.io/glimpse-ai/">')
    hosts = {host for link in links for host in re.findall(r'href="https://([^/"]+)', link)}
    assert hosts <= {'fonts.googleapis.com', 'fonts.gstatic.com'}
