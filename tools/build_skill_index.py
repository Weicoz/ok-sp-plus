"""Build matching references from a SilverWiki snapshot, without network access.

Pass the folder containing swiki-home.html, the linked wiki-*.json files
and the original icons/ tree. Writes the index and mask archive in assets/.
The full descriptions and standalone 技能图鉴.html stay in the snapshot.
"""
import argparse
from base64 import b64encode
from collections import defaultdict
from html import escape
import json
from pathlib import Path
import re

import cv2
import numpy as np


SITE = 'https://silverwiki.pages.dev/'
LABELS = {1: '普攻', 2: '技能', 3: '绝技', 4: '奇袭技', 6: '被动手法'}


def load_rows(folder):
    page = (folder / 'swiki-home.html').read_text(encoding='utf8')
    parts = list(dict.fromkeys(re.findall(r'wiki-[0-9a-f]+\.json', page)))
    if not parts:
        raise ValueError('No versioned wiki parts found')
    rows = [row for name in parts for row in json.loads((folder / name).read_bytes())]
    return parts, rows


def silhouette(folder, path):
    if not re.fullmatch(r'icons/(?:[\w-]+/)*[\w-]+\.png', path):
        raise ValueError(f'Invalid skill icon path: {path}')
    image = cv2.imdecode(np.frombuffer((folder / path).read_bytes(), np.uint8), cv2.IMREAD_UNCHANGED)
    if image is None or image.ndim != 3 or image.shape[2] != 4 or image.dtype != np.uint8:
        raise ValueError(f'Expected RGBA icon: {path}')
    # Hidden RGB varies across exports. Compare the alpha shape, not the white
    # foreground brightness, which can change with HUD state.
    mask = cv2.resize(image[:, :, 3], (64, 64), interpolation=cv2.INTER_AREA)
    if mask.min() == mask.max():
        raise ValueError(f'Empty silhouette: {path}')
    return mask


def render_catalog(folder, index, roster, notes):
    """Make an offline, searchable reference using only local PNG files."""
    articles = []
    for rid, hero in index['roles'].items():
        meta = roster[rid]
        cards = []
        for skill in hero['skills']:
            icon = '<span class="absent">暂无图标</span>'
            if skill['icon']:
                data = b64encode((folder / skill['icon']).read_bytes()).decode('ascii')
                icon = f'<img alt="" width="56" height="56" src="data:image/png;base64,{data}">'
            flag = '共享轮廓' if skill['mask'] in index['shared_masks'] else ''
            slot = escape(skill['slot'])
            cards.append(
                f'<li data-slot="{slot}" data-hints="{escape(" ".join(skill["mentions"]))}">'
                f'<div class="icon">{icon}</div><div><small>{slot} <em>{flag}</em></small>'
                f'<h3>{escape(skill["name"])}</h3><p>{escape(notes[skill["id"]])}</p></div></li>')
        articles.append(
            f'<article><header><h2>{escape(hero["name"])}</h2>'
            f'<span>{escape(meta["element"])} · {escape(meta["role"])}</span>'
            f'<span>绝技准备上限 {escape(str(hero["ultimate_max"]))}</span>'
            f'<a href="{SITE}character.html?id={escape(rid)}" target="_blank" rel="noopener">'
            f'Wiki 详情 ↗</a></header><ul>{"".join(cards)}</ul></article>')
    template = Path(__file__).with_name('skill_catalog.html').read_text(encoding='utf8')
    (folder / '技能图鉴.html').write_text(template.replace('<!-- roles -->', ''.join(articles)),
                                         encoding='utf8')


def build(folder, dest):
    parts, rows = load_rows(folder)
    roster = json.loads((dest / 'silver_index.json').read_bytes())['roles']
    by_owner = defaultdict(dict)
    for row in rows:
        # Match SilverWiki's character view. Type 5 is not a second passive.
        if row['c'] != '技能' or row['type'] == 5:
            continue
        for owner in row['owners']:
            kind = row['type']
            if kind not in LABELS or kind in by_owner[owner]:
                raise ValueError(f'Unexpected skill slot: {owner}/{kind}')
            by_owner[owner][kind] = row

    roles, masks, images, groups = {}, {}, {}, defaultdict(list)
    descriptions = {}
    for hero in rows:
        if hero['c'] != '角色':
            continue
        rid = hero['id']
        slots = by_owner[hero['dev']]
        if (rid in roles or roster[rid]['name'] != hero['t'] or slots.keys() != LABELS.keys()):
            raise ValueError(f'Check roster and skills for {rid}')
        skills = []
        for kind, label in LABELS.items():
            row = slots[kind]
            sid = row['id']
            if not row['b'] or not row['brief']:
                raise ValueError(f'Missing description: {sid}')
            descriptions[sid] = dict(name=row['t'], brief=row['brief'], description=row['b'])
            path = row.get('ic') or None
            key = None
            if path:
                mask = silhouette(folder, path)
                key = images.setdefault(mask.tobytes(), sid)
                masks[key] = mask
                groups[key].append(sid)
            # Resource names are text hints only. A duration, passive cooldown
            # or resource regeneration rate is not an active skill cooldown.
            mentions = list(dict.fromkeys(re.findall(r'【([^】\n]+)】', row['b'])))
            skills.append(dict(id=sid, slot=label, name=row['t'], icon=path, mask=key,
                               mentions=mentions))
        roles[rid] = dict(name=hero['t'], ultimate_max=hero['ultReadyMax'], skills=skills)
    if roles.keys() != roster.keys():
        raise ValueError('Snapshot does not cover the local roster')
    shared = {key: ids for key, ids in groups.items() if len(ids) > 1}
    index = dict(source=SITE, parts=parts, roles=roles, shared_masks=shared)
    notes = json.loads((dest / 'silver_skill_notes.json').read_bytes())
    if notes.keys() != descriptions.keys():
        raise ValueError(f'Check skill notes: {notes.keys() ^ descriptions.keys()}')
    render_catalog(folder, index, roster, notes)
    # Keep the long-form source text with the local snapshot only.
    (folder / 'descriptions.json').write_text(json.dumps(descriptions, ensure_ascii=False, indent=2)
                                               + '\n', encoding='utf8')
    (dest / 'silver_skills.json').write_text(json.dumps(index, ensure_ascii=False, indent=2)
                                            + '\n', encoding='utf8', newline='\n')
    np.savez_compressed(dest / 'silver_skill_icons.npz', **masks)
    print(f'{len(roles)} roles, {len(descriptions)} skills, {len(masks)} distinct masks')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    args = parser.parse_args()
    build(args.snapshot, Path(__file__).resolve().parents[1] / 'assets')
