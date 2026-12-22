"""Build the offline matching index from a local SilverWiki snapshot.

Save https://silverwiki.pages.dev/ as swiki-home.html alongside its wiki-*.json
parts and db-<ic basename> character head PNGs. Run with the snapshot folder
as the argument. No external URLs are opened by this script.
"""
from pathlib import Path
import json
import re
import sys

import cv2
import numpy as np


def hotel_tags(row,elements):
    # Keep just the mechanics named by the effect. A catalyst's icon colour
    # and its triggered damage element can differ, especially after upgrades.
    text=row['fx'].replace('普通攻击','普攻')
    tags=set()
    for word in ('高频','低频','持续','破韧'):
        if '['+word+']' in text or '['+word+'增势]' in text:tags.add(word)
    for word in ('普攻','技能','绝技','暴击','护盾','治疗','奇袭技','谐振','化解','击晕'):
        if word in text:tags.add(word)
    for element in elements:
        if element in text:tags.add(element)
    return sorted(tags)


def build(source, dest):
    page=(source/'swiki-home.html').read_text(encoding='utf8')
    parts=re.findall(r'wiki-[0-9a-f]+\.json',page)
    if not parts:raise ValueError('Missing SilverWiki data parts')
    rows=[r for part in parts for r in json.loads((source/part).read_bytes())]
    def group(name):return [r for r in rows if r['c']==name]
    items={r['id']:r for r in group('物品')}
    # F2 names are OK-SP config keys. Match material families, not guaranteed
    # drops at a particular difficulty. Weekly rewards verified on the F2 cards.
    targets={'实战锻炼':[f'1120100{i}' for i in range(1,5)],
             '动机分析':[f'122{i}0001' for i in range(2,6)],
             '资金筹集':['1'],'永恒与瞬息':['11300002'],'告别与焚毁':['11300001']}
    for i,element in enumerate(('燃烧','凝结','电激','重力','辐射','纯化','腐化'),1):
        ids=[f'117{tier}000{i}' for tier in range(2,6)]
        if not all(element+'属性' in items[k]['b'] for k in ids):raise ValueError(element)
        targets[element+'实验']=ids
    for i,title in enumerate(('英雄的道路','护卫的刚韧','凶手的执意','亡者的谕示','救星的援手','证人的裁决'),1):
        ids=[f'1140{i}00{tier}' for tier in range(1,5)]
        if not all(items[k]['t'].startswith(title[:2]) for k in ids):raise ValueError(title)
        targets[title]=ids
    names={k:items[k]['t'] for ids in targets.values() for k in ids}
    roles={}
    heads={}
    for role in group('角色'):
        rid=role['id']
        used={it['item_id'] for skill in group('技能') if rid in skill.get('owners',[])
              for lv in skill.get('costs',[]) for it in lv.get('items',[])}
        used.update(it['item_id'] for lv in role['breaks'] for it in lv.get('items',[]))
        goals=[title for title,ids in targets.items() if used.intersection(ids)]
        skins={}
        for skin in role['skins']:
            sid=skin['id']
            skins[sid]=skin['name']
            path=source/('db-'+Path(skin['ic']).name)
            head=cv2.imdecode(np.frombuffer(path.read_bytes(),np.uint8),cv2.IMREAD_COLOR)
            tile=cv2.resize(head,(40,40),interpolation=cv2.INTER_AREA)[5:-5,5:-5]
            heads[sid]=cv2.resize(tile,(15,15),interpolation=cv2.INTER_AREA)
        roles[rid]=dict(name=role['t'],alias=role['b'],targets=goals,skins=skins,
                        element=role['element'],role=role['role'])
    # Priority is a local heuristic, never an official rating.
    def priority(r):
        text=r['fx'].split('。')[0]
        if text.startswith('全队角色的'):
            for index,key in enumerate(('最终伤害','全属性伤害加深','伤害加成','攻击力','暴击率','暴击伤害',
                                        '忽略防御力影响','普通攻击伤害加成','技能伤害加成','绝技伤害加成')):
                if text.startswith('全队角色的'+key):
                    return 100-index*4+{'Ⅰ':1,'Ⅱ':2,'Ⅲ':3}.get(r['t'][-1],0)
        if text.startswith(('进入战斗时暴击率提升','进入战斗时暴击伤害提升')):return 50
        if r.get('kind')=='攻击':return 30
        return 0
    cards={r['id']:[r['t'],priority(r)] for r in group('礼宾卡')}
    gems={r['id']:[r['t'],r['tag']] for r in group('催化剂')}
    elements={role['element'] for role in roles.values()}
    effects={key:{r['id']:hotel_tags(r,elements) for r in group(category)}
             for key,category in (('cards','催化剂'),('gift','礼宾卡'))}
    # Exclusive upgrades appear in the same three-column offer as regular gifts.
    owners={r['name']:rid for rid,r in roles.items()}
    exclusive={}
    for row in group('角色专属强化'):
        if row['t']=='占位配置' or row['kind'] not in owners:continue
        cid=row['id']
        if cid in cards:raise ValueError('Duplicate gift '+cid)
        exclusive[cid]=owners[row['kind']]
        cards[cid]=[row['t'],0]
        effects['gift'][cid]=hotel_tags(row,elements)
    data=dict(source='https://silverwiki.pages.dev/',parts=parts,items=names,targets=targets,
              roles=roles,gift=cards,cards=gems,hotel_effects=effects,exclusive=exclusive)
    (dest/'silver_index.json').write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    np.savez_compressed(dest/'silver_heads.npz',**heads)


if __name__=='__main__':
    build(Path(sys.argv[1]),Path(__file__).resolve().parents[1] / 'assets')
