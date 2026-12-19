"""Refresh the four PR totals and publish a cached race for the current IST phase."""
import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

ORGS = ('rust-lang', 'django', 'uutils', 'CachyOS')
PHASES = ('dawn', 'day', 'afternoon', 'dusk', 'night')
AUTHOR = 'Pranjul-00'


def phase_at(hour):
    if 5 <= hour < 7:
        return 'dawn'
    if 7 <= hour < 16:
        return 'day'
    if 16 <= hour < 18:
        return 'afternoon'
    if 18 <= hour < 20:
        return 'dusk'
    return 'night'


def search(org):
    q = f'author:{AUTHOR} is:pr is:merged is:public org:{org}'
    for attempt in range(3):
        if attempt:
            time.sleep(5 * attempt)
        result = subprocess.run(['gh', 'api', '--method', 'GET', 'search/issues',
                                 '-f', f'q={q}', '-f', 'per_page=1'],
                                stdout=subprocess.PIPE, text=True)
        if result.returncode:
            continue
        data = json.loads(result.stdout)
        n = data.get('total_count')
        if data.get('incomplete_results') is False and type(n) is int and n >= 0:
            return n
    raise RuntimeError(f'No complete GitHub result for {org}')


def render(source, target, counts):
    # Preserve the indexed palette, variable frame times and moving row highlights.
    from PIL import GifImagePlugin as gif, Image, ImageChops, ImageDraw, ImageFont
    from functools import lru_cache
    gif.LOADING_STRATEGY = gif.LoadingStrategy.RGB_AFTER_DIFFERENT_PALETTE_ONLY
    race = Image.open(source)
    if race.size != (1200, 800) or race.n_frames != 960:
        raise ValueError('Unexpected Spa layout or frame count')
    palette = race.getpalette()
    font_path = next(p for p in (
        '/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf',
        '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf',
        '/usr/share/fonts/liberation/LiberationSans-Bold.ttf',
    ) if Path(p).exists())

    @lru_cache(None)
    def digits(n, bg):
        # Supersample the digits and use only colors in the source GIF.
        tile = Image.new('RGB', (4*42, 4*27), tuple(palette[3*bg:3*bg+3]))
        draw = ImageDraw.Draw(tile)
        text = str(n)
        size = min(23, 66 / len(text))
        font = ImageFont.truetype(font_path, round(size * 4))
        draw.text((4*39, 4*13), text, font=font, anchor='rm', fill='#ffe36a')
        tile = tile.resize((42, 27), Image.Resampling.LANCZOS)
        return tile.quantize(palette=race, dither=Image.Dither.NONE)

    with target.open('wb') as output:
        prev = None
        for i in range(race.n_frames):
            race.seek(i)
            current = race.copy()
            if current.mode != 'P':
                raise ValueError('Expected a single global palette')
            for org, y in zip(ORGS, (275, 316, 357, 399)):
                current.paste(digits(counts[org], race.getpixel((266, y))), (254, y-13))
            if prev is None:
                for block in gif.getheader(current, info={'loop': 0})[0]:
                    output.write(block)
                rect = (0, 0, *current.size)
            else:
                rect = ImageChops.difference(current, prev).getbbox() or (0, 0, 1, 1)
            patch = current.crop(rect)
            if prev is not None:
                unchanged = ImageChops.difference(patch, prev.crop(rect)).point([255]+[0]*255, 'L')
                patch.paste(255, mask=unchanged)
            for block in gif.getdata(patch, offset=rect[:2], duration=race.info['duration'],
                                     disposal=1, transparency=255):
                output.write(block)
            prev = current
        output.write(b';')


def update(live):
    cache = live / 'phases'
    cache.mkdir(exist_ok=True)
    snapshot = live / 'counts.json'
    old = json.loads(snapshot.read_text()) if snapshot.exists() else {}
    failure = None
    try:
        counts = {org: search(org) for org in ORGS}
    except RuntimeError as exc:
        if not old:
            raise
        failure = str(exc)
        counts = old['counts']
        print('::warning::' + failure + ', keeping previous totals')
    print('Merged public PRs', counts, flush=True)
    # Reuse generated GIFs between phase changes. Changing a template or this
    # renderer invalidates the relevant cached image.
    hashes = {}
    for name in PHASES:
        source = Path(f'spa-{name}.gif')
        target = cache / f'{name}.gif'
        hashes[name] = hashlib.sha256(Path(__file__).read_bytes() + source.read_bytes()).hexdigest()
        if (counts != old.get('counts') or old.get('sources', {}).get(name) != hashes[name]
                or not target.exists()):
            print('Rendering', name, flush=True)
            render(source, target, counts)
    phase = phase_at(datetime.now(ZoneInfo('Asia/Kolkata')).hour)
    print('IST phase', phase)
    active = live / 'spa.gif'
    if phase != old.get('phase') or hashes != old.get('sources') or counts != old.get('counts') or not active.exists():
        active.write_bytes((cache / f'{phase}.gif').read_bytes())
    state = dict(phase=phase, counts=counts, sources=hashes)
    if state != old:
        snapshot.write_text(json.dumps(state, indent=2) + '\n')
    if failure and os.getenv('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a') as out:
            print('stale=true', file=out)


if __name__ == '__main__':
    update(Path(sys.argv[1]))
