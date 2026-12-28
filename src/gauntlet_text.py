"""Exact English titles from the Agenda, scoped to verified dungeon controls."""
from game_text import token


def _key(text):
    return token(text).replace('’',"'")


_NAMES={
    'Combat Training':'实战锻炼', 'Motive Analysis':'动机分析', 'Funds Gathering':'资金筹集',
    'Experimentum Ignis':'燃烧实验', 'Experimentum Glaciei':'凝结实验',
    'Experimentum Fulminis':'电激实验', 'Experimentum Gravitatis':'重力实验',
    'Experimentum Radiationis':'辐射实验', 'Experimentum Albi':'纯化实验',
    'Experimentum Ferruginis':'腐化实验',
    "Hero's Path":'英雄的道路', "Guardian's Resilience":'护卫的刚韧',
    "Outlaw's Determination":'凶手的执意', "Victim's Decree":'亡者的谕示',
    "Saviour's Aid":'救星的援手', "Witness's Verdict":'证人的裁决',
}
_GEAR={
    "Wolf King's Hunt":'狼王的狩猎', 'Superintendence':'督察的管制',
    "Rebels' Turmoil":'乱党的骚动', 'Stonefall Artillery':'滚石的炮火',
    'Foreign Challenge':'异国的挑战', 'Knightly Joust':'骑士的决斗',
    'Fleeting Lamplight':'飞驰的灯影', "The Fugitive's Ploy":'逃犯的计谋',
}
_WEEKLY={'The Eternal and the Ephemeral':'永恒与瞬息', 'Farewells and Cinders':'告别与焚毁'}
NAMES={_key(title):name for title,name in (_NAMES|_GEAR|_WEEKLY).items()}
_WIDE={_key(title)+fee:name for group,fee in ((_GEAR,'30'),(_WEEKLY,'60'))
       for title,name in group.items()}
_ROMAN=('I','II','III','IV','V','VI')


def title(text):
    return NAMES.get(_key(text))


def detail(text,rank):
    # Require agreement with the independently detected highlighted row.
    # A character such as the final i in Glaciei is part of the title.
    if not rank or not 1<=rank<=len(_ROMAN):return
    key=_key(text)
    suffix=_ROMAN[rank-1].casefold()
    if key.endswith(suffix):
        name=NAMES.get(key[:-len(suffix)])
        if name:return name,rank


def card_titles(rows):
    """Only join the second printed line of the same card, never its neighbour."""
    for text,x,y in rows:
        key=_key(text)
        name=NAMES.get(key)
        if not name and 194<=y<=230:
            # In wide cards only, OCR can append the cost after the title.
            # A cost here is never a substitute for checking the map and detail.
            name=_WIDE.get(key)
        if name:
            yield name,x,y
            continue
        if key not in ('experimentum',"outlaw's",'theeternalandthe'):continue
        candidates=[NAMES[key+_key(s)] for s,u,t in rows
                    if abs(x-u)<=56 and 12<=t-y<=24 and key+_key(s) in NAMES]
        if len(candidates)==1:yield candidates[0],x,y
