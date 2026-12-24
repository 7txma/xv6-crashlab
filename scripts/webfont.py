#!/usr/bin/env python3
"""Embed the glyphs used by an offline teaching page. Maintainers only.

Pages open without a network, so each one carries a subset of Noto Serif SC and
Tinos (both SIL OFL 1.1) between /*fonts:begin*/ and /*fonts:end*/. Rerun this
after changing visible text. A missing glyph falls back to a system serif.
Needs: pip install fonttools brotli
"""
import argparse
import base64
from html import unescape
from io import BytesIO
from pathlib import Path
import re

BLOCK = re.compile(r'/\*fonts:begin\*/.*?/\*fonts:end\*/', re.S)
LATIN = [*range(0x20, 0x7f), 0xa0, 0x2212]
RANGE = 'U+0020-007E,U+00A0,U+2212'
NOTICE = ('/* Subsets of Noto Serif SC (c) 2017-2024 Adobe and Tinos (c) 2026 The Tinos Project Authors.\n'
          '   SIL Open Font License 1.1, https://openfontlicense.org */')


def cut(source, codes, axes=None):
    from fontTools import subset
    from fontTools.ttLib import TTFont
    from fontTools.varLib.instancer import instantiateVariableFont
    options = subset.Options()
    options.flavor = 'woff2'
    options.hinting = False
    options.layout_features = ['kern', 'tnum', 'lnum', 'halt', 'chws']
    options.drop_tables += ['Debg']
    options.name_IDs = [0, 1, 2, 3, 4, 5, 6, 13, 14]  # keep copyright and license
    font = TTFont(source)
    if axes:
        font = instantiateVariableFont(font, axes)
    work = subset.Subsetter(options)
    work.populate(unicodes=codes)
    work.subset(font)
    out = BytesIO()
    font.flavor = 'woff2'
    font.save(out)
    return base64.b64encode(out.getvalue()).decode('ascii')


def face(family, weight, style, local, encoded, extra=''):
    return (f'@font-face{{font-family:"{family}";font-weight:{weight};font-style:{style};{extra}'
            f'src:{local}url(data:font/woff2;base64,{encoded}) format("woff2")}}')


def embed(page, song, latin):
    text = page.read_text(encoding='utf-8')
    if len(BLOCK.findall(text)) != 1:
        raise SystemExit(f'{page}: expected one font block')
    visible = unescape(BLOCK.sub('', text))
    codes = sorted({ord(c) for c in visible if ord(c) > 0x7e} - set(LATIN))
    faces = [face('CL Song', '200 900', 'normal', '', cut(song, codes + LATIN))]
    for name, weight, style, installed in (
            ('Regular', '100 550', 'normal', 'Times New Roman'),
            ('Bold', '551 900', 'normal', 'Times New Roman Bold'),
            ('Italic', '100 900', 'italic', 'Times New Roman Italic')):
        faces.append(face('CL Latin', weight, style, f'local("{installed}"),',
                          cut(latin / f'Tinos-{name}.ttf', LATIN), f'unicode-range:{RANGE};'))
    block = '/*fonts:begin*/\n' + NOTICE + '\n' + '\n'.join(faces) + '\n/*fonts:end*/'
    page.write_text(BLOCK.sub(lambda _: block, text), encoding='utf-8', newline='\n')
    print(f'{page}: {len(codes)} glyphs, {len(block) // 1024} KiB')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--song', type=Path, required=True, help='NotoSerifSC[wght].ttf')
    parser.add_argument('--latin', type=Path, required=True, help='directory with Tinos-*.ttf')
    parser.add_argument('page', type=Path, nargs='+')
    args = parser.parse_args()
    for page in args.page:
        embed(page, args.song, args.latin)


if __name__ == '__main__':
    main()
